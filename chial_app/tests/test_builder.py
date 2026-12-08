"""Report builder: validation, safety, and that its numbers agree with the fixed reports."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

from chial_app.api import builder as b
from chial_app.api.builder_registry import DATASETS, STARTERS

DUES = Path(__file__).resolve().parents[2] / "data" / "Outstanding Dues Sheet from 01.08.2026 update.xlsx"
CONTRACTS = Path(__file__).resolve().parents[2] / "data" / "REVENUE CONTRACT DETAILS- MASTER FILE Commercial MIS.xlsx"


def spec(**kw):
    kw.setdefault("dataset", "accounts")
    return b.Spec(**kw)


def refused(**kw):
    with pytest.raises(HTTPException) as e:
        b.validate_spec(spec(**kw))
    return e.value.detail


# ------------------------------------------------------------------ definitions and validation (no database)

def test_registry_is_consistent_and_every_starter_is_valid():
    for key, ds in DATASETS.items():
        fk = [f["key"] for f in ds["fields"]]
        mk = [m["key"] for m in ds["measures"]]
        assert len(fk) == len(set(fk)) and len(mk) == len(set(mk)), key
        assert set(ds["params"]) <= {"dues_batch", "snapshot", "as_on", "prior_tds"}
        assert any(f["group"] for f in ds["fields"]) and ds["measures"]
    for st in STARTERS:
        b.validate_spec(b.Spec(**st["spec"], params={}))


def test_validation_refuses_what_it_should():
    assert "unknown dataset" in refused(dataset="nope")
    assert "cannot be used to group" in refused(group_by=["total_outstanding"])            # a raw number is not a group
    assert "cannot be used to group" in refused(group_by=["facility; drop table x"])
    assert "not a measure" in refused(group_by=["facility"], measures=["bogus"])
    assert "at most 4" in refused(group_by=["facility", "section", "bg_bank", "bg_status", "sd_status"])
    assert "cannot be used on" in refused(group_by=["facility"], filters=[dict(field="facility", op="gt", value="a")])
    assert "cannot be used on" in refused(group_by=["facility"], filters=[dict(field="facility", op="eq; select 1", value="a")])
    assert "two values" in refused(group_by=["facility"], filters=[dict(field="total_outstanding", op="between", value=[1])])
    assert "not a number" in refused(group_by=["facility"], filters=[dict(field="total_outstanding", op="gt", value="abc")])
    assert "not a date" in refused(dataset="invoices", group_by=["status"], filters=[dict(field="invoice_date", op="gt", value="soon")])
    assert "sort by one of the columns" in refused(group_by=["facility"], measures=["total_outstanding"], sort=dict(field="total_sd", dir="asc"))
    assert "different field" in refused(group_by=["facility"], pivot=dict(column="facility"))
    assert "at least one group-by" in refused(pivot=dict(column="facility"))
    assert "grouped report" in refused(mode="detail", columns=["party_name"], filters=[dict(field="total:accounts", op="gt", value=1)])
    assert "at most" in refused(group_by=["facility"], filters=[dict(field="facility", op="eq", value="x")] * 9)


def test_values_are_bound_never_written_into_the_sql():
    ds, fields, measures, v = b.validate_spec(spec(group_by=["facility"], measures=["total_outstanding"],
                                                  filters=[dict(field="facility", op="eq", value="x'; drop table chial.party; --"),
                                                           dict(field="total:sd_cover", op="gt", value="5")]))
    params = {}
    sql, _cols = b.build_sql(ds, fields, measures, v, params)
    assert "drop table" not in sql and "%(f0)s" in sql and "having" in sql and "%(h1)s" in sql
    assert params["f0"] == "x'; drop table chial.party; --" and params["h1"] == 0.05            # a percent filter is entered as percent


def test_percent_filters_are_entered_as_percent():
    *_x, v = b.validate_spec(spec(group_by=["facility"], measures=["sd_cover"], filters=[dict(field="total:sd_cover", op="lt", value="50")]))
    assert v["filters"][0]["value"] == 0.5


# ------------------------------------------------------------------ against the real workbooks

real = pytest.mark.skipif(not (DUES.exists() and CONTRACTS.exists()), reason="real workbooks not in data/")


@pytest.fixture(scope="module")
def world(test_db):
    import chial_app.api.main as m
    from chial_app.importer.loader import connect, import_workbook
    m.DSN = test_db
    conn = connect(test_db)
    cur = conn.cursor()
    cur.execute("truncate chial.import_batch, chial.contract, chial.contract_space, chial.party, chial.saved_report restart identity cascade")
    conn.commit()
    d = import_workbook(DUES, test_db, progress=lambda *_: None)
    c = import_workbook(CONTRACTS, test_db, progress=lambda *_: None)
    sid = next(s["snapshot_id"] for s in c["snapshots"] if s["sheet"] == "Comm MIS July-26")
    conn.close()
    return dict(client=TestClient(m.app), batch=d["batch_id"], snap=sid, db=test_db)


def run(w, **kw):
    kw.setdefault("params", {})
    kw["params"] = {**dict(batch_id=w["batch"], snapshot_id=w["snap"], as_on="2026-08-14"), **kw["params"]}
    r = w["client"].post("/api/builder/run", json=kw)
    assert r.status_code == 200, r.text
    return r.json()


@real
def test_accounts_total_equals_the_total_outstanding_report(world):
    w = world
    r = run(w, dataset="accounts", group_by=[], measures=["total_outstanding", "interest_incl_gst", "accounts"])
    fixed = w["client"].get(f"/api/batches/{w['batch']}/total-outstanding", params={"as_on": "2026-08-14"}).json()
    want = fixed["totals"]["total_outstanding"] + fixed["court_case_totals"]["total_outstanding"]
    assert abs(float(r["rows"][0]["total_outstanding"]) - want) < 1


@real
def test_dues_lines_by_party_adds_up_to_the_engine(world):
    w = world
    r = run(w, dataset="dues_lines", group_by=["party"], measures=["outstanding", "bills"], limit=5000)
    total = sum(float(x["outstanding"]) for x in r["rows"])
    assert abs(total - float(r["totals"]["outstanding"])) < 0.01
    from chial_app.importer.loader import connect
    conn = connect(w["db"])
    cur = conn.cursor()
    cur.execute("select sum(bills_outstanding) from fn_account_summary(%s, date '2026-08-14')", (w["batch"],))
    assert abs(total - float(cur.fetchone()[0])) < 1                                    # the engine's own sum of bill balances
    conn.close()


@real
def test_pivot_cells_rows_and_columns_all_add_up(world):
    w = world
    flat = run(w, dataset="dues_lines", group_by=[], measures=["bills"])["rows"][0]["bills"]
    p = run(w, dataset="dues_lines", group_by=["year_kind"], measures=["bills"], pivot=dict(column="payment_status", measure="bills"))
    assert [c["label"] for c in p["columns"]][:2] == ["Prior / current financial year", "Open"]
    keys = [c["key"] for c in p["columns"] if c["key"].startswith("pv")]
    assert sum(float(r[k] or 0) for r in p["rows"] for k in keys) == float(flat) == float(p["totals"]["row_total"])
    for r in p["rows"]:
        assert abs(sum(float(r.get(k) or 0) for k in keys) - float(r["row_total"])) < 1e-6


@real
def test_filters_having_in_contains_between_and_detail_mode(world):
    w = world
    open_n = run(w, dataset="dues_lines", group_by=[], measures=["bills"], filters=[dict(field="payment_status", op="eq", value="Open")])["rows"][0]["bills"]
    assert 0 < open_n < run(w, dataset="dues_lines", group_by=[], measures=["bills"])["rows"][0]["bills"]
    big = run(w, dataset="accounts", group_by=["party_name"], measures=["total_outstanding"], filters=[dict(field="total:total_outstanding", op="gt", value="20000000")], limit=100)
    assert 0 < len(big["rows"]) < 10 and all(float(x["total_outstanding"]) > 2e7 for x in big["rows"])
    each = run(w, dataset="accounts", group_by=["party_name"], measures=["total_outstanding"], filters=[dict(field="total_outstanding", op="gt", value="20000000")], limit=100)
    assert len(each["rows"]) <= len(big["rows"])                                       # "total_outstanding" filters rows, "total:total_outstanding" filters the group totals
    inn = run(w, dataset="invoices", group_by=["status"], measures=["invoices"], filters=[dict(field="status", op="in", value="MATCH, NOT IN LEDGER")])
    assert {x["status"] for x in inn["rows"]} == {"MATCH", "NOT IN LEDGER"}
    con = run(w, dataset="invoices", group_by=["party"], measures=["invoices"], filters=[dict(field="party", op="contains", value="interglobe")])
    assert con["rows"] and all("INTERGLOBE" in x["party"] for x in con["rows"])
    btw = run(w, dataset="invoices", mode="detail", columns=["invoice_no", "invoice_date", "total"], filters=[dict(field="invoice_date", op="between", value=["2025-03-01", "2025-03-31"])],
              sort=dict(field="total", dir="desc"), limit=5)
    assert len(btw["rows"]) == 5 and all("2025-03" in str(x["invoice_date"]) for x in btw["rows"])
    assert [float(x["total"]) for x in btw["rows"]] == sorted((float(x["total"]) for x in btw["rows"]), reverse=True)


@real
def test_other_datasets_agree_with_their_own_reports(world):
    w = world
    inv = run(w, dataset="invoices", group_by=["status"], measures=["invoices"])
    fixed = w["client"].get(f"/api/batches/{w['batch']}/invoice-check").json()
    assert {x["status"]: x["invoices"] for x in inv["rows"]} == {s["status"]: s["invoices"] for s in fixed["statuses"]}
    mis = run(w, dataset="contracts", group_by=["category"], measures=["contracts", "monthly_total"], params=dict(as_on="2026-07-31"))
    fx = w["client"].get(f"/api/mis/{w['snap']}/contracts").json()
    assert sum(x["contracts"] for x in mis["rows"]) == 48 and abs(float(mis["totals"]["monthly_total"]) - fx["totals"]["monthly_total"]) < 1
    lines = run(w, dataset="contract_lines", group_by=["rent_basis"], measures=["lines", "rent"], params=dict(as_on="2026-07-31"))
    assert sum(x["lines"] for x in lines["rows"]) == 94
    dep = run(w, dataset="deposits", group_by=["sd_type"], measures=["amount"])
    assert abs(float(dep["totals"]["amount"]) - 642901668) < 1                          # the report's own grand total of deposits


@real
def test_errors_are_plain_and_nothing_is_written(world):
    w = world
    c = w["client"]
    r = c.post("/api/builder/run", json=dict(dataset="accounts", group_by=["facility"], params={"batch_id": 999999}))
    assert r.status_code == 404
    r = c.post("/api/builder/run", json=dict(dataset="contracts", group_by=["category"], params={}))
    assert r.status_code == 400 and "contract sheet" in r.json()["detail"]
    r = c.post("/api/builder/run", json=dict(dataset="invoices", group_by=["status", "party"], pivot=dict(column="invoice_type", measure="invoices"), measures=["invoices"],
                                              filters=[], params={"batch_id": w["batch"]}))
    assert r.status_code == 200                                                         # 8 invoice types spread across columns is fine
    r = c.post("/api/builder/run", json=dict(dataset="invoices", group_by=["status"], pivot=dict(column="party", measure="invoices"), measures=["invoices"], params={"batch_id": w["batch"]}))
    assert r.status_code == 400 and "different values" in r.json()["detail"]
    v = c.post("/api/builder/run", json=dict(dataset="accounts", group_by=["facility"], filters=[dict(field="facility", op="eq", value="x'; drop table chial.party; --")],
                                              params={"batch_id": w["batch"]})).json()
    assert v["rows"] == []
    assert c.get("/api/builder/values", params=dict(dataset="accounts", field="facility", batch_id=w["batch"], as_on="2026-08-14")).json()
    cur_count = c.get("/api/builder/datasets").status_code
    assert cur_count == 200
    assert c.post("/api/builder/run", json=dict(dataset="accounts", group_by=["facility"], params={"batch_id": w["batch"]})).json()["meta"]["rows"] > 5


@real
def test_saved_reports_and_excel_export(world):
    c, w = world["client"], world
    body = dict(name="Mine", description="x", spec=dict(dataset="accounts", group_by=["facility"], measures=["total_outstanding"], filters=[], limit=10, params={"batch_id": 1}))
    rid = c.post("/api/builder/reports", json=body).json()["id"]
    assert c.post("/api/builder/reports", json=dict(body, name="MINE")).status_code == 409
    assert c.post("/api/builder/reports", json=dict(name="Bad", spec=dict(dataset="accounts", group_by=["nope"]))).status_code == 400
    assert c.post("/api/builder/reports", json=dict(name="Worse", spec=dict(no="dataset"))).status_code == 400
    lst = c.get("/api/builder/reports").json()
    assert len(lst["starters"]) == len(STARTERS) and [s["name"] for s in lst["saved"]] == ["Mine"] and "params" not in lst["saved"][0]["spec"]
    assert c.put(f"/api/builder/reports/{rid}", json=dict(body, name="Renamed")).json()["ok"]
    x = c.post("/api/builder/export.xlsx", json=dict(dataset="deposits", group_by=["sd_type"], measures=["amount"], params={"batch_id": w["batch"]}))
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert c.delete(f"/api/builder/reports/{rid}").json()["ok"] and c.delete(f"/api/builder/reports/{rid}").status_code == 404
