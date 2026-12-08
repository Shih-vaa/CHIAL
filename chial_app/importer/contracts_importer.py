"""Parse the Revenue Contract Details (Commercial MIS) workbook.

Three sheet layouts are handled by header label, never by position:
  * sectioned detail   ('Comm MIS July-26', 'Comm MIS MAR-25'): section header rows set the category
  * category-column    ('July 2025'): an unlabelled column before the licensee name holds the category
  * condensed summary  ('July 2026'): one licensee per row group, pasted totals, no rent breakdown

Rules (verified against the real file):
  * the header row is the one holding 'Name of the Licensee'; a 'Period' header is split into From / To on the next row
  * a licensee starts on a row with a name; later rows without a name are more space lines of the same licensee
  * 'Total' in the Location column marks a total row (never a space line); an unlabelled row whose rent is a formula over
    other rent cells is a total as well
  * rent is classified from its cell: area x rate formula, area x rate + fixed, trips x rate, fixed number, per-passenger text, other
  * SD / BG normally sit on the first row; several rows are summed and flagged; a 'Total' typed in the electricity column
    carries the contract's typed SD/BG total
"""
from __future__ import annotations

import ast
import datetime as dt
import re
from dataclasses import dataclass, field

from .xlsheet import SheetData, col_letter, is_formula, norm_label, norm_name, to_date, to_num

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
NIL = {"", "nil", "n/a", "na", "-", "–", "none"}
_REF = re.compile(r"^\$?([A-Z]{1,2})\$?(\d+)$")


@dataclass
class Snapshot:
    sheet: str
    kind: str = "DETAIL"                 # DETAIL | SUMMARY
    layout: str = "sectioned"            # sectioned | category_column | summary
    mis_month: dt.date | None = None
    title: str | None = None
    tab_hint: dt.date | None = None
    header_row: int = 0
    cols: dict = field(default_factory=dict)
    contracts: list = field(default_factory=list)
    section_totals: list = field(default_factory=list)
    issues: list = field(default_factory=list)


def _issue(snap: Snapshot, code, row=None, msg="", severity="warn", **detail):
    snap.issues.append(dict(sheet=snap.sheet, row=row, col=None, code=code, severity=severity, message=msg, detail=detail))


# ------------------------------------------------------------------ small helpers

def clean_text(v) -> str:
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def clean_category(v) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[()]", " ", str(v))).strip()


def parse_amount(v):
    """Number from a cell that may say 'NIL', '4,30,75,316/-' or hold a plain number. None for nil/blank."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if s.lower() in NIL:
        return None
    s = re.sub(r"(?i)\brs\.?|/-|₹", "", s).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def parse_month(text: str):
    m = re.search(r"month\s+of\s+([A-Za-z]+)[\s\-.]*(\d{2,4})", text or "", re.I)
    if not m:
        return None
    mon = MONTHS.get(m.group(1)[:3].lower())
    yr = int(m.group(2))
    if mon is None:
        return None
    return dt.date(yr + 2000 if yr < 100 else yr, mon, 1)


def tab_month(name: str):
    m = re.search(r"([A-Za-z]{3,9})[\s\-_]*(\d{2,4})", name or "")
    if not m or m.group(1)[:3].lower() not in MONTHS:
        return None
    yr = int(m.group(2))
    return dt.date(yr + 2000 if yr < 100 else yr, MONTHS[m.group(1)[:3].lower()], 1)


def _safe_eval(expr: str):
    """Evaluate a plain arithmetic expression (numbers and + - * / only)."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            return ev(n.operand) * (1 if isinstance(n.op, ast.UAdd) else -1)
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            a, b = ev(n.left), ev(n.right)
            return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b, ast.Div: a / b if b else 0.0}[type(n.op)]
        raise ValueError("not arithmetic")
    return ev(ast.parse(expr, mode="eval"))


def _split_terms(f: str):
    """Split an expression into additive top-level terms: [(sign, text)]."""
    terms, depth, cur, sign = [], 0, "", 1
    for i, ch in enumerate(f):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch in "+-" and depth == 0 and cur.strip(" ") != "":
            terms.append((sign, cur))
            cur, sign = "", (1 if ch == "+" else -1)
            continue
        if ch in "+-" and depth == 0 and cur == "":
            sign = sign * (1 if ch == "+" else -1)
            continue
        cur += ch
    if cur:
        terms.append((sign, cur))
    return terms


def _strip_parens(t: str) -> str:
    while t.startswith("(") and t.endswith(")"):
        depth = 0
        for i, ch in enumerate(t):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(t) - 1:
                return t
        t = t[1:-1]
    return t.lstrip("+")


def parse_cam(craw, cval, rent_col, area_col):
    """CAM cell -> (percent of rent, rate per sq m, typed amount). Formulas such as =+H7*10% or =E120*461."""
    if isinstance(craw, str) and craw.startswith("="):
        f = craw[1:].replace(" ", "")
        m = (re.fullmatch(r"\(?\+?\$?([A-Z]{1,2})\$?\d+\)?\*\(?\+?(\d*\.?\d+)(%?)\)?", f)
             or re.fullmatch(r"\(?\+?(\d*\.?\d+)(%?)\)?\*\(?\+?\$?([A-Z]{1,2})\$?\d+\)?", f))
        if m:
            g = m.groups()
            col, num, pct = (g[0], float(g[1]), g[2]) if re.fullmatch(r"[A-Z]{1,2}", g[0]) else (g[2], float(g[0]), g[1])
            if col == col_letter(rent_col):
                return (num / 100 if pct == "%" or num > 1 else num), None, None
            if area_col and col == col_letter(area_col):
                return None, num, None
        v = to_num(cval)
        return None, None, v if v is not None else 0.0
    if craw is None:
        return None, None, 0.0
    v = to_num(craw)
    return None, None, v if v is not None else 0.0


def parse_rent(sh: SheetData, r: int, rent_col: int, area_col: int, facility: str) -> dict:
    """Classify the rent cell. Inputs (area, rate, fixed part) are kept; the amount is derived by the SQL engine."""
    raw, val = sh.cells.get((r, rent_col), (None, None))
    out = dict(rent_basis="NONE", rate=None, rate_area=None, fixed_add=None, trips=None, per_pax_rate=None,
               rent_input=None, rent_xl=to_num(val), formula=None, flags=[])
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return out
    if isinstance(raw, (int, float)):
        out.update(rent_basis="FIXED", rent_input=float(raw))
        return out
    if not isinstance(raw, str):
        out["flags"].append("BAD_RENT_CELL")
        return out
    if not raw.startswith("="):
        m = re.match(r"^\s*([\d,]+(?:\.\d+)?)\s*\(\s*([\d.]+)\s*per\s*pax\s*\)", raw, re.I)
        if m:
            out.update(rent_basis="PER_PAX", rent_input=float(m.group(1).replace(",", "")), per_pax_rate=float(m.group(2)), rent_xl=float(m.group(1).replace(",", "")))
            return out
        n = parse_amount(raw)
        if n is not None:
            out.update(rent_basis="FIXED", rent_input=n)
            return out
        out["flags"].append("BAD_RENT_TEXT")
        return out

    out["formula"] = raw
    f = raw[1:].replace(" ", "")
    area_letter = col_letter(area_col) if area_col else None
    rate, rate_area, fixed, tot_val, area_terms = None, None, 0.0, 0.0, 0
    other_ref = False
    for sign, term in _split_terms(f):
        t = _strip_parens(term)
        refs = re.findall(r"\$?[A-Z]{1,2}\$?\d+", t)
        if not refs:
            try:
                v = _safe_eval(t) * sign
            except Exception:
                out["flags"].append("RENT_FORMULA_UNPARSED")
                other_ref = True
                continue
            fixed += v
            continue
        factors = re.split(r"([*/])", t)
        ref_factors = [x for x in factors[::2] if _REF.match(x)]
        if len(ref_factors) == 1 and _REF.match(ref_factors[0]).group(1) == area_letter and sign == 1:
            m = _REF.match(ref_factors[0])
            num = 1.0
            ok = True
            op = "*"
            for tok in factors:
                if tok in "*/" and tok:
                    op = tok
                    continue
                if _REF.match(tok):
                    op = "*"
                    continue
                try:
                    x = float(tok)
                except ValueError:
                    ok = False
                    break
                num = num * x if op == "*" else num / x
                op = "*"
            if ok:
                rate = (rate or 0.0) + num if area_terms else num
                area_terms += 1
                if int(m.group(2)) != r:
                    rate_area = to_num(sh.val(int(m.group(2)), area_col))
                    out["flags"].append("RENT_AREA_FROM_OTHER_ROW")
                continue
        other_ref = True
    if other_ref:
        out.update(rent_basis="FORMULA", rent_input=to_num(val))
        out["flags"].append("RENT_FORMULA_OTHER")
        return out
    if area_terms == 1:
        out.update(rent_basis="AREA_RATE", rate=rate, rate_area=rate_area, fixed_add=fixed or None)
        return out
    if area_terms == 0:
        nums = re.findall(r"[\d.]+", f)
        if "trip" in facility.lower() and len(nums) == 2 and "*" in f:
            out.update(rent_basis="PER_TRIP", trips=float(nums[0]), rate=float(nums[1]))
            return out
        out.update(rent_basis="EXPR", rent_input=to_num(val) if to_num(val) is not None else fixed)
        return out
    out.update(rent_basis="FORMULA", rent_input=to_num(val))
    out["flags"].append("RENT_FORMULA_OTHER")
    return out


def _dates_in(v):
    """All dates found in a period cell: real dates, 'dd.mm.yyyy', 'Deemed access 25.10.2023', '24-12-2023 to 23-12-2030'."""
    if isinstance(v, (dt.datetime, dt.date)):
        return [to_date(v)[0]]
    if not isinstance(v, str):
        return []
    out = []
    for m in re.finditer(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})(?!\d)", v):
        try:
            out.append(dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
        except ValueError:
            pass
    return out


# ------------------------------------------------------------------ sheet parsing

def find_header(sh: SheetData):
    for r in range(1, 12):
        if any(norm_label(sh.val(r, c)) == "name of the licensee" for c in range(1, sh.max_col + 1)):
            return r
    return None


def map_columns(sh: SheetData, h: int) -> dict:
    lab = lambda r, c: norm_label(sh.val(r, c))  # noqa: E731
    cols: dict = {}
    lic = [c for c in range(1, sh.max_col + 1) if lab(h, c) == "name of the licensee"]
    cols["licensee"] = lic[-1]
    cols["sno"] = next((c for c in range(1, cols["licensee"]) if lab(h, c).startswith("s.")), 1)
    if cols["licensee"] - cols["sno"] > 1:
        cols["category"] = cols["licensee"] - 1
    for c in range(1, sh.max_col + 1):
        l = lab(h, c)
        l2 = lab(h + 1, c)
        nospace = l.replace(" ", "")
        if l == "name of the facility": cols["facility"] = c
        elif l == "location": cols["location"] = c
        elif l.startswith("area in"): cols["area"] = c
        elif l == "period" and l2 == "from": cols["period_from"] = c; cols["period_to"] = c + 1
        elif l == "period from": cols["period_from"] = c
        elif l == "period to": cols["period_to"] = c
        elif l.startswith("license fee"):
            cols["incl"] = c if "+cam" in nospace else cols.get("incl")
            if "+cam" not in nospace: cols["rent"] = c
        elif l == "cam charges": cols["cam"] = c
        elif l == "total": cols["total"] = c
        elif l.startswith("gst"): cols["gst"] = c
        elif "sd for space in cash" in l: cols["sd_space"] = c
        elif "bg for space" in l: cols["bg_amt"] = c
        elif l.startswith("bg no"): cols["bg_no"] = c
        elif "bg valid" in l: cols["bg_valid"] = c
        elif "bg claim" in l: cols["bg_claim"] = c
        elif "sd for electricity" in l: cols["sd_elec"] = c
        elif l.startswith("total sd"): cols["sd_total"] = c
    cols = {k: v for k, v in cols.items() if v}
    return cols


def _text(sh, r, c):
    return clean_text(sh.val(r, c)) if c else ""


def parse_snapshot(sh: SheetData) -> Snapshot | None:
    h = find_header(sh)
    if h is None:
        return None
    snap = Snapshot(sheet=sh.name, header_row=h)
    cols = snap.cols = map_columns(sh, h)
    snap.kind = "DETAIL" if "rent" in cols else "SUMMARY"
    snap.layout = "summary" if snap.kind == "SUMMARY" else ("category_column" if "category" in cols else "sectioned")

    for r in range(1, h):
        for c in range(1, sh.max_col + 1):
            v = sh.val(r, c)
            if isinstance(v, str) and "month of" in v.lower():
                snap.title = clean_text(v)
                snap.mis_month = parse_month(v)
    snap.tab_hint = tab_month(sh.name)
    if snap.mis_month and snap.tab_hint and snap.tab_hint != snap.mis_month:
        _issue(snap, "TITLE_TAB_MISMATCH", msg=f"tab '{sh.name}' suggests {snap.tab_hint:%b %Y} but the title says {snap.mis_month:%B %Y}; the title is used",
               severity="warn", title_month=str(snap.mis_month), tab_month=str(snap.tab_hint))
    if not snap.mis_month:
        _issue(snap, "NO_MIS_MONTH", msg="title does not name a month", severity="warn")

    sno_c, lic_c = cols["sno"], cols["licensee"]
    fac_c, loc_c, area_c = cols.get("facility"), cols.get("location"), cols.get("area")
    rent_c = cols.get("rent")
    section = None
    cur = None
    other_cols = [c for k, c in cols.items() if k not in ("sno",)]

    has_subrow = any(norm_label(sh.val(h + 1, c)) in ("from", "to") for c in range(1, sh.max_col + 1))
    for r in range(h + (2 if has_subrow else 1), sh.max_row + 1):
        a = sh.val(r, sno_c)
        lic = _text(sh, r, lic_c)
        fac, loc = _text(sh, r, fac_c), _text(sh, r, loc_c)
        area = to_num(sh.val(r, area_c)) if area_c else None
        row_has = any(sh.has(r, c) for c in other_cols)
        if not sh.has(r, sno_c) and not row_has:
            continue
        # column-number row such as 1 | 2 | 3 ...
        if isinstance(a, (int, float)) and isinstance(sh.val(r, lic_c), (int, float)) and not lic.strip().isalpha():
            continue
        # section header: text in the first column and nothing else
        if isinstance(a, str) and a.strip() and not row_has:
            section = clean_category(a)
            cur = None
            continue

        rent_raw = sh.raw(r, rent_c) if rent_c else None
        is_total_label = loc.lower() == "total" or fac.lower() == "total"
        sd_elec_v = sh.val(r, cols["sd_elec"]) if "sd_elec" in cols else None
        sd_total_row = isinstance(sd_elec_v, str) and sd_elec_v.strip().lower() == "total"

        area_raw = sh.raw(r, area_c) if area_c else None
        sums_cells = lambda x: is_formula(x) and re.search(r"(SUM\(|\$?[A-Z]{1,2}\$?\d+\s*\+\s*\$?[A-Z]{1,2}\$?\d+)", str(x))  # noqa: E731
        if is_total_label or (not lic and not fac and not loc and (sums_cells(rent_raw) or sums_cells(area_raw))):
            tot = dict(row=r, area=area, rent=to_num(sh.val(r, rent_c)) if rent_c else None,
                       cam=to_num(sh.val(r, cols["cam"])) if "cam" in cols else None, rent_typed=bool(rent_c and sh.has(r, rent_c) and not is_formula(rent_raw)),
                       incl=to_num(sh.val(r, cols["incl"])) if "incl" in cols else None, formula=rent_raw if is_formula(rent_raw) else None)
            ref_src = rent_raw if is_formula(rent_raw) else (area_raw if is_formula(area_raw) else None)
            rows_ref = [int(x) for x in re.findall(r"[A-Z]{1,2}(\d+)", str(ref_src))] if ref_src else []
            inside = cur and rows_ref and all(cur["first_row"] <= x <= r for x in rows_ref)
            spans_before = cur is not None and rows_ref and min(rows_ref) < cur["first_row"]
            if cur is not None and not spans_before and (is_total_label or inside or not rows_ref):
                cur["xl_total"] = tot
            else:
                snap.section_totals.append(tot)
                _issue(snap, "SECTION_TOTAL_ROW", row=r, severity="info", msg="unlabelled total across several licensees; not attached to a contract")
            continue

        if sd_total_row and cur is not None:
            v = parse_amount(sh.val(r, cols["sd_total"])) if "sd_total" in cols else None
            if v is not None:
                cur["xl_sd_total_row"] = v
            continue

        if lic:
            category = (clean_category(sh.val(r, cols["category"])) if "category" in cols and sh.val(r, cols["category"]) else section) or "Uncategorised"
            cur = dict(licensee=lic, licensee_norm=norm_name(lic), category=category, sno=a if isinstance(a, (int, float)) else None,
                       first_row=r, lines=[], bgs=[], sd_space=None, sd_elec=None, xl_sd_rows=[], xl_incl_total=None,
                       xl_total=None, xl_sd_total_row=None, flags=[], sd_rows=0)
            snap.contracts.append(cur)
        elif cur is None:
            if row_has:
                _issue(snap, "ORPHAN_ROW", row=r, msg="row with data but no licensee above it; skipped")
            continue
        elif isinstance(a, (int, float)) and cur["sno"] is None:
            cur["sno"] = a

        # ---- space line
        if fac or loc or area is not None or (rent_c and sh.has(r, rent_c)):
            line = dict(row=r, seq=len(cur["lines"]) + 1, facility=fac or None, location=loc or None, area=area, flags=[])
            pf, pt = cols.get("period_from"), cols.get("period_to")
            raw_from = sh.val(r, pf) if pf else None
            raw_to = sh.val(r, pt) if pt else None
            df, dtt = _dates_in(raw_from), _dates_in(raw_to)
            line["period_from"] = df[0] if df else None
            line["period_to"] = dtt[-1] if dtt else (df[-1] if len(df) > 1 else None)
            if (isinstance(raw_from, str) and not to_date(raw_from)[0]) or (isinstance(raw_to, str) and not to_date(raw_to)[0]):
                line["flags"].append("PERIOD_TEXT")
            for lab_, c_, raw_, d_ in (("FROM", pf, raw_from, line["period_from"]), ("TO", pt, raw_to, line["period_to"])):
                if c_ and raw_ not in (None, "") and d_ is None:
                    line["flags"].append(f"BAD_PERIOD_{lab_}")
                    _issue(snap, "BAD_DATE", row=r, msg=f"period {lab_.lower()} '{raw_}' is not a date", cell=sh.addr(r, c_))
            if rent_c:
                line.update(parse_rent(sh, r, rent_c, area_c, fac or ""))
            else:
                line.update(rent_basis="NONE", rate=None, rate_area=None, fixed_add=None, trips=None, per_pax_rate=None, rent_input=None, rent_xl=None, formula=None)
            for k in ("cam", "gst", "total", "incl"):
                line[f"{k}_xl"] = to_num(sh.val(r, cols[k])) if k in cols else None
            line["cam_pct"], line["cam_rate"], line["cam_fixed"] = None, None, None
            if "cam" in cols and rent_c and line.get("rent_basis") != "NONE":
                craw, cval = sh.cells.get((r, cols["cam"]), (None, None))
                line["cam_pct"], line["cam_rate"], line["cam_fixed"] = parse_cam(craw, cval, rent_c, area_c)
                if craw is None:
                    line["flags"].append("CAM_BLANK")
            if "incl" in cols and line.get("rent_basis") not in ("NONE", None):
                iraw = sh.raw(r, cols["incl"])
                if iraw is not None and not is_formula(iraw):
                    line["flags"].append("INCL_TYPED")
                    _issue(snap, "LINE_TOTAL_TYPED", row=r, severity="info", cell=sh.addr(r, cols["incl"]),
                           msg=f"{cur['licensee']}: rent + CAM + GST on this line is a typed number ({to_num(iraw):,.2f}), not a formula")
            cur["lines"].append(line)

        # ---- SD / BG on this row
        sd_s = parse_amount(sh.val(r, cols["sd_space"])) if "sd_space" in cols else None
        sd_e = parse_amount(sh.val(r, cols["sd_elec"])) if "sd_elec" in cols and not sd_total_row else None
        if sd_s is not None or sd_e is not None:
            cur["sd_rows"] += 1
        cur["sd_space"] = (cur["sd_space"] or 0) + sd_s if sd_s is not None else cur["sd_space"]
        cur["sd_elec"] = (cur["sd_elec"] or 0) + sd_e if sd_e is not None else cur["sd_elec"]
        bg_amt = parse_amount(sh.val(r, cols["bg_amt"])) if "bg_amt" in cols else None
        bg_no_raw = sh.val(r, cols["bg_no"]) if "bg_no" in cols else None
        bg_no = clean_text(bg_no_raw) if bg_no_raw is not None and clean_text(bg_no_raw).lower() not in NIL else None
        raw_valid = sh.val(r, cols["bg_valid"]) if "bg_valid" in cols else None
        valid = to_date(raw_valid)[0] if raw_valid not in (None, "") else None
        raw_claim = sh.val(r, cols["bg_claim"]) if "bg_claim" in cols else None
        claim = to_date(raw_claim)[0] if raw_claim not in (None, "") else None
        if bg_amt is not None or bg_no:
            bad = raw_valid not in (None, "") and valid is None and clean_text(raw_valid).lower() not in NIL
            cur["bgs"].append(dict(row=r, bg_no=bg_no, amount=bg_amt, valid_upto=valid, claim_upto=claim, valid_raw=clean_text(raw_valid) if bad else None))
            if bad:
                _issue(snap, "BAD_BG_DATE", row=r, msg=f"BG valid-up-to '{raw_valid}' is not a date", cell=sh.addr(r, cols["bg_valid"]))
        if "sd_total" in cols:
            t = parse_amount(sh.val(r, cols["sd_total"]))
            if t is not None:
                cur["xl_sd_rows"].append(t)
        if "incl" in cols and snap.kind == "SUMMARY":
            v = to_num(sh.val(r, cols["incl"]))
            if v is not None and cur["xl_incl_total"] is None:
                cur["xl_incl_total"] = v

    for c in snap.contracts:
        tot = c.get("xl_total")
        if tot and tot.get("rent_typed") and (tot.get("rent") or 0) > 0 and c["lines"] and not any((ln.get("rent_xl") or 0) for ln in c["lines"]):
            # the whole rent is typed on the Total row and the space lines are blank (Heera Travels): carry it on the first line
            first = c["lines"][0]
            first.update(rent_basis="FIXED", rent_input=tot["rent"], rent_xl=tot["rent"], cam_pct=None, cam_rate=None, cam_fixed=tot.get("cam") or 0.0, incl_xl=tot.get("incl"))
            first["flags"].append("RENT_ON_TOTAL_ROW")
            _issue(snap, "RENT_ON_TOTAL_ROW", row=tot["row"], severity="warn",
                   msg=f"{c['licensee']}: monthly rent {tot['rent']:,.2f} is typed only on the Total row; the space lines are blank. Carried on the first line.")
        c["xl_sd_total"] = c["xl_sd_total_row"] if c["xl_sd_total_row"] is not None else (sum(c["xl_sd_rows"]) if c["xl_sd_rows"] else None)
        if c["sd_rows"] > 1:
            c["flags"].append("SD_ON_MULTIPLE_ROWS")
            _issue(snap, "SD_ON_MULTIPLE_ROWS", row=c["first_row"], severity="info", msg=f"{c['licensee']}: SD / BG typed on {c['sd_rows']} rows; summed")
        if len(c["bgs"]) > 1:
            _issue(snap, "SEVERAL_BANK_GUARANTEES", row=c["first_row"], severity="info", msg=f"{c['licensee']}: {len(c['bgs'])} bank guarantees")
        _check_contract(snap, c, sh)
    return snap


def _check_contract(snap: Snapshot, c: dict, sh: SheetData):
    """Row-level checks the importer can make without the SQL engine: CAM %, GST %, total-row SUM range."""
    for ln in c["lines"]:
        if "RENT_ON_TOTAL_ROW" in ln["flags"]:
            continue  # rent / CAM / GST were carried over from the total row, so the line's own cells say nothing
        rx, cam, gst = ln.get("rent_xl"), ln.get("cam_xl"), ln.get("gst_xl")
        if rx and cam is not None and abs(cam - rx * 0.10) > 1:
            ln["flags"].append("CAM_NOT_10_PERCENT")
        if rx and cam is not None and gst is not None and abs(gst - (rx + cam) * 0.18) > 1:
            ln["flags"].append("GST_NOT_18_PERCENT")
            _issue(snap, "GST_NOT_18_PERCENT", row=ln["row"], msg=f"{c['licensee']}: GST {gst:,.2f} is not 18% of rent + CAM")
        for f_ in ln.get("flags", []):
            if f_ in ("RENT_AREA_FROM_OTHER_ROW", "RENT_FORMULA_OTHER", "RENT_FORMULA_UNPARSED", "BAD_RENT_TEXT", "BAD_RENT_CELL"):
                _issue(snap, f_, row=ln["row"], severity="info", msg=f"{c['licensee']}: {ln.get('formula') or ''}")
    odd = [ln for ln in c["lines"] if "CAM_NOT_10_PERCENT" in ln["flags"]]
    if odd:
        _issue(snap, "CAM_NOT_10_PERCENT", row=odd[0]["row"], severity="info",
               msg=f"{c['licensee']}: CAM is not 10% of rent on {len(odd)} line(s), e.g. {odd[0]['cam_xl']:,.2f} on rent {odd[0]['rent_xl']:,.2f}", lines=len(odd))
    tot = c.get("xl_total")
    c["outside_total_range"] = []
    if tot and tot.get("formula"):
        m = re.search(r"SUM\(\s*\$?[A-Z]{1,2}\$?(\d+)\s*:\s*\$?[A-Z]{1,2}\$?(\d+)\s*\)", tot["formula"])
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            c["outside_total_range"] = [ln["row"] for ln in c["lines"] if not (lo <= ln["row"] <= hi) and (ln.get("rent_xl") or 0) != 0]
            if c["outside_total_range"]:
                _issue(snap, "TOTAL_RANGE_SKIPS_ROW", row=tot["row"],
                       msg=f"{c['licensee']}: the total row sums rows {lo}-{hi} but rent also sits on row(s) {c['outside_total_range']}",
                       rows=c["outside_total_range"])
