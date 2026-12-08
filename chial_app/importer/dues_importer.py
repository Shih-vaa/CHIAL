"""Parse the visible party-ledger sheets of the Outstanding Dues workbook.

Reading rules (from the build brief, verified against the real file):
* A block starts at a row whose first cell is "Bill No." (or "Invoice No.") and ends at a total row.
  Bill rows can continue after a total row (sub-blocks), so scanning goes on until the next header.
* Columns are found by header label, never by position.
* Outstanding is re-derived from the row's own formula (E - F - G ...). Constants hard-coded inside
  it become `manual_adj` and are flagged. A typed outstanding is kept as typed and flagged.
* Merged bill-number cells carry down over the merged rows.
* Everything Excel showed (days, ageing, interest, outstanding) is kept as `xl_*` for reconciliation
  only; the app recomputes from inputs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .xlsheet import SheetData, to_date, to_num, is_formula, norm_label, col_letter

# ------------------------------------------------------------------ header vocabulary

EXACT = {
    "bill no.": "bill_no", "invoice no.": "bill_no",
    "bill date": "bill_date", "invoice date": "bill_date",
    "bill period": "period", "bill duration": "period",
    "due date": "due_date", "as per award letter due date": "due_date_alt",
    "assessment": "bill_amt", "bill amount": "bill_amt", "invoice amount(₹)": "bill_amt",
    "realisation": "realisation", "amount realised": "realisation", "payment": "realisation",
    "outstanding": "outstanding", "outstanding amount(₹)": "outstanding",
    "realisation date": "real_date", "inv received date /": "real_date",
    "net payment received": "net_payment",
    "tds": "tds_plain",
    "tds received in 26as": "tds_26as", "tds not received in 26as": "tds_not_rcvd",
    "days": "days", "ageing": "ageing", "facility": "facility", "remarks": "remarks",
    "delay interest": "interest", "total interest": "interest_total", "total provisional interest": "interest_total",
    "total": "interest_total",
}


def classify_label(label: str) -> str | None:
    n = norm_label(label)
    if not n:
        return None
    if n in EXACT:
        return EXACT[n]
    if n.startswith("tds booked in books"):
        return "tds_booked"
    if n.startswith("interest on delay payment bill raised"):
        return "asondate"
    if n.startswith(("add gst", "gst18")):
        return "interest_gst"
    if n.startswith("interest"):
        return "interest_or_rate"
    return "other:" + n


SUMMARY_LABELS = {
    "today date": "today_date",
    "tds certificates due as on": "tds_due_prior",
    "outstanding as on": "os_prior",
    "total bill raised till date": "bills_current",
    "net payment received till date": "net_pay_current",
    "tds booked in books for the f.y.": "tds_booked_current",
    "total realisation for the f.y.": "realisation_current",
    "advance & excess payment received": "advance",
    "total outstanding bills": "total_outstanding",
    "total of tds outstanding": "tds_outstanding",
    "interest on delay payment": "interest_total",
    "outstanding amount including tds due": "grand_total",
    "nature of work": "nature_of_work",
    "sd space- in cash": "sd_space_cash",
    "sd electricity- in cash": "sd_elec_cash",
    "sd space- in bg": "sd_space_bg",
    "bg valid up to": "bg_valid_upto",
    "bg claim up to": "bg_claim_upto",
    "agreement period": "agreement_period",
    "increment date": "increment_date",
    "increment %": "increment_pct",
    "billing start date": "billing_start",
    "billing end date": "billing_end",
    "total o/s bill amount": "block_os_total",
    "grand total": "block_grand_total",
}

_REF = re.compile(r"\$?([A-Z]{1,2})\$?(\d+)")
_TERM = re.compile(r"\s*([+-]?)\s*(\$?[A-Z]{1,2}\$?\d+|\d+(?:\.\d+)?|\.\d+)\s*")
_RATE_IF = re.compile(r"IF\(\s*\$?[A-Z]{1,2}\$?\d+\s*<\s*(\d+)\s*,\s*([\d.]+)\s*(%?)\s*,\s*([\d.]+)\s*(%?)\s*\)", re.I)
_RATE_LIT = re.compile(r"\*\s*(\d*\.\d+|\d+)\s*(%?)(?=\s*(?:/|\*|$|\)))")


def _pct(x: str, pct: str) -> float:
    v = float(x)
    return v / 100 if pct == "%" or v > 1 else v


def parse_terms(formula: str, row: int):
    """Split '=E10-F10-4714191' into [(sign, ('ref', col_letter) | ('const', value))].
    Returns None when the formula is not a plain sum/difference of same-row cells and numbers."""
    body = formula.lstrip("=").lstrip("+")
    pos, terms = 0, []
    while pos < len(body):
        m = _TERM.match(body, pos)
        if not m:
            return None
        sign = -1 if m.group(1) == "-" else 1
        tok = m.group(2)
        ref = _REF.fullmatch(tok)
        if ref:
            if int(ref.group(2)) != row:
                return None
            terms.append((sign, ("ref", ref.group(1))))
        else:
            terms.append((sign, ("const", float(tok))))
        pos = m.end()
    return terms or None


@dataclass
class Ledger:
    sheet: str
    party_code: str | None = None
    party_name: str | None = None
    gstin: str | None = None
    lines: list[dict] = field(default_factory=list)
    blocks: list[dict] = field(default_factory=list)
    summary: dict[str, dict] = field(default_factory=dict)   # key -> {row, col, label, formula, value}
    summary_all: dict[str, list] = field(default_factory=dict)
    asondate_xl: Any = None
    issues: list[dict] = field(default_factory=list)
    header_wording: list[str] = field(default_factory=list)
    sum_ranges: list = field(default_factory=list)   # (lo, hi, total_row) of the outstanding-column totals


def _issue(led: Ledger, code, row=None, col=None, msg="", severity="warn", **detail):
    led.issues.append(dict(sheet=led.sheet, row=row, col=col, code=code, severity=severity, message=msg, detail=detail))


def parse_ledger(sh: SheetData) -> Ledger:
    led = Ledger(sheet=sh.name)
    # --- header fields (rows 1-8): values are formulas into Party Master, cached values are what we want
    for r in range(1, 9):
        lab = norm_label(sh.raw(r, 1))
        v = sh.val(r, 2)
        if lab == "party code":
            led.party_code = str(v).strip() if v else None
        elif lab == "name of party":
            led.party_name = str(v).strip() if v else None
        elif lab.startswith("gstin"):
            led.gstin = str(v).strip() if v else None

    header_rows = [r for r in range(1, sh.max_row + 1)
                   if norm_label(sh.raw(r, 1)).startswith(("bill no", "invoice no"))]
    if not header_rows:
        _issue(led, "NO_HEADER_ROW", msg="no 'Bill No.' header row", severity="error")
        _scan_summary(sh, led, 1, sh.max_row)
        return led

    block_no = 0
    for hi, h in enumerate(header_rows):
        end = header_rows[hi + 1] - 1 if hi + 1 < len(header_rows) else sh.max_row
        cols = {}
        header_labels = {}
        for c in range(1, sh.max_col + 1):
            lab = sh.val(h, c)
            if isinstance(lab, str) and lab.strip():
                k = classify_label(lab)
                if k and k not in cols.values():
                    cols[c] = k
                elif k:  # duplicate canonical label (e.g. second "Realisation"): keep as other
                    cols[c] = f"dup:{norm_label(lab)}"
                header_labels[c] = lab.strip()
        led.header_wording.extend(v for v in header_labels.values() if "interest" in v.lower())
        by_name = {}
        for c, k in cols.items():
            by_name.setdefault(k, c)
        _infer_columns(sh, h, end, cols, by_name, led)
        _resolve_interest_cols(sh, h, end, cols, by_name)
        fy_label = None
        for c, lab in header_labels.items():
            m = re.search(r"f\.?y\.?\s*(\d{4}-\d{2,4})", lab, re.I)
            if m:
                fy_label = m.group(1)
        blk = dict(sheet=sh.name, header_row=h, fy_label=fy_label, total_row=None, sub_blocks=0, cols={v: col_letter(k) for k, v in cols.items()})
        led.blocks.append(blk)
        if "bill_amt" not in by_name:
            blk["unsupported"] = True
            _issue(led, "UNSUPPORTED_BLOCK", row=h, msg="block has no bill-amount column (e.g. an interest-invoice list); skipped", severity="info", header=list(header_labels.values()))
            continue
        if "outstanding" not in by_name:
            _issue(led, "NO_OUTSTANDING_COL", row=h, msg="header row has no outstanding column")
        sub_no = 0
        block_no += 1
        asondate_col = by_name.get("asondate")
        if asondate_col and led.asondate_xl is None:
            led.asondate_xl = sh.val(h + 1, asondate_col)
        for r in range(h + 1, end + 1):
            a_lab = norm_label(sh.val(r, 1))
            if a_lab and any(a_lab.startswith(k) for k in STOP_LABELS):
                break  # roll-forward / contract-facts block: nothing below it is a bill line (e.g. SD receipt tables)
            if _is_total_row(sh, r, by_name):
                blk["total_row"] = r
                blk.setdefault("total_rows", []).append(r)
                blk["xl_totals"] = {k: to_num(sh.val(r, by_name[k])) for k in
                                    ("bill_amt", "realisation", "outstanding", "net_payment", "tds_booked", "tds_26as", "tds_not_rcvd", "interest")
                                    if k in by_name}
                sub_no += 1
                tc = by_name.get("tds_not_rcvd")
                if tc and sh.has(r, tc) and not is_formula(sh.raw(r, tc)) and (to_num(sh.val(r, tc)) or 0) != 0:
                    led.lines.append(dict(sheet=sh.name, row=r, block_no=block_no, sub_block=sub_no, header_row=h, fy_label=fy_label,
                                          bill_no=None, flags=["TDS_TYPED_ON_TOTAL_ROW"], kind="TDS_ADJ", bill_date=None, period=None,
                                          due_date=None, real_date=None, real_note=None, bill_amount=None, realised_amount=None, manual_adj=0.0,
                                          outstanding_xl=None, realisation_xl=None, net_payment=None, tds_booked=None, tds_26as=None,
                                          tds_tracked=True, tds_due_override=to_num(sh.val(r, tc)), days_xl=None, ageing_xl=None,
                                          interest_xl=None, interest_total_xl=None, facility=None, remarks=None, rate=None, rate_rule=None,
                                          interest_override=None, raw_cells={}))
                    _issue(led, "TDS_TYPED_ON_TOTAL_ROW", row=r, severity="info", msg=f"TDS not received typed on the total row: {to_num(sh.val(r, tc)):,.2f}", amount=to_num(sh.val(r, tc)))
                gc = by_name.get("outstanding")
                m = re.search(r"\(\s*(?:9\s*,\s*)?\$?[A-Z]+\$?(\d+)\s*:\s*\$?[A-Z]+\$?(\d+)\s*\)", str(sh.raw(r, gc))) if gc else None
                if m:
                    led.sum_ranges.append((int(m.group(1)), int(m.group(2)), r))
                continue
            line = _parse_row(sh, led, r, by_name, cols, h, block_no, sub_no, fy_label)
            if line:
                led.lines.append(line)
        blk["sub_blocks"] = sub_no
        block_no += 0
    _scan_summary(sh, led, header_rows[0], sh.max_row)
    _mark_superseded(led)
    counted = _counted_ranges(sh, led)
    in_counted = lambda row: any(lo <= row <= hi for lo, hi in counted)  # noqa: E731
    kept = []
    for ln in led.lines:
        if counted and ln["kind"] in ("BILL", "TDS_ADJ", "PAYMENT_ADJ") and "TDS_TYPED_ON_TOTAL_ROW" not in ln["flags"] and not in_counted(ln["row"]):
            ln["flags"].append("OUTSIDE_EXCEL_SUM_RANGE")
        if "POSITIVE_TYPED" in ln["flags"] and counted and "OUTSIDE_EXCEL_SUM_RANGE" in ln["flags"]:
            _issue(led, "UNCOUNTED_TYPED_AMOUNT", row=ln["row"], severity="warn",
                   msg=f"typed outstanding {-ln['realised_amount']:,.2f} on a row with no bill number, outside Excel's roll-forward ranges; not counted",
                   amount=-ln["realised_amount"])
            continue
        kept.append(ln)
    led.lines = kept
    _flag_range(sh, led, "tds_outstanding", "OUTSIDE_EXCEL_TDS_RANGE", ("BILL", "TDS_ADJ", "PAYMENT_ADJ"), "TDS_TOTAL_RANGE_SHORT", "TDS-not-received")
    _flag_range(sh, led, "os_prior", "OUTSIDE_EXCEL_SUM_RANGE", ("BILL", "PAYMENT_ADJ"), "OS_TOTAL_RANGE_SHORT", "prior-years outstanding")
    if not led.lines:
        _issue(led, "NO_LINES", msg="no bill lines found")
    return led


def _flag_range(sh, led: Ledger, key: str, flag: str, kinds: tuple, issue_code: str, what: str):
    """A ledger's roll-forward reads total cells such as =G212 (outstanding of the prior years) or =L361 (TDS not received), each a
    =SUM(...) or =SUBTOTAL(9,...) over a fixed row range. Where that range stops short of the lines of its block (HPCL: SUM(L352:L354) over
    rows 352-360; IB: SUBTOTAL(9,G164:G211) over a block that starts at row 10), the lines left out are flagged so the reconciliation can say so."""
    from .xlsheet import col_idx
    for ent in led.summary_all.get(key, []):
        m = re.match(r"=\s*\+?\$?([A-Z]+)\$?(\d+)\s*$", ent.get("formula") or "")
        if not m:
            continue
        trow = int(m.group(2))
        mm = re.search(r"(?:SUM|SUBTOTAL)\(\s*(?:9\s*,\s*)?\$?[A-Z]+\$?(\d+)\s*:\s*\$?[A-Z]+\$?(\d+)\s*\)", str(sh.raw(trow, col_idx(m.group(1)))))
        blk = next((b for b in led.blocks if trow in b.get("total_rows", [])), None)
        if not mm or not blk:
            continue
        lo, hi = int(mm.group(1)), int(mm.group(2))
        after = max([t for t in blk["total_rows"] if t < trow], default=blk["header_row"])   # the lines this total is meant to cover
        left_out = [ln for ln in led.lines if ln.get("header_row") == blk["header_row"] and after < ln["row"] < trow and ln["kind"] in kinds
                    and not (lo <= ln["row"] <= hi) and flag not in ln["flags"]]
        for ln in left_out:
            ln["flags"].append(flag)
        if left_out:
            _issue(led, issue_code, row=trow, severity="warn",
                   msg=f"Excel's {what} total at row {trow} sums rows {lo}-{hi}, but the block's lines run from row {after + 1} to {trow - 1}; "
                       f"{len(left_out)} lines (rows {left_out[0]['row']}-{left_out[-1]['row']}) are left out of Excel's figure",
                   first_row=lo, last_row=hi)


def _counted_ranges(sh, led: Ledger) -> list[tuple[int, int]]:
    """Row ranges that Excel's roll-forward actually sums: the SUM() ranges of the total cells that the ledger's summary block points at."""
    from .xlsheet import col_idx
    out = []
    for key in ("os_prior", "tds_due_prior", "bills_current", "net_pay_current", "tds_booked_current", "tds_outstanding"):
        for ent in led.summary_all.get(key, []):
            m = re.match(r"=\s*\+?\$?([A-Z]+)\$?(\d+)\s*$", ent.get("formula") or "")
            if not m:
                continue
            raw = sh.raw(int(m.group(2)), col_idx(m.group(1)))
            mm = re.search(r"\(\s*(?:9\s*,\s*)?\$?[A-Z]+\$?(\d+)\s*:\s*\$?[A-Z]+\$?(\d+)\s*\)", str(raw))
            if mm:
                out.append((int(mm.group(1)), int(mm.group(2))))
    return sorted(set(out))


def _mark_superseded(led: Ledger):
    """An unpaid listing of a bill that is listed again, same bill number and amount, as FULLY PAID elsewhere in the ledger
    is a superseded working row (Indus Tower, Times OOH: provisional lines kept next to the settled listing).
    It is excluded from every number and flagged for the client to review."""
    by_bill: dict[tuple, list] = {}
    for ln in led.lines:
        ln["superseded_by_row"] = None
        if ln["kind"] == "BILL" and ln["bill_no"]:
            by_bill.setdefault(ln["bill_no"], []).append(ln)
    for bill_no, lst in by_bill.items():
        if len(lst) < 2:
            continue
        os_of = lambda x: (x["bill_amount"] or 0) - (x["realised_amount"] or 0) + x["manual_adj"]  # noqa: E731
        for a in lst:
            os_a = os_of(a)
            if os_a <= 0.5:
                continue
            paid = [b for b in lst if b is not a and abs((b["bill_amount"] or 0) - (a["bill_amount"] or 0)) < 0.5 and os_of(b) <= 0.5]
            if paid:
                a["superseded_by_row"] = paid[0]["row"]
                a["flags"].append("SUPERSEDED_LISTING")
                _issue(led, "SUPERSEDED_LISTING", row=a["row"], severity="warn",
                       msg=f"{bill_no}: unpaid listing of {a['bill_amount']:,.2f} also appears fully paid at row {paid[0]['row']}; this row excluded",
                       amount=os_a, paid_row=paid[0]["row"])


def _resolve_interest_cols(sh, h, end, cols, by_name):
    """'Interest @...' columns are either a rate (0.18) or an amount; decide from the values."""
    for c in [c for c, k in cols.items() if k == "interest_or_rate"]:
        vals = []
        for r in range(h + 1, min(end, h + 400) + 1):
            v = to_num(sh.val(r, c))
            if v is not None:
                vals.append(abs(v))
        if vals and max(vals) <= 1.0:
            cols[c] = "rate"
            by_name.setdefault("rate", c)
        else:
            cols[c] = "interest"
            by_name.setdefault("interest", c)


def _looks_like_bill_no(s: str) -> bool:
    return bool(re.match(r"^[A-Za-z]{0,6}\d{5,}", s.strip()))


def _infer_columns(sh, h, end, cols, by_name, led):
    """Repair headers with a missing label: a number column right before 'Realisation' is the bill amount;
    an unlabelled column holding only 0.09/0.12/0.18 is the interest rate."""
    if "bill_amt" not in by_name and "realisation" in by_name:
        c = by_name["realisation"] - 1
        if c not in cols:
            nums = [to_num(sh.val(r, c)) for r in range(h + 1, min(end, h + 60) + 1)]
            nums = [x for x in nums if x is not None]
            if len(nums) >= 2:
                cols[c] = "bill_amt"
                by_name["bill_amt"] = c
                _issue(led, "INFERRED_COLUMN", row=h, col=col_letter(c), msg="unlabelled column treated as bill amount", severity="info")
    if "rate" not in by_name:
        for c in range(1, sh.max_col + 1):
            if c in cols:
                continue
            vals = {to_num(sh.val(r, c)) for r in range(h + 1, end + 1) if sh.has(r, c)}
            vals.discard(None)
            if vals and vals <= {0.09, 0.12, 0.18}:
                cols[c] = "rate"
                by_name["rate"] = c
                _issue(led, "INFERRED_COLUMN", row=h, col=col_letter(c), msg="unlabelled column treated as interest rate", severity="info")
                break


def _is_total_row(sh, r, by_name) -> bool:
    for k in ("bill_amt", "outstanding", "net_payment", "tds_booked", "tds_not_rcvd", "realisation"):
        c = by_name.get(k)
        if c:
            raw = sh.raw(r, c)
            if isinstance(raw, str) and re.match(r"=\s*(SUM|SUBTOTAL)\(", raw, re.I):
                return True
    a = norm_label(sh.raw(r, 1))
    return a == "total" or a.startswith("total ")


def _parse_row(sh, led, r, by_name, cols, h, block_no, sub_no, fy_label):
    g = lambda k: sh.val(r, by_name[k]) if k in by_name else None  # noqa: E731
    rw = lambda k: sh.raw(r, by_name[k]) if k in by_name else None  # noqa: E731

    bill_no = sh.val_merged(r, 1)
    bill_no = str(bill_no).strip() if bill_no not in (None, "") else None
    if bill_no and norm_label(bill_no) in SUMMARY_LABELS_NORM:
        return None
    if bill_no and _looks_like_summary_label(bill_no):
        return None
    E = to_num(g("bill_amt"))
    other_nums = {k: to_num(g(k)) for k in ("net_payment", "tds_booked", "tds_26as", "tds_not_rcvd", "interest", "realisation", "outstanding") if k in by_name}
    kind = None
    e_raw = rw("bill_amt")
    is_credit = any(isinstance(sh.val(r, c), str) and re.search(r"credit\s*note|cr\.?\s*note", sh.val(r, c), re.I) for c in range(1, 10))
    if E is not None and bill_no is None and not is_credit and is_formula(e_raw) and parse_terms(e_raw, r) is None:
        return None  # summary row such as '=G205' / '=E212+E214' under a block total
    if E is not None and bill_no is None and not is_credit and sub_no > 0:
        return None  # after a block total every real bill row carries a bill number
    if E is not None:
        kind = "BILL"
    elif bill_no is None or not _looks_like_bill_no(bill_no):
        # adjustment rows: only a typed TDS-not-received or a typed interest amount
        if other_nums.get("tds_not_rcvd") not in (None, 0.0) and not is_formula(rw("tds_not_rcvd")):
            kind = "TDS_ADJ"
        elif other_nums.get("interest") not in (None, 0.0) and not is_formula(rw("interest")) and bill_no is None:
            kind = "INT_ADJ"
        elif other_nums.get("net_payment") not in (None, 0.0) and not is_formula(rw("net_payment")) and bill_no is None:
            kind = "PAYMENT_ADJ"  # money received and typed without a bill: reduces the account's outstanding
        elif (other_nums.get("outstanding") or 0.0) > 0.5 and bill_no is None and not is_formula(rw("outstanding")):
            kind = "PAYMENT_ADJ"  # positive typed amount: kept only if Excel's roll-forward counts it (decided after parsing)
        elif other_nums.get("outstanding") not in (None, 0.0) and bill_no is None and (
                not is_formula(rw("outstanding")) or parse_terms(rw("outstanding"), r) is not None):
            # signed amount in the Outstanding column of a row with no bill: typed (-15,959,733) or =E-F with a payment in F
            kind = "PAYMENT_ADJ"
    if kind is None:
        if bill_no and E is None and any(isinstance(sh.val(r, c), str) and "credit note" in sh.val(r, c).lower() for c in (4, 5)):
            _issue(led, "CREDIT_NOTE_ROW", row=r, msg=f"{bill_no}: credit-note row with no amount", severity="info")
        return None

    line: dict[str, Any] = dict(sheet=sh.name, row=r, block_no=block_no, sub_block=sub_no, header_row=h, fy_label=fy_label,
                                bill_no=bill_no, flags=[])
    flags = line["flags"]
    # merged bill_no cells: other identity columns fall back to the top-left value
    for k in ("bill_date", "period", "due_date"):
        if k in by_name:
            v = sh.val_merged(r, by_name[k])
            if k == "period":
                line[k] = str(v).strip() if v not in (None, "") else None
            else:
                d, was_text = to_date(v)
                line[k] = d
                if was_text:
                    flags.append("TEXT_DATE")
                if v not in (None, "") and d is None:
                    flags.append("BAD_DATE_" + k.upper())
        else:
            line[k] = None
    if "due_date_alt" in by_name:
        d, _ = to_date(sh.val_merged(r, by_name["due_date_alt"]))
        if d:
            line["due_date"] = d
            flags.append("USED_AWARD_DUE_DATE")
    rd, was_text = to_date(g("real_date"))
    line["real_date"] = rd
    if was_text:
        flags.append("TEXT_DATE")
    line["real_note"] = None
    if g("real_date") not in (None, "") and rd is None:
        line["real_note"] = str(g("real_date")).strip()
        flags.append("REAL_DATE_NOTE")

    line["kind"] = kind
    line["bill_amount"] = E
    if is_credit and E is not None:
        flags.append("CREDIT_NOTE")

    # ---- realised / manual adjustment from the outstanding formula
    realised, manual_adj, os_xl = 0.0, 0.0, other_nums.get("outstanding")
    raw_os = rw("outstanding")
    ref_val = lambda letter: to_num(sh.val(r, _col_index(letter))) or 0.0  # noqa: E731
    if E is not None:
        done = False
        if is_formula(raw_os):
            terms = parse_terms(raw_os, r)
            if terms and terms[0][0] == 1 and terms[0][1][0] == "ref" and _col_index(terms[0][1][1]) == by_name.get("bill_amt"):
                for sign, (kind, tok) in terms[1:]:
                    if kind == "ref":
                        if sign < 0:
                            realised += ref_val(tok)
                        else:
                            manual_adj += ref_val(tok)
                            flags.append("PLUS_TERM_IN_OUTSTANDING")
                    else:
                        manual_adj += sign * tok
                        flags.append("MANUAL_ADJ")
                done = True
        if not done:
            if raw_os is None:
                realised = other_nums.get("realisation") or 0.0
            else:
                realised = E - (os_xl or 0.0)
                flags.append("OUTSTANDING_TYPED" if not is_formula(raw_os) else "OUTSTANDING_COMPLEX_FORMULA")
    if kind == "PAYMENT_ADJ":
        if other_nums.get("net_payment") not in (None, 0.0):
            realised = other_nums.get("net_payment")
        else:
            realised = -(other_nums.get("outstanding") or 0.0)
            flags.append("TYPED_IN_OUTSTANDING")
            if realised < 0:
                flags.append("POSITIVE_TYPED")
    line["realised_amount"] = realised if E is not None or kind == "PAYMENT_ADJ" else None
    line["manual_adj"] = manual_adj
    line["outstanding_xl"] = os_xl
    line["realisation_xl"] = other_nums.get("realisation")
    rf = rw("realisation")
    if is_formula(rf) and re.search(r"[+-]\s*\d+\.?\d*\s*(?:$|[+-])", rf.replace(f"E{r}", "")):
        flags.append("CONST_IN_REALISATION")
    line["net_payment"] = other_nums.get("net_payment")
    tdsb = other_nums.get("tds_booked")
    if tdsb is None and "tds_plain" in by_name:
        tdsb = to_num(g("tds_plain"))
    line["tds_booked"] = tdsb
    line["tds_26as"] = other_nums.get("tds_26as")
    line["tds_tracked"] = "tds_not_rcvd" in by_name and sh.has(r, by_name["tds_not_rcvd"])
    tnr_raw = rw("tds_not_rcvd")
    line["tds_due_override"] = (other_nums.get("tds_not_rcvd")
                               if line["tds_tracked"] and not (is_formula(tnr_raw) and parse_terms(tnr_raw, r) is not None) else None)
    line["days_xl"] = to_num(g("days"))
    line["ageing_xl"] = g("ageing") if isinstance(g("ageing"), str) else None
    line["interest_xl"] = other_nums.get("interest")
    line["interest_total_xl"] = to_num(g("interest_total")) if "interest_total" in by_name else None
    fac = g("facility")
    line["facility"] = str(fac).strip() if fac not in (None, "") else None
    line["remarks"] = (str(g("remarks")).strip() if g("remarks") not in (None, "") else None)

    # ---- interest rate: rate cell (with days-dependent rule) > literal in interest formula
    rate, rate_rule = None, None
    if "rate" in by_name:
        rv = to_num(g("rate"))
        rr = rw("rate")
        if rv is not None:
            rate = rv
        if is_formula(rr):
            m = _RATE_IF.search(rr)
            if m:
                lo, hi = _pct(m.group(2), m.group(3)), _pct(m.group(4), m.group(5))
                if abs(lo - hi) > 1e-9:
                    rate_rule = dict(days_lt=int(m.group(1)), lo=lo, hi=hi)
    if rate is None and "interest" in by_name:
        ir = rw("interest")
        if is_formula(ir):
            m = _RATE_LIT.search(ir)
            if m:
                rate = _pct(m.group(1), m.group(2))
    line["rate"], line["rate_rule"] = rate, rate_rule
    line["interest_override"] = None
    row_text = " ".join(str(sh.val(r, c)) for c in range(1, 25) if isinstance(sh.val(r, c), str))
    if kind == "BILL" and re.search(r"interest\s+(invoice|charges)", row_text, re.I):
        # an invoice CHIAL raised for delay interest: a real receivable, but no delay interest accrues on it
        flags.append("INTEREST_INVOICE")
        line["interest_override"] = line["interest_xl"] or 0.0

    if (line["realised_amount"] or 0) > 0.5 and rd is None:
        flags.append("PAYMENT_NO_DATE")
    if E is not None and line["due_date"] is None:
        flags.append("NO_DUE_DATE")
    if E is not None and line["bill_date"] is None:
        flags.append("NO_BILL_DATE")
    if E is not None and bill_no is None:
        flags.append("NO_BILL_NO")

    # ---- unlabelled amounts (numbers in columns that have no header)
    raw_cells = {}
    for c in range(1, min(sh.max_col, 30) + 1):
        if not sh.has(r, c):
            continue
        raw, val = sh.cells[(r, c)]
        lab = cols.get(c)
        raw_cells[col_letter(c)] = [raw if isinstance(raw, (str, int, float)) else str(raw), val if isinstance(val, (str, int, float, type(None))) else str(val)]
        if lab is None and to_num(val) is not None:
            flags.append("UNLABELLED_AMOUNT")
            _issue(led, "UNLABELLED_AMOUNT", row=r, col=col_letter(c), msg=f"number {val!r} in a column with no header", severity="info", value=to_num(val))
    line["raw_cells"] = raw_cells
    if "MANUAL_ADJ" in flags:
        _issue(led, "MANUAL_ADJUSTMENT", row=r, msg=f"hard-coded amount in outstanding formula {raw_os}", severity="info", amount=manual_adj, formula=raw_os)
    if "OUTSTANDING_TYPED" in flags:
        _issue(led, "OUTSTANDING_TYPED", row=r, msg="outstanding is typed, not a formula", severity="info", value=os_xl)
    if kind == "PAYMENT_ADJ":
        _issue(led, "UNALLOCATED_PAYMENT", row=r, msg=f"payment of {line['realised_amount']:,.2f} typed without a bill number", severity="info", amount=line["realised_amount"], date_text=str(g("real_date")))
    if line["kind"] == "INT_ADJ":
        _issue(led, "INTEREST_ADJUSTMENT_ROW", row=r, msg="interest-only row (manual adjustment)", severity="info", value=line["interest_xl"])
    return line


def _col_index(letter):
    from .xlsheet import col_idx
    return col_idx(letter)


SUMMARY_LABELS_NORM = set(SUMMARY_LABELS)
STOP_LABELS = ("today date", "tds certificates due as on", "outstanding as on", "total bill raised till date", "nature of work",
               "total outstanding bills", "party/vendor")


def _looks_like_summary_label(s: str) -> bool:
    n = norm_label(s)
    return any(n.startswith(k) for k in SUMMARY_LABELS)


def _scan_summary(sh, led, from_row, to_row):
    for r in range(from_row, to_row + 1):
        lab = sh.raw(r, 1)
        if lab is None:
            lab_v = None
        else:
            lab_v = sh.val(r, 1)
        n = norm_label(lab_v)
        if not n:
            continue
        key = next((v for k, v in SUMMARY_LABELS.items() if n.startswith(k)), None)
        if not key:
            continue
        for c in range(2, 7):
            if sh.has(r, c):
                raw, val = sh.cells[(r, c)]
                entry = dict(row=r, col=col_letter(c), label=str(lab_v), formula=raw if is_formula(raw) else None,
                             value=val if val is None or isinstance(val, (int, float, str)) else str(val), raw=raw if not is_formula(raw) else None)
                led.summary_all.setdefault(key, []).append(entry)
                led.summary[key] = entry
                break
        else:
            led.summary_all.setdefault(key, []).append(dict(row=r, col=None, label=str(lab_v), formula=None, value=None, raw=None))
