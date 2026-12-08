"""The client's real Commercial MIS workbook (skipped when the file is not present)."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

XLSX = Path(__file__).resolve().parents[2] / "data" / "REVENUE CONTRACT DETAILS- MASTER FILE Commercial MIS.xlsx"
pytestmark = pytest.mark.skipif(not XLSX.exists(), reason="real contract workbook not in data/")


@pytest.fixture(scope="module")
def loaded(test_db):
    from chial_app.importer.loader import connect, import_workbook
    stats = import_workbook(XLSX, test_db, progress=lambda *_: None)
    conn = connect(test_db)
    cur = conn.cursor()
    cur.execute("select sheet, snapshot_id from mis_snapshot where batch_id = %s", (stats["batch_id"],))
    yield cur, stats, dict(cur.fetchall())
    conn.close()


def test_four_sheets_48_contracts_each(loaded):
    cur, stats, ids = loaded
    assert stats["kind"] == "contracts" and set(ids) == {"Comm MIS MAR-25", "July 2025", "Comm MIS July-26", "July 2026"}
    cur.execute("select sheet, n_contracts, mis_month from mis_snapshot order by snapshot_id")
    rows = cur.fetchall()
    assert [r[1] for r in rows] == [48, 48, 48, 48]
    months = {r[0]: str(r[2]) for r in rows}
    assert months["Comm MIS MAR-25"] == "2025-07-01"          # the title wins over the tab name


def test_detail_sheets_reconcile_with_nothing_unexplained(loaded):
    cur, _stats, ids = loaded
    for sheet in ("Comm MIS July-26", "July 2025", "Comm MIS MAR-25"):
        cur.execute("select status, count(*) from fn_contract_recon(%s) group by 1", (ids[sheet],))
        got = dict(cur.fetchall())
        assert got.get("DIFF", 0) == 0, (sheet, got)
        assert got.get("MATCH", 0) > 100


def test_bird_airport_total_row_skips_a_rent_row(loaded):
    cur, _stats, ids = loaded
    cur.execute("select status, reasons from fn_contract_recon(%s) where licensee_name ilike '%%Bird Airport%%' and metric = 'monthly_total'", (ids["Comm MIS July-26"],))
    status, why = cur.fetchone()
    assert status == "EXPLAINED" and "row 136" in why


def test_summary_sheet_is_stale_against_the_detail_sheet(loaded):
    cur, _stats, ids = loaded
    cur.execute("select licensee_name, metric, status from fn_contract_cross_check(%s, %s) where status <> 'MATCH'", (ids["Comm MIS July-26"], ids["July 2026"]))
    bad = {(n.split()[0], m, s) for n, m, s in cur.fetchall()}
    assert ("Bird", "monthly_total", "DIFF") in bad and ("Parcom", "monthly_total", "BLANK IN SUMMARY") in bad


def test_contract_identity_holds_across_sheets_and_years(loaded):
    cur, _stats, ids = loaded
    cur.execute("select status, count(*) from fn_contract_compare(%s, %s) group by 1", (ids["July 2025"], ids["Comm MIS July-26"]))
    got = dict(cur.fetchall())
    assert got.get("CHANGED", 0) >= 30 and got.get("ADDED", 0) > 0 and got.get("REMOVED", 0) > 0
    # Saptagiri's food-and-beverage contract is worded differently in the summary sheet but is the same contract
    cur.execute("select count(*) from contract where licensee_norm like 'SAPTAGIRI RESTAURANT%' and first_facility ilike 'Master Concessionaire%'")
    assert cur.fetchone()[0] == 1


def test_mis_api(test_db, loaded):
    import chial_app.api.main as m
    m.DSN = test_db
    c = TestClient(m.app)
    _cur, _stats, ids = loaded
    sid = ids["Comm MIS July-26"]
    snaps = c.get("/api/mis/snapshots").json()
    assert {s["sheet"] for s in snaps} >= set(ids)
    r = c.get(f"/api/mis/{sid}/contracts").json()
    assert len(r["rows"]) == 48 and r["as_on"] == "2026-07-31" and r["totals"]["monthly_total"] > 5e7
    early = c.get(f"/api/mis/{sid}/contracts", params={"as_on": "2031-01-01"}).json()
    assert sum(1 for x in early["rows"] if x["status"] == "EXPIRED") > sum(1 for x in r["rows"] if x["status"] == "EXPIRED")
    cid = r["rows"][0]["contract_id"]
    d = c.get(f"/api/mis/{sid}/contracts/{cid}").json()
    assert d["lines"] and d["history"]
    assert c.get(f"/api/mis/{sid}/reconcile").json()["summary"]["monthly_total"]["MATCH"] >= 40
    assert c.get(f"/api/mis/{ids['July 2025']}/export.xlsx").content[:2] == b"PK"
    assert c.get(f"/api/batches/{snaps[0]['batch_id']}/export/verification.xlsx").content[:2] == b"PK"
