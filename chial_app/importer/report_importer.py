"""Read the 'TOTAL OUTSTANDING (Update)' sheet: Excel's own report figures plus its typed-only inputs
(SD by type, BG details, monthly billing, remarks, facility), and the Party Master / All Invoice sheets."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .xlsheet import SheetData, to_date, to_num, is_formula, norm_label, norm_name, col_idx

REPORT_SHEET = "TOTAL OUTSTANDING (Update)"
_XREF = re.compile(r"^=\s*\+?\s*(?:'((?:[^']|'')+)'|([A-Za-z0-9_.]+))!\$?([A-Z]{1,2})\$?(\d+)")

# report columns (by header text, resolved at parse time)
SD_COLS = {  # normalised header prefix -> sd_type
    "sd-cash-space": "SPACE",
    "sd-cash-electricity": "ELECTRICITY",
    "sd-cash- (udf)": "UDF",
    "sd-cash-(cargo": "CARGO",
    "sd-cash- (night": "NIGHT_PARKING",
    "sd- in the form of - bank guarantee": "BG",
}


def parse_xref(formula) -> tuple[str, str, int] | None:
    if not is_formula(formula):
        return None
    m = _XREF.match(formula)
    if not m:
        return None
    sheet = (m.group(1) or m.group(2)).replace("''", "'")
    return sheet, m.group(3), int(m.group(4))


@dataclass
class ReportRow:
    row: int
    section: str                       # MAIN | COURT
    sno: object
    name: str | None
    facility: str | None
    ref_sheet: str | None
    ref_cells: dict                    # {'os': ('B',370), 'interest': ..., 'tds': ...}
    figures: dict                      # metric -> value (cached)
    formulas: dict
    sd: list                           # [(sd_type, amount, formula, ref)]
    bg: dict | None
    monthly_billing: float | None
    remarks: str | None
    as_on: object = None


def _header_map(sh: SheetData, hrow: int) -> dict[int, str]:
    out = {}
    for c in range(1, sh.max_col + 1):
        v = sh.val(hrow, c)
        if isinstance(v, str) and v.strip():
            out[c] = norm_label(v)
    return out


FIG_BY_HEADER = {
    "total outstanding bills": "total_outstanding", "outstanding": "total_outstanding",
    "provisional interest on delay payment (including gst)": "interest_incl_gst",
    "o/s + provisional interest payment total (a+b)": "os_plus_interest",
    "total of tds outstanding (not showing in 26as)": "tds_outstanding",
    "total sd (provisional)": "total_sd",
    "sd v/s outstanding (%)": "os_to_sd_ratio",
    "not due": "age_not_due", "6 months": "age_6m", "6 months - 1 year": "age_6m_1y",
    "1 - 2 years": "age_1_2y", "2 - 3 years": "age_2_3y", "3 years": "age_3y",
    "monthly billing": "monthly_billing", "yearly billing": "yearly_billing",
}


def parse_report(sh: SheetData) -> list[ReportRow]:
    rows: list[ReportRow] = []
    hdr_main = next((r for r in range(1, 12) if norm_label(sh.val(r, 1)) == "s.no."), 3)
    hm = _header_map(sh, hdr_main)
    by = {v: c for c, v in hm.items()}
    sd_cols = {c: t for c, h in hm.items() for p, t in SD_COLS.items() if h.startswith(p)}
    colmap = {c: FIG_BY_HEADER[h] for c, h in hm.items() if h in FIG_BY_HEADER}
    bg_cols = {k: next((c for c, h in hm.items() if h.startswith(p)), None)
               for k, p in (("date", "bg date"), ("bank", "bank name"), ("valid", "valid upto"), ("claim", "claim date"))}
    asof_col = next((c for c, h in hm.items() if h.startswith("interest on delay payment bill raised")), None)
    rem_col = by.get("remarks")
    fac_col = by.get("facility")
    name_col = by.get("name of the party", 2)

    def read(r, section, cmap, sdc, bgc, asc):
        sno = sh.val(r, 1)
        name = sh.val(r, name_col)
        fac = sh.val(r, fac_col) if fac_col else None
        figs, forms = {}, {}
        for c, m in cmap.items():
            v = to_num(sh.val(r, c))
            if v is not None:
                figs[m] = v
            if is_formula(sh.raw(r, c)):
                forms[m] = sh.raw(r, c)
        refs = {}
        for key, m in (("os", "total_outstanding"), ("interest", "interest_incl_gst"), ("tds", "tds_outstanding")):
            c = next((c for c, mm in cmap.items() if mm == m), None)
            x = parse_xref(sh.raw(r, c)) if c else None
            if x:
                refs[key] = x
        ref_sheet = refs.get("os", (None,))[0]
        sd = []
        for c, t in sdc.items():
            v = to_num(sh.val(r, c))
            if v:
                sd.append((t, v, sh.raw(r, c) if is_formula(sh.raw(r, c)) else None, f"{REPORT_SHEET}!{sh.addr(r, c)}"))
        bg = None
        if bgc and any(bgc.get(k) and sh.val(r, bgc[k]) not in (None, "") for k in bgc):
            bg = dict(bg_date=to_date(sh.val(r, bgc["date"]))[0] if bgc.get("date") else None,
                      bank=sh.val(r, bgc["bank"]) if bgc.get("bank") else None,
                      valid_upto=to_date(sh.val(r, bgc["valid"]))[0] if bgc.get("valid") else None,
                      claim_upto=to_date(sh.val(r, bgc["claim"]))[0] if bgc.get("claim") else None,
                      src_ref=f"{REPORT_SHEET}!row {r}")
        remarks = sh.val(r, rem_col) if rem_col else None
        rr = ReportRow(row=r, section=section, sno=sno, name=str(name).strip() if name else None,
                       facility=str(fac).strip() if fac else None, ref_sheet=ref_sheet,
                       ref_cells={k: (v[1], v[2]) for k, v in refs.items()}, figures=figs, formulas=forms, sd=sd, bg=bg,
                       monthly_billing=figs.get("monthly_billing"),
                       remarks=str(remarks).strip() if remarks not in (None, "") else None,
                       as_on=to_date(sh.val(r, asc))[0] if asc else None)
        return rr

    r = hdr_main + 1
    while r <= sh.max_row:
        a, b = sh.val(r, 1), norm_label(sh.val(r, name_col))
        if b.startswith("total outstanding") and a is None:
            break
        if isinstance(a, (int, float)):
            rows.append(read(r, "MAIN", colmap, sd_cols, bg_cols, asof_col))
        r += 1
    # court-case block
    court_hdr = next((r for r in range(r, sh.max_row + 1) if norm_label(sh.val(r, 1)) == "court case"), None)
    if court_hdr:
        h2 = next((r for r in range(court_hdr + 1, court_hdr + 4) if norm_label(sh.val(r, 1)) == "s.no."), None)
        if h2:
            hm2 = _header_map(sh, h2)
            cmap2 = {c: FIG_BY_HEADER[h] for c, h in hm2.items() if h in FIG_BY_HEADER}
            sd2 = {}
            for c, h in hm2.items():
                if h.startswith("sd-cash"):
                    sd2[c] = "SPACE"
                elif h.startswith("sd-bg"):
                    sd2[c] = "BG"
            rr = h2 + 1
            while rr <= sh.max_row and isinstance(sh.val(rr, 1), (int, float)):
                rows.append(read(rr, "COURT", cmap2, sd2, {}, None))
                rr += 1
    return rows


# ------------------------------------------------------------------ Party Master

PARTY_FIELDS = {
    "party code": "party_code", "party legal name": "legal_name", "party legal address": "address", "gst": "gstin",
    "pan": "pan", "tan": "tan", "state": "state", "city": "city", "pincode": "pincode", "party status": "status",
    "contact name": "contact_name", "contact phone": "contact_phone", "contact email": "contact_email", "party name": "party_name",
}


def parse_party_master(sh: SheetData) -> list[dict]:
    hdr = {c: PARTY_FIELDS[norm_label(sh.val(1, c))] for c in range(1, sh.max_col + 1) if norm_label(sh.val(1, c)) in PARTY_FIELDS}
    out = []
    for r in range(2, sh.max_row + 1):
        rec = {k: sh.val(r, c) for c, k in hdr.items()}
        if not rec.get("party_code"):
            continue
        for k in ("gstin", "pan", "tan", "state", "city", "pincode", "status", "contact_name", "contact_email", "legal_name", "party_name", "address", "party_code"):
            if rec.get(k) is not None:
                rec[k] = str(rec[k]).strip() or None
        ph = rec.get("contact_phone")
        if isinstance(ph, float):  # phones stored as numbers, e.g. 8.6996e+009 (precision already lost in the file)
            rec["contact_phone"] = str(int(ph))
            rec["phone_lossy"] = True
        elif ph is not None:
            rec["contact_phone"] = str(ph).strip()
        rec["placeholder_ids"] = bool(re.search(r"AAAAA\d{4}A", f"{rec.get('gstin') or ''}{rec.get('pan') or ''}"))
        rec["row"] = r
        out.append(rec)
    return out


# ------------------------------------------------------------------ All Invoice

INV_FIELDS = {
    "party details": "party_name_raw", "type of invoice": "invoice_type", "invoice no.": "invoice_no",
    "invoice availabe in workbook or not available": "excel_check", "invoice available in workbook or not available": "excel_check",
    "invoice date": "invoice_date", "period": "period", "due date": "due_date", "invoice status": "status",
    "invoice amount(₹)": "amount", "cgst (₹)": "cgst", "sgst (₹)": "sgst", "igst (₹)": "igst", "tcs (₹)": "tcs", "total (₹)": "total",
}


def parse_invoices(sh: SheetData) -> list[dict]:
    hdr = {c: INV_FIELDS[norm_label(sh.val(1, c))] for c in range(1, sh.max_col + 1) if norm_label(sh.val(1, c)) in INV_FIELDS}
    out = []
    for r in range(2, sh.max_row + 1):
        rec = {k: sh.val(r, c) for c, k in hdr.items()}
        if not rec.get("invoice_no"):
            continue
        rec["invoice_no"] = str(rec["invoice_no"]).strip()
        for k in ("invoice_date", "due_date"):
            rec[k] = to_date(rec.get(k))[0]
        for k in ("amount", "cgst", "sgst", "igst", "tcs", "total", "excel_check"):
            rec[k] = to_num(rec.get(k))
        rec["row"] = r
        out.append(rec)
    return out
