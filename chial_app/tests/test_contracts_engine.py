"""Contract engine in SQL: rent, CAM and GST from inputs; status as on a date; reconcile; compare."""
import datetime as dt

import pytest

D = dt.date


@pytest.fixture()
def cdb(db):
    conn, cur, _aid, bid = db
    cur.execute("truncate chial.contract, chial.contract_space restart identity cascade")
    cur.execute("insert into chial.mis_snapshot (batch_id, sheet, kind, mis_month) values (%s, 'S1', 'DETAIL', date '2026-07-01') returning snapshot_id", (bid,))
    sid = cur.fetchone()[0]
    yield conn, cur, sid, bid


def contract(cur, sid, key, name, category="Airlines", sno=1, row=7, **fact):
    cur.execute("insert into chial.contract (contract_key, licensee_name, licensee_norm) values (%s, %s, %s) returning contract_id", (key, name, key))
    cid = cur.fetchone()[0]
    f = dict(sd_space_cash=None, sd_elec_cash=None, xl_sd_total=None, xl_area_total=None, xl_rent_total=None, xl_incl_total=None, outside_total_rows=[])
    f.update(fact)
    cur.execute("""insert into chial.contract_fact (snapshot_id, contract_id, category, sno, row_no, sd_space_cash, sd_elec_cash, xl_sd_total, xl_area_total,
                       xl_rent_total, xl_incl_total, outside_total_rows) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (sid, cid, category, sno, row, f["sd_space_cash"], f["sd_elec_cash"], f["xl_sd_total"], f["xl_area_total"], f["xl_rent_total"], f["xl_incl_total"], f["outside_total_rows"]))
    return cid


def line(cur, sid, cid, row, **kw):
    f = dict(area=None, rent_basis="FIXED", rate=None, rate_area=None, fixed_add=None, trips=None, rent_input=None, cam_pct=None, cam_rate=None, cam_fixed=None,
             period_from=D(2025, 4, 1), period_to=D(2028, 3, 31), incl_xl=None, rent_xl=None)
    f.update(kw)
    cur.execute("""insert into chial.contract_line_fact (snapshot_id, contract_id, row_no, seq, area, period_from, period_to, rent_basis, rate, rate_area, fixed_add,
                       trips, rent_input, cam_pct, cam_rate, cam_fixed, rent_xl, incl_xl) values (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (sid, cid, row, f["area"], f["period_from"], f["period_to"], f["rent_basis"], f["rate"], f["rate_area"], f["fixed_add"], f["trips"],
                 f["rent_input"], f["cam_pct"], f["cam_rate"], f["cam_fixed"], f["rent_xl"], f["incl_xl"]))


def lines(cur, sid):
    cur.execute("select * from chial.fn_contract_lines(%s) order by row_no", (sid,))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def test_area_rate_rent_cam_percent_and_gst(cdb):
    conn, cur, sid, _ = cdb
    cid = contract(cur, sid, "A", "Alpha")
    line(cur, sid, cid, 7, rent_basis="AREA_RATE", area=8.32, rate=4610, cam_pct=0.10)
    (r,) = lines(cur, sid)
    assert round(float(r["rent"]), 2) == 38355.20          # 8.32 x 4610 (hand-checked against the sheet: 38,355.2)
    assert round(float(r["cam"]), 2) == 3835.52
    assert round(float(r["gst"]), 4) == round((38355.2 + 3835.52) * 0.18, 4)
    assert round(float(r["total_incl"]), 2) == 49785.05    # the sheet's own figure for this line


def test_cam_per_sq_m_typed_cam_and_fixed_part(cdb):
    conn, cur, sid, _ = cdb
    cid = contract(cur, sid, "B", "Beta")
    line(cur, sid, cid, 7, rent_basis="FIXED", rent_input=211438.54, area=17, cam_rate=461)          # retail shop: CAM = 17 x 461
    line(cur, sid, cid, 8, rent_basis="AREA_RATE", area=18, rate=2015.83, fixed_add=12650, cam_fixed=0)
    line(cur, sid, cid, 9, rent_basis="FIXED", rent_input=100000, cam_fixed=2500)
    a, b, c = lines(cur, sid)
    assert float(a["cam"]) == 7837.0
    assert round(float(b["rent"]), 2) == 48934.94 and float(b["cam"]) == 0
    assert float(c["cam"]) == 2500.0


def test_rate_on_another_rows_area_and_trips(cdb):
    conn, cur, sid, _ = cdb
    cid = contract(cur, sid, "C", "Gamma")
    line(cur, sid, cid, 7, rent_basis="AREA_RATE", area=600, rate_area=900, rate=1680, cam_pct=0.1)
    line(cur, sid, cid, 8, rent_basis="PER_TRIP", trips=1741, rate=68, cam_pct=0.1)
    a, b = lines(cur, sid)
    assert float(a["rent"]) == 1512000.0 and float(b["rent"]) == 118388.0


def test_contract_mis_totals_status_and_bg_expiry(cdb):
    conn, cur, sid, _ = cdb
    cid = contract(cur, sid, "D", "Delta", sd_space_cash=100000, sd_elec_cash=10000)
    line(cur, sid, cid, 7, rent_input=100000, cam_pct=0.1, period_from=D(2025, 1, 1), period_to=D(2026, 12, 31))
    cur.execute("insert into chial.contract_bg_fact (snapshot_id, contract_id, amount, valid_upto) values (%s, %s, 50000, date '2026-09-30'), (%s, %s, 25000, date '2027-03-31')",
                (sid, cid, sid, cid))
    cur.execute("select * from chial.fn_contract_mis(%s, date '2026-07-31')", (sid,))
    cols = [c[0] for c in cur.description]
    m = dict(zip(cols, cur.fetchone()))
    assert round(float(m["monthly_total"]), 2) == round(100000 * 1.1 * 1.18, 2) and round(float(m["annual_total"]), 2) == round(100000 * 1.1 * 1.18 * 12, 2)
    assert float(m["total_sd_bg"]) == 100000 + 10000 + 75000 and m["status"] == "ACTIVE"
    assert m["bg_valid_upto"] == D(2026, 9, 30) and m["days_to_bg_expiry"] == 61
    cur.execute("select status from chial.fn_contract_mis(%s, date '2027-02-01')", (sid,))
    assert cur.fetchone()[0] == "EXPIRED"
    cur.execute("select status from chial.fn_contract_mis(%s, date '2024-06-01')", (sid,))
    assert cur.fetchone()[0] == "NOT STARTED"


def test_reconcile_explains_a_total_row_that_skips_a_line(cdb):
    conn, cur, sid, _ = cdb
    cid = contract(cur, sid, "E", "Echo", xl_rent_total=300000, xl_incl_total=300000 * 1.1 * 1.18, xl_area_total=20, outside_total_rows=[9])
    line(cur, sid, cid, 7, rent_input=100000, area=10, cam_pct=0.1)
    line(cur, sid, cid, 8, rent_input=200000, area=10, cam_pct=0.1)
    line(cur, sid, cid, 9, rent_input=50000, area=5, cam_pct=0.1)           # not covered by the total row
    cur.execute("select metric, status, reasons from chial.fn_contract_recon(%s) order by metric", (sid,))
    got = {m: (s, r) for m, s, r in cur.fetchall()}
    assert got["monthly_rent"][0] == "EXPLAINED" and "TOTAL_RANGE_SKIPS_ROW" in got["monthly_rent"][1]
    assert got["monthly_total"][0] == "EXPLAINED"


def test_reconcile_explains_a_typed_line_total(cdb):
    conn, cur, sid, _ = cdb
    cid = contract(cur, sid, "F", "Foxtrot", xl_incl_total=3160440.0 + 26305.27)
    line(cur, sid, cid, 7, rent_input=2608302, cam_pct=0.01, incl_xl=3160440.0)         # typed over the formula chain
    line(cur, sid, cid, 8, rent_input=20266, cam_pct=0.1, incl_xl=26305.268)
    cur.execute("select status, reasons from chial.fn_contract_recon(%s) where metric = 'monthly_total'", (sid,))
    status, why = cur.fetchone()
    assert status == "EXPLAINED" and "LINE_TOTAL_TYPED_OVER_FORMULA" in why


def test_compare_added_removed_changed(cdb):
    conn, cur, sid, bid = cdb
    cur.execute("insert into chial.mis_snapshot (batch_id, sheet, kind, mis_month) values (%s, 'S0', 'DETAIL', date '2025-07-01') returning snapshot_id", (bid,))
    old = cur.fetchone()[0]
    same = contract(cur, sid, "G1", "Same Co", row=7)
    chg = contract(cur, sid, "G2", "Change Co", row=8)
    new = contract(cur, sid, "G3", "New Co", row=9)
    for s_, c_, rent in ((sid, same, 1000), (sid, chg, 2000), (sid, new, 500)):
        line(cur, s_, c_, 7, rent_input=rent, cam_pct=0.1)
    cur.execute("insert into chial.contract_fact (snapshot_id, contract_id, category, row_no) values (%s, %s, 'Airlines', 1), (%s, %s, 'Airlines', 2), (%s, (select contract_id from chial.contract where contract_key = 'G3') + 0, 'Airlines', 3)",
                (old, same, old, chg, old))
    cur.execute("delete from chial.contract_fact where snapshot_id = %s and contract_id = %s", (old, new))     # New Co did not exist last year
    for c_, rent in ((same, 1000), (chg, 1500)):
        line(cur, old, c_, 7, rent_input=rent, cam_pct=0.1)
    cur.execute("insert into chial.contract_fact (snapshot_id, contract_id, category, row_no) values (%s, %s, 'Airlines', 4)", (old, contract(cur, sid, "G4", "Gone Co", row=10)))
    cur.execute("delete from chial.contract_fact where snapshot_id = %s and contract_id = (select contract_id from chial.contract where contract_key = 'G4')", (sid,))
    cur.execute("select licensee_name, status from chial.fn_contract_compare(%s, %s)", (old, sid))
    got = dict(cur.fetchall())
    assert got["Same Co"] == "SAME" and got["Change Co"] == "CHANGED" and got["New Co"] == "ADDED" and got["Gone Co"] == "REMOVED"


def test_linked_names_count_as_one_contract_and_unlinking_restores_both(cdb):
    conn, cur, sid, bid = cdb
    cur.execute("insert into chial.mis_snapshot (batch_id, sheet, kind, mis_month) values (%s, 'S0', 'DETAIL', date '2025-07-01') returning snapshot_id", (bid,))
    old = cur.fetchone()[0]
    older = contract(cur, old, "BSNL|TELEPHONE", "BSNL", row=7)          # the earlier sheet calls it BSNL
    newer = contract(cur, sid, "BHARAT SANCHAR|TELEPHONE", "Bharat Sanchar Nigam Limited", row=7)
    line(cur, old, older, 7, rent_input=40000, cam_pct=0.1)
    line(cur, sid, newer, 7, rent_input=50000, cam_pct=0.1)
    cur.execute("select licensee_name, status from chial.fn_contract_compare(%s, %s) order by 1", (old, sid))
    assert sorted(s for _n, s in cur.fetchall()) == ["ADDED", "REMOVED"]
    cur.execute("update chial.contract set canonical_id = %s where contract_id = %s", (newer, older))
    cur.execute("select licensee_name, status, monthly_total_a, monthly_total_b from chial.fn_contract_compare(%s, %s)", (old, sid))
    (name, status, a, b), = cur.fetchall()
    assert (name, status) == ("Bharat Sanchar Nigam Limited", "CHANGED") and round(float(a), 2) == 51920.0 and round(float(b), 2) == 64900.0
    cur.execute("select contract_id from chial.fn_contract_mis(%s, date '2025-07-31')", (old,))
    assert cur.fetchone()[0] == newer                                  # the earlier sheet now reports under the canonical id
    cur.execute("update chial.contract set canonical_id = null where contract_id = %s", (older,))
    cur.execute("select count(*) from chial.fn_contract_compare(%s, %s)", (old, sid))
    assert cur.fetchone()[0] == 2                                      # undone: two contracts again
