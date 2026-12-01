import random
import unittest

from erpfin import db, ledger, purchasing, reports
from erpfin.errors import ErpError, PermissionDenied

SEK = 100  # 1 SEK in ore


class ReportsTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.init_db(self.conn)

    def tearDown(self):
        self.conn.close()

    def post(self, date, *lines, description="Test"):
        return ledger.add_manual_entry(self.conn, "accountant", date, description, list(lines))

    def run_demo(self):
        """The example from docs/design.md 2.8."""
        self.post("2025-01-02", ("1930", 50_000 * SEK, 0), ("2010", 0, 50_000 * SEK))
        po = purchasing.create_order(self.conn, "buyer", "Staples", "Office supplies",
                                     10_000 * SEK, account="6110", date="2025-01-05")
        purchasing.register_invoice(self.conn, "accountant", po, "F-1001", 10_000 * SEK,
                                    date="2025-01-10")
        purchasing.attest(self.conn, "buyer", po)
        purchasing.propose_payment(self.conn, "accountant", po)
        purchasing.approve_payment(self.conn, "finance_head", po, date="2025-01-20")

    def trial(self, **kw):
        return reports.trial_balance(self.conn, "accountant", **kw)

    def income(self, **kw):
        return reports.income_statement(self.conn, "accountant", **kw)

    def balance(self, **kw):
        return reports.balance_sheet(self.conn, "accountant", **kw)


def amounts(items):
    return {i["code"]: i["amount"] for i in items}


class TestEmptyBooks(ReportsTestCase):
    def test_reports_on_empty_books(self):
        tb = self.trial()
        self.assertEqual((tb["rows"], tb["total_debit"], tb["total_credit"], tb["balanced"]),
                         ([], 0, 0, True))
        inc = self.income()
        self.assertEqual((inc["revenue"], inc["expenses"], inc["result"]), ([], [], 0))
        bs = self.balance()
        self.assertEqual((bs["assets"], bs["current_result"], bs["balanced"]), ([], 0, True))


class TestDemoExample(ReportsTestCase):
    def setUp(self):
        super().setUp()
        self.run_demo()

    def test_trial_balance(self):
        tb = self.trial()
        self.assertEqual(
            [(r["code"], r["debit"], r["credit"]) for r in tb["rows"]],
            [("1930", 40_000 * SEK, 0),      # bank
             ("2010", 0, 50_000 * SEK),      # owner's equity
             ("2440", 0, 0),                 # accounts payable: used, then cleared
             ("6110", 10_000 * SEK, 0)])     # office supplies
        self.assertEqual((tb["total_debit"], tb["total_credit"]), (50_000 * SEK, 50_000 * SEK))
        self.assertTrue(tb["balanced"])

    def test_income_statement(self):
        inc = self.income()
        self.assertEqual(inc["revenue"], [])
        self.assertEqual(amounts(inc["expenses"]), {"6110": 10_000 * SEK})
        self.assertEqual((inc["total_revenue"], inc["total_expenses"], inc["result"]),
                         (0, 10_000 * SEK, -10_000 * SEK))

    def test_balance_sheet(self):
        bs = self.balance()
        self.assertEqual(amounts(bs["assets"]), {"1930": 40_000 * SEK})
        self.assertEqual(bs["liabilities"], [])
        self.assertEqual(amounts(bs["equity"]), {"2010": 50_000 * SEK})
        self.assertEqual(bs["current_result"], -10_000 * SEK)
        self.assertEqual((bs["total_assets"], bs["total_liabilities"], bs["total_equity"]),
                         (40_000 * SEK, 0, 50_000 * SEK))
        self.assertTrue(bs["balanced"])

    def test_balance_sheet_before_payment_shows_debt(self):
        bs = self.balance(as_of="2025-01-15")  # after attest, before payment
        self.assertEqual(amounts(bs["assets"]), {"1930": 50_000 * SEK})
        self.assertEqual(amounts(bs["liabilities"]), {"2440": 10_000 * SEK})
        self.assertEqual(bs["current_result"], -10_000 * SEK)
        self.assertTrue(bs["balanced"])


class TestDates(ReportsTestCase):
    def setUp(self):
        super().setUp()
        self.post("2025-01-01", ("1930", 1000, 0), ("2010", 0, 1000))
        self.post("2025-02-01", ("6110", 300, 0), ("1930", 0, 300))
        self.post("2025-03-01", ("6110", 200, 0), ("1930", 0, 200))

    def test_as_of_includes_that_day_and_excludes_later(self):
        self.assertEqual(self.trial(as_of="2025-01-31")["total_debit"], 1000)
        self.assertEqual(amounts(self.balance(as_of="2025-02-01")["assets"]), {"1930": 700})
        self.assertEqual(amounts(self.balance()["assets"]), {"1930": 500})

    def test_income_period_is_inclusive(self):
        self.assertEqual(self.income(start="2025-02-01", end="2025-02-01")["total_expenses"], 300)
        self.assertEqual(self.income(start="2025-02-02")["total_expenses"], 200)
        self.assertEqual(self.income(end="2025-01-31")["total_expenses"], 0)
        self.assertEqual(self.income()["total_expenses"], 500)

    def test_invalid_dates(self):
        with self.assertRaisesRegex(ErpError, "Invalid date"):
            self.trial(as_of="2025-02-30")
        with self.assertRaisesRegex(ErpError, "YYYY-MM-DD"):
            self.balance(as_of="March 2025")
        with self.assertRaisesRegex(ErpError, "after end date"):
            self.income(start="2025-03-01", end="2025-02-01")


class TestAccountTypes(ReportsTestCase):
    def test_revenue_increases_result(self):
        self.post("2025-01-01", ("1930", 1000, 0), ("3010", 0, 1000), description="Sale")
        self.post("2025-01-02", ("5010", 400, 0), ("1930", 0, 400), description="Rent")

        inc = self.income()
        self.assertEqual(amounts(inc["revenue"]), {"3010": 1000})
        self.assertEqual(inc["result"], 600)
        bs = self.balance()
        self.assertEqual(bs["current_result"], 600)
        self.assertEqual(bs["total_assets"], 600)
        self.assertTrue(bs["balanced"])

    def test_inventory_is_an_asset_not_an_expense(self):
        self.post("2025-01-01", ("1930", 1000, 0), ("2010", 0, 1000))
        self.post("2025-01-02", ("1460", 300, 0), ("1930", 0, 300), description="Stock")

        self.assertEqual(self.income()["expenses"], [])
        self.assertEqual(amounts(self.balance()["assets"]), {"1460": 300, "1930": 700})

    def test_overdrawn_bank_shows_as_negative_asset(self):
        self.post("2025-01-01", ("6110", 500, 0), ("1930", 0, 500))

        tb = self.trial()
        self.assertEqual([(r["code"], r["debit"], r["credit"]) for r in tb["rows"]],
                         [("1930", 0, 500), ("6110", 500, 0)])
        bs = self.balance()
        self.assertEqual(amounts(bs["assets"]), {"1930": -500})
        self.assertTrue(bs["balanced"])


class TestDetectsBrokenBooks(ReportsTestCase):
    """Reports must reveal an unbalanced line written around ledger.py, e.g. by hand in SQL."""

    def setUp(self):
        super().setUp()
        entry_id = self.post("2025-01-01", ("1930", 1000, 0), ("2010", 0, 1000))
        self.conn.execute(
            "INSERT INTO journal_lines (entry_id, account_code, debit, credit)"
            " VALUES (?, '1930', 1, 0)", (entry_id,))

    def test_trial_balance_is_not_balanced(self):
        tb = self.trial()
        self.assertEqual((tb["total_debit"], tb["total_credit"]), (1001, 1000))
        self.assertFalse(tb["balanced"])

    def test_balance_sheet_is_not_balanced(self):
        self.assertFalse(self.balance()["balanced"])


class TestPermissions(ReportsTestCase):
    def test_buyer_may_not_view_reports(self):
        for report in (reports.trial_balance, reports.income_statement, reports.balance_sheet):
            for user in ("buyer", "nobody"):
                with self.subTest(report=report.__name__, user=user):
                    with self.assertRaises(PermissionDenied):
                        report(self.conn, user)

    def test_finance_roles_may_view_reports(self):
        for report in (reports.trial_balance, reports.income_statement, reports.balance_sheet):
            for user in ("accountant", "finance_head", "auditor"):
                with self.subTest(report=report.__name__, user=user):
                    report(self.conn, user)


class TestRandomBooks(ReportsTestCase):
    def test_reports_always_balance(self):
        rng = random.Random(42)
        codes = [r["code"] for r in self.conn.execute("SELECT code FROM accounts")]
        dates = [f"2025-{m:02d}-{d:02d}" for m in range(1, 13) for d in (1, 15, 28)]
        for _ in range(300):
            lines = []
            for _ in range(rng.randint(1, 3)):
                amount = rng.randint(1, 5_000_000)
                lines += [(rng.choice(codes), amount, 0), (rng.choice(codes), 0, amount)]
            rng.shuffle(lines)
            self.post(rng.choice(dates), *lines)

        for as_of in (None, "2025-01-01", "2025-03-15", "2025-06-30", "2025-12-31"):
            with self.subTest(as_of=as_of):
                tb = self.trial(as_of=as_of)
                self.assertTrue(tb["balanced"])
                bs = self.balance(as_of=as_of)
                self.assertTrue(bs["balanced"])
                self.assertEqual(bs["current_result"], self.income(end=as_of)["result"])


if __name__ == "__main__":
    unittest.main()
