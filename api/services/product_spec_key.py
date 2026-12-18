"""Rule-based spec-key extractor for item descriptions.

Pulls the values that tell two items apart (model codes, cable/dimension sizes,
voltage, current, power, thread/nominal sizes, IP rating) out of free text, then
compares two items:
    'conflict' - a value type is present on both items and the values differ
    'match'    - no conflict and a strong value is shared (model code, or cable
                 family + size)
    'unknown'  - nothing in common to decide on (let the embedding / a person decide)

No supplier- or file-specific rules. Nothing is guessed: a value that is not
written in the text is simply missing.
"""
import re

_NUM = r"\d+(?:\.\d+)?"
_X = r"[x×\*]"
_MARK = r"(?:\s*\([LWHDTBR]\))?"          # 700(L)x700(W)x500(H)

SIZE_RE = re.compile(
    rf"(?<![\w.])({_NUM}(?:\s*(?:mm|cm))?{_MARK}\s*{_X}\s*{_NUM}{_MARK}(?:\s*{_X}\s*{_NUM}{_MARK})?)"
    r"(?:\s*(?:mm2|mm²|sqmm|sq\.?\s*mm|mm))?(?![\w])", re.I)
KV_RANGE_RE = re.compile(rf"(?<![\w.])({_NUM})\s*/\s*({_NUM})\s*kv\b", re.I)
VOLT_RE = re.compile(rf"(?<![\w.])({_NUM})\s*(kv|vac|vdc|v\s*ac|v\s*dc|v)(?![a-z])", re.I)
AMP_RE = re.compile(rf"(?<![\w.])({_NUM})\s*(ma|a)(?![a-z])", re.I)
POWER_RE = re.compile(rf"(?<![\w.])({_NUM})\s*(kva|kw|va|w)(?![a-z])", re.I)
THREAD_RE = re.compile(r"(?<![\w.])(M\d{1,3}|DN\s?\d{1,4}|PN\s?\d{1,3}|NPT\s?\d+(?:/\d+)?|G\s?\d/\d)(?![\w])", re.I)
IP_RE = re.compile(r"(?<![\w])IP\s?(\d{2})(?![\w])", re.I)
STANDARD_RE = re.compile(r"(?<![\w])((?:ISO|DIN|EN|IEC|ASTM|BS|JIS|GB|UL|API|ANSI)[\s\-]?\d{2,6}(?:[\-:]\d+)?)(?![\w])", re.I)
NOMINAL_RE = re.compile(r"(?<![\w])NOM(?:INAL)?\.?\s*(?:SIZE|DIA\.?|BORE)\s*[:=]?\s*(\d+(?:\.\d+)?)(?:\s*([A-Z])(?![\w]))?", re.I)
COLOR_RE = re.compile(r"(?<![\w])(RAL\s?\d{4})(?![\w])", re.I)
SENSOR_RE = re.compile(r"(?<![\w])(PT\s?\d{3,4})(?![\w])", re.I)
PINS_RE = re.compile(r"(?<![\w])(\d{1,3})\s?-?\s?(?:PINS?|CORE|POLE)(?![\w])", re.I)
SPLIT_NUMBER_RE = re.compile(r"(?<![\w])([A-Z]{2,4}\d{2,4})((?:\s\d{3}){1,3})(?![\w])")   # 'WE133 000 616'
CAT_RE = re.compile(r"(?<![\w])CAT[\s\-]?(\d[AE]?)(?![\w])", re.I)
MATERIAL_RE = re.compile(r"(?<![\w])(ZG\s?\d{3}-\d{3}|SS\s?3\d{2}L?|3\d{2}L?\s?SS|AISI\s?\d{3}L?|AL\s?60\d{2}|AL\s?50\d{2})(?![\w])", re.I)
TOKEN_SPLIT = re.compile(r"[\s|,;()\[\]{}:•]+")
FAMILY_RE = re.compile(r"^[A-Z]{1,5}\d{2}/[A-Z]{1,3}$")       # cable type, e.g. CJPF96/SC
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-/\.\+]{3,}$")
# tokens that look like codes but are measurements, ratings, standards, materials,
# thread sizes with pitch, lead times or value ranges - not model codes
NOT_CODE_RE = re.compile(
    rf"^(?:{_NUM}(?:/{_NUM})?(?:KV|V|VAC|VDC|A|MA|W|KW|KVA|VA|HZ|MM|CM|M|MTR|MM2|SQMM|KG|MPA|BAR|PSI|RPM|AH|NM)"
    rf"(?:/[A-Z]+)?|IP\d{{2}}|M\d{{1,3}}(?:X{_NUM})?|DN\d+|PN\d+|{_NUM}{_X}{_NUM}.*"
    rf"|(?:ISO|DIN|EN|IEC|ASTM|BS|JIS|GB|UL|API|ANSI)[\-]?\d+.*|SS3\d{{2}}L?|3\d{{2}}L?SS|AISI\d+L?"
    rf"|\d+(?:NOS?|PCS?|SETS?|EA|PKT|ROLLS?|LTRS?|COILS?)|CAT-?\d[AE]?|OD-?\d+(?:MM)?|(?:AC|DC)\d+V?"
    rf"|[A-Z]?\d+X\d+X\d+|\d+MMX\d+|[A-Z]{{1,3}}/\d+|RAL\d{{4}}|PT\d{{3,4}}|ZG\d{{3}}-\d{{3}}.*|\d+-?PINS?|CLASS-?\d"
    rf"|M\d{{1,3}}[A-Z]?X\d+(?:\.\d+)?"
    rf"|\d+(?:-\d+)?(?:DAYS?|WEEKS?|HRS?|HOURS?|MONTHS?)|[A-Z]{{1,3}}/\d+-\d+|\d+VAC?-.*|.*(?:VAC|VDC)/.*)$", re.I)


UNIT_WORDS = {"MM", "CM", "M", "V", "A", "MA", "W", "KW", "HZ", "VAC", "VDC", "KV", "KG", "AH", "THCK",
              "OD", "ID", "DIA", "VA", "KVA", "BAR", "MPA", "PSI", "C", "DEG", "RPM", "NM", "LTR", "L", "MTR"}


def _is_measurement(token: str) -> bool:
    """True when the token is only numbers and unit words, e.g. '12V/0.5A', '0..600V', 'THCK-1.2MM'."""
    words = re.findall(r"[A-Z]+", token)
    return bool(words) and all(word in UNIT_WORDS for word in words)


def _size(text: str) -> str:
    return re.sub(r"\s+", "", re.sub(_X, "x", re.sub(r"\([lwhdtbr]\)|mm|cm", "", text.lower())))


def extract_spec(text: str) -> dict:
    """Returns sets of normalised values per attribute type."""
    raw = str(text or "")
    upper = raw.upper()
    spec = {"models": set(), "families": set(), "sizes": set(), "voltage": set(),
            "current": set(), "power": set(), "thread": set(), "ip": set(),
            "standard": set(), "material": set(), "cat": set(), "color": set(), "sensor": set(),
            "pins": set(), "nominal": set()}

    for match in SIZE_RE.finditer(raw):
        spec["sizes"].add(_size(match.group(1)))
    for match in KV_RANGE_RE.finditer(raw):
        spec["voltage"].add(f"{match.group(1)}/{match.group(2)}kv")
    without_kv_range = KV_RANGE_RE.sub(" ", raw)       # '0.6/1kV' is one rating, not also '1kV'
    for match in VOLT_RE.finditer(without_kv_range):
        unit = re.sub(r"\s+", "", match.group(2).lower())
        spec["voltage"].add(f"{match.group(1)}{unit}")
    for match in AMP_RE.finditer(raw):
        spec["current"].add(f"{match.group(1)}{match.group(2).lower()}")
    for match in POWER_RE.finditer(raw):
        spec["power"].add(f"{match.group(1)}{match.group(2).lower()}")
    for match in THREAD_RE.finditer(raw):
        spec["thread"].add(re.sub(r"\s+", "", match.group(1).upper()))
    for match in IP_RE.finditer(raw):
        spec["ip"].add(f"IP{match.group(1)}")
    for match in STANDARD_RE.finditer(raw):
        spec["standard"].add(re.sub(r"[\s\-]", "", match.group(1).upper()))
    for match in MATERIAL_RE.finditer(raw):
        grade = re.sub(r"\s", "", match.group(1).upper())
        spec["material"].add(re.sub(r"^(3\d{2}L?)SS$", r"SS\1", grade))      # 316SS = SS316
    for match in CAT_RE.finditer(raw):
        spec["cat"].add("CAT" + match.group(1).upper())
    for match in NOMINAL_RE.finditer(raw):                           # 'NOM. SIZE 450 A'
        spec["nominal"].add(match.group(1) + (match.group(2) or "").upper())
    for match in COLOR_RE.finditer(raw):
        spec["color"].add(re.sub(r"\s", "", match.group(1).upper()))
    for match in SENSOR_RE.finditer(raw):
        spec["sensor"].add(re.sub(r"\s", "", match.group(1).upper()))
    for match in PINS_RE.finditer(raw):
        if match.group(0).upper().rstrip("S").endswith("PIN"):
            spec["pins"].add(f"{match.group(1)}PIN")
    for match in SPLIT_NUMBER_RE.finditer(upper):                   # product number written in groups
        spec["models"].add(match.group(1) + re.sub(r"\s", "", match.group(2)))
    for match in re.finditer(r"(?<![\w])(M\d{1,3}[A-Z]?X\d+(?:\.\d+)?)(?![\w])", raw, re.I):
        spec["thread"].add(match.group(1).upper())          # thread with pitch, e.g. M20x1.5

    for token in TOKEN_SPLIT.split(upper):
        token = token.strip(".,-+/")
        if len(token) < 5 or not CODE_RE.match(token):
            continue
        if not (re.search(r"[A-Z]", token) and re.search(r"\d", token)):
            continue
        if NOT_CODE_RE.match(token) or _is_measurement(token):
            continue
        if re.match(r"^[A-Z]{1,4}\d{2,4}$", token) and SPLIT_NUMBER_RE.search(upper) and \
                any(m.group(1) == token for m in SPLIT_NUMBER_RE.finditer(upper)):
            continue                      # the full product number is added separately
        (spec["families"] if FAMILY_RE.match(token) else spec["models"]).add(token)
    # a long description that lists several parts (cabinet, panel, kit) is a bundle
    models = len(spec["models"])
    spec["bundle"] = models > 3 or (len(raw) > 300 and models >= 3)
    return spec


def spec_key(spec: dict) -> str:
    """Readable key for reports, e.g. 'CJPF96/SC | 3x2.5 | 0.6/1kv'."""
    parts = []
    for name in ("models", "families", "sizes", "voltage", "current", "power", "thread", "ip",
                 "standard", "material", "cat", "color", "sensor", "pins", "nominal"):
        if spec[name]:
            parts.append("+".join(sorted(spec[name])))
    return " | ".join(parts)


COMPARED = ("sizes", "voltage", "current", "power", "thread", "ip", "standard", "material", "cat", "color",
            "sensor", "pins", "nominal", "models")


def generic_codes(specs, rows_key, limit=6):
    """Model-like codes shared by many different products (product lines such as
    'S7-1200', sensor types, part fragments) say little about identity. Returns the
    codes used by more than `limit` distinct products; computed from the data, not listed by hand."""
    owners = {}
    for spec, key in zip(specs, rows_key):
        for code in spec["models"]:
            owners.setdefault(code, set()).add(key)
    return {code for code, keys in owners.items() if len(keys) > limit}


def spec_relation(a: dict, b: dict, generic=frozenset()):
    """Returns (relation, reason). `generic` = codes to ignore for model comparison."""
    models_a, models_b = a["models"] - generic, b["models"] - generic
    if a.get("bundle") or b.get("bundle"):
        models_a = models_b = set()       # a bundle / cabinet that lists many parts: model codes prove nothing
    for name in COMPARED:
        left, right = (models_a, models_b) if name == "models" else (a[name], b[name])
        if left and right and not (left & right):
            return "conflict", f"{name}: {sorted(left)} vs {sorted(right)}"
    if models_a & models_b:
        return "match", "shared model code " + sorted(models_a & models_b)[0]
    if a["families"] & b["families"] and a["sizes"] & b["sizes"]:
        return "match", "same cable family and size"
    return "unknown", "nothing in common to decide on"
