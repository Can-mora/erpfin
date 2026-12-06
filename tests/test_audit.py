import json
import os
import sqlite3
import tempfile
import unittest

from erpfin import audit, db
from erpfin.errors import PermissionDenied


class AuditTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.init_db(self.conn)

    def tearDown(self):
        self.conn.close()

    def write(self, *records):
        with db.transaction(self.conn):
            for user, action, entity, entity_id, detail in records:
                audit.record(self.conn, user, action, entity, entity_id, detail)

    def keys(self, **filters):
        return [(r["entity"], r["entity_id"])
                for r in audit.list_log(self.conn, "auditor", **filters)]


class TestRecord(AuditTestCase):
    def test_record_is_saved(self):
        self.write(("buyer", "po.create", "purchase_order", 1, {"supplier": "Åhléns", "amount": 5}))

        [log] = audit.list_log(self.conn, "auditor")
        self.assertEqual((log["user"], log["action"], log["entity"], log["entity_id"]),
                         ("buyer", "po.create", "purchase_order", 1))
        self.assertEqual(json.loads(log["detail"]), {"supplier": "Åhléns", "amount": 5})
        self.assertRegex(log["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")

    def test_detail_keys_are_sorted(self):
        self.write(("buyer", "po.create", "purchase_order", 1, {"b": 1, "a": 2}))
        self.assertEqual(audit.list_log(self.conn, "auditor")[0]["detail"], '{"a": 2, "b": 1}')

    def test_record_is_rolled_back_with_its_transaction(self):
        with self.assertRaises(RuntimeError):
            with db.transaction(self.conn):
                audit.record(self.conn, "buyer", "po.create", "purchase_order", 1, {})
                raise RuntimeError("the change itself failed")
        self.assertEqual(audit.list_log(self.conn, "auditor"), [])


class TestListLog(AuditTestCase):
    def setUp(self):
        super().setUp()
        self.write(("buyer", "po.create", "purchase_order", 1, {}),
                   ("accountant", "entry.create", "journal_entry", 1, {}),
                   ("buyer", "po.create", "purchase_order", 2, {}))

    def test_all_records_in_order(self):
        self.assertEqual(self.keys(), [("purchase_order", 1), ("journal_entry", 1),
                                       ("purchase_order", 2)])

    def test_filters(self):
        self.assertEqual(self.keys(entity="purchase_order"),
                         [("purchase_order", 1), ("purchase_order", 2)])
        self.assertEqual(self.keys(entity_id=1), [("purchase_order", 1), ("journal_entry", 1)])
        self.assertEqual(self.keys(entity="purchase_order", entity_id=1), [("purchase_order", 1)])
        self.assertEqual(self.keys(entity_id=99), [])

    def test_only_auditor_may_read(self):
        for user in ("buyer", "accountant", "finance_head", "nobody"):
            with self.subTest(user=user):
                with self.assertRaises(PermissionDenied):
                    audit.list_log(self.conn, user)


class TestProtectedTables(AuditTestCase):
    """Rows that must never change once written are guarded by database triggers."""

    def test_audit_log_cannot_be_changed_or_deleted(self):
        self.write(("buyer", "po.create", "purchase_order", 1, {}))
        for sql in ("UPDATE audit_log SET user = 'someone else'", "DELETE FROM audit_log"):
            with self.subTest(sql=sql):
                with self.assertRaisesRegex(sqlite3.DatabaseError, "audit log cannot be"):
                    self.conn.execute(sql)
        self.assertEqual(len(audit.list_log(self.conn, "auditor")), 1)

    def test_accounts_cannot_be_changed_or_deleted(self):
        for sql in ("UPDATE accounts SET name = 'x' WHERE code = '1930'",
                    "DELETE FROM accounts WHERE code = '1930'"):
            with self.subTest(sql=sql):
                with self.assertRaisesRegex(sqlite3.DatabaseError, "accounts cannot be"):
                    self.conn.execute(sql)

    def test_purchase_orders_cannot_be_deleted(self):
        self.conn.execute(
            "INSERT INTO purchase_orders (supplier, description, amount, account_code, status,"
            " order_date, created_by, created_at)"
            " VALUES ('S', 'D', 1, '6110', 'ordered', '2025-01-01', 'buyer', 't')")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "purchase orders cannot be deleted"):
            self.conn.execute("DELETE FROM purchase_orders")


class TestDatabase(unittest.TestCase):
    def test_init_is_idempotent(self):
        conn = db.connect(":memory:")
        db.init_db(conn)
        db.init_db(conn)
        self.assertEqual(conn.execute("SELECT count(*) FROM accounts").fetchone()[0], 10)
        self.assertEqual([r["name"] for r in conn.execute("SELECT name FROM users ORDER BY name")],
                         ["accountant", "auditor", "buyer", "finance_head"])
        conn.close()

    def test_transaction_locks_out_a_second_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.db")
            first = db.connect(path)
            db.init_db(first)
            second = sqlite3.connect(path, isolation_level=None, timeout=0)
            try:
                with db.transaction(first):
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        second.execute("BEGIN IMMEDIATE")
                second.execute("BEGIN IMMEDIATE")
                second.execute("ROLLBACK")
            finally:
                second.close()
                first.close()


if __name__ == "__main__":
    unittest.main()
