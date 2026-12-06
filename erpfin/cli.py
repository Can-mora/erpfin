import argparse
import os
import sqlite3
import sys

from . import audit, db, ledger, purchasing, reports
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


def _print_order_line(po, message):
    print(f"PO {po['id']} {message}. Status: {po['status']}")


def _print_posted(entry_id, debit_code, credit_code, amount):
    print(f"Posted entry {entry_id}: Dr {debit_code} {format_amount(amount)}"
          f" / Cr {credit_code} {format_amount(amount)}")


def cmd_po_create(conn, args):
    user = _user(args)
    po_id = purchasing.create_order(conn, user, args.supplier, args.desc,
                                    parse_amount(args.amount), account=args.account,
                                    date=args.date)
    po = purchasing.get_order(conn, user, po_id)
    _print_order_line(po, f"created: {po['supplier']}, {po['description']},"
                          f" {format_amount(po['amount'])} SEK to {po['account_code']}")
    print("No entry posted: an order is only an intention to buy.")


def cmd_po_invoice(conn, args):
    user = _user(args)
    purchasing.register_invoice(conn, user, args.po_id, args.invoice_no,
                                parse_amount(args.amount), date=args.date)
    po = purchasing.get_order(conn, user, args.po_id)
    _print_order_line(po, f"invoice {po['invoice_no']} registered ({po['invoice_date']})")
    print(f"Next: the buyer who placed the order attests it with 'po attest {po['id']}'.")


def cmd_po_attest(conn, args):
    user = _user(args)
    entry_id = purchasing.attest(conn, user, args.po_id)
    po = purchasing.get_order(conn, user, args.po_id)
    _print_order_line(po, f"invoice {po['invoice_no']} attested")
    # Built from the order, not read back with ledger.get_entry(): the buyer
    # may attest but has no right to view journal entries.
    _print_posted(entry_id, po["account_code"], purchasing.PAYABLE, po["amount"])


def cmd_po_propose(conn, args):
    user = _user(args)
    purchasing.propose_payment(conn, user, args.po_id)
    po = purchasing.get_order(conn, user, args.po_id)
    _print_order_line(po, "proposed for payment")
    print(f"Next: the head of finance approves it with 'po approve {po['id']}'.")


def cmd_po_approve(conn, args):
    user = _user(args)
    entry_id = purchasing.approve_payment(conn, user, args.po_id, date=args.date)
    po = purchasing.get_order(conn, user, args.po_id)
    _print_order_line(po, f"paid on {po['payment_date']}")
    _print_posted(entry_id, purchasing.PAYABLE, purchasing.BANK, po["amount"])


def cmd_po_list(conn, args):
    orders = purchasing.list_orders(conn, _user(args), status=args.status)
    if not orders:
        print("No purchase orders.")
        return
    rows = [(po["id"], po["order_date"], po["supplier"], po["description"], po["account_code"],
             format_amount(po["amount"]), po["status"], po["invoice_no"] or "",
             ", ".join(str(e) for e in (po["invoice_entry_id"], po["payment_entry_id"]) if e))
            for po in orders]
    print(_table(["No", "Date", "Supplier", "Description", "Account", "Amount", "Status",
                  "Invoice", "Entries"], rows, right=(0, 5)))


def _money_rows(items):
    return [(i["code"], i["name"], format_amount(i["amount"])) for i in items]


def _balanced_line(balanced):
    return "Balanced: yes" if balanced else "Balanced: NO - the books contain an error"


def cmd_report_trial(conn, args):
    tb = reports.trial_balance(conn, _user(args), as_of=args.as_of)
    print(f"Trial balance as of {tb['as_of'] or 'today (all entries)'}")
    print()
    rows = [(r["code"], r["name"],
             format_amount(r["debit"]) if r["debit"] else "",
             format_amount(r["credit"]) if r["credit"] else "") for r in tb["rows"]]
    rows.append(("", "Total", format_amount(tb["total_debit"]), format_amount(tb["total_credit"])))
    print(_table(["Account", "Name", "Debit", "Credit"], rows, right=(2, 3)))
    print()
    print(_balanced_line(tb["balanced"]))


def cmd_report_income(conn, args):
    inc = reports.income_statement(conn, _user(args), start=args.start, end=args.end)
    print(f"Income statement {inc['start'] or 'beginning'} to {inc['end'] or 'today'}")
    print()
    rows = [("", "Revenue", "")] + _money_rows(inc["revenue"])
    rows += [("", "Total revenue", format_amount(inc["total_revenue"])), ("", "", "")]
    rows += [("", "Expenses", "")] + _money_rows(inc["expenses"])
    rows += [("", "Total expenses", format_amount(inc["total_expenses"])), ("", "", "")]
    rows += [("", "Result", format_amount(inc["result"]))]
    print(_table(["Account", "Name", "Amount"], rows, right=(2,)))


def cmd_report_balance(conn, args):
    bs = reports.balance_sheet(conn, _user(args), as_of=args.as_of)
    print(f"Balance sheet as of {bs['as_of'] or 'today (all entries)'}")
    print()
    rows = [("", "Assets", "")] + _money_rows(bs["assets"])
    rows += [("", "Total assets", format_amount(bs["total_assets"])), ("", "", "")]
    rows += [("", "Liabilities", "")] + _money_rows(bs["liabilities"])
    rows += [("", "Total liabilities", format_amount(bs["total_liabilities"])), ("", "", "")]
    rows += [("", "Equity", "")] + _money_rows(bs["equity"])
    rows += [("", "Current result (not yet closed)", format_amount(bs["current_result"]))]
    rows += [("", "Total equity", format_amount(bs["total_equity"] + bs["current_result"])),
             ("", "", "")]
    rows += [("", "Total liabilities and equity",
              format_amount(bs["total_liabilities"] + bs["total_equity"] + bs["current_result"]))]
    print(_table(["Account", "Name", "Amount"], rows, right=(2,)))
    print()
    print(_balanced_line(bs["balanced"]))


def cmd_audit(conn, args):
    logs = audit.list_log(conn, _user(args), entity=args.entity, entity_id=args.id)
    if not logs:
        print("No audit records.")
        return
    rows = [(r["id"], r["ts"], r["user"], r["action"], f"{r['entity']} {r['entity_id']}",
             r["detail"]) for r in logs]
    print(_table(["No", "Time (UTC)", "User", "Action", "Object", "Detail"], rows, right=(0,)))


DEMO_STEPS = [
    ("The owner deposits 50,000 SEK in the bank (opening balance)", "accountant",
     ["entry", "add", "--date", "2025-01-02", "--desc", "Owner deposit",
      "--debit", "1930=50000", "--credit", "2010=50000"]),
    ("The buyer orders office supplies for 10,000 SEK", "buyer",
     ["po", "create", "--supplier", "Staples", "--desc", "Office supplies",
      "--amount", "10000", "--account", "6110", "--date", "2025-01-05"]),
    ("The supplier's invoice arrives and the accountant registers it", "accountant",
     ["po", "invoice", "1", "--invoice-no", "F-1001", "--amount", "10000", "--date", "2025-01-10"]),
    ("The buyer confirms the goods arrived and the invoice is correct", "buyer",
     ["po", "attest", "1"]),
    ("The accountant proposes the invoice for payment", "accountant",
     ["po", "propose", "1"]),
    ("The head of finance approves and pays", "finance_head",
     ["po", "approve", "1", "--date", "2025-01-20"]),
    ("Trial balance", "accountant", ["report", "trial"]),
    ("Income statement", "accountant", ["report", "income"]),
    ("Balance sheet", "accountant", ["report", "balance"]),
]


def _shown(argv) -> str:
    return " ".join(f'"{a}"' if " " in a else a for a in argv)


def cmd_demo(conn, args):
    db.init_db(conn)
    parser = build_parser()
    for number, (title, user, argv) in enumerate(DEMO_STEPS, start=1):
        print(f"=== {number}. {title} ===")
        print(f"$ python -m erpfin --user {user} {_shown(argv)}")
        print()
        step = parser.parse_args(["--user", user] + argv)
        step.func(conn, step)
        print()
    if args.keep:
        print(f"Demo data saved in {args.keep}. Explore it with, e.g.:")
        print(f"  python -m erpfin --db {args.keep} --user auditor audit")
    else:
        print("Demo finished. It ran in memory, so nothing was saved.")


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

    po = sub.add_parser("po", help="purchase orders: create, invoice, attest, propose, approve, list")
    po_sub = po.add_subparsers(dest="po_command", required=True, metavar="action")
    p = po_sub.add_parser("create", help="create a purchase order (buyer)")
    p.add_argument("--supplier", required=True)
    p.add_argument("--desc", required=True, help="what is bought")
    p.add_argument("--amount", required=True, help="amount in SEK, e.g. 10000 or 199.50")
    p.add_argument("--account", default="6110",
                   help="expense account or 1460 Inventory (default: 6110 Office supplies)")
    p.add_argument("--date", help="order date YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_po_create)
    p = po_sub.add_parser("invoice", help="register the supplier invoice (accountant)")
    p.add_argument("po_id", type=int, help="purchase order number")
    p.add_argument("--invoice-no", required=True, help="the supplier's invoice number")
    p.add_argument("--amount", required=True, help="invoice amount in SEK; must match the order")
    p.add_argument("--date", help="invoice date YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_po_invoice)
    p = po_sub.add_parser("attest", help="confirm goods received and invoice correct (buyer)")
    p.add_argument("po_id", type=int, help="purchase order number")
    p.set_defaults(func=cmd_po_attest)
    p = po_sub.add_parser("propose", help="propose the invoice for payment (accountant)")
    p.add_argument("po_id", type=int, help="purchase order number")
    p.set_defaults(func=cmd_po_propose)
    p = po_sub.add_parser("approve", help="approve and pay (head of finance)")
    p.add_argument("po_id", type=int, help="purchase order number")
    p.add_argument("--date", help="payment date YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_po_approve)
    p = po_sub.add_parser("list", help="list purchase orders")
    p.add_argument("--status", choices=purchasing.STATUSES, help="only orders with this status")
    p.set_defaults(func=cmd_po_list)

    report = sub.add_parser("report", help="financial reports: trial, income, balance")
    report_sub = report.add_subparsers(dest="report_command", required=True, metavar="report")
    p = report_sub.add_parser("trial", help="trial balance")
    p.add_argument("--as-of", help="include entries up to this date YYYY-MM-DD")
    p.set_defaults(func=cmd_report_trial)
    p = report_sub.add_parser("income", help="income statement for a period")
    p.add_argument("--from", dest="start", help="first date YYYY-MM-DD (default: beginning)")
    p.add_argument("--to", dest="end", help="last date YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_report_income)
    p = report_sub.add_parser("balance", help="balance sheet")
    p.add_argument("--as-of", help="include entries up to this date YYYY-MM-DD")
    p.set_defaults(func=cmd_report_balance)

    p = sub.add_parser("audit", help="show the audit log (auditor)")
    p.add_argument("--entity", choices=("purchase_order", "journal_entry"),
                   help="only records about this kind of object")
    p.add_argument("--id", type=int, help="only records about this object number")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("demo", help="run the 10,000 SEK purchase example from start to finish"
                                    " in memory (ignores --db)")
    p.add_argument("--keep", metavar="FILE",
                   help="save the demo data in this new database file (default: keep nothing)")
    p.set_defaults(func=cmd_demo)

    return parser


def main(argv=None) -> int:
    # A Windows console may not be able to print every character (e.g. "ö" on
    # a GBK console); replace those instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    args = build_parser().parse_args(argv)
    if args.command == "demo":
        path = args.keep or ":memory:"
        if args.keep and os.path.exists(args.keep):
            print(f"Error: {args.keep} already exists. Choose a new file for the demo data.",
                  file=sys.stderr)
            return 1
    else:
        path = args.db
        if getattr(args, "needs_db", True) and not os.path.exists(path):
            print(f"Error: database '{path}' not found. Run 'python -m erpfin init' first.",
                  file=sys.stderr)
            return 1

    conn = db.connect(path)
    try:
        args.func(conn, args)
    except ErpError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1
    except sqlite3.DatabaseError as err:
        # E.g. an empty or foreign file passed with --db, or a locked database.
        print(f"Error: database problem in '{path}': {err}."
              " If this is not an erpfin database, run 'python -m erpfin init' on a new file.",
              file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0
