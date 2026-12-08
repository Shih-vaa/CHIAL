"""HTTP API around the SQL calculation engine. Every report takes a batch_id and an as-on date."""
from __future__ import annotations

import datetime as dt
import io
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psycopg2
import psycopg2.extras
import xlsxwriter
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse

from ..importer.loader import ensure_schema, import_dues, import_workbook
from .causes import CAUSES
from .settings_admin import ageing_headings, current_assumptions, current_mis_rules, get_values

DSN = os.environ.get("CHIAL_DSN", "host=127.0.0.1 port=5433 dbname=chial user=chial")

app = FastAPI(title="CHIAL Commercial Reports", version="0.1.0")


@contextmanager
def db():
    conn = psycopg2.connect(DSN)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("set search_path = chial, public")
            yield cur
    finally:
        conn.close()


def _batch(cur, batch_id: int):
    cur.execute("select * from import_batch where batch_id = %s", (batch_id,))
    b = cur.fetchone()
    if not b:
        raise HTTPException(404, f"batch {batch_id} not found")
    return b


def _as_on(b, as_on: dt.date | None) -> dt.date:
    return as_on or b["as_on_excel"] or dt.date.today()


@app.get("/api/health")
def health():
    with db() as cur:
        cur.execute("select 1 as ok")
        return cur.fetchone()


@app.get("/api/batches")
def batches():
    with db() as cur:
        cur.execute("""select b.*, (select count(*) from bill_line l where l.batch_id = b.batch_id)
                                    + (select coalesce(sum(n_lines), 0) from mis_snapshot m where m.batch_id = b.batch_id) as lines,
                              (select count(*) from import_issue i where i.batch_id = b.batch_id and i.severity <> 'info') as open_issues
                       from import_batch b order by batch_id desc""")
        return cur.fetchall()


@app.post("/api/imports")
async def upload(file: UploadFile = File(...), note: str | None = None):
    """Upload a dues workbook; stage, parse and load it as a new batch."""
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "upload an .xlsx workbook")
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / Path(file.filename).name
        path.write_bytes(await file.read())
        try:
            return import_workbook(path, DSN, note=note, progress=lambda *_: None)
        except Exception as e:  # surfaced to the uploader; nothing is committed on failure
            raise HTTPException(422, f"could not import: {e}")


def _total_outstanding_rows(cur, batch_id, as_on, prior_tds):
    """The Total Outstanding rows, each tagged with its facility group (None = not grouped yet). prior_tds=None means 'use the setting'."""
    cur.execute("""select t.*, g.group_id as facility_group_id, g.group_name as facility_group, g.is_traffic
                   from fn_total_outstanding(%s, %s, %s) t left join v_facility_group g on g.facility = coalesce(nullif(t.facility, ''), '(none)')""",
                (batch_id, as_on, prior_tds))
    return cur.fetchall()


@app.get("/api/batches/{batch_id}/total-outstanding")
def total_outstanding(batch_id: int, as_on: dt.date | None = None, prior_tds_in_outstanding: bool | None = None):
    with db() as cur:
        b = _batch(cur, batch_id)
        d = _as_on(b, as_on)
        rows = _total_outstanding_rows(cur, batch_id, d, prior_tds_in_outstanding)
        keys = ["total_outstanding", "interest_incl_gst", "os_plus_interest", "tds_outstanding", "total_sd", "age_not_due", "age_6m",
                "age_6m_1y", "age_1_2y", "age_2_3y", "age_3y", "monthly_billing", "yearly_billing"]
        main = [r for r in rows if r["section"] == "MAIN"]
        court = [r for r in rows if r["section"] == "COURT"]
        totals = {k: sum(float(r[k] or 0) for r in main) for k in keys}
        court_totals = {k: sum(float(r[k] or 0) for r in court) for k in keys}
        return dict(batch_id=batch_id, as_on=d, assumptions=current_assumptions(cur), rows=rows, totals=totals, court_case_totals=court_totals)


@app.get("/api/batches/{batch_id}/ageing")
def ageing(batch_id: int, as_on: dt.date | None = None):
    """Debtor ageing: per account bucket amounts and open-bill counts."""
    with db() as cur:
        b = _batch(cur, batch_id)
        d = _as_on(b, as_on)
        # the six buckets + 'no due date' + 'credits' always add up to bills_outstanding (see fn_account_summary)
        cur.execute("""select a.account_id, a.display_name, s.age_not_due, s.age_6m, s.age_6m_1y, s.age_1_2y, s.age_2_3y, s.age_3y,
                              s.age_no_due_date, s.age_credits, s.bills_outstanding, s.open_bills
                       from fn_account_summary(%s, %s) s join account a using (account_id)
                       where s.bills_outstanding <> 0 order by s.bills_outstanding desc""", (batch_id, d))
        return dict(batch_id=batch_id, as_on=d, rows=cur.fetchall())


@app.get("/api/batches/{batch_id}/accounts/{account_id}/ledger")
def ledger(batch_id: int, account_id: int, as_on: dt.date | None = None):
    """Party statement for one account: every line as on the date, plus the roll-forward."""
    with db() as cur:
        b = _batch(cur, batch_id)
        d = _as_on(b, as_on)
        cur.execute("select account_id, account_key, display_name, facility from account where account_id = %s", (account_id,))
        acct = cur.fetchone()
        if not acct:
            raise HTTPException(404, "account not found")
        cur.execute("""select c.*, l.sheet, l.facility as line_facility, l.flags, l.outstanding_xl, l.days_xl, l.interest_xl
                       from fn_line_calc(%s, %s) c join bill_line l using (line_id)
                       where c.account_id = %s order by c.row_no""", (batch_id, d, account_id))
        lines = cur.fetchall()
        cur.execute("select * from fn_account_summary(%s, %s) where account_id = %s", (batch_id, d, account_id))
        return dict(account=acct, as_on=d, summary=cur.fetchone(), lines=lines)


@app.get("/api/batches/{batch_id}/reconcile")
def reconcile(batch_id: int, metric: str | None = None, status: str | None = None):
    """App vs Excel at the date Excel was computed for."""
    with db() as cur:
        b = _batch(cur, batch_id)
        cur.execute("select * from fn_reconcile(%s)", (batch_id,))
        rows = [r for r in cur.fetchall() if (not metric or r["metric"] == metric) and (not status or r["status"] == status)]
        summary: dict = {}
        for r in rows:
            summary.setdefault(r["metric"], {}).setdefault(r["status"], 0)
            summary[r["metric"]][r["status"]] += 1
        return dict(batch_id=batch_id, as_on=b["as_on_excel"], summary=summary, rows=rows, causes=CAUSES)


@app.get("/api/batches/{batch_id}/exceptions")
def exceptions(batch_id: int, code: str | None = None, severity: str | None = None, limit: int = Query(2000, le=20000)):
    with db() as cur:
        _batch(cur, batch_id)
        cur.execute("""select i.issue_id, i.code, i.severity, i.sheet, i.row_no, i.col, i.message, i.detail, a.display_name as account
                       from import_issue i left join account a using (account_id)
                       where i.batch_id = %s and (%s::text is null or i.code = %s) and (%s::text is null or i.severity = %s)
                       order by i.severity desc, i.code, i.sheet, i.row_no limit %s""", (batch_id, code, code, severity, severity, limit))
        rows = cur.fetchall()
        cur.execute("select code, severity, count(*) n from import_issue where batch_id = %s group by 1, 2 order by 3 desc", (batch_id,))
        return dict(batch_id=batch_id, counts=cur.fetchall(), rows=rows)


@app.get("/api/batches/{batch_id}/tds")
def tds_reconciliation(batch_id: int, as_on: dt.date | None = None):
    """TDS booked in the books vs seen in Form 26AS, per account, split into prior and current financial year."""
    with db() as cur:
        b = _batch(cur, batch_id)
        d = _as_on(b, as_on)
        cur.execute("""select a.account_id, a.display_name,
                              coalesce(sum(c.tds_booked) filter (where c.fy_kind = 'PRIOR'), 0)   as booked_prior,
                              coalesce(sum(c.tds_26as)   filter (where c.fy_kind = 'PRIOR'), 0)   as in_26as_prior,
                              coalesce(sum(c.tds_due)    filter (where c.fy_kind = 'PRIOR'), 0)   as due_prior,
                              coalesce(sum(c.tds_booked) filter (where c.fy_kind = 'CURRENT'), 0) as booked_current,
                              coalesce(sum(c.tds_26as)   filter (where c.fy_kind = 'CURRENT'), 0) as in_26as_current,
                              coalesce(sum(c.tds_due)    filter (where c.fy_kind = 'CURRENT'), 0) as due_current,
                              coalesce(sum(c.tds_due), 0) as due_total
                       from fn_line_calc(%s, %s) c join account a using (account_id)
                       group by 1, 2 having coalesce(sum(c.tds_due), 0) <> 0 or coalesce(sum(c.tds_booked), 0) <> 0
                       order by due_total desc""", (batch_id, d))
        return dict(batch_id=batch_id, as_on=d, rows=cur.fetchall())


@app.get("/api/batches/{batch_id}/dashboard")
def dashboard(batch_id: int, as_on: dt.date | None = None):
    with db() as cur:
        b = _batch(cur, batch_id)
        d = _as_on(b, as_on)
        all_rows = _total_outstanding_rows(cur, batch_id, d, None)
        warn_days = int(get_values(cur)["alerts.expiry_warning_days"])
        rows = [r for r in all_rows if r["section"] == "MAIN"]
        court_os = sum(float(r["total_outstanding"] or 0) for r in all_rows if r["section"] == "COURT")
        tot = lambda k: sum(float(r[k] or 0) for r in rows)  # noqa: E731
        expiring = sorted([r for r in rows if r["days_to_bg_expiry"] is not None], key=lambda r: r["days_to_bg_expiry"])[:10]
        top = sorted(rows, key=lambda r: -(r["total_outstanding"] or 0))[:10]
        return dict(batch_id=batch_id, as_on=d, outstanding=tot("total_outstanding"), court_case_outstanding=court_os, interest=tot("interest_incl_gst"),
                    tds_outstanding=tot("tds_outstanding"), total_sd=tot("total_sd"),
                    monthly_billing=tot("monthly_billing"), bg_expiring=expiring, top_outstanding=top, expiry_warning_days=warn_days)


TO_COLUMNS = [
    ("S.NO.", None), ("NAME OF THE PARTY", "party_name"), ("FACILITY", "facility"), ("Total Outstanding Bills", "total_outstanding"),
    ("PROVISIONAL INTEREST ON DELAY PAYMENT (Including GST)", "interest_incl_gst"), ("O/s + Provisional Interest Total (A+B)", "os_plus_interest"),
    ("Total of TDS Outstanding (Not Showing in 26AS)", "tds_outstanding"), ("SD-CASH-SPACE", "sd_space"), ("SD-CASH-ELECTRICITY", "sd_electricity"),
    ("SD-CASH-(UDF)", "sd_udf"), ("SD-CASH-(Cargo Operation)", "sd_cargo"), ("SD-CASH-(Night Parking)", "sd_night_parking"),
    ("SD in the form of Bank Guarantee", "sd_bg"), ("Total SD", "total_sd"), ("SD v/s Outstanding (%)", "os_to_sd_ratio"),
    ("NOT DUE", "age_not_due"), ("6 Months", "age_6m"), ("6 Months - 1 Year", "age_6m_1y"), ("1 - 2 Years", "age_1_2y"),
    ("2 - 3 Years", "age_2_3y"), ("3 Years", "age_3y"), ("Monthly Billing", "monthly_billing"), ("Yearly Billing", "yearly_billing"),
    ("Remarks", "remarks"), ("BG Date", "bg_date"), ("Bank Name", "bg_bank"), ("Valid Upto", "bg_valid_upto"), ("Claim Date", "bg_claim_upto"),
    ("Days to expiry of BG", "days_to_bg_expiry"),
]


@app.get("/api/batches/{batch_id}/export/total-outstanding.xlsx")
def export_total_outstanding(batch_id: int, as_on: dt.date | None = None, prior_tds_in_outstanding: bool | None = None):
    with db() as cur:
        b = _batch(cur, batch_id)
        d = _as_on(b, as_on)
        rows = _total_outstanding_rows(cur, batch_id, d, prior_tds_in_outstanding)
        assumptions = current_assumptions(cur)
        age_heads = ageing_headings(get_values(cur)["ageing.cutoffs"])
    columns = [(age_heads.get(k, h), k) for h, k in TO_COLUMNS]            # age headings follow the cut-offs in Settings
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "default_date_format": "dd-mmm-yyyy"})
    ws = wb.add_worksheet("TOTAL OUTSTANDING")
    title = wb.add_format({"bold": True, "font_size": 13})
    head = wb.add_format({"bold": True, "text_wrap": True, "valign": "top", "border": 1, "bg_color": "#DDEBF7"})
    money = wb.add_format({"num_format": "#,##0.00", "border": 1})
    pct = wb.add_format({"num_format": "0.00%", "border": 1})
    cell = wb.add_format({"border": 1})
    datef = wb.add_format({"num_format": "dd-mmm-yyyy", "border": 1})
    boldmoney = wb.add_format({"num_format": "#,##0.00", "bold": True, "border": 1, "top": 2})
    ws.write(0, 0, f"OUTSTANDING REPORT as on {d:%d-%b-%Y}", title)
    ws.write(1, 0, "Computed by the app from the imported ledgers. Assumptions: " + " | ".join(assumptions))
    for c, (h, _k) in enumerate(columns):
        ws.write(3, c, h, head)
    money_keys = {"total_outstanding", "interest_incl_gst", "os_plus_interest", "tds_outstanding", "sd_space", "sd_electricity", "sd_udf", "sd_cargo",
                  "sd_night_parking", "sd_bg", "total_sd", "age_not_due", "age_6m", "age_6m_1y", "age_1_2y", "age_2_3y", "age_3y", "monthly_billing", "yearly_billing"}
    for i, r in enumerate(rows):
        ws.write(4 + i, 0, i + 1, cell)
        for c, (_h, k) in enumerate(TO_COLUMNS[1:], start=1):
            v = r[k]
            if k in money_keys:
                ws.write_number(4 + i, c, float(v or 0), money)
            elif k == "os_to_sd_ratio":
                ws.write_number(4 + i, c, float(v), pct) if v is not None else ws.write_blank(4 + i, c, None, cell)
            elif isinstance(v, dt.date):
                ws.write_datetime(4 + i, c, dt.datetime.combine(v, dt.time()), datef)
            elif v is None:
                ws.write_blank(4 + i, c, None, cell)
            else:
                ws.write(4 + i, c, v, cell)
    last = 4 + len(rows)
    ws.write(last, 1, "TOTAL OUTSTANDING", head)
    for c, (_h, k) in enumerate(TO_COLUMNS):
        if k in money_keys:
            col = xlsxwriter.utility.xl_col_to_name(c)
            ws.write_formula(last, c, f"=SUM({col}5:{col}{last})", boldmoney, sum(float(r[k] or 0) for r in rows))
    ws.set_column(0, 0, 6); ws.set_column(1, 1, 46); ws.set_column(2, 2, 22); ws.set_column(3, 22, 16); ws.set_column(23, 23, 14)
    ws.freeze_panes(4, 2)
    wb.close()
    buf.seek(0)
    fn = f"total_outstanding_{d:%Y-%m-%d}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{fn}"'})


def build_verification_pack(cur, batch_id: int) -> bytes:
    """One workbook for the client's single sitting: what the app computed, what Excel showed, every difference and every assumption."""
    b = _batch(cur, batch_id)
    if b["kind"] == "contracts":
        return build_contract_pack(cur, batch_id, b)
    cur.execute("select * from fn_reconcile(%s)", (batch_id,))
    recon = cur.fetchall()
    cur.execute("""select i.code, i.severity, a.display_name as account, i.sheet, i.row_no, i.message
                   from import_issue i left join account a using (account_id) where i.batch_id = %s and i.severity <> 'info'
                   order by i.code, i.sheet, i.row_no""", (batch_id,))
    warns = cur.fetchall()
    cur.execute("""select i.code, a.display_name as account, i.sheet, i.row_no, i.message
                   from import_issue i left join account a using (account_id) where i.batch_id = %s and i.code in
                   ('MANUAL_ADJUSTMENT','SUPERSEDED_LISTING','UNALLOCATED_PAYMENT','UNCOUNTED_TYPED_AMOUNT','TDS_TYPED_ON_TOTAL_ROW','INTEREST_ADJUSTMENT_ROW','TDS_TOTAL_RANGE_SHORT','OS_TOTAL_RANGE_SHORT')
                   order by i.code, i.sheet, i.row_no""", (batch_id,))
    items = cur.fetchall()
    assumptions = current_assumptions(cur)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    h = wb.add_format({"bold": True, "bg_color": "#DDEBF7", "border": 1, "text_wrap": True})
    money = wb.add_format({"num_format": "#,##0.00"})
    wrap = wb.add_format({"text_wrap": True, "valign": "top"})
    bold = wb.add_format({"bold": True, "font_size": 13})
    red = wb.add_format({"bg_color": "#F8CBAD"}); green = wb.add_format({"bg_color": "#C6E0B4"}); amber = wb.add_format({"bg_color": "#FFE699"})

    ws = wb.add_worksheet("Read me")
    ws.set_column(0, 0, 120)
    lines = [("Verification pack", bold), (f"Source file: {b['source_file']}   |   Excel was computed as on {b['as_on_excel']:%d-%b-%Y}   |   batch {batch_id}", None), ("", None),
             ("How to read this workbook", bold),
             ("1. 'Reconciliation' puts the app's figure next to the figure Excel showed, per account and metric. MATCH = within Rs 1. EXPLAINED = the difference is fully accounted for by a listed cause.", wrap),
             ("2. 'Differences to review' lists every non-matching cell (interest apart) with the cause the app found; 'What the causes mean' explains each cause. NEAR / DIFF rows with no cause are the ones to look at first.", wrap),
             ("3. 'Hard-coded & manual items' lists every amount typed inside a formula, unallocated payment, superseded listing and similar item the app had to interpret.", wrap),
             ("4. Interest differences are expected: Excel's interest figure is built differently in different ledgers. The app applies ONE rule (below). Please confirm or correct it.", wrap),
             ("", None), ("Rules the app applied (each needs the client's confirmation)", bold)] + [(a, wrap) for a in assumptions] + [
             ("Unpaid listing of a bill that also appears fully paid elsewhere in the same ledger is treated as superseded and excluded (Indus Tower, Times OOH).", wrap),
             ("A positive amount typed in the Outstanding column of a row with no bill counts only where Excel's roll-forward counts it.", wrap),
             ("Credit-note rows are kept as negative bills; payments typed without a bill reduce the account's outstanding.", wrap)]
    for r, (t, f) in enumerate(lines):
        ws.write(r, 0, t, f) if f else ws.write(r, 0, t)

    ws = wb.add_worksheet("Reconciliation")
    cols = ["account", "metric", "app_value", "excel_value", "diff", "explained", "unexplained", "status", "reasons"]
    for c, name in enumerate(cols):
        ws.write(0, c, name, h)
    for i, r in enumerate(recon, start=1):
        for c, k in enumerate(cols):
            v = r[k]
            if isinstance(v, (int, float)) or hasattr(v, "as_tuple"):
                ws.write_number(i, c, float(v), money)
            elif v is not None:
                ws.write(i, c, v)
    ws.conditional_format(1, 7, len(recon), 7, {"type": "cell", "criteria": "==", "value": '"MATCH"', "format": green})
    ws.conditional_format(1, 7, len(recon), 7, {"type": "cell", "criteria": "==", "value": '"EXPLAINED"', "format": amber})
    ws.conditional_format(1, 7, len(recon), 7, {"type": "cell", "criteria": "==", "value": '"DIFF"', "format": red})
    ws.set_column(0, 0, 42); ws.set_column(1, 1, 20); ws.set_column(2, 6, 16); ws.set_column(7, 7, 16); ws.set_column(8, 8, 90)
    ws.freeze_panes(1, 2); ws.autofilter(0, 0, len(recon), 8)

    ws = wb.add_worksheet("Differences to review")
    bad = [r for r in recon if r["status"] in ("EXPLAINED", "NEAR", "DIFF") and r["metric"] != "interest_incl_gst"]   # interest waits for the client's rule
    for c, name in enumerate(cols):
        ws.write(0, c, name, h)
    for i, r in enumerate(bad, start=1):
        for c, k in enumerate(cols):
            v = r[k]
            if isinstance(v, (int, float)) or hasattr(v, "as_tuple"):
                ws.write_number(i, c, float(v), money)
            elif v is not None:
                ws.write(i, c, v)
    ws.set_column(0, 0, 42); ws.set_column(1, 1, 20); ws.set_column(2, 6, 16); ws.set_column(7, 7, 16); ws.set_column(8, 8, 90)

    ws = wb.add_worksheet("What the causes mean")
    for c, name in enumerate(["cause", "what it means", "differences it explains"]):
        ws.write(0, c, name, h)
    used = {}
    for r in recon:
        for part in (r["reasons"] or "").split("; "):
            code = part.split(" (")[0]
            if code in CAUSES:
                used[code] = used.get(code, 0) + 1
    for i, (code, text) in enumerate(sorted(CAUSES.items(), key=lambda kv: -used.get(kv[0], 0)), start=1):
        ws.write(i, 0, code); ws.write(i, 1, text, wrap); ws.write_number(i, 2, used.get(code, 0))
    ws.set_column(0, 0, 44); ws.set_column(1, 1, 130); ws.set_column(2, 2, 22)

    ws = wb.add_worksheet("Hard-coded & manual items")
    for c, name in enumerate(["what", "account", "sheet", "row", "detail"]):
        ws.write(0, c, name, h)
    for i, r in enumerate(items, start=1):
        for c, k in enumerate(["code", "account", "sheet", "row_no", "message"]):
            ws.write(i, c, r[k])
    ws.set_column(0, 0, 28); ws.set_column(1, 1, 40); ws.set_column(2, 2, 30); ws.set_column(4, 4, 120)

    ws = wb.add_worksheet("Data warnings")
    for c, name in enumerate(["code", "severity", "account", "sheet", "row", "message"]):
        ws.write(0, c, name, h)
    for i, r in enumerate(warns, start=1):
        for c, k in enumerate(["code", "severity", "account", "sheet", "row_no", "message"]):
            ws.write(i, c, r[k])
    ws.set_column(0, 0, 34); ws.set_column(2, 3, 34); ws.set_column(5, 5, 120)
    wb.close()
    return buf.getvalue()


@app.get("/api/batches/{batch_id}/export/verification.xlsx")
def export_verification(batch_id: int):
    with db() as cur:
        data = build_verification_pack(cur, batch_id)
    return StreamingResponse(io.BytesIO(data), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="verification_batch{batch_id}.xlsx"'})


# ====================================================================================================== Contract MIS

def _snapshot(cur, sid: int):
    cur.execute("""select m.*, b.source_file, b.imported_at from mis_snapshot m join import_batch b using (batch_id) where m.snapshot_id = %s""", (sid,))
    m = cur.fetchone()
    if not m:
        raise HTTPException(404, f"snapshot {sid} not found")
    return m


def _month_end(d: dt.date | None) -> dt.date:
    if not d:
        return dt.date.today()
    nxt = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return nxt - dt.timedelta(days=1)


@app.get("/api/mis/snapshots")
def mis_snapshots():
    with db() as cur:
        cur.execute("""select m.snapshot_id, m.batch_id, m.sheet, m.kind, m.layout, m.mis_month, m.title, m.tab_hint, m.n_contracts, m.n_lines,
                              b.source_file, b.imported_at
                       from mis_snapshot m join import_batch b using (batch_id)
                       order by m.mis_month desc nulls last, (m.kind = 'DETAIL') desc, m.snapshot_id desc""")
        return cur.fetchall()


@app.get("/api/mis/{sid}/contracts")
def mis_contracts(sid: int, as_on: dt.date | None = None):
    with db() as cur:
        snap = _snapshot(cur, sid)
        d = as_on or _month_end(snap["mis_month"])
        cur.execute("select * from fn_contract_mis(%s, %s)", (sid, d))
        rows = cur.fetchall()
        cur.execute("select * from fn_contract_category_summary(%s, %s)", (sid, d))
        cats = cur.fetchall()
        cur.execute("select contract_id from contract where party_id is not null and contract_id = any(%s)", ([r["contract_id"] for r in rows],))
        matched = {r["contract_id"] for r in cur.fetchall()}
        for r in rows:
            r["party_matched"] = r["contract_id"] in matched
        keys = ["area", "monthly_rent", "monthly_cam", "monthly_gst", "monthly_total", "annual_total", "sd_space_cash", "sd_elec_cash", "bg_amount", "total_sd_bg"]
        totals = {k: sum(float(r[k] or 0) for r in rows) for k in keys}
        return dict(snapshot=snap, as_on=d, rules=current_mis_rules(cur), rows=rows, categories=cats, totals=totals)


@app.get("/api/mis/{sid}/contracts/{cid}")
def mis_contract(sid: int, cid: int, as_on: dt.date | None = None):
    with db() as cur:
        snap = _snapshot(cur, sid)
        d = as_on or _month_end(snap["mis_month"])
        cur.execute("select * from fn_contract_mis(%s, %s) where contract_id = %s", (sid, d, cid))
        summary = cur.fetchone()
        if not summary:
            raise HTTPException(404, "contract not in this snapshot")
        cur.execute("select c.contract_id, c.contract_key, c.licensee_name, c.party_id from contract c where contract_id = %s", (cid,))
        contract = cur.fetchone()
        cur.execute("""select l.*, sp.facility, sp.location, f.rate, f.rate_area, f.fixed_add, f.trips, f.cam_pct, f.cam_rate, f.cam_fixed, f.formula, f.cam_xl, f.gst_xl
                       from fn_contract_lines(%s) l join contract_line_fact f using (line_id) left join contract_space sp on sp.space_id = l.space_id
                       where l.contract_id = %s order by l.row_no""", (sid, cid))
        lines = cur.fetchall()
        cur.execute("select row_no, bg_no, amount, valid_upto, claim_upto, valid_raw from v_contract_bg_fact where snapshot_id = %s and contract_id = %s order by row_no", (sid, cid))
        bgs = cur.fetchall()
        cur.execute("select * from v_contract_fact where snapshot_id = %s and contract_id = %s", (sid, cid))
        fact = cur.fetchone()
        cur.execute("select * from fn_contract_recon(%s) where contract_id = %s", (sid, cid))
        recon = cur.fetchall()
        cur.execute("""select m.snapshot_id, m.sheet, m.mis_month, m.kind, x.monthly_total, x.total_sd_bg, x.area
                       from mis_snapshot m cross join lateral fn_contract_mis(m.snapshot_id, m.mis_month) x
                       where x.contract_id = %s order by m.mis_month, m.snapshot_id""", (cid,))
        history = cur.fetchall()
        cur.execute("select account_id, display_name from account where party_id = %s order by display_name", (contract["party_id"],)) if contract["party_id"] else None
        accounts = cur.fetchall() if contract["party_id"] else []
        cur.execute("select contract_id, licensee_name, first_facility from contract where canonical_id = %s order by licensee_name", (cid,))
        aliases = cur.fetchall()
        party = None
        if contract["party_id"]:
            cur.execute("select party_id, party_code, legal_name from party where party_id = %s", (contract["party_id"],))
            party = cur.fetchone()
        return dict(snapshot=snap, as_on=d, contract=contract, summary=summary, fact=fact, lines=lines, bgs=bgs, recon=recon, history=history,
                    accounts=accounts, aliases=aliases, party=party)


@app.get("/api/mis/{sid}/reconcile")
def mis_reconcile(sid: int):
    with db() as cur:
        snap = _snapshot(cur, sid)
        cur.execute("select * from fn_contract_recon(%s)", (sid,))
        rows = cur.fetchall()
        summary: dict = {}
        for r in rows:
            summary.setdefault(r["metric"], {}).setdefault(r["status"], 0)
            summary[r["metric"]][r["status"]] += 1
        return dict(snapshot=snap, summary=summary, rows=rows)


@app.get("/api/mis/{sid}/cross-check")
def mis_cross_check(sid: int, other: int | None = None):
    """Detail sheet vs the pasted summary sheet of the same month. `sid` may be either one; the other is found by month unless given."""
    with db() as cur:
        snap = _snapshot(cur, sid)
        if other is None:
            cur.execute("""select snapshot_id from mis_snapshot where batch_id = %s and mis_month = %s and kind <> %s order by snapshot_id desc limit 1""",
                        (snap["batch_id"], snap["mis_month"], snap["kind"]))
            r = cur.fetchone()
            if not r:
                return dict(snapshot=snap, other=None, rows=[], summary={})
            other = r["snapshot_id"]
        o = _snapshot(cur, other)
        detail, summ = (snap, o) if snap["kind"] == "DETAIL" else (o, snap)
        if detail["kind"] != "DETAIL" or summ["kind"] != "SUMMARY":
            raise HTTPException(400, "cross-check needs one DETAIL and one SUMMARY snapshot")
        cur.execute("select * from fn_contract_cross_check(%s, %s)", (detail["snapshot_id"], summ["snapshot_id"]))
        rows = cur.fetchall()
        summary: dict = {}
        for r in rows:
            summary.setdefault(r["metric"], {}).setdefault(r["status"], 0)
            summary[r["metric"]][r["status"]] += 1
        return dict(detail=detail, summary_sheet=summ, rows=rows, summary=summary)


@app.get("/api/mis/compare")
def mis_compare(a: int, b: int):
    with db() as cur:
        sa, sb = _snapshot(cur, a), _snapshot(cur, b)
        cur.execute("select * from fn_contract_compare(%s, %s)", (a, b))
        rows = cur.fetchall()
        counts: dict = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        tot_a = sum(float(r["monthly_total_a"] or 0) for r in rows)
        tot_b = sum(float(r["monthly_total_b"] or 0) for r in rows)
        return dict(a=sa, b=sb, counts=counts, total_a=tot_a, total_b=tot_b, rows=rows)


MIS_COLUMNS = [
    ("S.No.", "sno"), ("Category", "category"), ("Name of the licensee", "licensee_name"), ("Facility", "first_facility"), ("Area (sq m)", "area"),
    ("Period from", "period_from"), ("Period to", "period_to"), ("Status", "status"), ("License fee / month", "monthly_rent"), ("CAM", "monthly_cam"),
    ("GST", "monthly_gst"), ("Rent + CAM + GST / month", "monthly_total"), ("Annual", "annual_total"), ("SD space (cash)", "sd_space_cash"),
    ("SD electricity (cash)", "sd_elec_cash"), ("BG amount", "bg_amount"), ("Total SD / BG", "total_sd_bg"), ("BG valid up to", "bg_valid_upto"),
    ("Days to BG expiry", "days_to_bg_expiry"),
]


@app.get("/api/mis/{sid}/export.xlsx")
def mis_export(sid: int, as_on: dt.date | None = None):
    """The Contract MIS as a workbook: one row per licensee with category subtotals, then every space line."""
    with db() as cur:
        snap = _snapshot(cur, sid)
        d = as_on or _month_end(snap["mis_month"])
        cur.execute("select * from fn_contract_mis(%s, %s)", (sid, d))
        rows = cur.fetchall()
        cur.execute("""select c.licensee_name, l.row_no, sp.facility, sp.location, l.area, l.period_from, l.period_to, l.rent_basis, l.rent, l.cam, l.gst, l.total_incl
                       from fn_contract_lines(%s) l join contract c using (contract_id) left join contract_space sp using (space_id) order by l.row_no""", (sid,))
        lines = cur.fetchall()
        mis_rules = current_mis_rules(cur)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    title = wb.add_format({"bold": True, "font_size": 13}); head = wb.add_format({"bold": True, "text_wrap": True, "valign": "top", "border": 1, "bg_color": "#DDEBF7"})
    money = wb.add_format({"num_format": "#,##0.00", "border": 1}); cell = wb.add_format({"border": 1}); datef = wb.add_format({"num_format": "dd-mmm-yyyy", "border": 1})
    sub = wb.add_format({"bold": True, "num_format": "#,##0.00", "border": 1, "bg_color": "#F2F2F2"}); subt = wb.add_format({"bold": True, "border": 1, "bg_color": "#F2F2F2"})
    ws = wb.add_worksheet("Contract MIS")
    ws.write(0, 0, f"MIS of the Commercial Department: {snap['mis_month']:%B %Y}  (sheet '{snap['sheet']}', as on {d:%d-%b-%Y})", title)
    ws.write(1, 0, "Computed by the app from the imported sheet. " + " | ".join(mis_rules))
    for c, (h, _k) in enumerate(MIS_COLUMNS):
        ws.write(3, c, h, head)
    money_keys = {"area", "monthly_rent", "monthly_cam", "monthly_gst", "monthly_total", "annual_total", "sd_space_cash", "sd_elec_cash", "bg_amount", "total_sd_bg"}
    r_i, first, cat = 4, None, None
    sums = {k: 0.0 for k in money_keys}
    grand = {k: 0.0 for k in money_keys}

    def flush(cat_name):
        nonlocal r_i, sums
        if cat_name is None:
            return
        ws.write(r_i, 2, f"Sub-total: {cat_name}", subt)
        for c, (_h, k) in enumerate(MIS_COLUMNS):
            if k in money_keys:
                ws.write_number(r_i, c, sums[k], sub)
        r_i += 1
        sums = {k: 0.0 for k in money_keys}

    for r in rows:
        if r["category"] != cat:
            flush(cat)
            cat = r["category"]
        for c, (_h, k) in enumerate(MIS_COLUMNS):
            v = r[k]
            if k in money_keys:
                ws.write_number(r_i, c, float(v or 0), money)
                sums[k] += float(v or 0); grand[k] += float(v or 0)
            elif isinstance(v, dt.date):
                ws.write_datetime(r_i, c, dt.datetime.combine(v, dt.time()), datef)
            elif v is None:
                ws.write_blank(r_i, c, None, cell)
            else:
                ws.write(r_i, c, float(v) if k == "sno" else v, cell)
        r_i += 1
    flush(cat)
    ws.write(r_i, 2, "GRAND TOTAL", subt)
    for c, (_h, k) in enumerate(MIS_COLUMNS):
        if k in money_keys:
            ws.write_number(r_i, c, grand[k], sub)
    ws.set_column(0, 0, 6); ws.set_column(1, 1, 24); ws.set_column(2, 3, 38); ws.set_column(4, 18, 15); ws.freeze_panes(4, 3)
    ws2 = wb.add_worksheet("Space lines")
    for c, h in enumerate(["Licensee", "Sheet row", "Facility", "Location", "Area", "From", "To", "Rent basis", "Rent", "CAM", "GST", "Rent + CAM + GST"]):
        ws2.write(0, c, h, head)
    for i, ln in enumerate(lines, start=1):
        for c, k in enumerate(["licensee_name", "row_no", "facility", "location", "area", "period_from", "period_to", "rent_basis", "rent", "cam", "gst", "total_incl"]):
            v = ln[k]
            if isinstance(v, dt.date):
                ws2.write_datetime(i, c, dt.datetime.combine(v, dt.time()), datef)
            elif v is None:
                ws2.write_blank(i, c, None, cell)
            elif k in ("area", "rent", "cam", "gst", "total_incl"):
                ws2.write_number(i, c, float(v), money)
            else:
                ws2.write(i, c, v, cell)
    ws2.set_column(0, 0, 40); ws2.set_column(2, 3, 34); ws2.set_column(4, 11, 15)
    wb.close()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="contract_mis_{snap["mis_month"]:%Y-%m}_{sid}.xlsx"'})


def build_contract_pack(cur, batch_id: int, b) -> bytes:
    """Verification workbook for a contract import: per sheet, app vs Excel, detail vs summary, rules, warnings."""
    cur.execute("select * from mis_snapshot where batch_id = %s order by snapshot_id", (batch_id,))
    snaps = cur.fetchall()
    rec, cross = [], []
    for m in snaps:
        cur.execute("select * from fn_contract_recon(%s)", (m["snapshot_id"],))
        rec += [dict(r, sheet=m["sheet"]) for r in cur.fetchall()]
    for dsn_ in [m for m in snaps if m["kind"] == "DETAIL"]:
        for ssn in [m for m in snaps if m["kind"] == "SUMMARY" and m["mis_month"] == dsn_["mis_month"]]:
            cur.execute("select * from fn_contract_cross_check(%s, %s)", (dsn_["snapshot_id"], ssn["snapshot_id"]))
            cross += [dict(r, detail_sheet=dsn_["sheet"], summary_sheet=ssn["sheet"]) for r in cur.fetchall() if r["status"] != "MATCH"]
    cur.execute("select code, severity, sheet, row_no, message from import_issue where batch_id = %s and severity <> 'info' order by code, sheet, row_no", (batch_id,))
    warns = cur.fetchall()
    mis_rules = current_mis_rules(cur)
    cur.execute("select code, sheet, row_no, message from import_issue where batch_id = %s and severity = 'info' and code in ('LINE_TOTAL_TYPED','CAM_NOT_10_PERCENT','SEVERAL_BANK_GUARANTEES','CONTRACT_MATCHED_BY_WORDING','CONTRACT_MATCHED_BY_LICENSEE','CONTRACT_MATCHED_BY_SPELLING') order by code, sheet, row_no", (batch_id,))
    notes = cur.fetchall()
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    h = wb.add_format({"bold": True, "bg_color": "#DDEBF7", "border": 1, "text_wrap": True}); money = wb.add_format({"num_format": "#,##0.00"})
    wrap = wb.add_format({"text_wrap": True, "valign": "top"}); bold = wb.add_format({"bold": True, "font_size": 13})
    ws = wb.add_worksheet("Read me"); ws.set_column(0, 0, 120)
    lines = [("Verification pack: Commercial MIS (contracts)", bold), (f"Source file: {b['source_file']}   |   batch {batch_id}", None), ("", None),
             ("Sheets imported", bold)] + [(f"{m['sheet']}: {m['kind'].lower()}, MIS month {m['mis_month']:%B %Y} (from the title), {m['n_contracts']} contracts, {m['n_lines']} space lines", None) for m in snaps] + [
             ("", None), ("How to read this workbook", bold),
             ("'Reconciliation' compares the app's figures with the sheet's own total rows and typed totals, per contract. MATCH = within Rs 1.", wrap),
             ("'Detail vs summary' compares the detailed sheet with the pasted summary sheet of the same month.", wrap),
             ("'Items to review' lists every typed total, unusual CAM and identity match the importer had to interpret.", wrap),
             ("", None), ("Rules the app applied", bold)] + [(x, wrap) for x in mis_rules]
    for i, (t, f) in enumerate(lines):
        ws.write(i, 0, t, f) if f else ws.write(i, 0, t)

    def sheet(name, cols, data, widths):
        w = wb.add_worksheet(name)
        for c, (lab, _k) in enumerate(cols):
            w.write(0, c, lab, h)
        for i, r in enumerate(data, start=1):
            for c, (_lab, k) in enumerate(cols):
                v = r.get(k)
                if isinstance(v, (int, float)) or hasattr(v, "as_tuple"):
                    w.write_number(i, c, float(v), money)
                elif v is not None:
                    w.write(i, c, str(v) if isinstance(v, (dt.date, dt.datetime)) else v)
        for c, wd in enumerate(widths):
            w.set_column(c, c, wd)
        w.freeze_panes(1, 0)
    sheet("Reconciliation", [("Sheet", "sheet"), ("Licensee", "licensee_name"), ("Figure", "metric"), ("App", "app_value"), ("Excel", "excel_value"), ("Difference", "diff"),
                             ("Status", "status"), ("Why", "reasons")], rec, [18, 40, 16, 16, 16, 16, 12, 70])
    sheet("Detail vs summary", [("Detail sheet", "detail_sheet"), ("Summary sheet", "summary_sheet"), ("Licensee", "licensee_name"), ("Figure", "metric"),
                                ("Detail", "detail_value"), ("Summary", "summary_value"), ("Difference", "diff"), ("Status", "status")], cross, [18, 18, 40, 16, 16, 16, 16, 18])
    sheet("Items to review", [("What", "code"), ("Sheet", "sheet"), ("Row", "row_no"), ("Detail", "message")], notes, [32, 18, 8, 130])
    sheet("Data warnings", [("What", "code"), ("Severity", "severity"), ("Sheet", "sheet"), ("Row", "row_no"), ("Detail", "message")], warns, [32, 10, 18, 8, 130])
    wb.close()
    return buf.getvalue()


from .mis_links import router as _links_router  # noqa: E402  (after the routes above; the UI mount below must stay last)
from .dues_compare import router as _compare_router  # noqa: E402
from .invoice_check import router as _invoice_router  # noqa: E402
from .builder import router as _builder_router  # noqa: E402
from .settings_admin import router as _settings_router  # noqa: E402
app.include_router(_builder_router)
app.include_router(_settings_router)
app.include_router(_links_router)
app.include_router(_compare_router)
app.include_router(_invoice_router)

# Serve the built UI (frontend/dist) from the same server when it exists; during development use the Vite dev server instead.
_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _DIST.exists():
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=_DIST, html=True), name="ui")
