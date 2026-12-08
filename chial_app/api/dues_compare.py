"""Dues compare: one import as on two dates, or two imports of the dues workbook.

The bridge columns add up exactly, so the page can say where every rupee of the change came from:
    closing = opening + new bills + collections + increases + dropped + TDS rule + advance
"""
from __future__ import annotations

import datetime as dt
import io

import xlsxwriter
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/api/dues")

BRIDGE = ["new_bills", "collections", "increases", "dropped", "tds_change", "advance_change"]
SUM_KEYS = ["total_a", "total_b", "change", *BRIDGE, "interest_a", "interest_b", "interest_change", "tds_out_a", "tds_out_b", "open_bills_a", "open_bills_b", "new_lines", "cleared_lines"]
BRIDGE_LABELS = {
    "new_bills": "New bills raised", "collections": "Payments and credits", "increases": "Upward changes on existing bills",
    "dropped": "Bills no longer in the later ledger", "tds_change": "Prior-year TDS counted as outstanding", "advance_change": "Advance / excess payment",
}


def _db():
    from . import main  # resolved at call time so tests can point main.DSN at another database
    return main.db()


def _side(cur, batch_id: int, as_on: dt.date | None):
    cur.execute("select batch_id, kind, source_file, as_on_excel, imported_at, note from import_batch where batch_id = %s", (batch_id,))
    b = cur.fetchone()
    if not b:
        raise HTTPException(404, f"import {batch_id} not found")
    if b["kind"] != "dues":
        raise HTTPException(400, f"import {batch_id} is not a dues workbook")
    return dict(b, as_on=as_on or b["as_on_excel"] or dt.date.today())


def _compare(cur, a: int, b: int, as_on_a, as_on_b, prior_tds: bool | None):
    sa, sb = _side(cur, a, as_on_a), _side(cur, b, as_on_b)
    cur.execute("select * from fn_dues_compare(%s, %s, %s, %s, %s)", (a, sa["as_on"], b, sb["as_on"], prior_tds))
    rows = cur.fetchall()
    totals = {k: sum(float(r[k] or 0) for r in rows) for k in SUM_KEYS}
    counts: dict = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    residual = max((abs(float(r["change"]) - sum(float(r[k]) for k in BRIDGE)) for r in rows), default=0.0)
    return sa, sb, rows, totals, counts, residual


@router.get("/compare")
def compare(a: int, b: int, as_on_a: dt.date | None = None, as_on_b: dt.date | None = None, prior_tds_in_outstanding: bool | None = None):
    with _db() as cur:
        sa, sb, rows, totals, counts, residual = _compare(cur, a, b, as_on_a, as_on_b, prior_tds_in_outstanding)
        return dict(a=sa, b=sb, same_import=(a == b), rows=rows, totals=totals, counts=counts, bridge_residual=residual,
                    bridge=[dict(key=k, label=BRIDGE_LABELS[k], value=totals[k]) for k in BRIDGE])


@router.get("/compare/lines")
def compare_lines(a: int, b: int, account_id: int, as_on_a: dt.date | None = None, as_on_b: dt.date | None = None, include_unchanged: bool = False):
    """Every bill line of one account that moved between the two sides."""
    with _db() as cur:
        sa, sb = _side(cur, a, as_on_a), _side(cur, b, as_on_b)
        cur.execute("select account_id, display_name, account_key from account where account_id = %s", (account_id,))
        acct = cur.fetchone()
        if not acct:
            raise HTTPException(404, "account not found")
        cur.execute("""select * from fn_dues_compare_lines(%s, %s, %s, %s) where account_id = %s
                       order by (category = 'UNCHANGED'), abs(change) desc, bill_date""", (a, sa["as_on"], b, sb["as_on"], account_id))
        lines = [r for r in cur.fetchall() if include_unchanged or r["category"] != "UNCHANGED"]
        return dict(account=acct, a=sa, b=sb, lines=lines)


@router.get("/compare.xlsx")
def compare_export(a: int, b: int, as_on_a: dt.date | None = None, as_on_b: dt.date | None = None, prior_tds_in_outstanding: bool | None = None):
    with _db() as cur:
        sa, sb, rows, totals, counts, residual = _compare(cur, a, b, as_on_a, as_on_b, prior_tds_in_outstanding)
        cur.execute("""select ac.display_name as account, l.* from fn_dues_compare_lines(%s, %s, %s, %s) l join account ac using (account_id)
                       where l.category <> 'UNCHANGED' order by ac.display_name, abs(l.change) desc""", (a, sa["as_on"], b, sb["as_on"]))
        lines = cur.fetchall()
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    title = wb.add_format({"bold": True, "font_size": 13}); head = wb.add_format({"bold": True, "text_wrap": True, "valign": "top", "border": 1, "bg_color": "#DDEBF7"})
    money = wb.add_format({"num_format": "#,##0.00", "border": 1}); cell = wb.add_format({"border": 1}); datef = wb.add_format({"num_format": "dd-mmm-yyyy", "border": 1})
    tot = wb.add_format({"num_format": "#,##0.00", "bold": True, "border": 1, "top": 2})
    ws = wb.add_worksheet("Compare")
    ws.write(0, 0, f"Dues compare: {sa['source_file']} as on {sa['as_on']:%d-%b-%Y}  ->  {sb['source_file']} as on {sb['as_on']:%d-%b-%Y}", title)
    ws.write(1, 0, "Closing = opening + new bills + payments and credits + upward changes + dropped bills + TDS rule + advance. Each account's columns add up exactly.")
    cols = [("Account", "account"), ("Status", "status"), ("Outstanding (A)", "total_a"), ("New bills", "new_bills"), ("Payments and credits", "collections"),
            ("Upward changes", "increases"), ("Dropped bills", "dropped"), ("TDS rule", "tds_change"), ("Advance", "advance_change"), ("Outstanding (B)", "total_b"),
            ("Change", "change"), ("Interest incl. GST (A)", "interest_a"), ("Interest incl. GST (B)", "interest_b"), ("Interest change", "interest_change"),
            ("TDS not in 26AS (A)", "tds_out_a"), ("TDS not in 26AS (B)", "tds_out_b"), ("Open bills (A)", "open_bills_a"), ("Open bills (B)", "open_bills_b")]
    for c, (h, _k) in enumerate(cols):
        ws.write(3, c, h, head)
    for i, r in enumerate(rows, start=4):
        for c, (_h, k) in enumerate(cols):
            v = r[k]
            ws.write(i, c, v, cell) if k in ("account", "status") else ws.write_number(i, c, float(v or 0), money)
    n = len(rows)
    ws.write(4 + n, 0, "TOTAL", head)
    for c, (_h, k) in enumerate(cols):
        if k not in ("account", "status"):
            col = xlsxwriter.utility.xl_col_to_name(c)
            ws.write_formula(4 + n, c, f"=SUM({col}5:{col}{4 + n})", tot, totals[k] if k in totals else 0)
    ws.set_column(0, 0, 46); ws.set_column(1, 1, 10); ws.set_column(2, 17, 17); ws.freeze_panes(4, 1)
    w2 = wb.add_worksheet("Changed bills")
    lcols = [("Account", "account"), ("Type", "kind"), ("Bill no.", "bill_no"), ("Bill date", "bill_date"), ("Due date", "due_date"), ("Bill amount", "bill_amount"),
             ("Outstanding (A)", "os_a"), ("Outstanding (B)", "os_b"), ("Change", "change"), ("What happened", "category"), ("Delay days (A)", "delay_days_a"),
             ("Delay days (B)", "delay_days_b"), ("Interest incl. GST (A)", "interest_a"), ("Interest incl. GST (B)", "interest_b")]
    for c, (h, _k) in enumerate(lcols):
        w2.write(0, c, h, head)
    for i, r in enumerate(lines, start=1):
        for c, (_h, k) in enumerate(lcols):
            v = r[k]
            if isinstance(v, dt.date):
                w2.write_datetime(i, c, dt.datetime.combine(v, dt.time()), datef)
            elif v is None:
                w2.write_blank(i, c, None, cell)
            elif k in ("bill_amount", "os_a", "os_b", "change", "interest_a", "interest_b"):
                w2.write_number(i, c, float(v), money)
            else:
                w2.write(i, c, v, cell)
    w2.set_column(0, 0, 44); w2.set_column(1, 13, 16); w2.freeze_panes(1, 1)
    wb.close()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="dues_compare_{sa["as_on"]:%Y-%m-%d}_to_{sb["as_on"]:%Y-%m-%d}.xlsx"'})
