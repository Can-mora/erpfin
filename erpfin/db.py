import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    name TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('buyer', 'accountant', 'finance_head', 'auditor'))
);

CREATE TABLE IF NOT EXISTS accounts (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('asset', 'liability', 'equity', 'revenue', 'expense'))
);

CREATE TABLE IF NOT EXISTS journal_entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_date  TEXT NOT NULL,
    description TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('manual', 'purchase_order')),
    source_id   INTEGER,
    created_by  TEXT NOT NULL REFERENCES users(name),
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journal_lines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id     INTEGER NOT NULL REFERENCES journal_entries(id),
    account_code TEXT NOT NULL REFERENCES accounts(code),
    debit        INTEGER NOT NULL CHECK (debit >= 0),
    credit       INTEGER NOT NULL CHECK (credit >= 0),
    CHECK ((debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0))
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier         TEXT NOT NULL,
    description      TEXT NOT NULL,
    amount           INTEGER NOT NULL CHECK (amount > 0),
    account_code     TEXT NOT NULL REFERENCES accounts(code),
    status           TEXT NOT NULL CHECK (status IN
                         ('ordered', 'invoiced', 'attested', 'payment_proposed', 'paid')),
    order_date       TEXT NOT NULL,
    invoice_no       TEXT,
    invoice_date     TEXT,
    invoice_entry_id INTEGER REFERENCES journal_entries(id),
    payment_date     TEXT,
    payment_entry_id INTEGER REFERENCES journal_entries(id),
    created_by       TEXT NOT NULL REFERENCES users(name),
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    user      TEXT NOT NULL,
    action    TEXT NOT NULL,
    entity    TEXT NOT NULL,
    entity_id INTEGER,
    detail    TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS accounts_no_update BEFORE UPDATE ON accounts
BEGIN SELECT RAISE(ABORT, 'accounts cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS accounts_no_delete BEFORE DELETE ON accounts
BEGIN SELECT RAISE(ABORT, 'accounts cannot be deleted'); END;

CREATE TRIGGER IF NOT EXISTS journal_entries_no_update BEFORE UPDATE ON journal_entries
BEGIN SELECT RAISE(ABORT, 'journal entries cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS journal_entries_no_delete BEFORE DELETE ON journal_entries
BEGIN SELECT RAISE(ABORT, 'journal entries cannot be deleted'); END;

CREATE TRIGGER IF NOT EXISTS journal_lines_no_update BEFORE UPDATE ON journal_lines
BEGIN SELECT RAISE(ABORT, 'journal lines cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS journal_lines_no_delete BEFORE DELETE ON journal_lines
BEGIN SELECT RAISE(ABORT, 'journal lines cannot be deleted'); END;

CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log cannot be deleted'); END;

CREATE TRIGGER IF NOT EXISTS purchase_orders_no_delete BEFORE DELETE ON purchase_orders
BEGIN SELECT RAISE(ABORT, 'purchase orders cannot be deleted'); END;
"""

# Swedish BAS chart of accounts.
DEFAULT_ACCOUNTS = [
    ("1460", "Inventory", "asset"),
    ("1510", "Accounts receivable", "asset"),
    ("1910", "Cash", "asset"),
    ("1930", "Bank", "asset"),
    ("2010", "Owner's equity", "equity"),
    ("2440", "Accounts payable", "liability"),
    ("3010", "Sales revenue", "revenue"),
    ("5010", "Rent", "expense"),
    ("6110", "Office supplies", "expense"),
    ("6990", "Other expenses", "expense"),
]

DEFAULT_USERS = [
    ("buyer", "buyer"),
    ("accountant", "accountant"),
    ("finance_head", "finance_head"),
    ("auditor", "auditor"),
]


def connect(path: str) -> sqlite3.Connection:
    # isolation_level=None: Python must not open transactions on its own;
    # transaction() below decides where each transaction starts and ends.
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    with transaction(conn):
        conn.executemany(
            "INSERT OR IGNORE INTO accounts (code, name, type) VALUES (?, ?, ?)",
            DEFAULT_ACCOUNTS,
        )
        conn.executemany(
            "INSERT OR IGNORE INTO users (name, role) VALUES (?, ?)",
            DEFAULT_USERS,
        )


@contextmanager
def transaction(conn: sqlite3.Connection):
    # A nested call joins the outer transaction, so purchasing can call
    # ledger.post_entry() and both commit or roll back together.
    if conn.in_transaction:
        yield
        return
    # IMMEDIATE takes the write lock up front, so a status check and the update
    # after it cannot interleave with another process working on the same order.
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
