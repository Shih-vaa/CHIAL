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
