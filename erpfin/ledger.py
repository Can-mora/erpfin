from . import audit, auth
from .db import transaction
from .errors import ErpError, LedgerError
from .money import check_size, format_amount, parse_date

# A line is (account_code, debit, credit), amounts in öre.
# Exactly one of debit and credit is greater than zero.


def validate_lines(conn, lines) -> list:
    lines = list(lines)
    if len(lines) < 2:
        raise LedgerError("An entry needs at least 2 lines")
    checked = []
    for code, debit, credit in lines:
        if conn.execute("SELECT 1 FROM accounts WHERE code = ?", (code,)).fetchone() is None:
            raise LedgerError(f"Unknown account: {code!r}")
        # bool is a subclass of int in Python, so True would pass as 1.
        for amount in (debit, credit):
            if not isinstance(amount, int) or isinstance(amount, bool):
                raise LedgerError(f"Account {code}: amounts must be integers (1 SEK = 100 ore)")
        if debit < 0 or credit < 0:
            raise LedgerError(f"Account {code}: amounts cannot be negative")
        if (debit > 0) == (credit > 0):
            raise LedgerError(f"Account {code}: a line needs either a debit or a credit")
        try:
            check_size(debit + credit)
        except ErpError as err:
            raise LedgerError(f"Account {code}: {err}") from None
        checked.append((code, debit, credit))
    total_debit = sum(debit for _, debit, _ in checked)
    total_credit = sum(credit for _, _, credit in checked)
    if total_debit != total_credit:
        raise LedgerError(
            f"Entry is unbalanced: debit {format_amount(total_debit)}"
            f" != credit {format_amount(total_credit)}"
            f" (difference {format_amount(total_debit - total_credit)})"
        )
    return checked


def post_entry(conn, *, user, date, description, lines,
               source_type="manual", source_id=None) -> int:
    # No permission check here: callers (add_manual_entry, purchasing) check first.
    try:
        entry_date = parse_date(date)
    except ErpError as err:
        raise LedgerError(str(err)) from None
    description = (description or "").strip()
    if not description:
        raise LedgerError("Description is required")
    with transaction(conn):
        checked = validate_lines(conn, lines)
        created_at = audit.utc_now()
        cur = conn.execute(
            "INSERT INTO journal_entries"
            " (entry_date, description, source_type, source_id, created_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (entry_date, description, source_type, source_id, user, created_at),
        )
        entry_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO journal_lines (entry_id, account_code, debit, credit) VALUES (?, ?, ?, ?)",
            [(entry_id, code, debit, credit) for code, debit, credit in checked],
        )
        audit.record(conn, user, "entry.create", "journal_entry", entry_id, {
            "date": entry_date,
            "description": description,
            "source_type": source_type,
            "source_id": source_id,
            "lines": [list(line) for line in checked],
        })
    return entry_id


def add_manual_entry(conn, user, date, description, lines) -> int:
    auth.require(conn, user, "entry.add")
    return post_entry(conn, user=user, date=date, description=description, lines=lines)


def list_accounts(conn, user) -> list:
    auth.require(conn, user, "account.view")
    return conn.execute("SELECT code, name, type FROM accounts ORDER BY code").fetchall()


def list_entries(conn, user) -> list:
    auth.require(conn, user, "entry.view")
    return conn.execute(
        "SELECT e.*, (SELECT sum(debit) FROM journal_lines WHERE entry_id = e.id) AS total"
        " FROM journal_entries e ORDER BY e.entry_date, e.id").fetchall()


def get_entry(conn, user, entry_id):
    auth.require(conn, user, "entry.view")
    entry = conn.execute("SELECT * FROM journal_entries WHERE id = ?", (entry_id,)).fetchone()
    if entry is None:
        raise LedgerError(f"No such entry: {entry_id}")
    lines = conn.execute(
        "SELECT l.account_code, a.name, l.debit, l.credit"
        " FROM journal_lines l JOIN accounts a ON a.code = l.account_code"
        " WHERE l.entry_id = ? ORDER BY l.id",
        (entry_id,),
    ).fetchall()
    return entry, lines
