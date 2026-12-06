import unittest

from erpfin.errors import ErpError
from erpfin.money import MAX_ORE, check_size, format_amount, parse_amount, parse_date


class TestParseAmount(unittest.TestCase):
    def test_valid_amounts(self):
        cases = {"10000": 1000000, "199.50": 19950, "199.5": 19950, "0.01": 1,
                 " 42 ": 4200, "0": 0, "-5": -500, 10000: 1000000}
        for text, ore in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text), ore)

    def test_invalid_amounts(self):
        for text in ("abc", "", "10,000", "1 000", "NaN", "Infinity", "1e"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ErpError, "Invalid amount"):
                    parse_amount(text)

    def test_more_than_two_decimals(self):
        with self.assertRaisesRegex(ErpError, "more than 2 decimals"):
            parse_amount("10.005")

    def test_largest_amount(self):
        self.assertEqual(parse_amount(str(MAX_ORE // 100)), MAX_ORE)
        with self.assertRaisesRegex(ErpError, "Amount too large"):
            parse_amount(str(MAX_ORE // 100 + 1))
        with self.assertRaisesRegex(ErpError, "Amount too large"):
            parse_amount("99999999999999999999")

    def test_check_size(self):
        check_size(MAX_ORE)
        check_size(-MAX_ORE)
        with self.assertRaises(ErpError):
            check_size(MAX_ORE + 1)


class TestFormatAmount(unittest.TestCase):
    def test_format(self):
        cases = {1000000: "10,000.00", 19950: "199.50", 1: "0.01", 0: "0.00",
                 -500000: "-5,000.00", -1: "-0.01"}
        for ore, text in cases.items():
            with self.subTest(ore=ore):
                self.assertEqual(format_amount(ore), text)

    def test_round_trip(self):
        for text in ("0.01", "199.50", "10,000.00", "1,234,567.89"):
            with self.subTest(text=text):
                self.assertEqual(format_amount(parse_amount(text.replace(",", ""))), text)


class TestParseDate(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse_date("2025-01-02"), "2025-01-02")
        self.assertEqual(parse_date(" 2024-02-29 "), "2024-02-29")

    def test_wrong_format(self):
        for text in ("2025-1-2", "20250102", "02/01/2025", "2025-01-02T10:00", ""):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ErpError, "YYYY-MM-DD"):
                    parse_date(text)

    def test_date_that_does_not_exist(self):
        for text in ("2025-02-29", "2025-13-01", "2025-04-31"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ErpError, "Invalid date"):
                    parse_date(text)


if __name__ == "__main__":
    unittest.main()
