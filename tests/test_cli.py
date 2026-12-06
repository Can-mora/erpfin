import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest

from erpfin import cli
from erpfin.money import today

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "test.db")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, user=None):
        """Run the CLI in-process. Returns (exit code, stdout, stderr)."""
        argv = ["--db", self.db] + (["--user", user] if user else []) + list(args)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(argv)
            except SystemExit as exc:  # argparse exits with 2 on bad arguments
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, *args, user=None):
        code, out, err = self.run_cli(*args, user=user)
        self.assertEqual(code, 0, f"command failed: {args}\n{err}")
        return out

    def fails(self, *args, user=None, code=1):
        actual, out, err = self.run_cli(*args, user=user)
        self.assertEqual(actual, code, f"unexpected exit code for {args}\n{out}{err}")
        return err


class TestInit(CliTestCase):
    def test_init_creates_database(self):
        out = self.ok("init")
        self.assertIn("Database ready", out)
        self.assertTrue(os.path.exists(self.db))

    def test_init_twice_is_safe(self):
        self.ok("init")
        self.ok("init")
        self.assertEqual(self.ok("accounts", user="buyer").count("\n"), 12)


class TestAccounts(CliTestCase):
    def test_lists_all_accounts(self):
        self.ok("init")
        out = self.ok("accounts", user="auditor")
        lines = out.splitlines()
        self.assertEqual(lines[0].split(), ["Code", "Name", "Type"])
        self.assertEqual(len(lines), 2 + 10)
        self.assertIn("1930  Bank", out)
        self.assertIn("2440  Accounts payable     liability", out)

    def test_needs_user(self):
        self.ok("init")
        self.assertIn("needs --user", self.fails("accounts"))

    def test_unknown_user(self):
        self.ok("init")
        self.assertIn("Unknown user", self.fails("accounts", user="nobody"))

    def test_database_must_exist(self):
        err = self.fails("accounts", user="buyer")
        self.assertIn("not found", err)
        self.assertIn("init", err)
        self.assertFalse(os.path.exists(self.db), "a failed command must not create the file")

    def test_file_that_is_not_an_erpfin_database(self):
        open(self.db, "w").close()  # an empty file, e.g. left over from a mistyped --db
        err = self.fails("accounts", user="buyer")
        self.assertIn("Error: database problem", err)
        self.assertIn("no such table", err)
        self.assertNotIn("Traceback", err)


class TestManualEntries(CliTestCase):
    DEPOSIT = ("entry", "add", "--date", "2025-01-02", "--desc", "Owner deposit",
               "--debit", "1930=50000", "--credit", "2010=50000")

    def setUp(self):
        super().setUp()
        self.ok("init")

    def test_add_prints_posted_entry(self):
        out = self.ok(*self.DEPOSIT, user="accountant")
        self.assertIn("Entry 1  2025-01-02  Owner deposit", out)
        self.assertIn("Source: manual, created by accountant", out)
        self.assertRegex(out, r"1930\s+Bank\s+50,000\.00")
        self.assertRegex(out, r"2010\s+Owner's equity\s+50,000\.00")
        self.assertRegex(out, r"Total\s+50,000\.00\s+50,000\.00")

    def test_add_with_several_lines_and_decimals(self):
        out = self.ok("entry", "add", "--date", "2025-01-03", "--desc", "Rent and paper",
                      "--debit", "5010=8000", "--debit", "6110=199.50",
                      "--credit", "1930=8199.50", user="accountant")
        self.assertRegex(out, r"6110\s+Office supplies\s+199\.50")
        self.assertRegex(out, r"Total\s+8,199\.50\s+8,199\.50")

    def test_date_defaults_to_today(self):
        out = self.ok("entry", "add", "--desc", "Deposit", "--debit", "1930=1",
                      "--credit", "2010=1", user="accountant")
        self.assertIn(f"Entry 1  {today()}", out)

    def test_unbalanced_entry_is_rejected(self):
        err = self.fails("entry", "add", "--desc", "Oops", "--debit", "1930=100",
                         "--credit", "2010=90", user="accountant")
        self.assertIn("Error: Entry is unbalanced: debit 100.00 != credit 90.00", err)
        self.assertIn("No entries yet", self.ok("entries", user="accountant"))

    def test_bad_line_format(self):
        for bad in ("1930:100", "=100", "1930=", "1930"):
            with self.subTest(line=bad):
                err = self.fails("entry", "add", "--desc", "x", "--debit", bad,
                                 "--credit", "2010=100", user="accountant")
                self.assertIn("Use ACCOUNT=AMOUNT", err)

    def test_bad_amount(self):
        err = self.fails("entry", "add", "--desc", "x", "--debit", "1930=10,000",
                         "--credit", "2010=10000", user="accountant")
        self.assertIn("Invalid amount", err)
        err = self.fails("entry", "add", "--desc", "x", "--debit", "1930=1.005",
                         "--credit", "2010=1.005", user="accountant")
        self.assertIn("more than 2 decimals", err)
        huge = "99999999999999999999"
        err = self.fails("entry", "add", "--desc", "x", "--debit", f"1930={huge}",
                         "--credit", f"2010={huge}", user="accountant")
        self.assertIn("Amount too large", err)
        self.assertNotIn("Traceback", err)

    def test_description_is_required(self):
        self.fails("entry", "add", "--debit", "1930=1", "--credit", "2010=1",
                   user="accountant", code=2)

    def test_only_accountant_may_add(self):
        for user in ("buyer", "finance_head", "auditor"):
            with self.subTest(user=user):
                err = self.fails(*self.DEPOSIT, user=user)
                self.assertIn(f"Role '{user}' may not do 'entry.add'", err)

    def test_list_entries(self):
        self.ok(*self.DEPOSIT, user="accountant")
        self.ok("entry", "add", "--date", "2025-01-03", "--desc", "Rent",
                "--debit", "5010=8000", "--credit", "1930=8000", user="accountant")
        lines = self.ok("entries", user="auditor").splitlines()
        self.assertEqual(lines[0].split(), ["No", "Date", "Description", "Source", "By", "Amount"])
        self.assertRegex(lines[2], r"^\s*1\s+2025-01-02\s+Owner deposit\s+manual\s+accountant\s+50,000\.00$")
        self.assertRegex(lines[3], r"^\s*2\s+2025-01-03\s+Rent\s+manual\s+accountant\s+8,000\.00$")

    def test_buyer_may_not_list_entries(self):
        self.assertIn("may not do 'entry.view'", self.fails("entries", user="buyer"))

    def test_show_entry(self):
        self.ok(*self.DEPOSIT, user="accountant")
        out = self.ok("entry", "show", "1", user="finance_head")
        self.assertIn("Entry 1  2025-01-02  Owner deposit", out)

    def test_show_missing_entry(self):
        self.assertIn("No such entry: 7", self.fails("entry", "show", "7", user="auditor"))

    def test_show_needs_a_number(self):
        self.fails("entry", "show", "one", user="auditor", code=2)


class TestPurchaseToPay(CliTestCase):
    def setUp(self):
        super().setUp()
        self.ok("init")

    def create(self, amount="10000"):
        return self.ok("po", "create", "--supplier", "Staples", "--desc", "Office supplies",
                       "--amount", amount, "--date", "2025-01-05", user="buyer")

    def invoice(self, po="1", amount="10000"):
        return self.ok("po", "invoice", po, "--invoice-no", "F-1001", "--amount", amount,
                       "--date", "2025-01-10", user="accountant")

    def test_full_flow(self):
        out = self.create()
        self.assertIn("PO 1 created: Staples, Office supplies, 10,000.00 SEK to 6110."
                      " Status: ordered", out)
        self.assertIn("No entry posted", out)

        out = self.invoice()
        self.assertIn("PO 1 invoice F-1001 registered (2025-01-10). Status: invoiced", out)
        self.assertIn("po attest 1", out)

        out = self.ok("po", "attest", "1", user="buyer")
        self.assertIn("PO 1 invoice F-1001 attested. Status: attested", out)
        self.assertIn("Posted entry 1: Dr 6110 10,000.00 / Cr 2440 10,000.00", out)

        out = self.ok("po", "propose", "1", user="accountant")
        self.assertIn("PO 1 proposed for payment. Status: payment_proposed", out)
        self.assertIn("po approve 1", out)

        out = self.ok("po", "approve", "1", "--date", "2025-01-20", user="finance_head")
        self.assertIn("PO 1 paid on 2025-01-20. Status: paid", out)
        self.assertIn("Posted entry 2: Dr 2440 10,000.00 / Cr 1930 10,000.00", out)

        out = self.ok("entries", user="auditor")
        self.assertIn("Invoice F-1001 from Staples (PO 1)", out)
        self.assertIn("Payment of invoice F-1001 to Staples (PO 1)", out)

    def test_list_orders(self):
        self.create()
        self.create(amount="199.50")
        self.invoice()
        lines = self.ok("po", "list", user="auditor").splitlines()
        self.assertEqual(lines[0].split(), ["No", "Date", "Supplier", "Description", "Account",
                                            "Amount", "Status", "Invoice", "Entries"])
        self.assertRegex(lines[2], r"^\s*1\s+2025-01-05\s+Staples\s+Office supplies\s+6110"
                                   r"\s+10,000\.00\s+invoiced\s+F-1001$")
        self.assertRegex(lines[3], r"^\s*2\s+.*\s+199\.50\s+ordered$")

    def test_list_by_status(self):
        self.create()
        self.create()
        self.invoice()
        out = self.ok("po", "list", "--status", "ordered", user="buyer")
        self.assertEqual(len(out.splitlines()), 3)
        self.assertIn("No purchase orders", self.ok("po", "list", "--status", "paid", user="buyer"))
        self.fails("po", "list", "--status", "shipped", user="buyer", code=2)

    def test_list_shows_entry_numbers(self):
        self.create()
        self.invoice()
        self.ok("po", "attest", "1", user="buyer")
        self.assertRegex(self.ok("po", "list", user="buyer").splitlines()[2], r"attested\s+F-1001\s+1$")

    def test_steps_out_of_order_are_refused(self):
        self.create()
        err = self.fails("po", "attest", "1", user="buyer")
        self.assertIn("Error: PO 1 is 'ordered'; this step needs 'invoiced'", err)
        err = self.fails("po", "approve", "1", user="finance_head")
        self.assertIn("this step needs 'payment_proposed'", err)

    def test_dates_must_follow_the_flow(self):
        self.create()  # ordered 2025-01-05
        self.assertIn("before the order date", self.fails(
            "po", "invoice", "1", "--invoice-no", "F", "--amount", "10000", "--date", "2025-01-04",
            user="accountant"))
        self.invoice()  # invoiced 2025-01-10
        self.ok("po", "attest", "1", user="buyer")
        self.ok("po", "propose", "1", user="accountant")
        self.assertIn("before the invoice date", self.fails(
            "po", "approve", "1", "--date", "2025-01-09", user="finance_head"))

    def test_invoice_amount_must_match(self):
        self.create()
        err = self.fails("po", "invoice", "1", "--invoice-no", "F-1", "--amount", "9999",
                         user="accountant")
        self.assertIn("Invoice amount 9,999.00 does not match PO amount 10,000.00", err)

    def test_roles_are_enforced(self):
        self.fails("po", "create", "--supplier", "S", "--desc", "D", "--amount", "1",
                   user="accountant")
        self.create()
        self.assertIn("may not do 'po.invoice'", self.fails(
            "po", "invoice", "1", "--invoice-no", "F", "--amount", "10000", user="buyer"))
        self.invoice()
        self.assertIn("may not do 'po.attest'", self.fails("po", "attest", "1", user="accountant"))

    def test_bad_input(self):
        self.assertIn("Invalid amount", self.fails(
            "po", "create", "--supplier", "S", "--desc", "D", "--amount", "ten", user="buyer"))
        self.assertIn("Amount too large", self.fails(
            "po", "create", "--supplier", "S", "--desc", "D",
            "--amount", "99999999999999999999", user="buyer"))
        self.assertIn("not an expense account", self.fails(
            "po", "create", "--supplier", "S", "--desc", "D", "--amount", "1",
            "--account", "1930", user="buyer"))
        self.assertIn("No such purchase order: 5", self.fails("po", "attest", "5", user="buyer"))
        self.fails("po", "attest", "one", user="buyer", code=2)
        self.fails("po", "create", "--desc", "D", "--amount", "1", user="buyer", code=2)


class TestReportsAndAudit(CliTestCase):
    def setUp(self):
        super().setUp()
        self.ok("init")
        self.ok("entry", "add", "--date", "2025-01-02", "--desc", "Owner deposit",
                "--debit", "1930=50000", "--credit", "2010=50000", user="accountant")
        self.ok("po", "create", "--supplier", "Staples", "--desc", "Office supplies",
                "--amount", "10000", "--date", "2025-01-05", user="buyer")
        self.ok("po", "invoice", "1", "--invoice-no", "F-1001", "--amount", "10000",
                "--date", "2025-01-10", user="accountant")
        self.ok("po", "attest", "1", user="buyer")
        self.ok("po", "propose", "1", user="accountant")
        self.ok("po", "approve", "1", "--date", "2025-01-20", user="finance_head")

    def test_trial_balance(self):
        out = self.ok("report", "trial", user="accountant")
        self.assertRegex(out, r"1930\s+Bank\s+40,000\.00\n")
        self.assertRegex(out, r"2010\s+Owner's equity\s+50,000\.00\n")
        self.assertRegex(out, r"6110\s+Office supplies\s+10,000\.00\n")
        self.assertRegex(out, r"Total\s+50,000\.00\s+50,000\.00")
        self.assertIn("Balanced: yes", out)

    def test_trial_balance_as_of(self):
        out = self.ok("report", "trial", "--as-of", "2025-01-02", user="auditor")
        self.assertIn("Trial balance as of 2025-01-02", out)
        self.assertRegex(out, r"Total\s+50,000\.00\s+50,000\.00")
        self.assertNotIn("6110", out)

    def test_income_statement(self):
        out = self.ok("report", "income", user="finance_head")
        self.assertRegex(out, r"Total revenue\s+0\.00")
        self.assertRegex(out, r"6110\s+Office supplies\s+10,000\.00")
        self.assertRegex(out, r"Total expenses\s+10,000\.00")
        self.assertRegex(out, r"Result\s+-10,000\.00")

    def test_income_statement_period(self):
        out = self.ok("report", "income", "--from", "2025-01-11", "--to", "2025-01-31",
                      user="accountant")
        self.assertIn("Income statement 2025-01-11 to 2025-01-31", out)
        self.assertRegex(out, r"Result\s+0\.00")
        self.assertIn("after end date", self.fails(
            "report", "income", "--from", "2025-02-01", "--to", "2025-01-01", user="accountant"))

    def test_balance_sheet(self):
        out = self.ok("report", "balance", user="auditor")
        self.assertRegex(out, r"Total assets\s+40,000\.00")
        self.assertRegex(out, r"Total liabilities\s+0\.00")
        self.assertRegex(out, r"Current result \(not yet closed\)\s+-10,000\.00")
        self.assertRegex(out, r"Total liabilities and equity\s+40,000\.00")
        self.assertIn("Balanced: yes", out)

    def test_balance_sheet_before_payment(self):
        out = self.ok("report", "balance", "--as-of", "2025-01-15", user="auditor")
        self.assertRegex(out, r"2440\s+Accounts payable\s+10,000\.00")
        self.assertRegex(out, r"Total liabilities and equity\s+50,000\.00")

    def test_reports_refuse_bad_dates_and_buyer(self):
        self.assertIn("Invalid date", self.fails("report", "balance", "--as-of", "2025-02-30",
                                                 user="accountant"))
        for report in ("trial", "income", "balance"):
            with self.subTest(report=report):
                self.assertIn("may not do 'report.view'", self.fails("report", report, user="buyer"))
        self.fails("report", "cashflow", user="accountant", code=2)

    def test_audit_log(self):
        lines = self.ok("audit", user="auditor").splitlines()
        self.assertEqual(lines[0].split()[:4], ["No", "Time", "(UTC)", "User"])
        actions = [line.split()[3] for line in lines[2:]]
        self.assertEqual(actions, ["entry.create", "po.create", "po.invoice", "entry.create",
                                   "po.attest", "po.propose", "entry.create", "po.approve"])

    def test_audit_log_filters(self):
        out = self.ok("audit", "--entity", "purchase_order", "--id", "1", user="auditor")
        self.assertEqual(len(out.splitlines()), 2 + 5)
        self.assertNotIn("entry.create", out)
        out = self.ok("audit", "--entity", "journal_entry", user="auditor")
        self.assertEqual(len(out.splitlines()), 2 + 3)
        self.assertIn("No audit records", self.ok("audit", "--id", "99", user="auditor"))

    def test_only_auditor_may_read_audit_log(self):
        for user in ("buyer", "accountant", "finance_head"):
            with self.subTest(user=user):
                self.assertIn("may not do 'audit.view'", self.fails("audit", user=user))


class TestDemo(CliTestCase):
    def test_demo_runs_the_full_example(self):
        out = self.ok("demo")
        for step in ("po create", "po invoice 1", "po attest 1", "po propose 1", "po approve 1",
                     "report trial", "report income", "report balance"):
            self.assertIn(step, out)
        self.assertIn("Posted entry 2: Dr 6110 10,000.00 / Cr 2440 10,000.00", out)
        self.assertIn("Posted entry 3: Dr 2440 10,000.00 / Cr 1930 10,000.00", out)
        self.assertRegex(out, r"1930\s+Bank\s+40,000\.00\n")
        self.assertRegex(out, r"Total\s+50,000\.00\s+50,000\.00")
        self.assertRegex(out, r"Result\s+-10,000\.00")
        self.assertRegex(out, r"Total liabilities and equity\s+40,000\.00")
        self.assertEqual(out.count("Balanced: yes"), 2)
        self.assertIn("nothing was saved", out)

    def test_demo_saves_nothing_by_default(self):
        self.ok("demo")
        self.assertFalse(os.path.exists(self.db))
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_demo_does_not_touch_existing_database(self):
        self.ok("init")
        self.ok("demo")
        self.assertIn("No purchase orders", self.ok("po", "list", user="buyer"))

    def test_demo_keep_saves_to_new_file(self):
        kept = os.path.join(self.tmp.name, "demo.db")
        out = self.ok("demo", "--keep", kept)
        self.assertIn(f"Demo data saved in {kept}", out)
        code, out, err = self.run_cli_on(kept, "po", "list", user="auditor")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"Staples.*paid")

    def test_demo_keep_refuses_existing_file(self):
        self.ok("init")
        self.assertIn("already exists", self.fails("demo", "--keep", self.db))
        self.assertIn("No purchase orders", self.ok("po", "list", user="buyer"))

    def run_cli_on(self, path, *args, user):
        saved, self.db = self.db, path
        try:
            return self.run_cli(*args, user=user)
        finally:
            self.db = saved


class TestArguments(CliTestCase):
    def test_no_command(self):
        self.fails(code=2)

    def test_unknown_command(self):
        self.fails("dance", code=2)


class TestEntryPoint(unittest.TestCase):
    def test_python_dash_m_erpfin(self):
        result = subprocess.run([sys.executable, "-m", "erpfin", "--help"],
                                cwd=PROJECT_ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage: python -m erpfin", result.stdout)


if __name__ == "__main__":
    unittest.main()
