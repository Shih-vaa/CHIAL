# CHIAL Commercial Reports

A web app for the Commercial Department of Chandigarh International Airport Ltd (CHIAL, with the Airports Authority of India).
Users upload their existing Excel workbooks (the Outstanding Dues workbook and the Commercial MIS contract workbook); the app stores the
data, recomputes every figure for any as-on date, reconciles it with what Excel showed, explains each difference and exports the reports.
It does not replace data entry: the Excel files stay the source.

* **Import → recompute → reconcile → report.** Derived numbers are never stored; they come from SQL functions that take an as-on date.
* **Excel parity by default.** Every rule starts as Excel's own and can be changed on the Settings page, with a before/after preview.
* Reports: total outstanding, ageing, facility-wise, SD cover and BG expiry, TDS vs 26AS, delay interest, comparison of two imports,
  invoice check, reconciliation, exceptions, Contract MIS, and a report builder with saved reports and Excel export.

`CLAUDE.md` holds the full project brief, the ledger quirks the importer handles and the current status of each feature.

## Requirements

* macOS or Linux, Python 3.13, Node 22
* PostgreSQL 16. `scripts/db.sh` runs a project-local cluster and expects the Homebrew path `/opt/homebrew/opt/postgresql@16/bin`
  (edit `PGBIN` in the script elsewhere)

## Set up

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
(cd frontend && npm install)
scripts/db.sh init          # once: creates .pgdata (port 5433, user chial, database chial)
```

The schema (`chial_app/db/schema.sql`) is applied by the app itself on first import and is safe to re-apply.
Put the client's workbooks in `data/` (they are git-ignored; they hold client data).

## Run

```bash
scripts/db.sh start
.venv/bin/uvicorn chial_app.api.main:app --port 8000     # API, and the built UI at /
(cd frontend && npm run dev)                              # UI with hot reload on :5173, proxies /api to :8000
(cd frontend && npm run build)                            # builds frontend/dist, which the API serves
```

Command line:

```bash
.venv/bin/python -m chial_app.cli import "data/<dues or contracts workbook>.xlsx"   # one import = one batch
.venv/bin/python -m chial_app.cli recon <batch>      # app vs Excel, per account and metric
.venv/bin/python -m chial_app.cli pack <batch>       # verification workbook for the client, written to reports/
```

PostgreSQL needs `LC_ALL=en_US.UTF-8` on macOS. Connection strings come from `CHIAL_DSN` (app) and `CHIAL_TEST_DSN` / `CHIAL_ADMIN_DSN` (tests);
the defaults point at the local cluster above.

## Test

```bash
LC_ALL=en_US.UTF-8 .venv/bin/python -m pytest chial_app/tests
```

Needs the database running. The tests use a throwaway `chial_test` database. Tests that read the real workbooks are skipped when
`data/` does not hold them.

## Layout

| Path | What |
|---|---|
| `chial_app/db/schema.sql` | tables, settings, and the SQL calculation engine (`fn_line_calc`, `fn_account_summary`, `fn_total_outstanding`, `fn_reconcile`, `fn_contract_*`, `fn_dues_compare`, `fn_invoice_recon`, ...) |
| `chial_app/importer/` | workbook parsers and loaders (dues ledgers, party master, invoice register, contract MIS) |
| `chial_app/api/` | FastAPI: reports, exports, verification packs, names and links, dues compare, invoice check, report builder, settings |
| `chial_app/cli.py` | import, reconcile and verification-pack commands |
| `chial_app/tests/` | pytest suite |
| `frontend/` | React + Vite + TanStack Table UI |
| `scripts/db.sh` | local PostgreSQL cluster helper |

## Open questions for the client

The assumptions that need the client's answer (interest rule, prior-year TDS, ageing cut-offs 730 / 1,095, Traffic vs Non-traffic) are
marked `CONFIRM` in the code and in every export, and each is a setting that can be changed without touching the code.
