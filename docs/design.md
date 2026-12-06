# erpfin Design

Developer reference. Diagrams are in `docs/diagrams/*.puml`; the data model is `06-er.puml`.

## 1. Purpose

Simulate the **Purchase-to-Pay** process of an ERP system: purchase order → supplier invoice → approval → payment. Every step that changes the company's finances automatically writes a balanced accounting entry, and the system produces financial reports from those entries.

Accounting in engineering terms:

- An **entry** is a transaction with 2..n lines. Each line puts an amount on one account as **debit** or **credit**.
- **Invariant:** in every entry, `sum(debit) == sum(credit)`.
- An account **balance** is not stored; it is `sum(debit) - sum(credit)` over its lines.
- Assets and expenses grow with debit; liabilities, equity and revenue grow with credit. Because every entry balances, `assets = liabilities + equity + (revenue - expenses)` always holds.

Tech: Python 3.10+ standard library only, SQLite, command line. Amounts are integer öre (1 SEK = 100 öre), never floats. One amount may be at most 10 trillion SEK (`money.MAX_ORE`).

Every command is run as `python -m erpfin [--db FILE] [--user NAME] COMMAND ...`. `--db` defaults to `erpfin.db` in the current directory; `python -m erpfin init` creates it.

## 2. Features and implementation

### 2.1 Users and roles

Users are chosen with `--user buyer|accountant|finance_head|auditor` (no passwords, demo only). `auth.py` checks every action. Diagrams: `01-usecase.puml` (main tasks), `02-permissions.puml` (all permissions).

Segregation of duties: every purchase passes through three people. The buyer orders and confirms the invoice, the accountant registers the invoice and prepares the payment, and the head of finance approves the payment. Nobody can move money alone.

| Action                                  | buyer | accountant | finance_head | auditor |
| --------------------------------------- | :---: | :--------: | :----------: | :-----: |
| List accounts and purchase orders       |   ✔   |     ✔      |      ✔       |    ✔    |
| Create PO                               |   ✔   |            |              |         |
| Register supplier invoice               |       |     ✔      |              |         |
| Attest invoice (own POs only)           |   ✔   |            |              |         |
| Propose payment                         |       |     ✔      |              |         |
| Approve payment                         |       |            |      ✔       |         |
| Post manual entry                       |       |     ✔      |              |         |
| View entries and reports                |       |     ✔      |      ✔       |    ✔    |
| View audit log                          |       |            |              |    ✔    |

`init` creates exactly one user per role, named after the role. There is no command to add users, so "own POs only" can never be broken from the CLI; it is enforced in `purchasing.attest()` and tested with a second buyer added directly in the database.

### 2.2 Chart of accounts

Created by `init` in table `accounts` (code, name, type). Fixed list, Swedish BAS codes; triggers block UPDATE and DELETE. `python -m erpfin --user NAME accounts` lists it.

| Code | Name                | Type      |
| ---- | ------------------- | --------- |
| 1460 | Inventory           | asset     |
| 1510 | Accounts receivable | asset     |
| 1910 | Cash                | asset     |
| 1930 | Bank                | asset     |
| 2010 | Owner's equity      | equity    |
| 2440 | Accounts payable    | liability |
| 3010 | Sales revenue       | revenue   |
| 5010 | Rent                | expense   |
| 6110 | Office supplies     | expense   |
| 6990 | Other expenses      | expense   |

### 2.3 Journal entries

`ledger.py` is the **only** code that writes tables `journal_entries` (header) and `journal_lines` (lines). Both manual entries and the purchase workflow go through `ledger.post_entry()`.

An entry is rejected unless (diagram `05-manual-entry-sequence.puml`):

1. Date is `YYYY-MM-DD` and exists, description is not empty.
2. It has at least 2 lines.
3. Each line uses an existing account and has exactly one of debit or credit, > 0, at most 2 decimals, at most 10 trillion SEK.
4. `sum(debit) == sum(credit)`. The error shows both totals and the difference.

Saved entries cannot be changed: SQLite triggers block UPDATE and DELETE.

| Command | Role | Shows |
| ------- | ---- | ----- |
| `entry add [--date D] --desc TEXT --debit ACCOUNT=SEK ... --credit ACCOUNT=SEK ...` | accountant | the posted entry; `--debit` / `--credit` may be repeated; date defaults to today |
| `entries` | accountant, finance_head, auditor | all entries with their total |
| `entry show ID` | accountant, finance_head, auditor | one entry with its lines |

```
python -m erpfin --user accountant entry add --date 2025-01-02 --desc "Owner deposit" --debit 1930=50000 --credit 2010=50000
```

### 2.4 Purchase-to-Pay

`purchasing.py`, table `purchase_orders`. Diagrams `03-p2p-sequence.puml`, `04-attest-sequence.puml`.

State machine; any other transition is rejected:

```
ordered --invoice--> invoiced --attest--> attested --propose--> payment_proposed --approve--> paid
```

| Step             | Role         | Command                                                                     | Rule                                                                   | Entry posted                                                     |
| ---------------- | ------------ | --------------------------------------------------------------------------- | ---------------------------------------------------------------------- | ---------------------------------------------------------------- |
| Create PO        | buyer        | `po create --supplier S --desc D --amount SEK [--account 6110] [--date D]`  | account is an expense account or 1460                                  | none                                                             |
| Register invoice | accountant   | `po invoice ID --invoice-no NO --amount SEK [--date D]`                     | invoice amount = PO amount; invoice date not before the order date     | none                                                             |
| Attest           | buyer        | `po attest ID`                                                              | only the buyer who created the PO                                      | Dr PO account / Cr 2440 Accounts payable, dated the invoice date |
| Propose payment  | accountant   | `po propose ID`                                                             | —                                                                      | none                                                             |
| Approve payment  | finance_head | `po approve ID [--date D]`                                                  | payment date not before the invoice date                               | Dr 2440 Accounts payable / Cr 1930 Bank, dated the payment date  |

Dates default to today. A date equal to the previous step's date is allowed. `po list [--status S]` lists orders with their invoice and entry numbers (everyone).

Why the cost is booked at attest, not at registration: until the buyer confirms that the goods arrived and the invoice is correct, the debt is not confirmed.

Attesting also confirms that the goods were received, so there is no separate goods receipt step.

v1 assumes every registered invoice is correct. Rejecting an invoice is not supported.

Status change, entry and audit records are written in **one transaction**: all or nothing. Transactions start with `BEGIN IMMEDIATE`, so a second process working on the same order waits instead of reading a status that is about to change.

### 2.5 Reports

`reports.py`, read-only, computed from `journal_lines`. Accountant, finance_head and auditor may view them.

| Command                           | Shows                                         | Must hold                              |
| --------------------------------- | --------------------------------------------- | -------------------------------------- |
| `report trial [--as-of D]`        | balance per account in debit or credit column | total debit = total credit             |
| `report income [--from D] [--to D]` | revenue, expenses, result                   | —                                      |
| `report balance [--as-of D]`      | assets, liabilities, equity, current result   | assets = liabilities + equity + result |

Dates are inclusive. Each report prints `Balanced: yes`, or `Balanced: NO` if the books were changed around `ledger.py` (e.g. by hand in SQL).

### 2.6 Audit log

`audit.py`, table `audit_log`: time (UTC), user, action, object, JSON snapshot of the content. Written in the same transaction as every entry and PO change. Triggers block UPDATE and DELETE. `python -m erpfin --user auditor audit [--entity purchase_order|journal_entry] [--id N]` lists it.

Actions: `entry.create`, `po.create`, `po.invoice`, `po.attest`, `po.propose`, `po.approve`. Attest and approve each write two records: `entry.create` for the posted entry (every entry is audited, whatever its source) and `po.attest` / `po.approve` for the order.

### 2.7 Automated tests

`python -m unittest`. Covered:

- Every rejection rule in 2.3, including the amount limit.
- The P2P example below produces exactly the expected entries and report figures.
- Every step is refused in every status except the one it needs (no skipping, no repeating).
- Invoice amount different from PO amount, dates out of order, and attest by another buyer are rejected.
- Reports balance, including randomised tests with many random balanced entries; reports reveal an unbalanced line written around `ledger.py`.
- UPDATE/DELETE on entries, lines, accounts and audit log fails; DELETE on purchase orders fails.
- Each role is refused actions it may not perform.
- A failure halfway through attest or approve, including inside the posting, leaves nothing behind.
- The CLI: every command, its output and exit codes (0 success, 1 refused, 2 bad arguments), and no traceback for bad input or a file that is not an erpfin database.

### 2.8 Demo and acceptance

`python -m erpfin demo` runs this example in memory and saves nothing. `demo --keep FILE` saves the data in a new file (it refuses an existing one). Each step prints the equivalent command and its output.

| Step                                | Role         | Entry                           |
| ----------------------------------- | ------------ | ------------------------------- |
| Opening deposit (demo data)         | accountant   | Dr 1930 50,000 / Cr 2010 50,000 |
| Create PO 1, office supplies 10,000 | buyer        | none                            |
| Register invoice F-1001, 10,000     | accountant   | none                            |
| Attest invoice                      | buyer        | Dr 6110 10,000 / Cr 2440 10,000 |
| Propose payment                     | accountant   | none                            |
| Approve payment                     | finance_head | Dr 2440 10,000 / Cr 1930 10,000 |

Expected: Bank 40,000, Accounts payable 0, Office supplies 10,000, Equity 50,000, result −10,000, trial balance 50,000 = 50,000, balance sheet 40,000 = 0 + 50,000 − 10,000.

Done when all tests pass and `python -m erpfin demo` prints these figures.
