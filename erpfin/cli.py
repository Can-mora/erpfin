import argparse
import os
import sys

from . import db, ledger
from .errors import ErpError
from .money import format_amount, parse_amount, today

DEFAULT_DB = "erpfin.db"


def _table(headers, rows, right=()) -> str:
    """Plain text table. Columns whose index is in `right` are right-aligned."""
    rows = [[str(cell) for cell in row] for row in rows]
    widths = [max(len(str(h)), *(len(r[i]) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(headers)]

    def line(cells):
        return "  ".join(c.rjust(w) if i in right else c.ljust(w)
                         for i, (c, w) in enumerate(zip(cells, widths))).rstrip()

    out = [line([str(h) for h in headers]), line(["-" * w for w in widths])]
    out += [line(r) for r in rows]
    return "\n".join(out)


def _user(args) -> str:
    if not args.user:
        raise ErpError("This command needs --user, e.g. --user accountant")
    return args.user


def _line(text, side) -> tuple:
    """Turn "1930=500.00" into ("1930", debit, credit) in ore."""
    code, sep, amount = text.partition("=")
    if not sep or not code.strip() or not amount.strip():
        raise ErpError(f"Use ACCOUNT=AMOUNT for --{side}, e.g. 1930=500.00 (got {text!r})")
    ore = parse_amount(amount)
    return (code.strip(), ore, 0) if side == "debit" else (code.strip(), 0, ore)


def _print_entry(conn, user, entry_id):
    entry, lines = ledger.get_entry(conn, user, entry_id)
    source = entry["source_type"]
    if entry["source_id"] is not None:
        source += f" {entry['source_id']}"
    print(f"Entry {entry['id']}  {entry['entry_date']}  {entry['description']}")
    print(f"Source: {source}, created by {entry['created_by']} at {entry['created_at']}")
    print()
    rows = [(l["account_code"], l["name"],
             format_amount(l["debit"]) if l["debit"] else "",
             format_amount(l["credit"]) if l["credit"] else "") for l in lines]
    rows.append(("", "Total", format_amount(sum(l["debit"] for l in lines)),
                 format_amount(sum(l["credit"] for l in lines))))
    print(_table(["Account", "Name", "Debit", "Credit"], rows, right=(2, 3)))


def cmd_init(conn, args):
    db.init_db(conn)
    print(f"Database ready: {args.db}")


def cmd_accounts(conn, args):
    rows = ledger.list_accounts(conn, _user(args))
    print(_table(["Code", "Name", "Type"], [tuple(r) for r in rows]))


def cmd_entry_add(conn, args):
    user = _user(args)
    lines = [_line(t, "debit") for t in args.debit] + [_line(t, "credit") for t in args.credit]
    entry_id = ledger.add_manual_entry(conn, user, args.date or today(), args.desc, lines)
    _print_entry(conn, user, entry_id)


def cmd_entry_show(conn, args):
    _print_entry(conn, _user(args), args.entry_id)


def cmd_entries(conn, args):
    rows = [(e["id"], e["entry_date"], e["description"],
             e["source_type"] + (f" {e['source_id']}" if e["source_id"] is not None else ""),
             e["created_by"], format_amount(e["total"]))
            for e in ledger.list_entries(conn, _user(args))]
    if not rows:
        print("No entries yet.")
        return
    print(_table(["No", "Date", "Description", "Source", "By", "Amount"], rows, right=(0, 5)))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m erpfin",
        description="Small ERP finance module: Purchase-to-Pay with double-entry bookkeeping.")
    parser.add_argument("--db", default=DEFAULT_DB,
                        help=f"database file (default: {DEFAULT_DB})")
    parser.add_argument("--user", help="acting user: buyer, accountant, finance_head or auditor")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    p = sub.add_parser("init", help="create the database with accounts and users")
    p.set_defaults(func=cmd_init, needs_db=False)

    p = sub.add_parser("accounts", help="list the chart of accounts")
    p.set_defaults(func=cmd_accounts)

    entry = sub.add_parser("entry", help="post or show a manual journal entry")
    entry_sub = entry.add_subparsers(dest="entry_command", required=True, metavar="action")
    p = entry_sub.add_parser("add", help="post a manual entry (accountant)")
    p.add_argument("--date", help="entry date YYYY-MM-DD (default: today)")
    p.add_argument("--desc", required=True, help="description")
    p.add_argument("--debit", action="append", default=[], metavar="ACCOUNT=AMOUNT",
                   help="debit line in SEK, e.g. 1930=50000; repeat for more lines")
    p.add_argument("--credit", action="append", default=[], metavar="ACCOUNT=AMOUNT",
                   help="credit line in SEK, e.g. 2010=50000; repeat for more lines")
    p.set_defaults(func=cmd_entry_add)
    p = entry_sub.add_parser("show", help="show one entry with its lines")
    p.add_argument("entry_id", type=int, help="entry number")
    p.set_defaults(func=cmd_entry_show)

    p = sub.add_parser("entries", help="list all journal entries")
    p.set_defaults(func=cmd_entries)

    return parser


def main(argv=None) -> int:
    # A Windows console may not be able to print every character (e.g. "ö" on
    # a GBK console); replace those instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    args = build_parser().parse_args(argv)
    if getattr(args, "needs_db", True) and not os.path.exists(args.db):
        print(f"Error: database '{args.db}' not found. Run 'python -m erpfin init' first.",
              file=sys.stderr)
        return 1

    conn = db.connect(args.db)
    try:
        args.func(conn, args)
    except ErpError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0
