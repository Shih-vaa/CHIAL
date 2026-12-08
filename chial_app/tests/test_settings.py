"""Settings: the rules the client can change. Defaults must equal Excel's behaviour, each rule must change what the engine says,
a preview must leave nothing behind, and every change must be logged and reversible."""
import datetime as dt
import json
import re
from pathlib import Path

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2.extras import Json

from chial_app.api import settings_registry as reg
from test_contracts_engine import contract, line as cline
from test_engine import add_line, calc

D = dt.date
ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ fixtures

@pytest.fixture(autouse=True)
def clean_settings(test_db):
    def wipe():
        c = psycopg2.connect(test_db)
        c.autocommit = True
        with c.cursor() as cur:
            cur.execute("truncate chial.setting, chial.setting_log, chial.facility_group_map, chial.facility_group restart identity cascade")
        c.close()
    wipe()
    yield
    wipe()


@pytest.fixture()
def api(test_db):
    import chial_app.api.main as m
    m.DSN = test_db
    return TestClient(m.app)


def put_setting(cur, key, value):
    cur.execute("insert into chial.setting (key, value) values (%s, %s) on conflict (key) do update set value = excluded.value", (key, Json(value)))


def one(cur, sql, *args):
    cur.execute(sql, args)
    return cur.fetchone()


def rows(test_db, sql, *args):
    c = psycopg2.connect(test_db)
    with c.cursor() as cur:
        cur.execute(sql, args)
        out = cur.fetchall()
    c.close()
    return out


# ------------------------------------------------------------------ the registry (no database)

def test_registry_defaults_equal_the_defaults_written_into_the_sql():
    """The default lives at each fn_setting_* call (SQL, builder) and in the registry; they must not drift apart."""
    pat = re.compile(r"fn_setting(?:_text|_num|_bool)?\(\s*'([a-z_.]+)'\s*,\s*('[^']*'(?:::jsonb)?|[-\d.]+|true|false)\s*\)")
    found: dict[str, set] = {}
    for f in [ROOT / "db" / "schema.sql", *(ROOT / "api").glob("*.py")]:
        for key, raw in pat.findall(f.read_text()):
            found.setdefault(key, set()).add(raw)
    assert set(found) == set(reg.BY_KEY), "every setting is read by the engine, and the engine reads nothing unregistered"

    def parse(raw):
        raw = raw.removesuffix("::jsonb").strip("'")
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    for key, raws in found.items():
        for raw in raws:
            assert parse(raw) == reg.default_of(key), f"{key}: SQL says {raw}, registry says {reg.default_of(key)}"


def test_validate_accepts_good_values_and_refuses_bad_ones_in_plain_words():
    assert reg.validate("interest.basis", "split") == "split"
    assert reg.validate("interest.current_year_only", True) is True
    assert reg.validate("contracts.gst_pct", "0.12") == 0.12
    assert reg.validate("alerts.expiry_warning_days", 45.0) == 45
    assert reg.validate("ageing.cutoffs", [90, "180", 365.0, 730]) == [90, 180, 365, 730]
    bad = [("interest.basis", "weekly"), ("interest.rate_source", None), ("tds.prior_in_outstanding", "yes"), ("contracts.gst_pct", 1.5),
           ("contracts.gst_pct", "abc"), ("contracts.cam_default_pct", -0.1), ("alerts.expiry_warning_days", 0), ("alerts.expiry_warning_days", 5000),
           ("ageing.cutoffs", [180, 180, 365, 730]), ("ageing.cutoffs", [180, 365, 730]), ("ageing.cutoffs", [0, 1, 2, 3]), ("ageing.cutoffs", ["a", 1, 2, 3]),
           ("no.such.key", 1)]
    for key, value in bad:
        with pytest.raises(ValueError) as e:
            reg.validate(key, value)
        assert str(e.value)


# ------------------------------------------------------------------ each rule changes the engine

def test_defaults_are_excels_rules(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, rate=0.12, realised_amount=100000.0, real_date=D(2026, 5, 21))     # 40 days late at the line's own 12%
    add_line(cur, aid, bid, 2, bill_date=D(2026, 2, 1), due_date=D(2026, 2, 11))                  # prior-year bill, unpaid
    a, b = calc(cur, bid, D(2026, 8, 14))
    assert round(float(a["interest"]), 2) == round(100000 * 0.12 * 40 / 365, 2)
    assert float(b["interest"]) > 0
    assert a["ageing"] is None and b["ageing"] == "6 Months - 1 Year"       # paid line: no bucket; 184 days past due


def test_rate_source_policy_ignores_the_rate_typed_in_the_ledger(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, rate=0.12, realised_amount=100000.0, real_date=D(2026, 5, 21))
    put_setting(cur, "interest.rate_source", "policy")
    (r,) = calc(cur, bid, D(2026, 8, 14))
    assert round(float(r["interest"]), 2) == 1972.60                  # the policy's 18%, not the ledger's 12%
    cur.execute("update chial.interest_policy set base_rate = 0.09")
    (r,) = calc(cur, bid, D(2026, 8, 14))
    assert round(float(r["interest"]), 2) == round(100000 * 0.09 * 40 / 365, 2)   # and editing the policy rate moves it


def test_split_basis_charges_the_unpaid_part_up_to_the_as_on_date(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, realised_amount=40000.0, real_date=D(2026, 5, 21))      # due 11-Apr: 40,000 paid 40 days late, 60,000 still unpaid (125 days)
    (full,) = calc(cur, bid, D(2026, 8, 14))
    assert round(float(full["interest"]), 2) == 1972.60                                # Excel: the full bill to the payment date
    put_setting(cur, "interest.basis", "split")
    (split,) = calc(cur, bid, D(2026, 8, 14))
    assert round(float(split["interest"]), 2) == round(0.18 * (40000 * 40 + 60000 * 125) / 365, 2) == 4487.67
    assert round(float(split["interest_gst"]), 2) == round(4487.67 * 0.18, 2)


def test_current_year_only_leaves_out_interest_on_earlier_years(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, bill_date=D(2026, 2, 1), due_date=D(2026, 2, 11))
    add_line(cur, aid, bid, 2)                                                           # April 2026: current year
    put_setting(cur, "interest.current_year_only", True)
    prior, current = calc(cur, bid, D(2026, 8, 14))
    assert float(prior["interest"]) == 0 and float(prior["interest_gst"]) == 0
    assert float(current["interest"]) > 0
    assert float(prior["outstanding"]) == 100000.0                                     # only interest is affected, never the balance


def test_ageing_cutoffs_move_the_buckets(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1)                                                           # 125 days past due
    assert calc(cur, bid, D(2026, 8, 14))[0]["ageing"] == "6 Months"
    put_setting(cur, "ageing.cutoffs", [90, 365, 730, 1095])
    assert calc(cur, bid, D(2026, 8, 14))[0]["ageing"] == "6 Months - 1 Year"           # now the 2nd bucket
    assert one(cur, "select chial.fn_ageing_bucket(100)")[0] == "6 Months - 1 Year"
    assert one(cur, "select chial.fn_ageing_bucket(100, 180, 365, 730, 1095)")[0] == "6 Months"   # the pure version ignores settings


def test_prior_year_tds_setting_is_the_default_but_an_explicit_choice_wins(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, bill_date=D(2026, 2, 1), due_date=D(2026, 2, 11), realised_amount=100000.0, real_date=D(2026, 2, 11),
             tds_booked=10000.0, tds_26as=0.0, tds_tracked=True)
    add_line(cur, aid, bid, 2, realised_amount=100000.0, real_date=D(2026, 4, 11), tds_booked=5000.0, tds_26as=0.0, tds_tracked=True)
    cur.execute("insert into chial.account_input (batch_id, account_id, advance) values (%s, %s, 2000)", (bid, aid))
    q = "select total_outstanding, tds_outstanding from chial.fn_account_summary(%s, date '2026-08-14'%s)"
    assert [float(x) for x in one(cur, q % ("%s", ""), bid)] == [8000.0, 5000.0]
    put_setting(cur, "tds.prior_in_outstanding", False)
    assert [float(x) for x in one(cur, q % ("%s", ""), bid)] == [-2000.0, 15000.0]             # the setting is the default...
    assert [float(x) for x in one(cur, q % ("%s", ", true"), bid)] == [8000.0, 5000.0]         # ...an explicit argument still wins
    assert float(one(cur, "select sum(total_outstanding) from chial.fn_total_outstanding(%s, date '2026-08-14')", bid)[0]) == -2000.0


def test_contract_gst_and_default_cam_come_from_settings(db):
    conn, cur, aid, bid = db
    cur.execute("truncate chial.contract, chial.contract_space restart identity cascade")
    cur.execute("insert into chial.mis_snapshot (batch_id, sheet, kind, mis_month) values (%s, 'S1', 'DETAIL', date '2026-07-01') returning snapshot_id", (bid,))
    sid = cur.fetchone()[0]
    cid = contract(cur, sid, "A", "Alpha")
    cline(cur, sid, cid, 7, rent_basis="FIXED", rent_input=100000)                       # no CAM rule on the line
    cid2 = contract(cur, sid, "B", "Beta", sno=2, row=9)
    cline(cur, sid, cid2, 9, rent_basis="FIXED", rent_input=100000, cam_pct=0.20)         # its own CAM rule

    def calc_lines():
        cur.execute("select rent, cam, gst from chial.fn_contract_lines(%s) order by row_no", (sid,))
        return [[round(float(x), 2) for x in r] for r in cur.fetchall()]
    assert calc_lines() == [[100000, 10000, 19800], [100000, 20000, 21600]]
    put_setting(cur, "contracts.cam_default_pct", 0.05)
    put_setting(cur, "contracts.gst_pct", 0.12)
    assert calc_lines() == [[100000, 5000, 12600], [100000, 20000, 14400]]               # only the line without a rule follows the default
    cur.execute("select cam, gst from chial.fn_contract_lines(%s, 0.18, 0.10) order by row_no", (sid,))
    assert [[round(float(x), 2) for x in r] for r in cur.fetchall()] == [[10000, 19800], [20000, 21600]]   # explicit arguments still win
    cur.execute("select sum(monthly_cam), sum(monthly_gst) from chial.fn_contract_mis(%s, date '2026-07-31')", (sid,))
    assert [round(float(x), 2) for x in cur.fetchone()] == [25000.0, 27000.0]                   # the MIS follows the same settings


# ------------------------------------------------------------------ the settings API

def test_get_settings_lists_every_rule_with_excels_default_marked(api):
    d = api.get("/api/settings").json()
    keys = [s["key"] for g in d["groups"] for s in g["settings"]]
    assert sorted(keys) == sorted(reg.BY_KEY)
    assert all(not s["changed"] for g in d["groups"] for s in g["settings"])
    assert d["values"] == {s["key"]: s["default"] for s in reg.SETTINGS}
    assert all("CONFIRM" in a for a in d["assumptions"] if a.startswith(("Interest", "Part-paid", "Prior-year", "Ageing")))


def test_put_validates_stores_only_non_defaults_logs_and_reset_restores(api, test_db):
    r = api.put("/api/settings/values", json={"values": {"ageing.cutoffs": [10, 5, 7, 9]}})
    assert r.status_code == 400 and "increasing" in r.json()["detail"]
    r = api.put("/api/settings/values", json={"values": {"interest.basis": "split", "alerts.expiry_warning_days": 45}, "note": "client call 8 Dec"})
    assert r.status_code == 200 and sorted(r.json()["changed"]) == ["alerts.expiry_warning_days", "interest.basis"]
    assert rows(test_db, "select key from chial.setting order by key") == [("alerts.expiry_warning_days",), ("interest.basis",)]
    log = api.get("/api/settings").json()["log"]
    assert {l["key"] for l in log} == {"alerts.expiry_warning_days", "interest.basis"} and all(l["note"] == "client call 8 Dec" for l in log)
    assert [l["new_text"] for l in log if l["key"] == "alerts.expiry_warning_days"] == ["45"]
    assert [l["old_text"] for l in log if l["key"] == "interest.basis"] == [next(o["label"] for o in reg.BY_KEY["interest.basis"]["options"] if o["value"] == "full_bill")]
    a = api.get("/api/settings").json()["assumptions"]
    assert any("changed in Settings" in x for x in a) and any("unpaid part" in x for x in a)
    # setting a rule back to Excel's value removes the stored row instead of keeping a copy of the default
    api.put("/api/settings/values", json={"values": {"interest.basis": "full_bill"}})
    assert rows(test_db, "select key from chial.setting") == [("alerts.expiry_warning_days",)]
    r = api.post("/api/settings/reset", json={"group": "alerts"})
    assert r.json()["values"]["alerts.expiry_warning_days"] == 90
    assert rows(test_db, "select count(*) from chial.setting") == [(0,)]
    assert rows(test_db, "select count(*) from chial.setting_log") == [(4,)]


def test_preview_shows_the_impact_and_leaves_nothing_behind(api, db, test_db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, realised_amount=40000.0, real_date=D(2026, 5, 21))
    conn.commit()
    r = api.post("/api/settings/preview", json={"values": {"interest.basis": "split"}})
    assert r.status_code == 200, r.text
    by = {x["key"]: x for x in r.json()["rows"]}
    assert r.json()["changed"] == ["interest.basis"]
    want = (0.18 * (40000 * 40 + 60000 * 125) / 365 - 100000 * 0.18 * 40 / 365) * 1.18
    assert abs(by["interest"]["change"] - want) < 0.01
    assert by["os"]["change"] == 0                                                         # the balance does not move
    assert rows(test_db, "select count(*) from chial.setting") == [(0,)] and rows(test_db, "select count(*) from chial.setting_log") == [(0,)]
    assert api.get("/api/settings/values").json()["interest.basis"] == "full_bill"
    assert api.post("/api/settings/preview", json={"values": {"interest.basis": "weekly"}}).status_code == 400


def test_the_report_defaults_follow_the_setting(api, db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, bill_date=D(2026, 2, 1), due_date=D(2026, 2, 11), realised_amount=100000.0, real_date=D(2026, 2, 11),
             tds_booked=10000.0, tds_26as=0.0, tds_tracked=True)
    conn.commit()
    url = f"/api/batches/{bid}/total-outstanding"
    tot = lambda **p: api.get(url, params=dict(as_on="2026-08-14", **p)).json()["totals"]["total_outstanding"]   # noqa: E731
    assert tot() == 10000.0
    api.put("/api/settings/values", json={"values": {"tds.prior_in_outstanding": False}})
    assert tot() == 0.0 and tot(prior_tds_in_outstanding="true") == 10000.0
    a = api.get(url, params=dict(as_on="2026-08-14")).json()["assumptions"]
    assert any("not added to outstanding" in x for x in a)


# ------------------------------------------------------------------ interest policies

def test_interest_policies_create_edit_assign_and_the_guard_rails(api, db, test_db):
    conn, cur, aid, bid = db
    conn.commit()
    std = api.get("/api/settings").json()["policies"][0]["policy_id"]
    assert api.post("/api/settings/policies", json={"code": "bad code", "name": "x", "base_rate": 0.1, "gst_rate": 0.18}).status_code == 400
    assert api.post("/api/settings/policies", json={"code": "NAB9", "name": "NABARD", "base_rate": 1.5, "gst_rate": 0.18}).status_code == 400
    r = api.post("/api/settings/policies", json={"code": "nab9", "name": "NABARD", "base_rate": 0.09, "gst_rate": 0.18, "note": "9%"})
    assert r.status_code == 200
    pid = r.json()["policy_id"]
    assert api.post("/api/settings/policies", json={"code": "NAB9", "name": "again", "base_rate": 0.09, "gst_rate": 0.18}).status_code == 409

    # moving the account to the policy changes the interest; editing the policy rate changes it again and is logged
    add_line(cur, aid, bid, 1, realised_amount=100000.0, real_date=D(2026, 5, 21))
    conn.commit()
    assert api.put("/api/settings/accounts-policy", json={"account_ids": [aid], "policy_id": pid}).json() == {"updated": 1}
    interest = lambda: round(float(one(cur, "select interest from chial.fn_line_calc(%s, date '2026-08-14')", bid)[0]), 2)   # noqa: E731
    conn.commit()
    assert interest() == round(100000 * 0.09 * 40 / 365, 2)
    api.put(f"/api/settings/policies/{pid}", json={"name": "NABARD", "base_rate": 0.12, "gst_rate": 0.18})
    conn.commit()
    assert interest() == round(100000 * 0.12 * 40 / 365, 2)
    assert any(l["key"] == f"policy:{pid}" for l in api.get("/api/settings").json()["log"])

    # a date window on the policy changes the rate for bills due in it
    assert api.post(f"/api/settings/policies/{pid}/rules", json={"rate": 0.05}).status_code == 400
    rid = api.post(f"/api/settings/policies/{pid}/rules", json={"due_from": "2026-04-01", "rate": 0.05}).json()["rule_id"]
    conn.commit()
    assert interest() == round(100000 * 0.05 * 40 / 365, 2)
    assert api.delete(f"/api/settings/rules/{rid}").status_code == 200 and api.delete(f"/api/settings/rules/{rid}").status_code == 404

    # guard rails: the standard policy stays, and a policy in use cannot be deleted
    assert api.delete(f"/api/settings/policies/{std}").status_code == 409
    assert api.delete(f"/api/settings/policies/{pid}").status_code == 409
    api.put("/api/settings/accounts-policy", json={"account_ids": [aid], "policy_id": std})
    assert api.delete(f"/api/settings/policies/{pid}").status_code == 200
    assert [a["display_name"] for a in api.get("/api/settings/accounts", params={"q": "test"}).json()] == ["Test party"]


# ------------------------------------------------------------------ facility groups

def test_facility_groups_map_labels_and_flow_into_reports_and_the_builder(api, db, test_db):
    conn, cur, aid, bid = db
    cur.execute("insert into chial.account (account_key, display_name, policy_id) select 'A2', 'Second', policy_id from chial.account where account_id = %s returning account_id", (aid,))
    aid2 = cur.fetchone()[0]
    for acc, fac in ((aid, "Aviation Fuel"), (aid2, "Check-in counters")):
        cur.execute("insert into chial.account_input (batch_id, account_id, facility) values (%s, %s, %s)", (bid, acc, fac))
    add_line(cur, aid, bid, 1)
    add_line(cur, aid2, bid, 1, bill_amount=50000.0)
    conn.commit()

    g1 = api.post("/api/settings/facility-groups", json={"name": "Fuel", "is_traffic": False}).json()["group_id"]
    g2 = api.post("/api/settings/facility-groups", json={"name": "Airlines", "is_traffic": True}).json()["group_id"]
    assert api.post("/api/settings/facility-groups", json={"name": "fuel"}).status_code == 409
    assert api.post("/api/settings/facility-groups", json={"name": "  "}).status_code == 400
    f = api.get("/api/settings/facilities").json()
    assert {x["facility"]: x["group_id"] for x in f["facilities"]} == {"Aviation Fuel": None, "Check-in counters": None}

    assert api.put("/api/settings/facility-map", json={"assignments": [{"facility": "Aviation Fuel", "group_id": g1}, {"facility": "Check-in counters", "group_id": g2}]}).json() == {"updated": 2}
    assert api.put("/api/settings/facility-map", json={"assignments": [{"facility": "Aviation Fuel", "group_id": 9999}]}).status_code == 404

    d = api.get(f"/api/batches/{bid}/total-outstanding", params={"as_on": "2026-08-14"}).json()
    by = {r["party_name"]: (r["facility_group"], r["is_traffic"]) for r in d["rows"] if r["section"] == "MAIN"}
    assert by == {"Test party": ("Fuel", False), "Second": ("Airlines", True)}

    def build(group_by):
        r = api.post("/api/builder/run", json=dict(dataset="accounts", group_by=group_by, measures=["total_outstanding"], params=dict(batch_id=bid, as_on="2026-08-14")))
        assert r.status_code == 200, r.text
        return {tuple(row[g] for g in group_by): float(row["total_outstanding"]) for row in r.json()["rows"]}
    assert build(["facility_group"]) == {("Fuel",): 100000.0, ("Airlines",): 50000.0}
    assert build(["traffic"]) == {("Non-traffic",): 100000.0, ("Traffic",): 50000.0}
    lines = api.post("/api/builder/run", json=dict(dataset="dues_lines", group_by=["traffic"], measures=["outstanding"], params=dict(batch_id=bid, as_on="2026-08-14")))
    assert {r["traffic"]: float(r["outstanding"]) for r in lines.json()["rows"]} == {"Non-traffic": 100000.0, "Traffic": 50000.0}

    # unclassify one group: its accounts become '(not classified)', and deleting a group leaves its labels ungrouped
    api.put(f"/api/settings/facility-groups/{g2}", json={"name": "Airlines", "is_traffic": None})
    assert build(["traffic"]) == {("Non-traffic",): 100000.0, ("(not classified)",): 50000.0}
    assert api.delete(f"/api/settings/facility-groups/{g1}").status_code == 200
    assert build(["facility_group"]) == {("(not grouped)",): 100000.0, ("Airlines",): 50000.0}
    assert api.delete(f"/api/settings/facility-groups/{g1}").status_code == 404


def test_guarantee_status_uses_the_warning_window_from_settings(api, db):
    conn, cur, aid, bid = db
    cur.execute("insert into chial.account_input (batch_id, account_id, facility) values (%s, %s, 'F')", (bid, aid))
    cur.execute("insert into chial.bank_guarantee (batch_id, account_id, amount, bank, bg_date, valid_upto) values (%s, %s, 500000, 'SBI', date '2025-10-20', date '2026-10-20')", (bid, aid))
    add_line(cur, aid, bid, 1)
    conn.commit()

    def status():
        r = api.post("/api/builder/run", json=dict(dataset="accounts", group_by=["bg_status"], measures=["accounts"], params=dict(batch_id=bid, as_on="2026-08-14")))
        assert r.status_code == 200, r.text
        return [row["bg_status"] for row in r.json()["rows"]]
    assert status() == ["Expiring soon"]                                                   # expires in 67 days; the default window is 90
    api.put("/api/settings/values", json={"values": {"alerts.expiry_warning_days": 30}})
    assert status() == ["Valid beyond the warning window"]
    api.put("/api/settings/values", json={"values": {"alerts.expiry_warning_days": 120}})
    assert status() == ["Expiring soon"]
    assert api.get(f"/api/batches/{bid}/dashboard", params={"as_on": "2026-08-14"}).json()["expiry_warning_days"] == 120


def test_excel_export_uses_the_live_rules_in_its_headings_and_notes(api, db):
    import io
    import openpyxl
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1)
    conn.commit()
    url = f"/api/batches/{bid}/export/total-outstanding.xlsx"

    def sheet():
        r = api.get(url, params={"as_on": "2026-08-14"})
        assert r.status_code == 200
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        return ws["A2"].value, [c.value for c in ws[4]]
    note, heads = sheet()
    assert "6 Months - 1 Year" in heads and "CONFIRM" in note
    api.put("/api/settings/values", json={"values": {"ageing.cutoffs": [90, 180, 365, 730], "interest.basis": "split"}})
    note, heads = sheet()
    assert "Up to 90 days" in heads and "90 - 180 days" in heads and "Over 730 days" in heads and "6 Months" not in heads
    assert "90, 180, 365, 730" in note and "unpaid part" in note and "changed in Settings" in note
