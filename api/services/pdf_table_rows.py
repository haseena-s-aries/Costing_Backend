"""Recover priced rows of clearly ruled PDF tables that the model skipped.

A table qualifies when its header row names a description column and a
price column (a currency code such as USD/AED, or Amount/Rate/Price/Charge).
Each data row with a description and a numeric price becomes a row with
that currency, its "Unit Type"/"Unit"/"Per" cell as the unit and its
comments/remarks as an attribute. A recovered row is only added when no
extracted row already has the same price, currency and a matching name, so
model rows are never duplicated or replaced.
"""
import io
import re
from decimal import Decimal, InvalidOperation

CURRENCY = re.compile(r"^(USD|AED|EUR|GBP|SGD|CNY|RMB|INR|SAR|QAR|KWD|OMR|BHD|JPY|AUD|CAD)$", re.I)
DESCRIPTION = re.compile(r"^(?:description|charge(?:s)?(?:\s+name)?|item(?:\s+description)?|particulars|service(?:s)?|details)$", re.I)
PRICE = re.compile(r"^(?:amount|rate|price|unit\s+price|charge|cost)(?:\s*\(?([A-Z]{3})\)?)?$", re.I)
UNIT = re.compile(r"^(?:unit(?:\s+type)?|uom|per|basis)$", re.I)
NOTE = re.compile(r"^(?:comments?|remarks?|notes?)$", re.I)
STOP = re.compile(r"^\s*(?:sub\s*total|grand\s+total|total|net\s+amount|vat|tax)\b", re.I)


def _clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _number(value):
    text = _clean(value).replace(",", "")
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _unit(value):
    text = _clean(value)
    match = re.match(r"^per\s+(.+)$", text, re.I)
    return (match[1] if match else text).replace(" /PER ", "/").lower() or None


def table_rows(file_bytes):
    import pdfplumber
    rows = []
    try:
        pdf = pdfplumber.open(io.BytesIO(file_bytes))
    except Exception:
        return rows
    with pdf:
        for page_number, page in enumerate(pdf.pages, 1):
            for table in page.extract_tables() or []:
                if not table:
                    continue
                header = [_clean(cell) for cell in table[0]]
                desc = next((i for i, h in enumerate(header) if DESCRIPTION.match(h)), None)
                price, code = None, None
                for i, h in enumerate(header):
                    if CURRENCY.match(h):
                        price, code = i, h.upper()
                        break
                    match = PRICE.match(h)
                    if match and price is None:
                        price, code = i, (match[1] or '').upper() or None
                if desc is None or price is None:
                    continue
                unit = next((i for i, h in enumerate(header) if UNIT.match(h)), None)
                note = next((i for i, h in enumerate(header) if NOTE.match(h)), None)
                if note is None:
                    # An unlabelled text column after the price holds comments.
                    note = next((i for i in range(price + 1, len(header)) if not header[i]
                                 and any(_clean(r[i]) for r in table[1:] if i < len(r))), None)
                for raw in table[1:]:
                    cells = [_clean(c) for c in raw]
                    name = cells[desc] if desc < len(cells) else ''
                    amount = _number(cells[price]) if price < len(cells) else None
                    if not name or amount is None or STOP.match(name):
                        continue
                    attrs = []
                    comment = cells[note] if note is not None and note < len(cells) else ''
                    if comment:
                        attrs.append({'label': 'Comments', 'value': comment})
                    rows.append({
                        'row_type': 'CHARGE', 'product_name': name, 'display_name': name,
                        'quantity': None, 'uom': _unit(cells[unit]) if unit is not None and unit < len(cells) else None,
                        'unit_price': str(amount), 'line_total': None, 'currency': code,
                        'page_number': page_number, 'extra_attributes': attrs,
                        'source_row_id': f"pdf-table:{page_number}:{len(rows)}",
                        '_pdf_table_row': True,
                    })
    return rows


def recover_table_rows(result, file_bytes):
    recovered = table_rows(file_bytes)
    if not recovered:
        return result
    items = list(result.get('items') or [])

    def tokens(value):
        return set(re.findall(r"[a-z0-9]{3,}", str(value or '').split('|')[0].casefold())) - {'charges', 'charge'}

    def amount(value):
        try:
            return Decimal(str(value).replace(',', ''))
        except (InvalidOperation, ValueError):
            return None

    added = []
    for row in recovered:
        present = any(amount(item.get('unit_price')) == Decimal(row['unit_price'])
                      and (not item.get('currency') or not row['currency'] or item.get('currency') == row['currency'])
                      and (tokens(item.get('product_name')) & tokens(row['product_name'])
                           or not tokens(row['product_name']))
                      for item in items)
        if present:
            continue
        row['supplier_name'] = result.get('supplier_name')
        row['purchase_date'] = result.get('document_date')
        row['currency'] = row['currency'] or result.get('currency')
        added.append(row)
    if added:
        result = dict(result, items=items + added)
        result['_pdf_table_rows_added'] = len(added)
    return result


# Invoice charge lines with a foreign-currency amount and its local
# equivalent: "FREIGHT CHARGE 1.000 30,360.00 USD 3.685000 30360.000 111876.600 0%".
CONVERTED_LINE = re.compile(
    r"^\s*(?:\d+\s+)?(?P<name>[A-Za-z][^\n]*?)\s+(?P<qty>\d+(?:\.\d+)?)\s+(?P<unit>\d[\d,]*\.\d+)\s+"
    r"(?P<cur>[A-Z]{3})\s+(?P<roe>\d+\.\d{3,})\s+(?P<amount>\d[\d,]*\.\d+)\s+(?P<local>\d[\d,]*\.\d+)")
LOCAL_HEADER = re.compile(r"\b(?:amount\s+)?in\s+(?P<code>[A-Z]{3})\b", re.I)


def fix_converted_amounts(result, file_bytes):
    """Keep each charge in the currency it is priced in. A row whose unit
    price is in USD but whose total/currency came from the local-currency
    equivalent column (ROE != 1) gets its printed currency and amount; the
    local amount and exchange rate are kept as attributes."""
    from api.services.freight_quote_sections import pdf_text
    text = pdf_text(file_bytes)
    if not text or not re.search(r"\bROE\b|rate\s+of\s+exchange|exchange\s+rate", text, re.I):
        return result
    header = LOCAL_HEADER.search(text)
    local_code = header['code'].upper() if header else None
    lines = [m for m in (CONVERTED_LINE.match(line) for line in text.splitlines()) if m]
    if not lines:
        return result

    def amount(value):
        try:
            return Decimal(str(value).replace(',', ''))
        except (InvalidOperation, ValueError):
            return None

    def key(value):
        return re.sub(r"[^a-z0-9]", "", str(value or '').casefold())

    for item in result.get('items') or []:
        for match in lines:
            roe = amount(match['roe'])
            if not roe or roe == 1 or amount(item.get('unit_price')) != amount(match['unit']):
                continue
            name, source = key(item.get('product_name')), key(match['name'])
            if not name or not (name.startswith(source) or source.startswith(name)):
                continue
            item['currency'] = match['cur']
            item['line_total'] = str(amount(match['amount']))
            attrs = [a for a in item.get('extra_attributes') or []
                     if str((a or {}).get('label', '')).casefold() not in {'roe', 'amount in local currency'}]
            attrs.append({'label': 'ROE', 'value': match['roe']})
            attrs.append({'label': f"Amount in {local_code}" if local_code else 'Amount in local currency',
                          'value': str(amount(match['local']))})
            item['extra_attributes'] = attrs
            item['_currency_from_source_line'] = True
            break
    return result


LUMP_SUM_LINE = re.compile(
    r"(?P<cur>\b[A-Z]{3}\b)\s*(?P<amount>\d[\d,]*(?:\.\d+)?)\s*(?:/-|/=)?\s*"
    r"(?:for|till|up\s*to|upto)\s+(?:the\s+first\s+)?(?P<n>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>hrs?|hours?|days?|trips?|shifts?)\b[^\n]{0,20}?\(?\s*(?:lump\s*-?\s*sum|LS)\b",
    re.I)


def fix_split_lump_sums(result, file_bytes):
    """A price printed as a lump sum for a stated period ("USD 1,600 for
    08 hrs (lumpsum)") is one price, not period x rate. When a row has that
    currency, the stated period as quantity and quantity x unit price equal
    to the lump sum, it becomes one lump-sum row: unit price = the amount,
    no quantity, unit LS, with the period kept as a detail."""
    from api.services.freight_quote_sections import pdf_text
    text = pdf_text(file_bytes)
    if not text:
        return result
    sums = list(LUMP_SUM_LINE.finditer(text))
    if not sums:
        return result

    def number(value):
        try:
            return Decimal(str(value).replace(',', '').strip())
        except (InvalidOperation, ValueError):
            return None

    for item in result.get('items') or []:
        qty, unit = number(item.get('quantity')), number(item.get('unit_price'))
        row_total = number(item.get('line_total'))
        currency = str(item.get('currency') or '').upper()
        if not qty or qty <= 1 or (not unit and not row_total):
            continue
        for match in sums:
            total, period = number(match['amount']), number(match['n'])
            if match['cur'].upper() != currency or period != qty or total is None:
                continue
            # the row's own figures must agree with the printed lump sum:
            # unit price x period, or a row total with no unit price
            if unit and abs(qty * unit - total) > Decimal('0.01'):
                continue
            if not unit and abs(row_total - total) > Decimal('0.01'):
                continue
            word = match['unit'].lower().rstrip('s')
            word = {'hr': 'hour'}.get(word, word)
            label = f"{period.normalize():f} {word}{'s' if period != 1 else ''}"
            item['unit_price'] = str(total)
            item['line_total'] = str(total)
            item['quantity'] = None
            item['uom'] = 'LS'
            name = str(item.get('product_name') or '')
            name = re.sub(r"\s*[-–|]\s*for\s+\d+(?:\.\d+)?\s*(?:hrs?|hours?|days?|trips?|shifts?)\b\.?\s*$",
                          '', name, flags=re.I).strip()
            if name:
                item['product_name'] = name
            attrs = [a for a in item.get('extra_attributes') or []
                     if str((a or {}).get('label', '')).casefold() != 'lump sum period']
            attrs.append({'label': 'Lump sum period', 'value': label})
            item['extra_attributes'] = attrs
            item['_lump_sum_from_source_line'] = True
            break

    # The same lump sum may already be present as a more detailed row (read
    # straight from the quote text). Keep that one, not both.
    period_words = {'for', 'hr', 'hrs', 'hour', 'hours', 'day', 'days', 'trip', 'trips',
                    'shift', 'shifts', 'lumpsum', 'lump', 'sum', 'ls', 'first', 'till', 'upto'}

    def words(value):
        # the period wording ("FOR 08 HRS", "(LUMPSUM)") is not part of the item
        return {w for w in re.findall(r"[a-z0-9]+", str(value or '').casefold())
                if w not in period_words and not w.isdigit()}

    items = result.get('items') or []

    def repeated(item):
        if not item.get('_lump_sum_from_source_line'):
            return False
        mine = words(item.get('product_name'))
        return any(
            other is not item and not other.get('_lump_sum_from_source_line')
            and number(other.get('unit_price')) == number(item.get('unit_price'))
            and other.get('quantity') in (None, '', 0)
            and (other.get('currency') or None) == (item.get('currency') or None)
            and (other.get('supplier_name') or None) == (item.get('supplier_name') or None)
            and str(other.get('purchase_date') or '') == str(item.get('purchase_date') or '')
            and mine and mine < words(other.get('product_name'))
            for other in items)

    if any(repeated(item) for item in items):
        result['items'] = [item for item in items if not repeated(item)]
    return result
