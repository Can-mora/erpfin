from . import auth
from .errors import ErpError
from .money import parse_date

# Normal balance side per account type: which side increases the account.
DEBIT_NORMAL = ("asset", "expense")


def _optional_date(value):
    return None if value is None else parse_date(value)


def _account_totals(conn, start=None, end=None) -> list:
    """Sum of debits and credits per account for entries dated start..end (inclusive)."""
    return conn.execute(
        "SELECT a.code, a.name, a.type,"
        "       coalesce(sum(l.debit), 0) AS debit, coalesce(sum(l.credit), 0) AS credit"
        " FROM accounts a"
        " LEFT JOIN (SELECT jl.account_code, jl.debit, jl.credit"
        "            FROM journal_lines jl JOIN journal_entries je ON je.id = jl.entry_id"
        "            WHERE (:start IS NULL OR je.entry_date >= :start)"
        "              AND (:end IS NULL OR je.entry_date <= :end)) l"
        "   ON l.account_code = a.code"
        " GROUP BY a.code ORDER BY a.code",
        {"start": start, "end": end},
    ).fetchall()


def _balance(row) -> int:
    """Balance on the account's normal side, so a normal balance is positive."""
    if row["type"] in DEBIT_NORMAL:
        return row["debit"] - row["credit"]
    return row["credit"] - row["debit"]


def trial_balance(conn, user, as_of=None) -> dict:
    auth.require(conn, user, "report.view")
    as_of = _optional_date(as_of)
    rows = []
    for r in _account_totals(conn, end=as_of):
        if r["debit"] == 0 and r["credit"] == 0:
            continue
        # Shown on its raw side (debit minus credit), not the normal side used
        # by the other reports: that is what a trial balance lists.
        net = r["debit"] - r["credit"]
        rows.append({"code": r["code"], "name": r["name"],
                     "debit": max(net, 0), "credit": max(-net, 0)})
    total_debit = sum(r["debit"] for r in rows)
    total_credit = sum(r["credit"] for r in rows)
    return {"as_of": as_of, "rows": rows,
            "total_debit": total_debit, "total_credit": total_credit,
            "balanced": total_debit == total_credit}


def income_statement(conn, user, start=None, end=None) -> dict:
    auth.require(conn, user, "report.view")
    start, end = _optional_date(start), _optional_date(end)
    if start and end and start > end:
        raise ErpError(f"Start date {start} is after end date {end}")
    revenue, expenses = [], []
    for r in _account_totals(conn, start, end):
        if r["type"] not in ("revenue", "expense") or (r["debit"] == 0 and r["credit"] == 0):
            continue
        item = {"code": r["code"], "name": r["name"], "amount": _balance(r)}
        (revenue if r["type"] == "revenue" else expenses).append(item)
    total_revenue = sum(i["amount"] for i in revenue)
    total_expenses = sum(i["amount"] for i in expenses)
    return {"start": start, "end": end, "revenue": revenue, "expenses": expenses,
            "total_revenue": total_revenue, "total_expenses": total_expenses,
            "result": total_revenue - total_expenses}


def balance_sheet(conn, user, as_of=None) -> dict:
    auth.require(conn, user, "report.view")
    as_of = _optional_date(as_of)
    sections = {"asset": [], "liability": [], "equity": []}
    result = 0  # revenue minus expenses, not yet closed into equity
    for r in _account_totals(conn, end=as_of):
        amount = _balance(r)
        if r["type"] == "revenue":
            result += amount
        elif r["type"] == "expense":
            result -= amount
        elif amount != 0:
            sections[r["type"]].append({"code": r["code"], "name": r["name"], "amount": amount})
    total_assets = sum(i["amount"] for i in sections["asset"])
    total_liabilities = sum(i["amount"] for i in sections["liability"])
    total_equity = sum(i["amount"] for i in sections["equity"])
    return {"as_of": as_of,
            "assets": sections["asset"], "liabilities": sections["liability"],
            "equity": sections["equity"], "current_result": result,
            "total_assets": total_assets, "total_liabilities": total_liabilities,
            "total_equity": total_equity,
            "balanced": total_assets == total_liabilities + total_equity + result}
