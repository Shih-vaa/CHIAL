"""Invoice check: is every invoice in the register in its party's ledger, at the same amount?

The register's own check ('Invoice available in workbook?') only searches one sheet (Zenith). This one looks in every
party ledger of the chosen dues import, matching on bill number and comparing amounts, and also lists ledger bills the
register does not contain.
"""
from __future__ import annotations

import datetime as dt
import io

import xlsxwriter
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/api/batches/{batch_id}")

ATTENTION = ("AMOUNT DIFFERS", "WRONG PARTY", "NOT IN LEDGER")
STATUS_HELP = {
    "MATCH": "In the party's ledger and the amount agrees",
    "AMOUNT DIFFERS": "In the party's ledger, but the ledger lines add up to a different amount",
    "WRONG PARTY": "Found only in the ledger of a different company",
    "NOT IN LEDGER": "The party has a ledger, but this bill is not in any ledger",
    "PARTY HAS NO LEDGER": "The party has no ledger in this workbook, so there is nothing to check against",
    "COUNTER SALE": "Cash and carry sales are not listed bill by bill in party ledgers",
    "CREDIT NOTE": "Credit notes are not listed by number in party ledgers; not checked",
}


def _db():
    from . import main  # resolved at call time so tests can point main.DSN at another database
    return main.db()


def _batch(cur, batch_id: int):
    cur.execute("select batch_id, kind, source_file, as_on_excel from import_batch where batch_id = %s", (batch_id,))
    b = cur.fetchone()
    if not b:
        raise HTTPException(404, f"import {batch_id} not found")
    if b["kind"] != "dues":
        raise HTTPException(400, f"import {batch_id} is not a dues workbook")
    return b


def _check(cur, batch_id: int, as_on: dt.date | None):
    b = _batch(cur, batch_id)
    d = as_on or b["as_on_excel"] or dt.date.today()
    cur.execute("select * from fn_invoice_recon(%s, %s)", (batch_id, d))
    rows = cur.fetchall()
    cur.execute("select * from fn_ledger_not_in_register(%s, %s)", (batch_id, d))
    ledger_only = cur.fetchall()
    cur.execute("select min(invoice_date) lo, max(invoice_date) hi, count(*) n from invoice")
    reg = cur.fetchone()
    return b, d, rows, ledger_only, reg


def _summaries(rows):
    by_status: dict = {}
    by_type: dict = {}
    for r in rows:
        s = by_status.setdefault(r["status"], dict(status=r["status"], invoices=0, total=0.0))
        s["invoices"] += 1
        s["total"] += float(r["total"] or 0)
        t = by_type.setdefault(r["invoice_type"] or "(none)", dict(invoice_type=r["invoice_type"] or "(none)", invoices=0, total=0.0))
        t["invoices"] += 1
        t["total"] += float(r["total"] or 0)
        t[r["status"]] = t.get(r["status"], 0) + 1
    order = ["MATCH", "AMOUNT DIFFERS", "WRONG PARTY", "NOT IN LEDGER", "PARTY HAS NO LEDGER", "COUNTER SALE", "CREDIT NOTE"]
    statuses = sorted(by_status.values(), key=lambda s: order.index(s["status"]) if s["status"] in order else 99)
    for s in statuses:
        s["help"] = STATUS_HELP.get(s["status"], "")
    return statuses, sorted(by_type.values(), key=lambda t: -t["invoices"])


def _by_party(rows):
    out: dict = {}
    for r in rows:
        if r["status"] not in ATTENTION:
            continue
        p = out.setdefault(r["party"] or "(unknown party)", dict(party=r["party"] or "(unknown party)", not_in_ledger=0, not_in_ledger_total=0.0, differs=0, differs_total=0.0, wrong_party=0))
        if r["status"] == "NOT IN LEDGER":
            p["not_in_ledger"] += 1
            p["not_in_ledger_total"] += float(r["total"] or 0)
        elif r["status"] == "AMOUNT DIFFERS":
            p["differs"] += 1
            p["differs_total"] += abs(float(r["diff"] or 0))
        else:
            p["wrong_party"] += 1
    return sorted(out.values(), key=lambda p: -(p["not_in_ledger_total"] + p["differs_total"]))


@router.get("/invoice-check")
def invoice_check(batch_id: int, as_on: dt.date | None = None):
    with _db() as cur:
        b, d, rows, ledger_only, reg = _check(cur, batch_id, as_on)
        statuses, by_type = _summaries(rows)
        excel_yes = sum(1 for r in rows if (r["excel_check"] or 0) > 0)
        matched = next((s["invoices"] for s in statuses if s["status"] == "MATCH"), 0)
        return dict(batch=b, as_on=d, register=dict(first=reg["lo"], last=reg["hi"], invoices=reg["n"], checked=len(rows)),
                    excel_check=dict(says_available=excel_yes, app_matches=matched,
                                     note="The register's own check searches only the Zenith sheet, so it can confirm very few invoices."),
                    statuses=statuses, by_type=by_type, by_party=_by_party(rows), rows=rows, ledger_only=ledger_only)


@router.get("/invoice-check.xlsx")
def invoice_check_export(batch_id: int, as_on: dt.date | None = None):
    with _db() as cur:
        b, d, rows, ledger_only, reg = _check(cur, batch_id, as_on)
    statuses, by_type = _summaries(rows)
    parties = _by_party(rows)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    title = wb.add_format({"bold": True, "font_size": 13}); head = wb.add_format({"bold": True, "text_wrap": True, "valign": "top", "border": 1, "bg_color": "#DDEBF7"})
    money = wb.add_format({"num_format": "#,##0.00"}); datef = wb.add_format({"num_format": "dd-mmm-yyyy"}); wrap = wb.add_format({"text_wrap": True, "valign": "top"})

    def table(ws, cols, data, widths):
        for c, (h, _k) in enumerate(cols):
            ws.write(0, c, h, head)
        for i, r in enumerate(data, start=1):
            for c, (_h, k) in enumerate(cols):
                v = r.get(k)
                if isinstance(v, dt.date):
                    ws.write_datetime(i, c, dt.datetime.combine(v, dt.time()), datef)
                elif isinstance(v, (int, float)) or hasattr(v, "as_tuple"):
                    ws.write_number(i, c, float(v), money)
                elif v is not None:
                    ws.write(i, c, v)
        for c, w in enumerate(widths):
            ws.set_column(c, c, w)
        ws.freeze_panes(1, 1)
        ws.autofilter(0, 0, max(len(data), 1), len(cols) - 1)

    ws = wb.add_worksheet("Summary")
    ws.set_column(0, 0, 26); ws.set_column(1, 2, 16); ws.set_column(3, 3, 100)
    ws.write(0, 0, f"Invoice check: {b['source_file']}, invoices dated up to {d:%d-%b-%Y}", title)
    ws.write(1, 0, f"Register: {reg['n']} invoices, {reg['lo']:%d-%b-%Y} to {reg['hi']:%d-%b-%Y}. Each is looked up by bill number in every party ledger of this import and the amounts are compared.", wrap)
    for c, h in enumerate(["Result", "Invoices", "Value (Rs)", "What it means"]):
        ws.write(3, c, h, head)
    for i, s in enumerate(statuses, start=4):
        ws.write(i, 0, s["status"]); ws.write_number(i, 1, s["invoices"]); ws.write_number(i, 2, s["total"], money); ws.write(i, 3, s["help"])
    excel_yes = sum(1 for r in rows if (r["excel_check"] or 0) > 0)
    ws.write(5 + len(statuses), 0, f"The register's own 'available in workbook' check confirms {excel_yes} invoices (it only searches the Zenith sheet).", wrap)

    attention = [r for r in rows if r["status"] in ATTENTION]
    cols = [("Invoice no.", "invoice_no"), ("Result", "status"), ("Party", "party"), ("Type", "invoice_type"), ("Invoice date", "invoice_date"), ("Invoice total", "total"),
            ("Ledger", "ledger_account"), ("Ledger amount", "ledger_amount"), ("Difference", "diff"), ("Ledger lines", "ledger_lines"), ("Note", "note")]
    table(wb.add_worksheet("Needs attention"), cols, attention, [18, 16, 36, 20, 13, 16, 34, 16, 16, 10, 70])
    table(wb.add_worksheet("By party"), [("Party", "party"), ("Not in ledger (invoices)", "not_in_ledger"), ("Not in ledger (value)", "not_in_ledger_total"),
                                         ("Amount differs (invoices)", "differs"), ("Amount differs (total gap)", "differs_total"), ("Wrong party", "wrong_party")],
          parties, [44, 14, 18, 14, 18, 12])
    table(wb.add_worksheet("Ledger bills not in register"), [("Ledger", "account"), ("Bill no.", "bill_no"), ("Bill date", "bill_date"), ("Due date", "due_date"),
                                                              ("Amount", "bill_amount"), ("Sheet", "sheet"), ("Row", "row_no")], ledger_only, [40, 18, 13, 13, 16, 26, 8])
    table(wb.add_worksheet("All invoices"), cols, rows, [18, 16, 36, 20, 13, 16, 34, 16, 16, 10, 70])
    wb.close()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="invoice_check_{d:%Y-%m-%d}.xlsx"'})
