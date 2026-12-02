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
