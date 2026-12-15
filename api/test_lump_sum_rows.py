from unittest import TestCase
from unittest.mock import patch

from api.services.pdf_table_rows import fix_split_lump_sums


class SplitLumpSumTests(TestCase):
    TEXT = ("PLEASE FIND OUR RATES\n"
            "HIRE CHARGES FOR WORK BOAT - EUR 2,400/- FOR 12 HRS (LUMPSUM).\n"
            "THERE AFTER EUR 150/- PER HR.\n")

    def run_fix(self, items, text=TEXT):
        with patch('api.services.freight_quote_sections.pdf_text', return_value=text):
            return fix_split_lump_sums({'items': items}, b'%PDF')['items']

    def test_period_times_rate_becomes_one_lump_sum(self):
        row = self.run_fix([{'product_name': 'HIRE CHARGES FOR WORK BOAT - FOR 12 HRS', 'quantity': 12,
                             'uom': 'HR', 'unit_price': '200', 'currency': 'EUR'}])[0]
        self.assertEqual(row['unit_price'], '2400')
        self.assertIsNone(row['quantity'])
        self.assertEqual(row['uom'], 'LS')
        self.assertEqual(row['product_name'], 'HIRE CHARGES FOR WORK BOAT')
        self.assertIn({'label': 'Lump sum period', 'value': '12 hours'}, row['extra_attributes'])

    def test_unrelated_rows_unchanged(self):
        items = [
            {'product_name': 'After hours', 'quantity': None, 'unit_price': '150', 'currency': 'EUR'},
            {'product_name': 'Boat', 'quantity': 12, 'unit_price': '200', 'currency': 'USD'},
            {'product_name': 'Boat', 'quantity': 6, 'unit_price': '400', 'currency': 'EUR'},
        ]
        before = [dict(i) for i in items]
        self.assertEqual(self.run_fix(items), before)

    def test_no_lump_sum_wording_no_change(self):
        items = [{'product_name': 'Boat', 'quantity': 12, 'unit_price': '200', 'currency': 'EUR'}]
        text = "HIRE CHARGES - EUR 2,400 FOR 12 HRS\n"
        self.assertEqual(self.run_fix([dict(items[0])], text), items)
