import json
import random
import sqlite3
import unittest

from erpfin import audit, db, ledger
from erpfin.errors import LedgerError, PermissionDenied

DEPOSIT = [("1930", 5000000, 0), ("2010", 0, 5000000)]


class LedgerTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.init_db(self.conn)

    def tearDown(self):
        self.conn.close()

    def count(self, table):
        return self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def row_counts(self):
        return tuple(self.count(t) for t in ("journal_entries", "journal_lines", "audit_log"))

    def add(self, lines, date="2025-01-02", description="Test", user="accountant"):
        return ledger.add_manual_entry(self.conn, user, date, description, lines)


class TestPostEntry(LedgerTestCase):
    def test_balanced_entry_is_saved(self):
        entry_id = self.add(DEPOSIT, description="Owner deposit")

        entry, lines = ledger.get_entry(self.conn, "auditor", entry_id)
        self.assertEqual(entry["entry_date"], "2025-01-02")
        self.assertEqual(entry["description"], "Owner deposit")
        self.assertEqual(entry["source_type"], "manual")
        self.assertEqual(entry["created_by"], "accountant")
        self.assertEqual(
            [(l["account_code"], l["debit"], l["credit"]) for l in lines], DEPOSIT)

    def test_entry_writes_audit_record(self):
        entry_id = self.add(DEPOSIT)

        [log] = audit.list_log(self.conn, "auditor")
        self.assertEqual(log["action"], "entry.create")
        self.assertEqual(log["entity_id"], entry_id)
        self.assertEqual(json.loads(log["detail"])["lines"], [list(l) for l in DEPOSIT])

    def test_entry_numbers_increase(self):
        first = self.add(DEPOSIT)
        second = self.add(DEPOSIT)
        self.assertEqual(second, first + 1)

    def test_entry_with_many_lines(self):
        lines = [("6110", 300, 0), ("5010", 700, 0), ("1930", 0, 1000)]
        entry_id = self.add(lines)
        _, saved = ledger.get_entry(self.conn, "accountant", entry_id)
        self.assertEqual(len(saved), 3)

    def test_description_is_trimmed(self):
        entry_id = self.add(DEPOSIT, description="  Owner deposit  ")
        entry, _ = ledger.get_entry(self.conn, "accountant", entry_id)
        self.assertEqual(entry["description"], "Owner deposit")


class TestRejectedEntries(LedgerTestCase):
    OK = [("1930", 100, 0), ("2010", 0, 100)]

    def assertRejected(self, lines=None, date="2025-01-02", description="Test", message=""):
        before = self.row_counts()
        with self.assertRaisesRegex(LedgerError, message):
            self.add(self.OK if lines is None else lines, date=date, description=description)
        self.assertEqual(self.row_counts(), before, "a rejected entry must save nothing")

    def test_unbalanced(self):
        self.assertRejected([("1930", 100, 0), ("2010", 0, 90)],
                            message=r"unbalanced: debit 1\.00 != credit 0\.90 \(difference 0\.10\)")

    def test_single_line(self):
        self.assertRejected([("1930", 100, 0)], message="at least 2 lines")

    def test_no_lines(self):
        self.assertRejected([], message="at least 2 lines")

    def test_line_without_amount(self):
        self.assertRejected([("1930", 0, 0), ("2010", 0, 0)], message="either a debit or a credit")

    def test_line_with_both_sides(self):
        self.assertRejected([("1930", 100, 100), ("2010", 0, 0)], message="either a debit or a credit")

    def test_negative_amount(self):
        self.assertRejected([("1930", -100, 0), ("2010", 0, -100)], message="cannot be negative")

    def test_unknown_account(self):
        self.assertRejected([("9999", 100, 0), ("2010", 0, 100)], message="Unknown account")

    def test_float_amount(self):
        self.assertRejected([("1930", 1.5, 0), ("2010", 0, 1.5)], message="must be integers")

    def test_bool_amount(self):
        self.assertRejected([("1930", True, 0), ("2010", 0, True)], message="must be integers")

    def test_amount_too_large(self):
        too_big = 10**15 + 1
        self.assertRejected([("1930", too_big, 0), ("2010", 0, too_big)],
                            message="Account 1930: Amount too large")

    def test_bad_date_format(self):
        self.assertRejected(date="2025-1-2", message="YYYY-MM-DD")

    def test_date_that_does_not_exist(self):
        self.assertRejected(date="2025-02-30", message="Invalid date")

    def test_empty_description(self):
        self.assertRejected(description="   ", message="Description is required")


class TestPermissions(LedgerTestCase):
    def test_only_accountant_may_post(self):
        for user in ("buyer", "finance_head", "auditor"):
            with self.subTest(user=user):
                with self.assertRaises(PermissionDenied):
                    self.add(DEPOSIT, user=user)
        self.assertEqual(self.count("journal_entries"), 0)

    def test_unknown_user_may_not_post(self):
        with self.assertRaises(PermissionDenied):
            self.add(DEPOSIT, user="nobody")

    def test_buyer_may_not_view_entries(self):
        entry_id = self.add(DEPOSIT)
        with self.assertRaises(PermissionDenied):
            ledger.list_entries(self.conn, "buyer")
        with self.assertRaises(PermissionDenied):
            ledger.get_entry(self.conn, "buyer", entry_id)

    def test_finance_roles_may_view_entries(self):
        self.add(DEPOSIT)
        for user in ("accountant", "finance_head", "auditor"):
            with self.subTest(user=user):
                [entry] = ledger.list_entries(self.conn, user)
                self.assertEqual(entry["total"], 5000000)

    def test_everyone_may_list_accounts(self):
        for user in ("buyer", "accountant", "finance_head", "auditor"):
            with self.subTest(user=user):
                self.assertEqual(len(ledger.list_accounts(self.conn, user)), 10)
        with self.assertRaises(PermissionDenied):
            ledger.list_accounts(self.conn, "nobody")

    def test_missing_entry(self):
        with self.assertRaisesRegex(LedgerError, "No such entry"):
            ledger.get_entry(self.conn, "auditor", 99)


class TestImmutability(LedgerTestCase):
    def test_entries_and_lines_cannot_be_changed_or_deleted(self):
        self.add(DEPOSIT)
        for sql in ("UPDATE journal_entries SET description = 'changed'",
                    "DELETE FROM journal_entries",
                    "UPDATE journal_lines SET debit = 1",
                    "DELETE FROM journal_lines"):
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.DatabaseError):
                    self.conn.execute(sql)
        self.assertEqual(self.row_counts(), (1, 2, 1))


class TestTransactions(LedgerTestCase):
    def test_outer_failure_rolls_back_posted_entry(self):
        with self.assertRaises(RuntimeError):
            with db.transaction(self.conn):
                ledger.post_entry(self.conn, user="buyer", date="2025-01-03", description="Invoice",
                                  lines=DEPOSIT, source_type="purchase_order", source_id=1)
                raise RuntimeError("a later step failed")
        self.assertEqual(self.row_counts(), (0, 0, 0))

    def test_post_entry_records_source(self):
        entry_id = ledger.post_entry(self.conn, user="buyer", date="2025-01-03", description="Invoice",
                                     lines=DEPOSIT, source_type="purchase_order", source_id=7)
        entry, _ = ledger.get_entry(self.conn, "auditor", entry_id)
        self.assertEqual((entry["source_type"], entry["source_id"]), ("purchase_order", 7))


class TestRandomEntries(LedgerTestCase):
    def test_books_always_balance(self):
        rng = random.Random(2025)
        codes = [r["code"] for r in self.conn.execute("SELECT code FROM accounts")]
        for _ in range(200):
            lines = []
            for _ in range(rng.randint(1, 4)):
                amount = rng.randint(1, 10_000_000)
                if rng.random() < 0.5:
                    lines.append((rng.choice(codes), amount, 0))
                    lines.append((rng.choice(codes), 0, amount))
                else:
                    # One debit split over several credits, e.g. 100 = 37 + 63.
                    lines.append((rng.choice(codes), amount, 0))
                    cuts = sorted(rng.sample(range(1, amount), min(2, amount - 1))) if amount > 2 else []
                    parts = [b - a for a, b in zip([0] + cuts, cuts + [amount])]
                    lines += [(rng.choice(codes), 0, part) for part in parts]
            rng.shuffle(lines)
            self.add(lines)

        debit, credit = self.conn.execute(
            "SELECT sum(debit), sum(credit) FROM journal_lines").fetchone()
        self.assertEqual(debit, credit)
        unbalanced = self.conn.execute(
            "SELECT entry_id FROM journal_lines GROUP BY entry_id"
            " HAVING sum(debit) != sum(credit)").fetchall()
        self.assertEqual(unbalanced, [])


if __name__ == "__main__":
    unittest.main()
