from . import audit, auth, ledger
from .db import transaction
from .errors import ErpError, PurchasingError
from .money import check_size, format_amount, parse_date, today

INVENTORY = "1460"
BANK = "1930"
PAYABLE = "2440"
STATUSES = ("ordered", "invoiced", "attested", "payment_proposed", "paid")


def _date_or_today(date) -> str:
    try:
        return parse_date(date) if date is not None else today()
    except ErpError as err:
        raise PurchasingError(str(err)) from None


def _positive_ore(amount) -> int:
    if not isinstance(amount, int) or isinstance(amount, bool):
        raise PurchasingError("Amount must be an integer in ore (1 SEK = 100 ore)")
    if amount <= 0:
        raise PurchasingError("Amount must be greater than zero")
    try:
        check_size(amount)
    except ErpError as err:
        raise PurchasingError(str(err)) from None
    return amount


def _get_order(conn, po_id):
    po = conn.execute("SELECT * FROM purchase_orders WHERE id = ?", (po_id,)).fetchone()
    if po is None:
        raise PurchasingError(f"No such purchase order: {po_id}")
    return po


def _require_status(po, expected):
    if po["status"] != expected:
        raise PurchasingError(
            f"PO {po['id']} is {po['status']!r}; this step needs {expected!r}")


def create_order(conn, user, supplier, description, amount, account="6110", date=None) -> int:
    auth.require(conn, user, "po.create")
    supplier = (supplier or "").strip()
    description = (description or "").strip()
    if not supplier:
        raise PurchasingError("Supplier is required")
    if not description:
        raise PurchasingError("Description is required")
    amount = _positive_ore(amount)
    order_date = _date_or_today(date)

    with transaction(conn):
        row = conn.execute("SELECT type FROM accounts WHERE code = ?", (account,)).fetchone()
        if row is None:
            raise PurchasingError(f"Unknown account: {account!r}")
        if row["type"] != "expense" and account != INVENTORY:
            raise PurchasingError(
                f"Account {account} is not an expense account or {INVENTORY} Inventory")
        cur = conn.execute(
            "INSERT INTO purchase_orders"
            " (supplier, description, amount, account_code, status, order_date,"
            "  created_by, created_at)"
            " VALUES (?, ?, ?, ?, 'ordered', ?, ?, ?)",
            (supplier, description, amount, account, order_date, user, audit.utc_now()),
        )
        po_id = cur.lastrowid
        audit.record(conn, user, "po.create", "purchase_order", po_id, {
            "supplier": supplier,
            "description": description,
            "amount": amount,
            "account": account,
            "date": order_date,
        })
    return po_id


def register_invoice(conn, user, po_id, invoice_no, amount, date=None) -> None:
    auth.require(conn, user, "po.invoice")
    invoice_no = (invoice_no or "").strip()
    if not invoice_no:
        raise PurchasingError("Invoice number is required")
    amount = _positive_ore(amount)
    invoice_date = _date_or_today(date)

    with transaction(conn):
        po = _get_order(conn, po_id)
        _require_status(po, "ordered")
        if invoice_date < po["order_date"]:
            raise PurchasingError(
                f"Invoice date {invoice_date} is before the order date {po['order_date']}")
        if amount != po["amount"]:
            raise PurchasingError(
                f"Invoice amount {format_amount(amount)} does not match"
                f" PO amount {format_amount(po['amount'])}")
        conn.execute(
            "UPDATE purchase_orders SET status = 'invoiced', invoice_no = ?, invoice_date = ?"
            " WHERE id = ?",
            (invoice_no, invoice_date, po_id),
        )
        audit.record(conn, user, "po.invoice", "purchase_order", po_id, {
            "invoice_no": invoice_no,
            "amount": amount,
            "date": invoice_date,
        })


def attest(conn, user, po_id) -> int:
    auth.require(conn, user, "po.attest")
    with transaction(conn):
        po = _get_order(conn, po_id)
        _require_status(po, "invoiced")
        if po["created_by"] != user:
            raise PurchasingError(
                f"Only {po['created_by']!r}, who created PO {po_id}, may attest its invoice")
        # Booked on the invoice date: the cost belongs to the day the debt arose.
        entry_id = ledger.post_entry(
            conn,
            user=user,
            date=po["invoice_date"],
            description=f"Invoice {po['invoice_no']} from {po['supplier']} (PO {po_id})",
            lines=[(po["account_code"], po["amount"], 0), (PAYABLE, 0, po["amount"])],
            source_type="purchase_order",
            source_id=po_id,
        )
        conn.execute(
            "UPDATE purchase_orders SET status = 'attested', invoice_entry_id = ? WHERE id = ?",
            (entry_id, po_id),
        )
        audit.record(conn, user, "po.attest", "purchase_order", po_id, {"entry_id": entry_id})
    return entry_id


def propose_payment(conn, user, po_id) -> None:
    auth.require(conn, user, "po.propose")
    with transaction(conn):
        po = _get_order(conn, po_id)
        _require_status(po, "attested")
        conn.execute(
            "UPDATE purchase_orders SET status = 'payment_proposed' WHERE id = ?", (po_id,))
        audit.record(conn, user, "po.propose", "purchase_order", po_id, {})


def approve_payment(conn, user, po_id, date=None) -> int:
    auth.require(conn, user, "po.approve")
    payment_date = _date_or_today(date)
    with transaction(conn):
        po = _get_order(conn, po_id)
        _require_status(po, "payment_proposed")
        if payment_date < po["invoice_date"]:
            raise PurchasingError(
                f"Payment date {payment_date} is before the invoice date {po['invoice_date']}")
        entry_id = ledger.post_entry(
            conn,
            user=user,
            date=payment_date,
            description=f"Payment of invoice {po['invoice_no']} to {po['supplier']} (PO {po_id})",
            lines=[(PAYABLE, po["amount"], 0), (BANK, 0, po["amount"])],
            source_type="purchase_order",
            source_id=po_id,
        )
        conn.execute(
            "UPDATE purchase_orders SET status = 'paid', payment_date = ?, payment_entry_id = ?"
            " WHERE id = ?",
            (payment_date, entry_id, po_id),
        )
        audit.record(conn, user, "po.approve", "purchase_order", po_id,
                     {"date": payment_date, "entry_id": entry_id})
    return entry_id


def get_order(conn, user, po_id):
    auth.require(conn, user, "po.view")
    return _get_order(conn, po_id)


def list_orders(conn, user, status=None) -> list:
    auth.require(conn, user, "po.view")
    if status is None:
        return conn.execute("SELECT * FROM purchase_orders ORDER BY id").fetchall()
    if status not in STATUSES:
        raise PurchasingError(f"Unknown status {status!r}, use one of: {', '.join(STATUSES)}")
    return conn.execute(
        "SELECT * FROM purchase_orders WHERE status = ? ORDER BY id", (status,)).fetchall()
