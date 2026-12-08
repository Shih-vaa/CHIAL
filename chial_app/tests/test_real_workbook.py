"""Regression guard on the client's real workbook (skipped when the file is not present)."""
from pathlib import Path

import pytest

XLSX = Path(__file__).resolve().parents[2] / "data" / "Outstanding Dues Sheet from 01.08.2026 update.xlsx"
pytestmark = pytest.mark.skipif(not XLSX.exists(), reason="real dues workbook not in data/")


@pytest.fixture(scope="module")
def loaded(test_db):
    from chial_app.importer.loader import connect, import_dues
    stats = import_dues(XLSX, test_db, progress=lambda *_: None)
    conn = connect(test_db)
    yield conn.cursor(), stats
    conn.close()


def test_import_counts_match_the_brief(loaded):
    cur, s = loaded
    assert s["ledgers"] == 62 and s["parties"] == 562 and s["invoices"] == 4139
    assert str(s["as_on_excel"]) == "2026-08-14"


def test_total_outstanding_reconciles_to_excel_or_is_explained(loaded):
    cur, s = loaded
    cur.execute("select status, count(*) from fn_reconcile(%s) where metric = 'total_outstanding' group by 1", (s["batch_id"],))
    got = dict(cur.fetchall())
    assert got.get("DIFF", 0) == 0, got
    assert got.get("MATCH", 0) >= 50, got


def test_delay_days_agree_with_excel_on_almost_every_line(loaded):
    cur, s = loaded
    cur.execute("""select count(*) filter (where c.delay_days = l.days_xl)::float / count(*)
                   from fn_line_calc(%s, date '2026-08-14') c join bill_line l using (line_id)
                   where c.kind = 'BILL' and l.days_xl is not null""", (s["batch_id"],))
    assert cur.fetchone()[0] > 0.97


def test_every_hard_coded_adjustment_is_listed(loaded):
    cur, s = loaded
    cur.execute("select count(*) from import_issue where batch_id = %s and code = 'MANUAL_ADJUSTMENT'", (s["batch_id"],))
    assert cur.fetchone()[0] >= 8


# ------------------------------------------------------------------ every difference from Excel is traced to a cause

def test_every_non_interest_difference_is_matched_or_explained(loaded):
    """Interest waits for the client's rule; everything else must match Excel or be explained by a named cause."""
    cur, s = loaded
    cur.execute("""select account, metric, status, diff, unexplained from fn_reconcile(%s)
                   where metric <> 'interest_incl_gst' and status in ('NEAR', 'DIFF')""", (s["batch_id"],))
    assert cur.fetchall() == []


def reasons(cur, batch, account_like, metric):
    cur.execute("select status, reasons from fn_reconcile(%s) where account ilike %s and metric = %s", (batch, account_like, metric))
    return cur.fetchall()


@pytest.mark.parametrize("account, metric, cause", [
    ("AIR CHARTER%", "tds_outstanding", "EXCEL_TDS_CELL_IS_THE_TOTAL_OUTSTANDING_CELL"),      # both report cells read B93
    ("CIVIL AVIATION HARYANA", "tds_outstanding", "TDS_CELL_EMPTY_IN_LEDGER"),               # B161 never filled
    ("HINDUSTAN PETROLEUM%", "tds_outstanding", "OUTSIDE_EXCEL_TDS_RANGE"),                  # =SUM(L352:L354) over rows 352-360
    ("INDUS TOWER%", "total_outstanding", "CONST_IN_REALISATION"),                           # 0.31 typed into ten Realisation formulas
    ("JOINT DIRECTOR, INTELLIGENCE%", "total_outstanding", "OUTSIDE_EXCEL_SUM_RANGE"),       # =SUBTOTAL(9,G164:G211) over a block from row 10
    ("INDUS TOWER%", "age_6m_1y", "HARD_CODED_AMOUNT_IN_AGEING_FORMULA"),                    # =SUMIF(...)+947982
    ("BHARAT PETROLEUM%", "age_6m", "AGEING_OUTSIDE_EXCEL_RANGE"),                           # SUMIF range stops at row 441
    ("AIRLINE ALLIED%", "age_3y", "AGEING_LEDGER_NOT_IMPORTED"),                             # hidden sheet
    ("INDIAN OIL%", "age_3y", "AGEING_BUCKET_DIFFERS"),                                      # Excel files these unpaid bills under '6 Months' (Days column is 0)
    ("INDIAN OIL%", "age_6m", "AGEING_CREDIT_IN_EXCEL_BUCKET"),                              # ...and nets their credit rows there; the app shows credits apart
    ("AIR INDIA LIMITED - UDF+CARGO", "age_6m", "AGEING_READS_OTHER_LEDGER"),                # reads the Space+Elec sheet
])
def test_each_known_excel_quirk_is_named(loaded, account, metric, cause):
    cur, s = loaded
    got = reasons(cur, s["batch_id"], account, metric)
    assert got and all(st == "EXPLAINED" for st, _ in got), got
    assert any(cause in (why or "") for _, why in got), got


def test_ageing_buckets_add_up_to_bills_outstanding_for_every_account(loaded):
    cur, s = loaded
    cur.execute("""select count(*), count(*) filter (where abs(age_not_due + age_6m + age_6m_1y + age_1_2y + age_2_3y + age_3y + age_no_due_date + age_credits
                                                              - bills_outstanding) > 0.01)
                   from fn_account_summary(%s, date '2026-08-14')""", (s["batch_id"],))
    n, bad = cur.fetchone()
    assert n > 60 and bad == 0


def test_short_total_ranges_are_reported_as_import_issues(loaded):
    cur, s = loaded
    cur.execute("select code, sheet from import_issue where batch_id = %s and code in ('TDS_TOTAL_RANGE_SHORT', 'OS_TOTAL_RANGE_SHORT')", (s["batch_id"],))
    got = set(cur.fetchall())
    assert ("TDS_TOTAL_RANGE_SHORT", "HPCL") in got and ("OS_TOTAL_RANGE_SHORT", "IB DEPARTMENT") in got


def test_every_cause_named_in_the_reconciliation_has_a_plain_language_meaning(loaded):
    from chial_app.api.causes import CAUSES
    cur, s = loaded
    cur.execute("select reasons from fn_reconcile(%s) where reasons is not null", (s["batch_id"],))
    named = {part.split(" (")[0] for (r,) in cur.fetchall() for part in r.split("; ")}
    assert named and named <= set(CAUSES), named - set(CAUSES)


def test_verification_pack_lists_the_causes_and_the_ageing_differences(loaded, test_db):
    import io
    import openpyxl
    from chial_app.api import main as m
    from chial_app.importer.loader import connect
    cur, s = loaded
    conn = connect(test_db)
    m.DSN = test_db
    with conn.cursor(cursor_factory=__import__("psycopg2.extras", fromlist=["RealDictCursor"]).RealDictCursor) as c:
        c.execute("set search_path = chial, public")
        data = m.build_verification_pack(c, s["batch_id"])
    conn.close()
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert "What the causes mean" in wb.sheetnames
    review = [r[1] for r in wb["Differences to review"].iter_rows(min_row=2, values_only=True)]
    assert any(x and x.startswith("age_") for x in review)                       # ageing differences are now itemised too
