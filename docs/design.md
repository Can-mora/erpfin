# erpfin Design

Developer reference. Diagrams are in `docs/diagrams/*.puml`; the data model is `06-er.puml`.

## 1. Purpose

Simulate the **Purchase-to-Pay** process of an ERP system: purchase order → supplier invoice → approval → payment. Every step that changes the company's finances automatically writes a balanced accounting entry, and the system produces financial reports from those entries.

Accounting in engineering terms:

- An **entry** is a transaction with 2..n lines. Each line puts an amount on one account as **debit** or **credit**.
- **Invariant:** in every entry, `sum(debit) == sum(credit)`.
- An account **balance** is not stored; it is `sum(debit) - sum(credit)` over its lines.
- Assets and expenses grow with debit; liabilities, equity and revenue grow with credit. Because every entry balances, `assets = liabilities + equity + (revenue - expenses)` always holds.

Tech: Python 3.11+ standard library, SQLite, command line. Amounts are integer öre (1 SEK = 100 öre), never floats.

## 2. Features and implementation

### 2.1 Users and roles

Users are chosen with `--user buyer|accountant|finance_head|auditor` (no passwords, demo only). `auth.py` checks every action. Diagrams: `01-usecase.puml` (main tasks), `02-permissions.puml` (all permissions).

Segregation of duties: every purchase passes through three people. The buyer orders and confirms the invoice, the accountant registers the invoice and prepares the payment, and the head of finance approves the payment. Nobody can move money alone.

| Action                                  | buyer | accountant | finance_head | auditor |
| --------------------------------------- | :---: | :--------: | :-----: | :-----: |
| List accounts and purchase orders       |   ✔   |     ✔      |    ✔    |    ✔    |
| Create PO                               |   ✔   |            |         |         |
| Register supplier invoice               |       |     ✔      |         |         |
| Attest invoice (own POs only)           |   ✔   |            |         |         |
| Propose payment                         |       |     ✔      |         |         |
| Approve payment                         |       |            |    ✔    |         |
| Post manual entry                       |       |     ✔      |         |         |
| View entries and reports                |       |     ✔      |    ✔    |    ✔    |
| View audit log                          |       |            |         |    ✔    |

### 2.2 Chart of accounts

Created by `erpfin init` in table `accounts` (code, name, type). Fixed list, Swedish BAS codes; cannot be edited.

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

1. Date is `YYYY-MM-DD`, description is not empty.
2. It has at least 2 lines.
3. Each line uses an existing account and has exactly one of debit or credit, > 0, at most 2 decimals.
4. `sum(debit) == sum(credit)`. The error shows both totals.

Saved entries cannot be changed: SQLite triggers block UPDATE and DELETE.

```
erpfin --user accountant entry add --date 2025-01-02 --desc "Owner deposit" --debit 1930=50000 --credit 2010=50000
erpfin --user accountant entries
```

### 2.4 Purchase-to-Pay

`purchasing.py`, table `purchase_orders`. Diagrams `03-p2p-sequence.puml`, `04-attest-sequence.puml`.

State machine; any other transition is rejected:

```
ordered --invoice--> invoiced --attest--> attested --propose--> payment_proposed --approve--> paid
```

| Step             | Role       | Command                                                           | Rule                                  | Entry posted                                                     |
| ---------------- | ---------- | ----------------------------------------------------------------- | ------------------------------------- | ---------------------------------------------------------------- |
| Create PO        | buyer      | `po create --supplier S --desc D --amount 10000 [--account 6110]` | account is an expense account or 1460 | none                                                             |
| Register invoice | accountant | `po invoice 1 --invoice-no F-1001 --amount 10000 [--date D]`      | invoice amount = PO amount            | none                                                             |
| Attest           | buyer      | `po attest 1`                                                     | only the buyer who created the PO     | Dr PO account / Cr 2440 Accounts payable, dated the invoice date |
| Propose payment  | accountant | `po propose 1`                                                    | —                                     | none                                                             |
| Approve payment  | finance_head | `po approve 1 [--date D]`                                         | —                                     | Dr 2440 Accounts payable / Cr 1930 Bank                          |

Why the cost is booked at attest, not at registration: until the buyer confirms that the goods arrived and the invoice is correct, the debt is not confirmed.

Attesting also confirms that the goods were received, so there is no separate goods receipt step.

v1 assumes every registered invoice is correct. Rejecting an invoice is not supported.

Status change, entry and audit records are written in **one transaction**: all or nothing.

### 2.5 Reports

`reports.py`, read-only, computed from `journal_lines`.

| Command                           | Shows                                         | Must hold                              |
| --------------------------------- | --------------------------------------------- | -------------------------------------- |
| `report trial [--as-of D]`        | balance per account in debit or credit column | total debit = total credit             |
| `report income [--from D --to D]` | revenue, expenses, result                     | —                                      |
| `report balance [--as-of D]`      | assets, liabilities, equity, current result   | assets = liabilities + equity + result |

### 2.6 Audit log

`audit.py`, table `audit_log`: time (UTC), user, action, object, JSON snapshot of the content. Written in the same transaction as every entry and PO change. Triggers block UPDATE and DELETE. `erpfin --user auditor audit` lists it.

Actions: `entry.create`, `po.create`, `po.invoice`, `po.attest`, `po.propose`, `po.approve`.

### 2.7 Automated tests

`python -m unittest`. Must cover:

- Every rejection rule in 2.3.
- The P2P example below produces exactly the expected entries.
- Every invalid state transition is rejected (e.g. approve before attest, attest twice).
- Invoice amount different from PO amount is rejected; attest by another buyer is rejected.
- Reports balance, including a randomised test with many random balanced entries.
- UPDATE/DELETE on entries, lines and audit log fails.
- Each role is refused actions it may not perform.
- A failure halfway through attest or approve leaves nothing behind.

### 2.8 Demo and acceptance

`erpfin demo` runs this on a fresh database:

| Step                                | Role       | Entry                           |
| ----------------------------------- | ---------- | ------------------------------- |
| Opening deposit (demo data)         | accountant | Dr 1930 50,000 / Cr 2010 50,000 |
| Create PO 1, office supplies 10,000 | buyer      | none                            |
| Register invoice F-1001, 10,000     | accountant | none                            |
| Attest invoice                      | buyer      | Dr 6110 10,000 / Cr 2440 10,000 |
| Propose payment                     | accountant | none                            |
| Approve payment                     | finance_head | Dr 2440 10,000 / Cr 1930 10,000 |

Expected: Bank 40,000, Accounts payable 0, Office supplies 10,000, Equity 50,000, result −10,000, trial balance 50,000 = 50,000, balance sheet 40,000 = 0 + 50,000 − 10,000.

Done when all tests pass and `erpfin demo` prints these figures.
