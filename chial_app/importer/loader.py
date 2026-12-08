"""Load a parsed dues workbook into PostgreSQL as one new import batch.

Masters are upserted by stable keys (party_code, account_key, invoice_no); facts always go in a NEW batch.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import psycopg2
from psycopg2.extras import Json, execute_values

from .dues_importer import parse_ledger
from .report_importer import REPORT_SHEET, parse_invoices, parse_party_master, parse_report
from .xlsheet import file_sha256, load_sheets, norm_name, to_date, to_num

SCHEMA_SQL = Path(__file__).resolve().parents[1] / "db" / "schema.sql"
NON_LEDGER = {REPORT_SHEET, "Party Master", "All Invoice "}
LEDGER_SKIP = {"Zenith"} - set()  # Zenith is a ledger like any other; kept in the set only to make a skip easy

SUMMARY_METRICS = {  # ledger summary key -> xl_figure metric
    "os_prior": "ledger.os_prior", "tds_due_prior": "ledger.tds_due_prior", "bills_current": "ledger.bills_current",
    "net_pay_current": "ledger.net_pay_current", "tds_booked_current": "ledger.tds_booked_current",
    "realisation_current": "ledger.realisation_current", "advance": "ledger.advance",
    "total_outstanding": "ledger.total_outstanding", "tds_outstanding": "ledger.tds_outstanding",
    "interest_total": "ledger.interest_total", "grand_total": "ledger.grand_total",
}


def connect(dsn: str):
    conn = psycopg2.connect(dsn)
    conn.autocommit = False
    with conn.cursor() as cur:
        cur.execute("create schema if not exists chial; set search_path = chial, public;")
    return conn


def ensure_schema(conn, force=False):
    with conn.cursor() as cur:
        cur.execute("select to_regclass('chial.import_batch') is not null and to_regclass('chial.mis_snapshot') is not null")
        exists = cur.fetchone()[0]
        if force or not exists:
            cur.execute(SCHEMA_SQL.read_text())
    conn.commit()


def _issue_row(batch_id, account_id, i):
    return (batch_id, account_id, i.get("sheet"), i.get("row"), i.get("col"), i["code"], i.get("severity", "warn"),
            (i.get("message") or "")[:500], Json(_jsonable(i.get("detail") or {})))


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    return o


def import_dues(path, dsn, note=None, progress=print):
    path = Path(path)
    sheets = load_sheets(path)
    progress(f"loaded {len(sheets)} visible sheets")
    ledgers = {n: parse_ledger(s) for n, s in sheets.items() if n not in NON_LEDGER}
    report = parse_report(sheets[REPORT_SHEET]) if REPORT_SHEET in sheets else []
    parties = parse_party_master(sheets["Party Master"]) if "Party Master" in sheets else []
    invoices = parse_invoices(sheets["All Invoice "]) if "All Invoice " in sheets else []
    progress(f"parsed {len(ledgers)} ledgers, {sum(len(l.lines) for l in ledgers.values())} lines, "
             f"{len(report)} report rows, {len(parties)} parties, {len(invoices)} invoices")

    conn = connect(dsn)
    ensure_schema(conn)
    cur = conn.cursor()

    # ---- policy seed
    cur.execute("""insert into interest_policy (code, name, base_rate, gst_rate, note)
                   values ('STD18', 'Standard: 18% p.a. simple + 18% GST on interest', 0.18, 0.18, 'Default. Per-line rates from the ledger override it.')
                   on conflict (code) do nothing""")
    cur.execute("select policy_id from interest_policy where code = 'STD18'")
    std_policy = cur.fetchone()[0]

    # ---- parties and aliases
    party_id = {}
    for p in parties:
        cur.execute("""insert into party (party_code, legal_name, address, gstin, pan, tan, state, city, pincode, status,
                                          contact_name, contact_phone, contact_email, placeholder_ids)
                       values (%(party_code)s, %(legal_name)s, %(address)s, %(gstin)s, %(pan)s, %(tan)s, %(state)s, %(city)s, %(pincode)s,
                               %(status)s, %(contact_name)s, %(contact_phone)s, %(contact_email)s, %(placeholder_ids)s)
                       on conflict (party_code) do update set legal_name = excluded.legal_name, address = excluded.address,
                           gstin = excluded.gstin, pan = excluded.pan, tan = excluded.tan, state = excluded.state, city = excluded.city,
                           pincode = excluded.pincode, status = excluded.status, contact_name = excluded.contact_name,
                           contact_phone = excluded.contact_phone, contact_email = excluded.contact_email,
                           placeholder_ids = excluded.placeholder_ids
                       returning party_id""", {k: p.get(k) for k in ("party_code", "legal_name", "address", "gstin", "pan", "tan", "state", "city",
                                                                    "pincode", "status", "contact_name", "contact_phone", "contact_email", "placeholder_ids")})
        pid = cur.fetchone()[0]
        party_id[p["party_code"]] = pid
        for nm in {p.get("legal_name"), p.get("party_name")}:
            if nm:
                cur.execute("insert into party_alias (party_id, alias_norm, source) values (%s, %s, 'party_master') on conflict (alias_norm) do nothing",
                            (pid, norm_name(nm)))

    # ---- batch
    as_on_candidates = [r.as_on for r in report if r.as_on] + [to_date(l.asondate_xl)[0] for l in ledgers.values() if l.asondate_xl]
    as_on_xl = max(set(as_on_candidates), key=as_on_candidates.count) if as_on_candidates else None
    cur.execute("""insert into import_batch (kind, source_file, file_sha256, as_on_excel, note) values ('dues', %s, %s, %s, %s) returning batch_id""",
                (path.name, file_sha256(path), as_on_xl, note))
    batch_id = cur.fetchone()[0]

    # ---- accounts. A sheet read by several report rows (Three Vee + its court-case block) is split by summary-cell position.
    refs_by_sheet: dict[str, list] = {}
    unmapped = []
    for rr in report:
        if rr.ref_sheet and rr.ref_sheet in ledgers and "os" in rr.ref_cells:
            refs_by_sheet.setdefault(rr.ref_sheet, []).append(rr)
        else:
            unmapped.append(rr)
    for v in refs_by_sheet.values():
        v.sort(key=lambda rr: rr.ref_cells["os"][1])

    account_of_report: dict[int, int] = {}     # report row -> account_id
    account_key_of_ref: dict[str, list] = {}   # sheet -> [(os_row, account_id)]
    all_accounts: dict[str, int] = {}

    def upsert_account(key, display, facility, party_code):
        pid = party_id.get(party_code)
        cur.execute("""insert into account (account_key, party_id, display_name, facility, policy_id)
                       values (%s, %s, %s, %s, %s)
                       on conflict (account_key) do update set display_name = excluded.display_name,
                            facility = coalesce(excluded.facility, account.facility), party_id = coalesce(excluded.party_id, account.party_id)
                       returning account_id""", (key, pid, display, facility, std_policy))
        return cur.fetchone()[0]

    for rr in unmapped:
        # a report row that reads no ledger we imported (a hidden ledger, or a conditional formula): keep it, with Excel's typed figures
        key = f"{REPORT_SHEET}!row {rr.row}"
        aid = upsert_account(key, rr.name or key, rr.facility, None)
        all_accounts[key] = aid
        account_of_report[rr.row] = aid

    for sheet, led in ledgers.items():
        refs = refs_by_sheet.get(sheet, [])
        if not refs:
            aid = upsert_account(sheet, led.party_name or sheet, None, led.party_code)
            all_accounts[sheet] = aid
            account_key_of_ref[sheet] = [(10 ** 9, aid)]
            continue
        lst = []
        for i, rr in enumerate(refs):
            key = sheet if i == 0 else f"{sheet} ({'COURT CASE' if rr.section == 'COURT' else 'SECTION ' + str(i + 1)})"
            aid = upsert_account(key, rr.name or led.party_name or sheet, rr.facility, led.party_code)
            all_accounts[key] = aid
            account_of_report[rr.row] = aid
            lst.append((rr.ref_cells["os"][1], aid))
        account_key_of_ref[sheet] = lst

    def account_for(sheet, row):
        for os_row, aid in account_key_of_ref[sheet]:
            if row <= os_row:
                return aid
        return account_key_of_ref[sheet][-1][1]

    # ---- bill lines
    cols = ["batch_id", "account_id", "sheet", "row_no", "block_no", "header_row", "fy_label", "kind", "bill_no", "bill_date", "period",
            "due_date", "real_date", "real_note", "bill_amount", "realised_amount", "manual_adj", "net_payment", "tds_booked", "tds_26as",
            "tds_tracked", "tds_due_override", "rate", "rate_rule", "facility", "remarks", "outstanding_xl", "realisation_xl", "days_xl",
            "ageing_xl", "interest_xl", "interest_total_xl", "flags", "raw_cells", "superseded_by_row", "interest_override"]
    batch_rows = []
    per_account_lines: dict[int, int] = {}
    for sheet, led in ledgers.items():
        for ln in led.lines:
            aid = account_for(sheet, ln["row"])
            ln["_account_id"] = aid
            per_account_lines[aid] = per_account_lines.get(aid, 0) + 1
            batch_rows.append((batch_id, aid, sheet, ln["row"], ln["block_no"], ln["header_row"], ln["fy_label"], ln["kind"], ln["bill_no"],
                               ln["bill_date"], ln["period"], ln["due_date"], ln["real_date"], ln["real_note"], ln["bill_amount"],
                               ln["realised_amount"], ln["manual_adj"], ln["net_payment"], ln["tds_booked"], ln["tds_26as"], ln["tds_tracked"],
                               ln["tds_due_override"], ln["rate"], Json(ln["rate_rule"]) if ln["rate_rule"] else None, ln["facility"],
                               ln["remarks"], ln["outstanding_xl"], ln["realisation_xl"], ln["days_xl"], ln["ageing_xl"], ln["interest_xl"],
                               ln["interest_total_xl"], ln["flags"], Json(_jsonable(ln["raw_cells"])), ln.get("superseded_by_row"), ln.get("interest_override")))
    execute_values(cur, f"insert into bill_line ({', '.join(cols)}) values %s", batch_rows, page_size=2000)

    # ---- Excel figures (reconciliation only) + typed inputs
    figs, inputs, sds, bgs = [], {}, [], []
    for rr in report:
        aid = account_of_report.get(rr.row)
        if not aid:
            continue
        for metric, v in rr.figures.items():
            figs.append((batch_id, aid, f"report.{metric}", v, None, f"{REPORT_SHEET}!row {rr.row}", rr.formulas.get(metric)))
        for t, amt, f, ref in rr.sd:
            sds.append((batch_id, aid, t, amt, "REPORT", ref, f))
        if rr.bg:
            bm = next((a for t, a, *_ in rr.sd if t == "BG"), None)
            bgs.append((batch_id, aid, bm, rr.bg["bank"], rr.bg["bg_date"], rr.bg["valid_upto"], rr.bg["claim_upto"], rr.bg["src_ref"]))
        inputs[aid] = dict(report_row=rr.row, report_name=rr.name, facility=rr.facility, monthly_billing=rr.monthly_billing, remarks=rr.remarks,
                           section=rr.section)

    for sheet, led in ledgers.items():
        lst = account_key_of_ref[sheet]
        last_by_acct: dict[int, dict] = {}
        for key, entries in led.summary_all.items():
            for e in entries:
                aid = account_for(sheet, e["row"])
                last_by_acct.setdefault(aid, {})[key] = e
        for aid, d in last_by_acct.items():
            main_acct = lst[0][1] == aid
            for key, e in d.items():
                if key in SUMMARY_METRICS and main_acct:
                    v = to_num(e["value"])
                    figs.append((batch_id, aid, SUMMARY_METRICS[key], v, None, f"{sheet}!{e['col']}{e['row']}", e["formula"]))
            if main_acct:
                inp = inputs.setdefault(aid, {})
                g = lambda k: (d.get(k) or {}).get("value")  # noqa: E731
                inp.update(advance=to_num(g("advance")), nature_of_work=g("nature_of_work") if isinstance(g("nature_of_work"), str) else None,
                           agreement_period=str(g("agreement_period")) if g("agreement_period") is not None else None,
                           increment_date=to_date(g("increment_date"))[0], increment_pct=to_num(g("increment_pct")),
                           billing_start=to_date(g("billing_start"))[0], billing_end=to_date(g("billing_end"))[0])
                for key, t in (("sd_space_cash", "SPACE"), ("sd_elec_cash", "ELECTRICITY"), ("sd_space_bg", "BG")):
                    v = to_num(g(key))
                    if v:
                        sds.append((batch_id, aid, t, v, "LEDGER", f"{sheet}!B{d[key]['row']}", d[key]["formula"]))
        for b in led.blocks:
            aid = lst[0][1]
            for k, v in (b.get("xl_totals") or {}).items():
                if v is not None:
                    figs.append((batch_id, account_for(sheet, b["total_row"]), f"block{b['header_row']}.{k}", v, None, f"{sheet}!row {b['total_row']}", None))
    # de-duplicate figs on primary key (batch, account, metric): keep the last
    seen = {}
    for f in figs:
        seen[(f[1], f[2])] = f
    execute_values(cur, "insert into xl_figure (batch_id, account_id, metric, value, text_value, src_ref, formula) values %s", list(seen.values()))
    for aid, d in inputs.items():
        cur.execute("""insert into account_input (batch_id, account_id, report_row, report_name, facility, monthly_billing, remarks, advance,
                                                  nature_of_work, agreement_period, increment_date, increment_pct, billing_start, billing_end, section)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (batch_id, aid, d.get("report_row"), d.get("report_name"), d.get("facility"), d.get("monthly_billing"), d.get("remarks"),
                     d.get("advance"), d.get("nature_of_work"), d.get("agreement_period"), d.get("increment_date"), d.get("increment_pct"),
                     d.get("billing_start"), d.get("billing_end"), d.get("section") or "MAIN"))
    if sds:
        execute_values(cur, "insert into security_deposit (batch_id, account_id, sd_type, amount, source, src_ref, formula) values %s", sds)
    if bgs:
        execute_values(cur, "insert into bank_guarantee (batch_id, account_id, amount, bank, bg_date, valid_upto, claim_upto, src_ref) values %s", bgs)

    # ---- invoices (master by invoice_no; latest batch wins)
    cur.execute("select alias_norm, party_id from party_alias")
    alias = dict(cur.fetchall())
    inv_rows = []
    for iv in invoices:
        inv_rows.append((iv["invoice_no"], alias.get(norm_name(iv.get("party_name_raw"))), iv.get("party_name_raw"), iv.get("invoice_type"),
                         iv["invoice_date"], iv.get("period"), iv["due_date"], iv.get("status"), iv.get("amount"), iv.get("cgst"), iv.get("sgst"),
                         iv.get("igst"), iv.get("tcs"), iv.get("total"), iv.get("excel_check"), batch_id))
    if inv_rows:
        execute_values(cur, """insert into invoice (invoice_no, party_id, party_name_raw, invoice_type, invoice_date, period, due_date, status, amount,
                                                    cgst, sgst, igst, tcs, total, excel_check, last_batch_id) values %s
                               on conflict (invoice_no) do update set party_id = excluded.party_id, party_name_raw = excluded.party_name_raw,
                                 invoice_type = excluded.invoice_type, invoice_date = excluded.invoice_date, period = excluded.period,
                                 due_date = excluded.due_date, status = excluded.status, amount = excluded.amount, cgst = excluded.cgst,
                                 sgst = excluded.sgst, igst = excluded.igst, tcs = excluded.tcs, total = excluded.total, excel_check = excluded.excel_check,
                                 last_batch_id = excluded.last_batch_id""",
                       list({r[0]: r for r in inv_rows}.values()))

    # ---- reconciliation explanations: found from the sheets' own formulas
    expl = []
    for sheet, led in ledgers.items():
        sums: dict[tuple, list] = {}
        for ln in led.lines:
            if ln["kind"] not in ("BILL", "PAYMENT_ADJ") or ln.get("superseded_by_row"):
                continue
            os_ = ((ln["bill_amount"] or 0) if ln["kind"] == "BILL" else 0) - (ln["realised_amount"] or 0) + ln["manual_adj"]
            aid = ln["_account_id"]
            if ln["manual_adj"]:
                sums.setdefault((aid, "MANUAL_ADJUSTMENT"), []).append((ln["row"], ln["manual_adj"]))
            if "OUTSIDE_EXCEL_SUM_RANGE" in ln["flags"] and abs(os_) > 0.005:
                sums.setdefault((aid, "OUTSIDE_EXCEL_SUM_RANGE"), []).append((ln["row"], os_))
        tds_out = {}
        for ln in led.lines:
            if ln["kind"] == "TDS_ADJ" and "OUTSIDE_EXCEL_SUM_RANGE" in ln["flags"] and ln.get("tds_due_override"):
                tds_out.setdefault(ln["_account_id"], []).append((ln["row"], ln["tds_due_override"]))
        for aid, items in tds_out.items():
            expl.append((batch_id, aid, "tds_outstanding", "OUTSIDE_EXCEL_SUM_RANGE", sum(v for _r, v in items),
                         "TDS-not-received amounts typed on rows outside Excel's total range", Json({"rows": [r for r, _ in items]})))
        for (aid, code), items in sums.items():
            amt = sum(v for _r, v in items)
            if abs(amt) < 0.005:
                continue
            note = {"MANUAL_ADJUSTMENT": "hard-coded amount(s) inside the outstanding formula; Excel's roll-forward total ignores them",
                    "OUTSIDE_EXCEL_SUM_RANGE": "lines with an outstanding balance that Excel's SUM() total range does not cover"}[code]
            expl.append((batch_id, aid, "total_outstanding", code, amt, note, Json({"rows": [r for r, _ in items][:30]})))
        # roll-forward cells left empty while the ledger has current-year bills (e.g. SBI)
        keys = ("bills_current", "net_pay_current", "realisation_current")
        if led.lines and all((led.summary.get(k) or {}).get("value") is None for k in keys) and led.summary:
            aid = account_key_of_ref[sheet][0][1]
            cur.execute("select count(*) from bill_line where batch_id=%s and account_id=%s and fy_label is not null", (batch_id, aid))
            if cur.fetchone()[0]:
                expl.append((batch_id, aid, "total_outstanding", "ROLLFORWARD_CELLS_EMPTY", None, "the ledger's roll-forward block is empty, so Excel's total ignores the current-year bills", Json({})))
    for rr in unmapped:
        aid = account_of_report.get(rr.row)
        for metric in ("total_outstanding", "tds_outstanding", "interest_incl_gst"):
            v = rr.figures.get(metric)
            if aid and v:
                expl.append((batch_id, aid, metric, "LEDGER_NOT_IMPORTED", -v,
                             "Excel's report row reads a hidden ledger or a conditional cell; no bill lines were imported for it", Json({"report_row": rr.row})))
    if expl:
        # ROLLFORWARD_CELLS_EMPTY has no amount of its own: its effect is whatever remains of the difference (computed below)
        known = [e for e in expl if e[4] is not None]
        execute_values(cur, "insert into recon_explanation (batch_id, account_id, metric, code, effect, note, detail) values %s", known)
        pending = [e for e in expl if e[4] is None]
        for e in pending:
            cur.execute("""insert into recon_explanation (batch_id, account_id, metric, code, effect, note, detail)
                           select %s, %s, 'total_outstanding', %s,
                                  (select coalesce(sum(outstanding), 0) from fn_line_calc(%s, %s) c
                                    where c.account_id = %s and c.fy_kind = 'CURRENT'), %s, %s""",
                        (batch_id, e[1], e[3], batch_id, as_on_xl, e[1], e[5], e[6]))

    # ---- issues
    issues = []
    for sheet, led in ledgers.items():
        for i in led.issues:
            aid = account_for(sheet, i["row"]) if i.get("row") else account_key_of_ref[sheet][0][1]
            issues.append(_issue_row(batch_id, aid, i))
    for rr in unmapped:
        issues.append(_issue_row(batch_id, account_of_report.get(rr.row), dict(sheet=REPORT_SHEET, row=rr.row, code="REPORT_ROW_UNMAPPED", severity="warn",
                                 message=f"report row {rr.row} '{rr.name}' does not read an imported ledger (hidden sheet or conditional formula); "
                                         f"Excel shows {rr.figures.get('total_outstanding', 0):,.2f}, the app has no bill lines for it")))
    for rr in report:
        aid = account_of_report.get(rr.row)
        for m in ("age_not_due", "age_6m", "age_6m_1y", "age_1_2y", "age_2_3y", "age_3y"):
            f = rr.formulas.get(m)
            mm = re.search(r"SUMIF\(\s*'?([^'!]+)'?!", f or "")
            if aid and mm and mm.group(1) != rr.ref_sheet:
                issues.append(_issue_row(batch_id, aid, dict(sheet=REPORT_SHEET, row=rr.row, code="REPORT_AGEING_READS_WRONG_LEDGER", severity="warn",
                                                              message=f"ageing columns of '{rr.name}' read ledger '{mm.group(1)}' but its totals read '{rr.ref_sheet}'",
                                                              detail=dict(ageing_ledger=mm.group(1), totals_ledger=rr.ref_sheet))))
                break
    for p in parties:
        if p["placeholder_ids"]:
            issues.append(_issue_row(batch_id, None, dict(sheet="Party Master", row=p["row"], code="PARTY_PLACEHOLDER_ID", severity="info",
                                                          message=f"{p['party_code']} {p['legal_name']}: placeholder GST/PAN")))
    execute_values(cur, "insert into import_issue (batch_id, account_id, sheet, row_no, col, code, severity, message, detail) values %s", issues, page_size=2000)

    conn.commit()
    stats = dict(batch_id=batch_id, as_on_excel=as_on_xl, ledgers=len(ledgers), lines=len(batch_rows), accounts=len(all_accounts),
                 report_rows=len(report), unmapped_report_rows=len(unmapped), parties=len(parties), invoices=len(inv_rows), issues=len(issues))
    conn.close()
    return stats


def import_workbook(path, dsn, note=None, progress=print):
    """Recognise which workbook this is and import it as one new batch: dues ledgers, or the Commercial MIS contract sheets."""
    from .contracts_importer import find_header
    sheets = load_sheets(path)
    if "Party Master" in sheets or REPORT_SHEET in sheets:
        return dict(kind="dues", **import_dues(path, dsn, note=note, progress=progress))
    if any(find_header(sh) for sh in sheets.values()):
        from .contracts_loader import import_contracts
        return import_contracts(path, dsn, note=note, progress=progress)
    raise ValueError("this workbook is neither the Outstanding Dues workbook nor the Commercial MIS contract workbook")
