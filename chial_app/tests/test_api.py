from pathlib import Path

import pytest
from fastapi.testclient import TestClient

XLSX = Path(__file__).resolve().parents[2] / "data" / "Outstanding Dues Sheet from 01.08.2026 update.xlsx"
pytestmark = pytest.mark.skipif(not XLSX.exists(), reason="real dues workbook not in data/")


@pytest.fixture(scope="module")
def client(test_db):
    import chial_app.api.main as m
    m.DSN = test_db
    from chial_app.importer.loader import import_dues
    stats = import_dues(XLSX, test_db, progress=lambda *_: None)
    c = TestClient(m.app)
    c.batch = stats["batch_id"]
    return c


def test_total_outstanding_report(client):
    r = client.get(f"/api/batches/{client.batch}/total-outstanding").json()
    assert r["as_on"] == "2026-08-14" and len(r["rows"]) >= 60
    assert r["totals"]["total_outstanding"] > 1e8
    # as-on date is a real parameter: an earlier date changes the answer
    early = client.get(f"/api/batches/{client.batch}/total-outstanding", params={"as_on": "2025-03-31"}).json()
    assert early["totals"]["total_outstanding"] != r["totals"]["total_outstanding"]


def test_reconcile_and_exceptions(client):
    r = client.get(f"/api/batches/{client.batch}/reconcile", params={"metric": "total_outstanding"}).json()
    assert r["summary"]["total_outstanding"]["MATCH"] >= 50
    e = client.get(f"/api/batches/{client.batch}/exceptions", params={"code": "MANUAL_ADJUSTMENT"}).json()
    assert len(e["rows"]) >= 8


def test_excel_export(client):
    r = client.get(f"/api/batches/{client.batch}/export/total-outstanding.xlsx", params={"as_on": "2026-08-14"})
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_ledger_and_dashboard(client):
    rows = client.get(f"/api/batches/{client.batch}/total-outstanding").json()["rows"]
    aid = rows[0]["account_id"]
    led = client.get(f"/api/batches/{client.batch}/accounts/{aid}/ledger").json()
    assert led["lines"] and led["summary"]
    d = client.get(f"/api/batches/{client.batch}/dashboard").json()
    assert d["outstanding"] > 0
