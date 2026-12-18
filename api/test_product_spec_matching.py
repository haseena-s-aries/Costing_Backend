from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from django.test import override_settings

from api.models import ProductMatchStatus
from api.services.product_matching_service import ProductMatchingService


def product(pk, name):
    return SimpleNamespace(id=pk, product_name=name, normalized_description=name.lower(), item_code=None,
                           part_number=None, brand=None)


def match(name, catalog):
    with patch("api.services.product_matching_service.Product") as model:
        model.objects.filter.return_value = catalog
        return ProductMatchingService().match({"product_name": name}, supplier=None)


class ProductSpecMatchingTests(TestCase):
    def test_other_size_is_never_suggested(self):
        catalog = [product(1, "CABLE CJPF96/SC 3x2.5 0.6/1kV"), product(2, "CABLE CJPF96/SC 3x95 0.6/1kV")]
        result = match("CABLE CJPF96/SC 3x1.5 0.6/1kV", catalog)
        self.assertEqual(result["status"], ProductMatchStatus.NEW_PRODUCT)
        self.assertEqual(result["suggestions"], [])

    def test_same_spec_under_different_wording_is_suggested(self):
        catalog = [product(1, "POWER | Type CJPF96/SC | Size 3x1.5+E | Voltage 0.6/1KV"),
                   product(2, "CABLE CJPF96/SC 3x2.5")]
        result = match("CJPF96/SC 0.6/1kV | Size (SQMM) 3x1.5", catalog)
        self.assertEqual(result["status"], ProductMatchStatus.SUGGESTED)
        self.assertEqual([s["product_id"] for s in result["suggestions"]], [1])
        self.assertIsNone(result["product"])

    @override_settings(PRODUCT_SPEC_AUTO_MATCH=True)
    def test_auto_match_links_a_single_confirmed_match_when_enabled(self):
        catalog = [product(7, "14PIN RELAY 24VDC RXM4AB1BD WITH BASE"), product(8, "Relay base 24V")]
        result = match("Relay RXM4AB1BD", catalog)
        self.assertEqual(result["status"], ProductMatchStatus.MATCHED)
        self.assertEqual(result["product_id"], 7)

    @override_settings(PRODUCT_SPEC_AUTO_MATCH=True)
    def test_two_confirmed_matches_stay_ambiguous_even_when_enabled(self):
        catalog = [product(7, "RELAY RXM4AB1BD WITH BASE"), product(9, "RXM4AB1BD relay 24VDC")]
        result = match("Relay RXM4AB1BD", catalog)
        self.assertEqual(result["status"], ProductMatchStatus.AMBIGUOUS)

    def test_text_without_specs_behaves_as_before(self):
        catalog = [product(1, "Safety shoes size 42"), product(2, "Safety helmet white")]
        result = match("Safety shoes", catalog)
        self.assertIn(result["status"], {ProductMatchStatus.NEW_PRODUCT, ProductMatchStatus.SUGGESTED, ProductMatchStatus.AMBIGUOUS})
        self.assertNotEqual(result["status"], ProductMatchStatus.MATCHED)
