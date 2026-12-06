import json
import unittest
from unittest import mock

from erpfin import audit, db, ledger, purchasing
from erpfin.errors import PermissionDenied, PurchasingError
from erpfin.money import today

AMOUNT = 1000000  # 10,000 SEK in ore


class PurchasingTestCase(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        db.init_db(self.conn)

    def tearDown(self):
        self.conn.close()

    def count(self, table):
        return self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def row_counts(self):
        return tuple(self.count(t) for t in
                     ("purchase_orders", "journal_entries", "journal_lines", "audit_log"))

    def order(self, po_id):
        return self.conn.execute("SELECT * FROM purchase_orders WHERE id = ?", (po_id,)).fetchone()

    def create(self, user="buyer", supplier="Staples", description="Office supplies",
               amount=AMOUNT, **kwargs):
        kwargs.setdefault("date", "2025-01-05")
        return purchasing.create_order(self.conn, user, supplier, description, amount, **kwargs)

    def invoice(self, po_id, user="accountant", invoice_no="F-1001", amount=AMOUNT, **kwargs):
        purchasing.register_invoice(self.conn, user, po_id, invoice_no, amount, **kwargs)

    def invoiced_order(self, **kwargs):
        po_id = self.create(**kwargs)
        self.invoice(po_id, date="2025-01-10")
        return po_id

    def attested_order(self, **kwargs):
        po_id = self.invoiced_order(**kwargs)
        purchasing.attest(self.conn, "buyer", po_id)
        return po_id

    def proposed_order(self, **kwargs):
        po_id = self.attested_order(**kwargs)
        purchasing.propose_payment(self.conn, "accountant", po_id)
        return po_id

    def paid_order(self, **kwargs):
        po_id = self.proposed_order(**kwargs)
        purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-01-20")
        return po_id


class TestCreateOrder(PurchasingTestCase):
    def test_order_is_saved(self):
        po_id = self.create(account="6110", date="2025-01-05")

        po = self.order(po_id)
        self.assertEqual(po["supplier"], "Staples")
        self.assertEqual(po["description"], "Office supplies")
        self.assertEqual(po["amount"], AMOUNT)
        self.assertEqual(po["account_code"], "6110")
        self.assertEqual(po["status"], "ordered")
        self.assertEqual(po["order_date"], "2025-01-05")
        self.assertEqual(po["created_by"], "buyer")
        self.assertIsNone(po["invoice_no"])
        self.assertIsNone(po["invoice_entry_id"])

    def test_order_posts_no_journal_entry(self):
        self.create()
        self.assertEqual(self.count("journal_entries"), 0)
        self.assertEqual(self.count("journal_lines"), 0)

    def test_order_writes_audit_record(self):
        po_id = self.create(date="2025-01-05")

        [log] = audit.list_log(self.conn, "auditor")
        self.assertEqual((log["user"], log["action"], log["entity"], log["entity_id"]),
                         ("buyer", "po.create", "purchase_order", po_id))
        self.assertEqual(json.loads(log["detail"]), {
            "supplier": "Staples", "description": "Office supplies",
            "amount": AMOUNT, "account": "6110", "date": "2025-01-05"})

    def test_defaults_are_office_supplies_and_today(self):
        po = self.order(self.create(date=None))
        self.assertEqual(po["account_code"], "6110")
        self.assertEqual(po["order_date"], today())

    def test_inventory_account_is_allowed(self):
        po = self.order(self.create(account="1460"))
        self.assertEqual(po["account_code"], "1460")

    def test_every_expense_account_is_allowed(self):
        for code in ("5010", "6110", "6990"):
            with self.subTest(account=code):
                self.assertEqual(self.order(self.create(account=code))["account_code"], code)

    def test_text_is_trimmed(self):
        po = self.order(self.create(supplier="  Staples ", description=" Paper  "))
        self.assertEqual((po["supplier"], po["description"]), ("Staples", "Paper"))

    def test_order_numbers_increase(self):
        first = self.create()
        self.assertEqual(self.create(), first + 1)


class TestRejectedOrders(PurchasingTestCase):
    def assertRejected(self, message, **kwargs):
        before = self.row_counts()
        with self.assertRaisesRegex(PurchasingError, message):
            self.create(**kwargs)
        self.assertEqual(self.row_counts(), before, "a rejected order must save nothing")

    def test_zero_amount(self):
        self.assertRejected("greater than zero", amount=0)

    def test_negative_amount(self):
        self.assertRejected("greater than zero", amount=-100)

    def test_float_amount(self):
        self.assertRejected("must be an integer", amount=100.5)

    def test_bool_amount(self):
        self.assertRejected("must be an integer", amount=True)

    def test_amount_too_large(self):
        self.assertRejected("Amount too large", amount=10**15 + 1)

    def test_empty_supplier(self):
        self.assertRejected("Supplier is required", supplier="  ")

    def test_empty_description(self):
        self.assertRejected("Description is required", description="")

    def test_bad_date(self):
        self.assertRejected("YYYY-MM-DD", date="5 Jan 2025")

    def test_unknown_account(self):
        self.assertRejected("Unknown account", account="9999")

    def test_accounts_that_are_not_purchases(self):
        for code in ("1930", "1910", "1510", "2440", "2010", "3010"):
            with self.subTest(account=code):
                self.assertRejected("not an expense account", account=code)


class TestOrderPermissions(PurchasingTestCase):
    def test_only_buyer_may_create(self):
        for user in ("accountant", "finance_head", "auditor", "nobody"):
            with self.subTest(user=user):
                with self.assertRaises(PermissionDenied):
                    self.create(user=user)
        self.assertEqual(self.count("purchase_orders"), 0)


class TestListOrders(PurchasingTestCase):
    def test_everyone_may_list(self):
        self.create()
        for user in ("buyer", "accountant", "finance_head", "auditor"):
            with self.subTest(user=user):
                self.assertEqual(len(purchasing.list_orders(self.conn, user)), 1)

    def test_unknown_user_may_not_list(self):
        with self.assertRaises(PermissionDenied):
            purchasing.list_orders(self.conn, "nobody")

    def test_filter_by_status(self):
        first, second = self.create(), self.create()
        self.conn.execute("UPDATE purchase_orders SET status = 'invoiced' WHERE id = ?", (second,))

        ordered = purchasing.list_orders(self.conn, "buyer", status="ordered")
        invoiced = purchasing.list_orders(self.conn, "buyer", status="invoiced")
        self.assertEqual([r["id"] for r in ordered], [first])
        self.assertEqual([r["id"] for r in invoiced], [second])
        self.assertEqual(purchasing.list_orders(self.conn, "buyer", status="paid"), [])

    def test_unknown_status(self):
        with self.assertRaisesRegex(PurchasingError, "Unknown status"):
            purchasing.list_orders(self.conn, "buyer", status="shipped")

    def test_get_order(self):
        po_id = self.create()
        for user in ("buyer", "accountant", "finance_head", "auditor"):
            with self.subTest(user=user):
                self.assertEqual(purchasing.get_order(self.conn, user, po_id)["supplier"], "Staples")
        with self.assertRaises(PermissionDenied):
            purchasing.get_order(self.conn, "nobody", po_id)
        with self.assertRaisesRegex(PurchasingError, "No such purchase order: 99"):
            purchasing.get_order(self.conn, "buyer", 99)


class TestRegisterInvoice(PurchasingTestCase):
    def test_invoice_is_saved(self):
        po_id = self.create()
        self.invoice(po_id, invoice_no=" F-1001 ", date="2025-01-10")

        po = self.order(po_id)
        self.assertEqual(po["status"], "invoiced")
        self.assertEqual(po["invoice_no"], "F-1001")
        self.assertEqual(po["invoice_date"], "2025-01-10")

    def test_invoice_posts_no_journal_entry(self):
        self.invoiced_order()
        self.assertEqual(self.count("journal_entries"), 0)
        self.assertIsNone(self.order(1)["invoice_entry_id"])

    def test_invoice_writes_audit_record(self):
        po_id = self.create()
        self.invoice(po_id, date="2025-01-10")

        log = audit.list_log(self.conn, "auditor")[-1]
        self.assertEqual((log["user"], log["action"], log["entity_id"]),
                         ("accountant", "po.invoice", po_id))
        self.assertEqual(json.loads(log["detail"]),
                         {"invoice_no": "F-1001", "amount": AMOUNT, "date": "2025-01-10"})

    def test_default_date_is_today(self):
        po_id = self.create()
        self.invoice(po_id)
        self.assertEqual(self.order(po_id)["invoice_date"], today())


class TestRejectedInvoices(PurchasingTestCase):
    def assertRejected(self, po_id, message, error=PurchasingError, **kwargs):
        before = (self.row_counts(), dict(self.order(po_id)) if self.order(po_id) else None)
        with self.assertRaisesRegex(error, message):
            self.invoice(po_id, **kwargs)
        after = (self.row_counts(), dict(self.order(po_id)) if self.order(po_id) else None)
        self.assertEqual(after, before, "a rejected invoice must change nothing")

    def test_amount_does_not_match_order(self):
        self.assertRejected(self.create(), r"9,999\.00 does not match PO amount 10,000\.00",
                            amount=999900)

    def test_zero_amount(self):
        self.assertRejected(self.create(), "greater than zero", amount=0)

    def test_empty_invoice_number(self):
        self.assertRejected(self.create(), "Invoice number is required", invoice_no="  ")

    def test_bad_date(self):
        self.assertRejected(self.create(), "Invalid date", date="2025-02-30")

    def test_missing_order(self):
        self.assertRejected(99, "No such purchase order: 99")

    def test_order_already_invoiced(self):
        po_id = self.invoiced_order()
        self.assertRejected(po_id, "'invoiced'; this step needs 'ordered'", invoice_no="F-2")

    def test_invoice_before_order_date(self):
        self.assertRejected(self.create(date="2025-01-05"),
                            "Invoice date 2025-01-04 is before the order date 2025-01-05",
                            date="2025-01-04")

    def test_invoice_on_order_date_is_allowed(self):
        po_id = self.create(date="2025-01-05")
        self.invoice(po_id, date="2025-01-05")
        self.assertEqual(self.order(po_id)["status"], "invoiced")

    def test_only_accountant_may_register(self):
        po_id = self.create()
        for user in ("buyer", "finance_head", "auditor", "nobody"):
            with self.subTest(user=user):
                self.assertRejected(po_id, "", error=PermissionDenied, user=user)


class TestAttest(PurchasingTestCase):
    def test_attest_posts_expense_and_payable(self):
        po_id = self.invoiced_order()
        entry_id = purchasing.attest(self.conn, "buyer", po_id)

        entry, lines = ledger.get_entry(self.conn, "auditor", entry_id)
        self.assertEqual(entry["entry_date"], "2025-01-10")
        self.assertEqual(entry["description"], "Invoice F-1001 from Staples (PO 1)")
        self.assertEqual((entry["source_type"], entry["source_id"]), ("purchase_order", po_id))
        self.assertEqual(entry["created_by"], "buyer")
        self.assertEqual([(l["account_code"], l["debit"], l["credit"]) for l in lines],
                         [("6110", AMOUNT, 0), ("2440", 0, AMOUNT)])

    def test_attest_updates_order(self):
        po_id = self.invoiced_order()
        entry_id = purchasing.attest(self.conn, "buyer", po_id)

        po = self.order(po_id)
        self.assertEqual(po["status"], "attested")
        self.assertEqual(po["invoice_entry_id"], entry_id)

    def test_attest_writes_audit_records(self):
        po_id = self.invoiced_order()
        entry_id = purchasing.attest(self.conn, "buyer", po_id)

        logs = audit.list_log(self.conn, "auditor")[-2:]
        self.assertEqual([(l["action"], l["entity_id"]) for l in logs],
                         [("entry.create", entry_id), ("po.attest", po_id)])
        self.assertEqual(json.loads(logs[1]["detail"]), {"entry_id": entry_id})

    def test_inventory_order_debits_inventory(self):
        po_id = self.invoiced_order(account="1460")
        _, lines = ledger.get_entry(self.conn, "auditor", purchasing.attest(self.conn, "buyer", po_id))
        self.assertEqual([l["account_code"] for l in lines], ["1460", "2440"])


class TestRejectedAttest(PurchasingTestCase):
    def assertRejected(self, po_id, message, user="buyer", error=PurchasingError):
        po = self.order(po_id)
        before = (self.row_counts(), dict(po) if po else None)
        with self.assertRaisesRegex(error, message):
            purchasing.attest(self.conn, user, po_id)
        po = self.order(po_id)
        self.assertEqual((self.row_counts(), dict(po) if po else None), before,
                         "a rejected attest must change nothing")

    def test_order_not_invoiced_yet(self):
        self.assertRejected(self.create(), "'ordered'; this step needs 'invoiced'")

    def test_order_already_attested(self):
        po_id = self.invoiced_order()
        purchasing.attest(self.conn, "buyer", po_id)
        self.assertRejected(po_id, "'attested'; this step needs 'invoiced'")

    def test_missing_order(self):
        self.assertRejected(99, "No such purchase order")

    def test_other_buyer_may_not_attest(self):
        self.conn.execute("INSERT INTO users (name, role) VALUES ('buyer2', 'buyer')")
        po_id = self.invoiced_order()
        self.assertRejected(po_id, "Only 'buyer', who created PO 1", user="buyer2")

    def test_only_buyer_role_may_attest(self):
        po_id = self.invoiced_order()
        for user in ("accountant", "finance_head", "auditor", "nobody"):
            with self.subTest(user=user):
                self.assertRejected(po_id, "", user=user, error=PermissionDenied)

    def test_failure_halfway_leaves_nothing_behind(self):
        po_id = self.invoiced_order()
        real_record = audit.record

        def fail_on_attest(conn, user, action, *args):
            if action == "po.attest":
                raise RuntimeError("disk full")
            real_record(conn, user, action, *args)

        with mock.patch.object(audit, "record", side_effect=fail_on_attest):
            self.assertRejected(po_id, "disk full", error=RuntimeError)

    def test_failure_inside_posting_leaves_nothing_behind(self):
        po_id = self.invoiced_order()
        real_record = audit.record

        def fail_on_entry(conn, user, action, *args):
            if action == "entry.create":
                raise RuntimeError("disk full")
            real_record(conn, user, action, *args)

        with mock.patch.object(audit, "record", side_effect=fail_on_entry):
            self.assertRejected(po_id, "disk full", error=RuntimeError)


class TestProposePayment(PurchasingTestCase):
    def test_propose_updates_status_only(self):
        po_id = self.attested_order()
        entries_before = self.count("journal_entries")

        purchasing.propose_payment(self.conn, "accountant", po_id)

        self.assertEqual(self.order(po_id)["status"], "payment_proposed")
        self.assertEqual(self.count("journal_entries"), entries_before)
        log = audit.list_log(self.conn, "auditor")[-1]
        self.assertEqual((log["user"], log["action"], log["entity_id"]),
                         ("accountant", "po.propose", po_id))

    def test_only_accountant_may_propose(self):
        po_id = self.attested_order()
        for user in ("buyer", "finance_head", "auditor", "nobody"):
            with self.subTest(user=user):
                with self.assertRaises(PermissionDenied):
                    purchasing.propose_payment(self.conn, user, po_id)
        self.assertEqual(self.order(po_id)["status"], "attested")

    def test_missing_order(self):
        with self.assertRaisesRegex(PurchasingError, "No such purchase order"):
            purchasing.propose_payment(self.conn, "accountant", 99)


class TestApprovePayment(PurchasingTestCase):
    def test_approve_posts_payable_and_bank(self):
        po_id = self.proposed_order()
        entry_id = purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-01-20")

        entry, lines = ledger.get_entry(self.conn, "auditor", entry_id)
        self.assertEqual(entry["entry_date"], "2025-01-20")
        self.assertEqual(entry["description"], "Payment of invoice F-1001 to Staples (PO 1)")
        self.assertEqual((entry["source_type"], entry["source_id"]), ("purchase_order", po_id))
        self.assertEqual(entry["created_by"], "finance_head")
        self.assertEqual([(l["account_code"], l["debit"], l["credit"]) for l in lines],
                         [("2440", AMOUNT, 0), ("1930", 0, AMOUNT)])

    def test_approve_updates_order(self):
        po_id = self.proposed_order()
        entry_id = purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-01-20")

        po = self.order(po_id)
        self.assertEqual(po["status"], "paid")
        self.assertEqual(po["payment_date"], "2025-01-20")
        self.assertEqual(po["payment_entry_id"], entry_id)

    def test_approve_writes_audit_records(self):
        po_id = self.proposed_order()
        entry_id = purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-01-20")

        logs = audit.list_log(self.conn, "auditor")[-2:]
        self.assertEqual([(l["action"], l["entity_id"]) for l in logs],
                         [("entry.create", entry_id), ("po.approve", po_id)])
        self.assertEqual(json.loads(logs[1]["detail"]),
                         {"date": "2025-01-20", "entry_id": entry_id})

    def test_default_date_is_today(self):
        po_id = self.proposed_order()
        purchasing.approve_payment(self.conn, "finance_head", po_id)
        self.assertEqual(self.order(po_id)["payment_date"], today())

    def test_bad_date(self):
        po_id = self.proposed_order()
        with self.assertRaisesRegex(PurchasingError, "Invalid date"):
            purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-13-01")
        self.assertEqual(self.order(po_id)["status"], "payment_proposed")

    def test_payment_before_invoice_date(self):
        po_id = self.proposed_order()  # invoice dated 2025-01-10
        before = self.row_counts()
        with self.assertRaisesRegex(PurchasingError,
                                    "Payment date 2025-01-09 is before the invoice date 2025-01-10"):
            purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-01-09")
        self.assertEqual(self.row_counts(), before)
        self.assertEqual(self.order(po_id)["status"], "payment_proposed")

    def test_payment_on_invoice_date_is_allowed(self):
        po_id = self.proposed_order()
        purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-01-10")
        self.assertEqual(self.order(po_id)["status"], "paid")

    def test_only_head_of_finance_may_approve(self):
        po_id = self.proposed_order()
        for user in ("buyer", "accountant", "auditor", "nobody"):
            with self.subTest(user=user):
                with self.assertRaises(PermissionDenied):
                    purchasing.approve_payment(self.conn, user, po_id)
        self.assertEqual(self.order(po_id)["status"], "payment_proposed")

    def test_failure_halfway_leaves_nothing_behind(self):
        po_id = self.proposed_order()
        before = (self.row_counts(), dict(self.order(po_id)))
        real_record = audit.record

        def fail_on_approve(conn, user, action, *args):
            if action == "po.approve":
                raise RuntimeError("disk full")
            real_record(conn, user, action, *args)

        with mock.patch.object(audit, "record", side_effect=fail_on_approve):
            with self.assertRaisesRegex(RuntimeError, "disk full"):
                purchasing.approve_payment(self.conn, "finance_head", po_id)
        self.assertEqual((self.row_counts(), dict(self.order(po_id))), before)

    def test_failure_inside_posting_leaves_nothing_behind(self):
        po_id = self.proposed_order()
        before = (self.row_counts(), dict(self.order(po_id)))
        real_record = audit.record

        def fail_on_entry(conn, user, action, *args):
            if action == "entry.create":
                raise RuntimeError("disk full")
            real_record(conn, user, action, *args)

        with mock.patch.object(audit, "record", side_effect=fail_on_entry):
            with self.assertRaisesRegex(RuntimeError, "disk full"):
                purchasing.approve_payment(self.conn, "finance_head", po_id)
        self.assertEqual((self.row_counts(), dict(self.order(po_id))), before)


class TestStepOrder(PurchasingTestCase):
    """Every step is refused in every status except the one it expects."""

    def order_in_status(self, status):
        setup = {
            "ordered": self.create,
            "invoiced": self.invoiced_order,
            "attested": self.attested_order,
            "payment_proposed": self.proposed_order,
            "paid": self.paid_order,
        }
        return setup[status]()

    def steps(self, po_id):
        return {
            "ordered": lambda: self.invoice(po_id, invoice_no="F-2"),
            "invoiced": lambda: purchasing.attest(self.conn, "buyer", po_id),
            "attested": lambda: purchasing.propose_payment(self.conn, "accountant", po_id),
            "payment_proposed": lambda: purchasing.approve_payment(self.conn, "finance_head", po_id),
        }

    def test_steps_cannot_be_skipped_or_repeated(self):
        for status in purchasing.STATUSES:
            for needed, step in self.steps(None).items():
                if needed == status:
                    continue
                with self.subTest(status=status, step_needs=needed):
                    self.tearDown()
                    self.setUp()
                    po_id = self.order_in_status(status)
                    before = (self.row_counts(), dict(self.order(po_id)))
                    with self.assertRaisesRegex(PurchasingError, f"this step needs '{needed}'"):
                        self.steps(po_id)[needed]()
                    self.assertEqual((self.row_counts(), dict(self.order(po_id))), before)


class TestFullExample(PurchasingTestCase):
    """The 10,000 SEK office supplies example from docs/design.md 2.8."""

    def balance(self, code):
        debit, credit = self.conn.execute(
            "SELECT coalesce(sum(debit), 0), coalesce(sum(credit), 0)"
            " FROM journal_lines WHERE account_code = ?", (code,)).fetchone()
        return debit - credit

    def test_purchase_to_pay(self):
        ledger.add_manual_entry(self.conn, "accountant", "2025-01-02", "Owner deposit",
                                [("1930", 5000000, 0), ("2010", 0, 5000000)])
        po_id = purchasing.create_order(self.conn, "buyer", "Staples", "Office supplies",
                                        AMOUNT, account="6110", date="2025-01-05")
        purchasing.register_invoice(self.conn, "accountant", po_id, "F-1001", AMOUNT,
                                    date="2025-01-10")
        purchasing.attest(self.conn, "buyer", po_id)
        purchasing.propose_payment(self.conn, "accountant", po_id)
        purchasing.approve_payment(self.conn, "finance_head", po_id, date="2025-01-20")

        self.assertEqual(self.balance("1930"), 4000000)    # bank 40,000 (debit balance)
        self.assertEqual(self.balance("2440"), 0)          # nothing owed to the supplier
        self.assertEqual(self.balance("6110"), 1000000)    # office supplies 10,000
        self.assertEqual(self.balance("2010"), -5000000)   # equity 50,000 (credit balance)
        self.assertEqual(self.count("journal_entries"), 3)
        self.assertEqual(self.order(po_id)["status"], "paid")
        self.assertEqual(
            [l["action"] for l in audit.list_log(self.conn, "auditor")],
            ["entry.create", "po.create", "po.invoice", "entry.create", "po.attest",
             "po.propose", "entry.create", "po.approve"])


if __name__ == "__main__":
    unittest.main()
