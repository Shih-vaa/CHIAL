# CHIAL Commercial Reports App: Build Brief

> **Status (2026-12-07). Read this first.** The schema, SQL engine and importer named in section 4 were NOT available on this machine
> (they lived in the earlier chat's sandbox), so they were **rebuilt from this brief** (client's choice). Section 4's "importer results" therefore
> describe the old build; the current numbers are below. Stack: FastAPI + psycopg2 + PostgreSQL 16 + openpyxl/xlsxwriter + pytest. **React UI built (frontend/).**
>
> **Run it** (Python venv in `.venv`, PostgreSQL 16 cluster in `.pgdata` on port 5433, separate from the Homebrew PG14):
> `scripts/db.sh start` · `python -m chial_app.cli import data/<dues>.xlsx` · `python -m chial_app.cli recon <batch>` ·
> `python -m chial_app.cli pack <batch>` (client verification workbook -> `reports/`) · API: `uvicorn chial_app.api.main:app` (launch config `chial-api`) ·
> UI: `cd frontend && npm run dev` (port 5173, proxies /api to 8000; launch config `chial-ui`), or `npm run build` and open the API server's `/` (serves `frontend/dist`) ·
> tests: `LC_ALL=en_US.UTF-8 pytest chial_app/tests` (needs the DB running; uses a throwaway `chial_test` database).
> Postgres needs `LC_ALL=en_US.UTF-8` on this Mac.
>
> **Layout:** `chial_app/db/schema.sql` (tables + `fn_line_calc`, `fn_account_summary`, `fn_total_outstanding`, `fn_interest_breakdown`, `fn_reconcile`),
> `chial_app/importer/` (`xlsheet.py` cached workbook access, `dues_importer.py` ledger parser, `report_importer.py` report/party/invoice sheets, `loader.py` batch loader),
> `chial_app/api/main.py` (reports, reconcile, exceptions, Excel export, verification pack), `chial_app/tests/`.
>
> **Result on the real dues file (as on 14-Aug-2026, 62 ledgers, 9,686 lines):** delay days equal Excel's on 98% of lines. Every figure except interest now matches Excel
> within Rs 1 or is explained by a named cause (0 near, 0 different): total outstanding 56 match + 7 explained; TDS outstanding 55 match + 5 explained; each of the six ageing
> columns matches or is explained (54 ageing cells differed from Excel, 51 by more than Rs 1000; all explained). Interest: 11 match, 38 differ, 5 near (needs the client's rule, section 7 Q1). SD grand total
> matches Excel exactly. A test (`test_every_non_interest_difference_is_matched_or_explained`) keeps it that way.
>
> **Why Excel differs (built 2026-12-08):** `fn_reconcile` names the cause of each difference and `chial_app/api/causes.py` says what each means in plain words (shown under the
> Reconciliation table and on the pack's "What the causes mean" sheet). Causes live in SQL where the explanation depends on the as-on date or settings: `fn_ageing_explain` replays
> Excel's report ageing formulas (`=SUMIF(ledger!N:N, label, ledger!G:G)` over a fixed row range) from the per-line values stored at import and traces each difference to a line:
> range stops before later bills (42 cells, 24 accounts, Rs 12.6 cr; the range was never extended), report row reads another ledger or a hidden one, a typed amount at the end of
> the formula (Indus Tower +947,982), Excel's Days column being 0 for unpaid bills so old bills fall under '6 Months' (IOCL), credits netted inside a bucket. TDS: Air Charter's TDS and
> total cells read the same cell (B93), Civil Aviation Haryana's TDS cell is blank, HPCL's `SUM(L352:L354)` stops short of rows 355-357. Total: IB's `SUBTOTAL(9,G164:G211)` leaves
> out a block from row 10; Indus Tower types 0.31 into ten Realisation formulas that the roll-forward totals ignore. The importer flags lines left out of a short total range
> (`OUTSIDE_EXCEL_TDS_RANGE`, `OUTSIDE_EXCEL_SUM_RANGE`; issues `TDS_TOTAL_RANGE_SHORT`, `OS_TOTAL_RANGE_SHORT`), so changing the importer needs a re-import to refresh them.
>
> **Ageing now ties out (built 2026-12-08):** the six buckets hold open bills that have a due date. `fn_account_summary` also returns `age_no_due_date` (amounts typed with no
> due date: 9 lines, Rs 8.7 lakh) and `age_credits` (credit notes and payments typed without a bill, not applied to any bucket: Rs 2.0 cr net), so buckets + both = bills
> outstanding for every account (19 accounts did not tie before). The Debtor ageing page shows both columns. Credits are not applied to the oldest bucket on purpose: which bill a
> credit settles is the client's call.
>
> **Ledger facts learned from the real file** (all handled in `dues_importer.py`): totals can appear mid-block and bills continue after them; the roll-forward
> block / SD receipt tables below a ledger must not be read as bills; payments are sometimes typed with no bill (in the Net Payment, Outstanding or Realisation
> column); credit-note rows carry a negative bill amount; an unpaid listing can be repeated as fully paid elsewhere in the same ledger (Indus Tower, Times OOH);
> some Excel SUM ranges skip rows (Air India UDF+Cargo, IB Dept); interest invoices are real receivables with no delay interest; one sheet holds two accounts
> (Three Vee + court case, split by the report's own cell references); two report rows read a hidden or conditional ledger (Airline Allied, Parcom retail).
> `dues_importer.py` flags each of these in `import_issue`, and `recon_explanation` carries the amount each cause explains.
>
> **UI pages:** dashboard, reports (total outstanding with Excel download, ageing, facility-wise, SD cover and BG expiry, TDS vs 26AS, delay interest, reconciliation, exceptions),
> account ledger drill-down, imports (upload, history, verification pack), settings (editable, see below). As-on date and amount units (rupees / lakh / crore) are in the top bar.
>
> **Contract MIS (built 2026-12-08):** `chial_app/importer/contracts_importer.py` (parser) + `contracts_loader.py` (loader); `import_workbook()` in `loader.py` recognises which workbook an upload is.
> Tables `contract`, `contract_space`, `mis_snapshot`, `contract_fact`, `contract_line_fact`, `contract_bg_fact`; functions `fn_contract_lines`, `fn_contract_mis`, `fn_contract_category_summary`,
> `fn_contract_recon`, `fn_contract_cross_check`, `fn_contract_compare` (all in `schema.sql`). One import = one batch with one snapshot per MIS sheet; the MIS month comes from the sheet title, not the tab name.
> Real file: 4 sheets x 48 contracts (362 space lines); every detail sheet reconciles with nothing unexplained (Bird Airport's Total row skips a rent row; Lovelin has a typed line total).
> The pasted `July 2026` summary is stale against the detailed sheet (Bird Airport understated, Parcom Meet & Greet blank). CAM is 10% of rent on 55 of 85 July-2026 rent lines, 1% on 2, a typed amount on 27
> (retail shops: 461 per sq m) and a per-sq-m rate on 1, so it is a per-line input, not a global rule. Contracts are matched across sheets and months by licensee + facility wording
> (exact key, then closest wording, then single contract per licensee, then spelling variants); licensee renames (BSNL / Bharat Sanchar Nigam) still show as removed + added. UI: Contract MIS group in the sidebar.
>
> **Names & links (built 2026-12-08):** `chial_app/api/mis_links.py` + UI tab "Names & links". Two undoable links. (1) Same contract under another name: `contract.canonical_id`; the views
> `v_contract_fact`, `v_contract_line_fact`, `v_contract_bg_fact` report a linked contract under its canonical id and every `fn_contract_*` function reads those views, so linking or unlinking changes all reports at
> once and nothing is deleted. Two contracts that appear in the same sheet cannot be linked. The loader resolves linked keys to the canonical contract, so links survive re-imports. Suggestions score
> name (wording, shared words, initials: BSNL / Bharat Sanchar Nigam Limited), facility wording and category. (2) Contract to party: `contract.party_id` plus a manual `party_alias`, so the contract shows its dues ledgers and
> future imports link by themselves. Suggestions come from Party Master name similarity.
>
> **Dues compare (built 2026-12-08):** `fn_dues_compare_lines` and `fn_dues_compare` in `schema.sql`, `chial_app/api/dues_compare.py`, UI Reports > Compare. Compares one import as on two dates
> (time effect only) or two imports of the dues workbook. Lines are matched by account + type + bill number + bill amount + occurrence (account ids are stable across imports), so re-importing the same file
> matches 9,676 of 9,676 lines. The bridge is exact per account: closing = opening + new bills + payments and credits (negative) + upward changes + bills dropped from the later ledger + prior-year TDS rule
> change + advance change. Bill-level movement per account (NEW, NEW PAID, CLEARED, PART PAID, INCREASED, DROPPED) and an Excel download. Defaults: the previous import if one exists, else 31 March before the
> financial year. Real file as on 31-Mar-2026 -> 14-Aug-2026: 11.96 cr -> 15.36 cr (+3.40 cr): bills raised 104.16 cr, payments and credits 100.76 cr, TDS rule 0.41 lakh.
>
> **Invoice check (built 2026-12-08):** `fn_invoice_recon`, `fn_ledger_not_in_register`, `fn_name_key`, `fn_bill_key` in `schema.sql`; `chial_app/api/invoice_check.py`; UI Reports > Invoice check; `invoice.excel_check`
> keeps what the register's own formula showed. Each register invoice is looked up by bill number in every party ledger of the chosen dues import and compared on total (amount + GST + TCS, within Rs 1). Results: MATCH,
> AMOUNT DIFFERS, WRONG PARTY, NOT IN LEDGER, PARTY HAS NO LEDGER, COUNTER SALE, CREDIT NOTE (the last three are not checked). Same company = same Party Master name after punctuation and legal-form words are removed
> ('PARCOM ENTERPRISES.' and 'Parcom Enterprises' are two party records). Real file: 2,150 of 4,139 match (Rs 360 cr; the register's own check confirms 30), 606 are not in the ledger of a party that has one (Rs 73.7 cr:
> Interglobe 61 invoices Rs 51.8 cr, Air India 45, Saptagiri 69), 30 differ in amount (Rs 12.3 cr), 116 matched bills are also listed in a second ledger (Interglobe's two sheets). Ledger bills the register lacks: 2
> (Rare Planet 'NTR2026270117', one digit short; SITA CUTE NTR20262700925, Rs 40.4 lakh, dated 5-Aug-2026).
>
> **Report builder (built 2026-12-08):** `chial_app/api/builder_registry.py` (datasets: fields and measures), `chial_app/api/builder.py` (validation, SQL builder, pivot, export, saved reports), UI "Report builder" in the sidebar,
> table `saved_report`. Six datasets: dues bills line by line (`fn_line_calc`), dues accounts (`fn_total_outstanding`), invoices (`fn_invoice_recon`), deposits, contracts (`fn_contract_mis`), contract space lines
> (`fn_contract_lines`), so every figure comes from the same engine as the fixed reports. A report is a spec (dataset, group_by up to 4, measures, filters, sort, limit, optional pivot of one group-by across columns, or detail
> mode listing rows); the app picks keys from the registry only: identifiers and expressions in the SQL come from the registry, user values are bound parameters, queries run read-only with a 25 s limit. A filter field
> `outstanding` filters each row, `total:outstanding` filters the group totals (HAVING). Saved definitions hold no import or date, so they run on any import. Ten starter reports. Excel export, chart, CSV.
> Tests check that builder totals equal the fixed reports (accounts = Total Outstanding grand total incl. court case, deposits = Rs 642.9 cr, invoice statuses = invoice check, contracts = MIS totals).
> To add a field or measure, add one line to the dataset in `builder_registry.py`.
>
> **Settings (built 2026-12-08):** `chial_app/api/settings_registry.py` (the rules and their Excel-parity defaults), `chial_app/api/settings_admin.py` (API: `/api/settings`, values, preview, reset, policies, facility groups),
> UI "Settings" (tabs: Calculation rules, Interest policies, Facility groups, Change log, Rules in force). Tables `setting` (only non-default values are stored) and `setting_log`; functions `fn_setting*`; the engine reads them:
> interest rate source (ledger-typed rate vs policy rate), interest on part-paid bills (full bill to payment date, as Excel, vs paid part + unpaid part), interest only on current-year bills, prior-year TDS in outstanding,
> ageing cut-offs (`fn_ageing_bucket`), contract GST % and default CAM %, BG/contract expiry warning days. Defaults reproduce Excel, so a fresh install reconciles as before; a test keeps the defaults in the registry equal to the
> defaults written at the SQL call sites. "Preview the impact" applies the draft inside a transaction, recomputes headline figures (outstanding, interest, ageing, Excel agreement counts, contract totals) and rolls back.
> Reports, exports, verification packs and the report builder all read the live rules (rule text in exports says "CONFIRM" until changed). Interest policies: edit rate / GST, date-window rules, move accounts between policies
> (STD18 cannot be deleted; a policy in use cannot be deleted). Facility groups (Traffic / Non-traffic / not classified) map facility labels typed in the Excel report; Reports > Facility-wise can group by facility, group or
> traffic, and the builder has `facility_group` and `traffic` fields on dues lines, accounts and deposits. Bucket NAMES in SQL stay Excel's ('6 Months', ...); UI and Excel headings show day ranges when cut-offs change.
> To add a setting: add it to `SETTINGS` in the registry, read it with `fn_setting_*('key', default)` in SQL (same default), and the test will check the two agree.
>
> **Known gaps:** only one real dues import exists, so cross-import changes (corrections to old bills) have only been tested on synthetic cases and on the same file imported twice; 18 of the 48 July-2026 contracts are not linked to a party until someone confirms them on the Names & links page;  party alias matching only uses Party Master names;
> upload endpoint imports synchronously; facility groups can now be defined in Settings but none are set yet (the client has not said what Traffic means or who assigns it). The brief's "NABARD 60 days at 18% = 3,491.50" is 3,491.51 exactly (3,491.5068).

---

## 1. What we are building (one paragraph)

A web app for the **Commercial Department of CHIAL (Chandigarh International Airport Ltd, with the Airports Authority of India)**. Users **upload their existing Excel workbooks**, the app **reads and stores the data**, and then **generates the reports they want for any "as-on" date**, with Excel/PDF export. It is an **import, recompute, reconcile, report** tool.

**Decisions already made with the client (an official at AAI/CHIAL):**
- He **keeps making the Excel files**. The app does **not** replace data entry (no billing, payment-entry or contract-editing screens in v1).
- He wants to **import the Excel and get reports as he desires**. A flexible report view with filters and export matters.
- He is **rarely available**. So the app must make verification easy: after each import, show the app's numbers next to what Excel showed, flag differences, and list every assumption. He will check the working in one short sitting.
- The **57 hidden sheets** in the dues workbook are **out of scope** (he said they are not needed and not in use).
- Ownership, hosting and approvals: **deferred**. Don't design around them yet.

---

## 2. The business in 10 lines

- CHIAL **licenses airport space/services** to airlines, fuel companies, shops, banks, taxis, advertisers, govt offices. Each customer is a **party / licensee**.
- Monthly **rent = area (sq m) × rate**, or a **fixed fee**, or **per trip / per passenger**. Then **CAM = 10%**, then **GST = 18%** on (rent + CAM).
- Bills are due about 10 days after the bill date.
- Customers pay **net of TDS** (tax they deduct). TDS must later appear in **Form 26AS**. If it does not, it is a receivable ("TDS not received in 26AS").
- **Late payment interest = 18% p.a. simple** (`bill × rate × days late / 365`) **plus 18% GST on the interest**. Some customers have other terms (12% from 1-Apr-2022 for a few; NABARD 9% up to 30 days then 18%).
- **Ageing** buckets of unpaid money by days past due: Not due, <180 days ("6 Months"), <365 ("6 Months–1 Year"), 1–2 Years, 2–3 Years, 3 Years+. The 730 and 1,095 day cut-offs are **assumed** (to confirm).
- **SD** = security deposit (cash, by type: space, electricity, UDF, cargo, night parking). **BG** = bank guarantee (amount, bank, date, valid-upto, claim-upto).
- **SD vs outstanding %** says whether deposits cover dues. **Days to BG expiry** is tracked.
- Financial year = 1 April to 31 March. A ledger has a PRIOR-years block and a CURRENT-FY block.
- A customer can have several ledgers (Air India: Space+Elec and UDF+Cargo).

---

## 3. Inputs (the two real workbooks)

Real copies are in `data/` (non-sensitive, shared by the client).

### 3a. `Outstanding Dues Sheet from 01.08.2026 update.xlsx` (the main one)
122 sheets: 65 visible, 57 hidden (**ignore hidden**).

| Group | Sheets | Role |
|---|---|---|
| **Party ledgers** | 62 visible (e.g. `AIR INDIA (SPACE+ELEC)`, `INTERGLOBE (SPACE+ELEC)`, `BPCL`, `THREE VEE`, `SBI`, `Go Air`) | **BASE data.** Bill rows with typed payments/TDS, plus bottom block with contract facts and a roll-forward |
| `Party Master` | 562 parties (PAR01..PAR562) | **BASE.** Name, GST/PAN/TAN, address, contact |
| `All Invoice ` (trailing space) | 4,139 invoices, Jan-2025 to Aug-2026 | **BASE.** Invoice register export: type, number, dates, GST split, TCS, total |
| `TOTAL OUTSTANDING (Update)` | 62 party rows + a COURT CASE block | **Main generated report**, but also holds **typed-only inputs**: SD by type, BG details, monthly billing, remarks, facility |
| Hidden: old reports, SD ledgers, 44 old ledgers | | **Out of scope** |

**Ledger sheet structure** (reading rules, see `importer/dues_importer.py`):
- Rows 1-8: party header (formulas to `Party Master` by row number).
- A **block** starts at a row whose first cell is `Bill No.` and ends at a total row (labelled "Total", or the Assessment cell is `=SUM(...)`).
- Columns are found **by header label**, never by position. There are ~40 header variants (e.g. `Assessment`/`Bill Amount`, `TDS Booked in Books`/`TDS`, several interest-column wordings).
- Bill-number cells may be **merged over several rows** (one bill, several lines).
- Some rows have only "TDS Not Received" filled: TDS adjustment lines.
- Bottom block: SD/BG fields, agreement period, increment date/%, billing start/end, `Today Date` (`=TODAY()`), then a **roll-forward**:
  `Total Outstanding = outstanding at 31-Mar + TDS due at 31-Mar + bills this FY − (net payments + TDS booked this FY) − advance`
  `Interest = prior-block interest + current-block interest (+GST in some ledgers)`

**Excel quirks the importer has to handle** (all found in the real file):
- A typed **Realisation** cell in older blocks; current-year lines use net payment + TDS booked.
- **Amounts hard-coded inside formulas**, e.g. `=E185-F185-4714191`. The importer stores these as `manual_adjustment` and flags them.
- **Per-line interest-rate cell** (0.18 = 18%) beats the header wording.
- Mixed date formats (real dates plus text `dd-Mon-yyyy`, `dd.mm.yyyy`).
- The report's Interest cell sums different ledger columns in different ledgers (with or without GST, prior only or both). This is a real inconsistency to surface, not hide.
- One report row (court case) reads the same ledger as another (`THREE VEE`).
- `Dainik Bhaskar` has no standard header (invoice-style table).

### 3b. `REVENUE CONTRACT DETAILS- MASTER FILE Commercial MIS.xlsx`
4 sheets, none hidden. **48 licensee contracts**.

| Sheet | Role |
|---|---|
| `Comm MIS July-26` | Detailed working sheet: one row per space line, rent formula, CAM, GST, SD/BG |
| `July 2026` | Condensed one-row-per-licensee summary (values **pasted**, not linked) with an explicit Category column |
| `July 2025` | Previous year, old rates, extra Category column in col B |
| `Comm MIS MAR-25` | Older copy (tab says March, title says July 2025) |

Rules: header row detected by text "Name of the Licensee"; section headers (Airlines, Retail Shops, ...) set the category; licensee name is forward-filled; **"Total" appears in the Location column** (drop those rows); rent cell is a formula like `=E7*4610`, `=(E12*2015.83)+12650`, a typed number, or text like `7902432.53 (27.36 per pax)`; SD/BG usually sits on a licensee's first row only (5 of 35 licensees have it on several rows). Full import rules: `chial_schema_v1_1.sql` section 9.

The client's own Software Design Spec (`CHIAL_Commercial_MIS_SDS_v1.0.pdf`) covered only this workbook. It is **superseded by `chial_schema_v1_1.sql`**, which fixes the issues found in review (no cross-sheet contract identity, a rate table that didn't match how pricing works, SD attached to the wrong row, licensee identified by name, and no dues side).

---

## 4. What already exists (in `/mnt/user-data/outputs/` of the earlier chat; NOT yet on this machine)

| File | What it is | Status |
|---|---|---|
| `chial_schema_v1_1.sql` | PostgreSQL 15+ schema: masters, import batches, contract + dues facts, interest policies, SQL functions for the calculation engine and reports, reconcile views, import rules | Loads cleanly on PG16. Hand-checked tests pass |
| `chial_schema_tests.sql` | Test data and deliberate constraint violations. Expected: 3 errors at the end. Hand-checked: 40 days late on ₹1,00,000 gives interest ₹1,972.60 + GST ₹355.07 = ₹2,327.67; NABARD 20 days at 9% gives ₹581.92, 60 days at 18% gives ₹3,491.50 | Pass |
| `chial_app/importer/dues_importer.py` | Parses visible ledger sheets into line dicts | Working, see results below |
| `chial_app/importer/load_and_reconcile.py` | Loads a batch into PostgreSQL and compares the SQL engine with Excel's saved numbers | Working |

Design rules baked into the schema (keep them):
1. **Masters are upserted by stable keys.** Party, account, agreement, contract_line (key = facility + location + dup_seq, *not* area or rate), invoice (by number).
2. **Facts belong to an import batch.** A re-import is a **new batch**, never an edit. Old batches stay for month-on-month comparison.
3. **Derived numbers are never stored.** Outstanding, delay days, ageing, interest, SD cover % come from functions that take an **as-on date** the user picks (no `TODAY()`/`CURRENT_DATE`).
4. Store the **raw cell values and the original formulas** (staging table) so every number is traceable to sheet + row.

### Importer results on the real file (as-on 2026-08-14)
- 62 ledger sheets parsed, **9,513 bill lines** loaded.
- Delay days: **97.8%** of 9,119 lines identical to Excel's own Days column.
- TDS outstanding: **53 of 56** accounts match Excel.
- Total outstanding: **28 of 57** match within ₹1; 4 more within ₹1,000; **25 accounts still differ** (some by crores: Three Vee, NASFT, Indus Tower, Go Air, IOCL, ...). Not yet diagnosed one by one.
- Interest: only **5 of 49** match. Excel's own interest figure is not consistent across ledgers (see quirks), so this needs the client's rule.
- Import issues raised: 41 `UNLABELLED_AMOUNT`, 1 `NO_HEADER_ROW`, 3 `NO_LINES`, 1 `NO_ASSESSMENT_COL`.

Run it: start PostgreSQL, create a DB, `psql -f chial_schema_v1_1.sql`, then
`python load_and_reconcile.py <dues.xlsx> "dbname=... user=... password=... host=localhost"` (needs `openpyxl`, `psycopg2-binary`).

---

## 5. What to build (scope)

### v1 reports (the client's real outputs)
1. **Total Outstanding**, party/account-wise, as-on a chosen date (columns: outstanding, interest incl. GST, total, TDS outstanding, SD cash by type, BG, total SD, SD-vs-outstanding %, ageing buckets, monthly/yearly billing, remarks, BG date/bank/valid-upto/claim/days-to-expiry). Source of truth for layout: `TOTAL OUTSTANDING (Update)`.
2. **Facility-wise** and **Traffic / Non-traffic** outstanding (group by facility group; traffic meaning to be confirmed, leave unset).
3. **Debtor ageing** (per party, bucket amounts and bill counts).
4. **Party ledger / statement** for one account with the roll-forward.
5. **Delay-interest statement** and **TDS reconciliation** (booked vs 26AS).
6. **SD cover and BG expiry** (as-on date is a parameter).
7. **Contract MIS**: detailed and per-licensee summary, category subtotals, for any imported month.
8. **Reconciliation**: app vs Excel per account and metric, flagged differences, plus the list of hard-coded adjustments and unlabelled amounts.

### v1 screens
Upload and import (with preview and validation report) · Dashboard (outstanding, interest, TDS due, SD cover, BG expiries, monthly billing) · Party/account 360 · Reports (pick report, **as-on date**, filters, export Excel/PDF) · Import history and batch compare · Settings (interest policy, facility groups).

### Not in v1
Data-entry for billing/payments/contracts, user roles/approvals, hidden-sheet import, 26AS or bank-statement import, report builder with arbitrary group-by (design for it, build after the fixed reports work).

### Suggested stack (a proposal, change if you prefer)
Python 3.12 + FastAPI + SQLAlchemy/psycopg · PostgreSQL 15+ (keep the SQL functions; they are the tested calculation engine) · React + Vite + TanStack Table front end · openpyxl for read, xlsxwriter/openpyxl for export · pytest.

---

## 6. Build order

1. **Finish the dues importer.** Diagnose the 25 differing accounts; make `Party Master` and `All Invoice` importers; import `TOTAL OUTSTANDING (Update)` typed columns (SD by type, BG fields, monthly billing, remarks, facility) into `security_deposit`, `bank_guarantee`, `account_input`; add alias-based party matching (`party_alias`) so the same customer matches across files. Add an **exceptions report** for the client to review.
2. **Backend API** around the existing SQL functions: upload → stage → validate → commit batch; report endpoints taking `batch_id` and `as_on`.
3. **Reports UI** for Total Outstanding, ageing, party ledger, reconciliation. Export to Excel in the layout of the client's current sheets.
4. **Contract MIS importer and reports** (rules in schema section 9).
5. **SD/BG reports, facility/traffic grouping, dashboard**, then the flexible report builder.

**Acceptance for each step:** run against the two real workbooks; show app vs Excel per account; every difference must be either fixed or **explained in the exceptions report** (hard-coded adjustment, Excel inconsistency, missing data). Never silently "match" Excel by copying its numbers.

---

## 7. Open questions for the client (assumptions are marked in code with `CONFIRM`)

1. **Interest:** which rule should the app use: with or without GST on interest, prior years included? Is it charged on the full bill for part-paid bills (Excel does this)?
2. Do **prior-year TDS amounts not seen in 26AS** count as outstanding (Excel's roll-forward adds them)?
3. What are the **hard-coded adjustments** (e.g. SRPL F&B subtracts ₹47,14,191)?
4. **Ageing cut-offs** for 1–2 and 2–3 years (assumed 730 / 1,095 days).
5. NABARD's 9%: whole bill if paid within 30 days? Is every line's CAM 10%?
6. What does **"Traffic" vs "Non-traffic"** mean, and who assigns a party's group?
7. Where do **payments and TDS** come from today (bank statement, accounts software, 26AS)? They exist in the files only as typed cells.
8. Is the layout of the Excel files **stable month to month**? Can he share older versions (e.g. the 15-Sep-2025 dues file) to test the import?
9. What do the Remarks **"Correct"** and **"CONFIRMATION OF SD"** mean?

---

## 8. Data-quality pitfalls to design for

- `July 2026` summary values are pasted from the detail sheet, not linked. The detail sheet's Bird Airport rent total skips a row (area total includes it).
- The ageing columns in `TOTAL OUTSTANDING (Update)` don't reconcile to outstanding, and some rows read the wrong ledger (Air India UDF+Cargo, Alliance UDF+Parking read Space+Elec sheets). `O.S. TRF. & NON TRF.` (hidden) has a `#REF!`.
- The `Invoice available in workbook?` check in `All Invoice` only searches the `Zenith` sheet. The intended check is "is this invoice in its party ledger at the same amount?" (`fn_invoice_recon`).
- SD amounts are retyped in both files and drift (₹2,49,163 vs ₹2,49,168 for Alliance Air).
- Party Master has placeholder GST/PAN values (`AAAAA1111A`) and phones stored as numbers.
- Party names differ between files (e.g. "Indusland Bank" vs "INDUSIND BANK"), so match through `party_alias`.
- Many Excel formulas use `TODAY()`, so saved totals depend on when the file was last opened. Always report with an explicit as-on date.

---

## 9. How to start in Claude Code

1. Create the project folder and copy `chial_schema_v1_1.sql`, `chial_schema_tests.sql`, `chial_app/importer/` and the two real `.xlsx` files into it, plus this file as `CLAUDE.md`.
2. Start a local PostgreSQL and load the schema. Re-run `chial_schema_tests.sql` to confirm the engine.
3. Run `load_and_reconcile.py` on the real dues file and reproduce the numbers in section 4.
4. Then follow section 6, step 1.

Ask the user before choosing the stack if they have a preference. Keep ownership, hosting and access control out of scope until the user raises them.
