# erpfin: Purchase-to-Pay with automatic bookkeeping

A small ERP finance module. It follows one business process from start to finish, **Purchase-to-Pay**: a purchase order, the supplier's invoice, its approval and the payment. Each step that changes the company's finances posts a balanced double-entry journal entry automatically, and the system produces a trial balance, an income statement and a balance sheet from those entries.

- **Segregation of duties:** four roles (buyer, accountant, head of finance, auditor). Nobody can order something and pay for it alone.
- **Books that always balance:** an entry whose debits and credits differ is refused.
- **An audit trail that cannot be changed:** every action is logged, and saved entries and log records cannot be edited or deleted.
- **Swedish standards:** BAS account codes, invoice approval (*attest*), amounts in SEK.

Python standard library only, SQLite, command line. 175 automated tests.

For the business background and the reasoning behind the design, read the [project overview](docs/overview.md). The developer reference is [docs/design.md](docs/design.md), with diagrams in [docs/diagrams](docs/diagrams).

## Quick start

You need Python 3.10 or newer. Nothing else needs to be installed.

```
git clone https://github.com/Can-mora/erpfin.git
cd erpfin
python -m erpfin demo
```

On macOS and Linux the command may be `python3` instead of `python`.

`demo` runs the whole example below in memory: an owner's deposit, a 10,000 SEK purchase of office supplies, and the three reports. It prints every command it runs, so you can repeat the steps by hand. It saves nothing.

## Step by step

Run every command from the project folder (the one with `README.md`). The data is kept in `erpfin.db` in that folder; delete the file to start again.

**1. Create the database** with the chart of accounts and one user per role:

```
python -m erpfin init
```

**2. The owner deposits 50,000 SEK** in the bank. The accountant records it as a manual entry:

```
python -m erpfin --user accountant entry add --date 2025-01-02 --desc "Owner deposit" --debit 1930=50000 --credit 2010=50000
```

```
Account  Name                Debit     Credit
-------  --------------  ---------  ---------
1930     Bank            50,000.00
2010     Owner's equity             50,000.00
         Total           50,000.00  50,000.00
```

**3. The buyer orders office supplies** for 10,000 SEK. An order is only an intention to buy, so nothing is booked yet:

```
python -m erpfin --user buyer po create --supplier Staples --desc "Office supplies" --amount 10000 --date 2025-01-05
```

```
PO 1 created: Staples, Office supplies, 10,000.00 SEK to 6110. Status: ordered
No entry posted: an order is only an intention to buy.
```

**4. The supplier's invoice arrives** and the accountant registers it. The system checks that the amount matches the order:

```
python -m erpfin --user accountant po invoice 1 --invoice-no F-1001 --amount 10000 --date 2025-01-10
```

**5. The buyer attests the invoice**: the goods arrived and the invoice is correct. Now the cost and the debt to the supplier are booked:

```
python -m erpfin --user buyer po attest 1
```

```
PO 1 invoice F-1001 attested. Status: attested
Posted entry 2: Dr 6110 10,000.00 / Cr 2440 10,000.00
```

**6. The accountant proposes the payment**, and **7. the head of finance approves and pays it**. The debt is cleared and the bank balance goes down:

```
python -m erpfin --user accountant po propose 1
python -m erpfin --user finance_head po approve 1 --date 2025-01-20
```

```
PO 1 paid on 2025-01-20. Status: paid
Posted entry 3: Dr 2440 10,000.00 / Cr 1930 10,000.00
```

**8. Look at the results:**

```
python -m erpfin --user accountant report trial
python -m erpfin --user accountant report income
python -m erpfin --user accountant report balance
python -m erpfin --user auditor audit
```

The balance sheet shows the bank at 40,000, nothing owed to the supplier, and the 10,000 cost as the current result:

```
Account  Name                                 Amount
-------  -------------------------------  ----------
         Assets
1930     Bank                              40,000.00
         Total assets                      40,000.00

         Liabilities
         Total liabilities                      0.00

         Equity
2010     Owner's equity                    50,000.00
         Current result (not yet closed)  -10,000.00
         Total equity                      40,000.00

         Total liabilities and equity      40,000.00

Balanced: yes
```

**Try breaking the rules.** Each of these is refused with a clear message, and nothing is saved:

```
python -m erpfin --user buyer po approve 1
python -m erpfin --user buyer po attest 1
python -m erpfin --user accountant entry add --desc "Oops" --debit 1930=100 --credit 2010=90
```

```
Error: Role 'buyer' may not do 'po.approve'
Error: PO 1 is 'paid'; this step needs 'invoiced'
Error: Entry is unbalanced: debit 100.00 != credit 90.00 (difference 10.00)
```

## Roles

| Role | `--user` | Does |
| ---- | -------- | ---- |
| Buyer | `buyer` | creates purchase orders, attests the invoices of their own orders |
| Accountant | `accountant` | registers supplier invoices, proposes payments, posts manual entries, reads reports |
| Head of Finance | `finance_head` | approves payments, reads reports |
| Auditor | `auditor` | reads everything, including the audit log; changes nothing |

`--user` selects the acting user. There are no passwords: this is a demonstration of the permission model, not real authentication.

## Commands

Global options come before the command: `python -m erpfin [--db FILE] [--user NAME] COMMAND`. Add `--help` to any command for details.

| Command | What it does |
| ------- | ------------ |
| `init` | create the database |
| `accounts` | list the chart of accounts |
| `entry add --desc TEXT --debit ACCOUNT=SEK --credit ACCOUNT=SEK [--date D]` | post a manual entry; repeat `--debit` / `--credit` for more lines |
| `entries`, `entry show ID` | list entries, show one entry |
| `po create --supplier S --desc D --amount SEK [--account 6110] [--date D]` | create a purchase order |
| `po invoice ID --invoice-no NO --amount SEK [--date D]` | register the supplier's invoice |
| `po attest ID` | confirm goods received and invoice correct |
| `po propose ID` | propose the invoice for payment |
| `po approve ID [--date D]` | approve and pay |
| `po list [--status S]` | list purchase orders |
| `report trial`, `report balance [--as-of D]` | trial balance, balance sheet |
| `report income [--from D] [--to D]` | income statement for a period |
| `audit [--entity purchase_order\|journal_entry] [--id N]` | audit log |
| `demo [--keep FILE]` | run the example; `--keep` saves its data in a new file |

Amounts are in SEK with at most two decimals, written with a dot: `199.50`. Dates are `YYYY-MM-DD` and default to today.

## Tests

```
python -m unittest -v
```

The tests check every bookkeeping and workflow rule: unbalanced entries are refused, steps cannot be skipped or repeated, each role can only do its own tasks, a failure halfway through a step leaves nothing behind, saved records cannot be changed, and the reports balance even for hundreds of random entries.

## Project layout

```
erpfin/
  cli.py          command line: parses commands and prints results
  purchasing.py   Purchase-to-Pay steps and their rules
  ledger.py       journal entries; the only code that writes them
  reports.py      trial balance, income statement, balance sheet
  audit.py        audit log
  auth.py         permission table and checks
  db.py           SQLite schema, protective triggers, transactions
  money.py        amounts in öre (1 SEK = 100 öre) and dates
  errors.py       error types
tests/            unit tests, one file per module
docs/             overview, design document and PlantUML diagrams
```

## Limitations

This is a demonstration, not an accounting system for real use. It has no VAT, no partial payments, no invoice rejection or corrections, no period closing and no passwords. The [project overview](docs/overview.md) describes natural next steps.
