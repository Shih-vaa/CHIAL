"""Names & links: merging renamed contracts and linking contracts to parties, on the real contract workbook."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

XLSX = Path(__file__).resolve().parents[2] / "data" / "REVENUE CONTRACT DETAILS- MASTER FILE Commercial MIS.xlsx"
pytestmark = pytest.mark.skipif(not XLSX.exists(), reason="real contract workbook not in data/")


@pytest.fixture(scope="module")
def env(test_db):
    import chial_app.api.main as m
    from chial_app.importer.loader import connect, import_workbook
    m.DSN = test_db
    conn = connect(test_db)
    cur = conn.cursor()
    cur.execute("truncate chial.import_batch, chial.contract, chial.contract_space, chial.party restart identity cascade")
    conn.commit()
    stats = import_workbook(XLSX, test_db, progress=lambda *_: None)
    cur.execute("select sheet, snapshot_id from mis_snapshot where batch_id = %s", (stats["batch_id"],))
    ids = dict(cur.fetchall())
    cur.execute("""insert into party (party_code, legal_name) values ('PARX1', 'BHARAT SANCHAR NIGAM LIMITED'), ('PARX2', 'THREE VEE MARKETING PRIVATE LIMITED') returning party_id""")
    party_ids = [r[0] for r in cur.fetchall()]
    conn.commit()
    client = TestClient(m.app)
    yield dict(client=client, ids=ids, cur=cur, conn=conn, parties=party_ids, db=test_db)
    for link in client.get("/api/mis/links").json()["merges"]:                       # leave nothing behind for the other modules
        client.delete(f"/api/mis/merge/{link['contract_id']}")
    conn.close()


def counts(c, ids):
    return c.get("/api/mis/compare", params={"a": ids["July 2025"], "b": ids["Comm MIS July-26"]}).json()["counts"]


def pair_ids(c, ids):
    r = c.get("/api/mis/suggestions/renames", params={"a": ids["July 2025"], "b": ids["Comm MIS July-26"]}).json()
    bsnl = next(p for p in r["pairs"] if p["removed"]["licensee_name"].strip() == "BSNL")
    return r, bsnl["removed"]["contract_id"], bsnl["added"]["contract_id"]


def test_rename_suggestions_find_the_obvious_pairs(env):
    r, _from, _into = pair_ids(env["client"], env["ids"])
    names = {(p["removed"]["licensee_name"].strip(), p["added"]["licensee_name"].strip()) for p in r["pairs"]}
    assert ("BSNL", "BHARAT SANCHAR NIGAM LIMITED") in names
    assert any("Intelligence" in a and "Intelligence" in b for a, b in names)
    assert all(p["score"] >= 0.4 for p in r["pairs"])


def test_linking_two_names_changes_every_report_and_undo_restores(env):
    c, ids = env["client"], env["ids"]
    before = counts(c, ids)
    _r, frm, into = pair_ids(c, ids)
    assert c.post("/api/mis/merge", json={"from_id": frm, "into_id": into, "note": "test"}).json()["ok"]
    after = counts(c, ids)
    assert after["ADDED"] == before["ADDED"] - 1 and after["REMOVED"] == before["REMOVED"] - 1 and after["CHANGED"] == before["CHANGED"] + 1
    d = c.get(f"/api/mis/{ids['Comm MIS July-26']}/contracts/{into}").json()
    assert len(d["history"]) == 4 and [a["licensee_name"].strip() for a in d["aliases"]] == ["BSNL"]
    links = c.get("/api/mis/links").json()["merges"]
    assert links[0]["licensee_name"].strip() == "BSNL" and links[0]["canonical_id"] == into
    assert c.delete(f"/api/mis/merge/{frm}").json()["ok"]
    assert counts(c, ids) == before
    assert c.delete(f"/api/mis/merge/{frm}").status_code == 404           # nothing left to undo


def test_two_contracts_in_the_same_sheet_cannot_be_linked(env):
    c, ids = env["client"], env["ids"]
    rows = c.get(f"/api/mis/{ids['Comm MIS July-26']}/contracts").json()["rows"]
    r = c.post("/api/mis/merge", json={"from_id": rows[0]["contract_id"], "into_id": rows[1]["contract_id"]})
    assert r.status_code == 409 and "two different contracts" in r.json()["detail"]
    assert c.post("/api/mis/merge", json={"from_id": rows[0]["contract_id"], "into_id": rows[0]["contract_id"]}).status_code == 400


def test_links_survive_a_reimport_without_duplicating_contracts(env):
    from chial_app.importer.loader import import_workbook
    c, ids, cur = env["client"], env["ids"], env["cur"]
    _r, frm, into = pair_ids(c, ids)
    c.post("/api/mis/merge", json={"from_id": frm, "into_id": into})
    cur.execute("select count(*) from contract")
    n_before = cur.fetchone()[0]
    stats = import_workbook(XLSX, env["db"], progress=lambda *_: None)
    env["conn"].commit()
    cur.execute("select count(*) from contract")
    assert cur.fetchone()[0] == n_before                                  # the same 61 contracts, no new ones
    cur.execute("select sheet, snapshot_id from mis_snapshot where batch_id = %s", (stats["batch_id"],))
    new = dict(cur.fetchall())
    cmp = c.get("/api/mis/compare", params={"a": new["July 2025"], "b": new["Comm MIS July-26"]}).json()["counts"]
    assert cmp == counts(c, ids)                                           # the new snapshots see BSNL and Bharat Sanchar as one contract
    c.delete(f"/api/mis/merge/{frm}")


def test_party_link_unlink_and_remembered_for_next_import(env):
    c, ids, cur = env["client"], env["ids"], env["cur"]
    sid = ids["Comm MIS July-26"]
    rows = c.get("/api/mis/unlinked", params={"snapshot_id": sid}).json()["rows"]
    tv = next(r for r in rows if "Three Vee" in r["licensee_name"])
    assert tv["suggestions"] and tv["suggestions"][0]["party_code"] == "PARX2"
    assert c.post("/api/mis/party-link", json={"contract_id": tv["contract_id"], "party_id": env["parties"][1]}).json()["ok"]
    assert all(r["contract_id"] != tv["contract_id"] for r in c.get("/api/mis/unlinked", params={"snapshot_id": sid}).json()["rows"])
    cur.execute("select source, party_id from party_alias where alias_norm = (select licensee_norm from contract where contract_id = %s)", (tv["contract_id"],))
    assert cur.fetchone() == ("manual", env["parties"][1])
    d = c.get(f"/api/mis/{sid}/contracts/{tv['contract_id']}").json()
    assert d["party"]["party_code"] == "PARX2"
    assert c.delete(f"/api/mis/party-link/{tv['contract_id']}").json()["ok"]
    cur.execute("select count(*) from party_alias where source = 'manual'")
    assert cur.fetchone()[0] == 0
    assert any(r["contract_id"] == tv["contract_id"] for r in c.get("/api/mis/unlinked", params={"snapshot_id": sid}).json()["rows"])


def test_party_search(env):
    r = env["client"].get("/api/parties", params={"q": "sanchar"}).json()
    assert [p["party_code"] for p in r] == ["PARX1"]
