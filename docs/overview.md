# Automating the Purchase-to-Pay Process: a Small ERP Finance Module

## The problem

In many small companies, buying something leaves a trail in three different places. The purchase order is in an e-mail, the supplier's invoice is on paper, and the payment is in the online bank. At the end of the month an accountant collects all three and types them into the books by hand.

This is slow and error-prone. Invoices get recorded twice or forgotten, figures are typed wrong, and when the books are corrected afterwards it is hard to see who changed what. Larger companies solve this with ERP systems such as SAP or Visma, where business events and accounting live in one system. Small companies often cannot afford that.

## The solution

I built a small finance module that works the way an ERP system does for one business process: **Purchase-to-Pay**. Each person records the step they are responsible for, and the system does the bookkeeping:

| Business event | Done by | What the system books automatically |
|---|---|---|
| Place a purchase order | Buyer | Nothing. An order is only an intention to buy |
| Supplier invoice arrives | Accountant registers it | Nothing yet. The system checks that the amount matches the order |
| Invoice is approved (attest) | Buyer confirms goods received and invoice correct | The cost, and a debt to the supplier |
| Payment is prepared | Accountant | Nothing |
| Payment is approved | Head of Finance | The debt is cleared and the bank balance goes down |
| Review the results | Accountant, head of finance, auditor | Three financial reports, produced on demand |

Every booking follows double-entry bookkeeping, so the books always balance. The system refuses to save any record that does not.

## Example

A company buys office supplies for **10,000 SEK**.

1. The buyer creates a purchase order. The books do not change.
2. The invoice arrives at the finance department. The accountant registers it, and the system confirms it matches the order.
3. The buyer attests the invoice. The system records an office supply cost of 10,000 SEK and a debt of 10,000 SEK to the supplier.
4. The accountant proposes the payment, and the head of finance approves it. The system clears the debt and reduces the bank balance by 10,000 SEK.
5. The reports show:
   - **Income statement:** costs are up by 10,000 SEK.
   - **Balance sheet:** the bank balance is 10,000 SEK lower and nothing is owed to the supplier. Assets still equal liabilities plus equity.
   - **Trial balance:** debits and credits are equal.

Nobody had to type an accounting entry. Each person only recorded what actually happened in their part of the process.

## What the system shows

The output below comes from the program itself (`python -m erpfin demo`), with the example above preceded by the owner depositing 50,000 SEK in the company's bank account.

When the buyer attests the invoice, the system books the cost and the debt by itself:

```
> python -m erpfin --user buyer po attest 1
PO 1 invoice F-1001 attested. Status: attested
Posted entry 2: Dr 6110 10,000.00 / Cr 2440 10,000.00
```

*Dr 6110 Office supplies* records the cost; *Cr 2440 Accounts payable* records what is owed to the supplier.

**Balance sheet** after the payment: the bank holds 40,000 SEK, nothing is owed to the supplier, and the 10,000 SEK cost appears as the period's result. Assets equal liabilities plus equity.

```
Balance sheet as of today (all entries)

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

**Income statement:** no sales yet, so the office supplies make a loss of 10,000 SEK.

```
Income statement beginning to today

Account  Name                 Amount
-------  ---------------  ----------
         Revenue
         Total revenue          0.00

         Expenses
6110     Office supplies   10,000.00
         Total expenses    10,000.00

         Result           -10,000.00
```

**Trial balance:** the balance of every account used. Total debits equal total credits, which proves every entry was balanced. Accounts payable is listed with a zero balance: it was used for the debt and cleared by the payment.

```
Trial balance as of today (all entries)

Account  Name                  Debit     Credit
-------  ----------------  ---------  ---------
1930     Bank              40,000.00
2010     Owner's equity               50,000.00
2440     Accounts payable
6110     Office supplies   10,000.00
         Total             50,000.00  50,000.00

Balanced: yes
```

The system also refuses actions that break the rules, and saves nothing when it does:

```
> python -m erpfin --user buyer po approve 1
Error: Role 'buyer' may not do 'po.approve'

> python -m erpfin --user accountant entry add --desc "Oops" --debit 1930=100 --credit 2010=90
Error: Entry is unbalanced: debit 100.00 != credit 90.00 (difference 10.00)
```

## Business principles in the design

**Accrual accounting.** The cost is recorded when the invoice is confirmed, not when the money leaves the bank. This shows the company's real financial position at any moment, including what it owes.

**Internal control and segregation of duties.** Every purchase passes through three people. The *buyer* orders and confirms the invoice, the *accountant* registers the invoice and prepares the payment, and the *head of finance* approves the payment. The *auditor* can look at everything but change nothing. No single person can order something and pay for it.

**Invoice approval (attest).** As in most Swedish companies, the person who ordered must confirm each invoice before it is paid. Only the buyer who created the order can attest its invoice. The system also checks automatically that the invoice amount matches the order, and that the invoice and the payment are not dated before the step they follow.

**Audit trail.** Every action is logged with who did it and when. Saved records cannot be changed or deleted. This follows the spirit of the Swedish Bookkeeping Act (Bokföringslagen), which requires that accounting records are permanent and traceable.

**Swedish standards.** Accounts are numbered according to the BAS chart of accounts used by most Swedish companies. For example, 1930 is the bank account and 2440 is accounts payable.

## How it is built

The program is written in Python and stores its data in a SQLite database. Automated tests check the core rules every time the code changes: every booking balances, the reports always balance, steps cannot be skipped, each role can only do its own tasks, and saved records cannot be altered.

## Limitations and next steps

This is a demonstration, not a complete accounting system. Natural next steps would be:

- **VAT (moms):** split each invoice into the cost and the deductible VAT.
- **Goods receipt:** record deliveries separately and match order, delivery and invoice (three-way match).
- **Sales process (Order-to-Cash):** customer invoices and incoming payments, using the same bookkeeping engine.
- **Corrections:** reversing a wrong booking with a new opposite booking, as accounting rules require.
- **A graphical interface** for non-technical users.

## What I learned

*To be written by the applicant after development.*
