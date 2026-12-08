"""Dues compare: the bridge from opening to closing must add up exactly, on small cases and on the real workbook."""
import datetime as dt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from psycopg2.extras import Json

D = dt.date
XLSX = Path(__file__).resolve().parents[2] / "data" / "Outstanding Dues Sheet from 01.08.2026 update.xlsx"


# ------------------------------------------------------------------ small cases

def add_line(cur, aid, bid, row, **kw):
    f = dict(kind="BILL", bill_no=f"B{row}", bill_date=D(2026, 4, 1), due_date=D(2026, 4, 11), real_date=None, bill_amount=100000.0, realised_amount=0.0,
             manual_adj=0.0, tds_booked=None, tds_26as=None, tds_tracked=False, tds_due_override=None, fy_label=None)
    f.update(kw)
    cur.execute("""insert into chial.bill_line (batch_id, account_id, sheet, row_no, block_no, header_row, kind, bill_no, bill_date, due_date, real_date, bill_amount,
                       realised_amount, manual_adj, tds_booked, tds_26as, tds_tracked, tds_due_override, fy_label)
                   values (%s,%s,'S',%s,1,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (bid, aid, row, f["kind"], f["bill_no"], f["bill_date"], f["due_date"], f["real_date"], f["bill_amount"], f["realised_amount"], f["manual_adj"],
                 f["tds_booked"], f["tds_26as"], f["tds_tracked"], f["tds_due_override"], f["fy_label"]))


@pytest.fixture()
def two(db):
    conn, cur, aid, bid_a = db
    cur.execute("insert into chial.import_batch (kind, source_file, file_sha256, as_on_excel) values ('dues', 'later.xlsx', 'y', date '2026-08-14') returning batch_id")
    bid_b = cur.fetchone()[0]
    return conn, cur, aid, bid_a, bid_b


def cmp_rows(cur, a, b, da=D(2026, 7, 31), db_=D(2026, 8, 14)):
    cur.execute("select * from chial.fn_dues_compare(%s, %s, %s, %s)", (a, da, b, db_))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def lines_by_bill(cur, a, b, da=D(2026, 7, 31), db_=D(2026, 8, 14)):
    cur.execute("select bill_no, category, os_a, os_b, change from chial.fn_dues_compare_lines(%s, %s, %s, %s)", (a, da, b, db_))
    return {r[0]: (r[1], r[2], r[3], r[4]) for r in cur.fetchall()}


def test_every_kind_of_movement_and_the_bridge_adds_up(two):
    conn, cur, aid, a, b = two
    # side A (earlier ledger)
    add_line(cur, aid, a, 1, bill_no="STAY", bill_amount=1000)                                   # unchanged, unpaid
    add_line(cur, aid, a, 2, bill_no="PAYS", bill_amount=5000)                                   # unpaid, later paid in full
    add_line(cur, aid, a, 3, bill_no="PART", bill_amount=8000)                                   # unpaid, later part paid
    add_line(cur, aid, a, 4, bill_no="UP", bill_amount=2000)                                     # later corrected upwards
    add_line(cur, aid, a, 5, bill_no="GONE", bill_amount=700)                                    # removed from the later ledger
    # side B (later ledger)
    add_line(cur, aid, b, 1, bill_no="STAY", bill_amount=1000)
    add_line(cur, aid, b, 2, bill_no="PAYS", bill_amount=5000, realised_amount=5000, real_date=D(2026, 8, 5))
    add_line(cur, aid, b, 3, bill_no="PART", bill_amount=8000, realised_amount=3000, real_date=D(2026, 8, 6))
    add_line(cur, aid, b, 4, bill_no="UP", bill_amount=2000, manual_adj=500)
    add_line(cur, aid, b, 6, bill_no="NEWOPEN", bill_amount=9000, bill_date=D(2026, 8, 1), due_date=D(2026, 8, 11))
    add_line(cur, aid, b, 7, bill_no="NEWPAID", bill_amount=4000, bill_date=D(2026, 8, 2), due_date=D(2026, 8, 12), realised_amount=4000, real_date=D(2026, 8, 9))
    cur.execute("insert into chial.account_input (batch_id, account_id, advance) values (%s, %s, 0), (%s, %s, 250)", (a, aid, b, aid))   # advance grew by 250
    got = lines_by_bill(cur, a, b)
    assert got["STAY"][0] == "UNCHANGED" and got["PAYS"][0] == "CLEARED" and got["PART"][0] == "PART PAID" and got["UP"][0] == "INCREASED"
    assert got["GONE"][0] == "DROPPED" and got["NEWOPEN"][0] == "NEW" and got["NEWPAID"][0] == "NEW, PAID"
    (r,) = cmp_rows(cur, a, b)
    f = lambda k: round(float(r[k]), 2)  # noqa: E731
    assert f("total_a") == 16700 and f("total_b") == 1000 + 0 + 5000 + 2500 + 9000 + 0 - 250
    assert f("new_bills") == 13000                         # NEWOPEN 9,000 + NEWPAID 4,000
    assert f("collections") == -(5000 + 3000 + 4000)       # paid in full, part paid, and the payment on the new bill
    assert f("increases") == 500 and f("dropped") == -700 and f("advance_change") == -250 and f("tds_change") == 0
    assert round(f("change") - sum(f(k) for k in ("new_bills", "collections", "increases", "dropped", "tds_change", "advance_change")), 6) == 0
    assert r["status"] == "CHANGED" and (r["new_lines"], r["cleared_lines"]) == (2, 1)


def test_same_ledger_twice_is_same_and_prior_year_tds_moves_the_bridge(two):
    conn, cur, aid, a, b = two
    for bid in (a, b):
        add_line(cur, aid, bid, 1, bill_no="X", bill_amount=1000)
    (r,) = cmp_rows(cur, a, b, D(2026, 8, 14), D(2026, 8, 14))
    assert r["status"] == "SAME" and float(r["change"]) == 0
    (r,) = cmp_rows(cur, a, b)                              # as on 31 Jul against 14 Aug: the unpaid bill has aged, so interest moved
    assert r["status"] == "CHANGED" and float(r["change"]) == 0 and float(r["interest_change"]) > 0
    # a prior-year bill with TDS booked but not in 26AS appears only in the later ledger's rule inputs
    add_line(cur, aid, b, 2, bill_no="OLD", bill_date=D(2026, 2, 1), due_date=D(2026, 2, 11), bill_amount=100000, realised_amount=100000, real_date=D(2026, 2, 11),
             tds_booked=10000, tds_26as=0, tds_tracked=True)
    (r,) = cmp_rows(cur, a, b, D(2026, 8, 14), D(2026, 8, 14))
    assert round(float(r["tds_change"]), 2) == 10000 and round(float(r["change"]) - float(r["tds_change"]) - float(r["new_bills"]) - float(r["collections"]), 6) == 0


def test_an_account_only_on_one_side_is_new_or_gone(two):
    conn, cur, aid, a, b = two
    cur.execute("insert into chial.account (account_key, display_name) values ('A2', 'Second') returning account_id")
    aid2 = cur.fetchone()[0]
    add_line(cur, aid, a, 1, bill_amount=1000)
    add_line(cur, aid2, b, 1, bill_amount=2000)
    st = {r["account"]: r["status"] for r in cmp_rows(cur, a, b)}
    assert st == {"Test party": "GONE", "Second": "NEW"}


def test_time_travel_inside_one_batch_new_bills_and_payments_by_date(two):
    conn, cur, aid, a, _b = two
    add_line(cur, aid, a, 1, bill_no="EARLY", bill_date=D(2026, 4, 1), bill_amount=1000, realised_amount=1000, real_date=D(2026, 8, 10))   # paid on 10 Aug
    add_line(cur, aid, a, 2, bill_no="LATE", bill_date=D(2026, 8, 1), due_date=D(2026, 8, 11), bill_amount=500)
    (r,) = cmp_rows(cur, a, a, D(2026, 7, 31), D(2026, 8, 14))
    assert (float(r["total_a"]), float(r["total_b"])) == (1000.0, 500.0)
    assert float(r["new_bills"]) == 500 and float(r["collections"]) == -1000


# ------------------------------------------------------------------ the real workbook

pytestmark_real = pytest.mark.skipif(not XLSX.exists(), reason="real dues workbook not in data/")


@pytest.fixture(scope="module")
def real(test_db):
    import chial_app.api.main as m
    from chial_app.importer.loader import import_dues
    m.DSN = test_db
    one = import_dues(XLSX, test_db, progress=lambda *_: None)["batch_id"]
    two = import_dues(XLSX, test_db, progress=lambda *_: None)["batch_id"]
    return dict(client=TestClient(m.app), a=one, b=two)


@pytestmark_real
def test_real_bridge_adds_up_for_every_account_between_two_dates(real):
    c = real["client"]
    r = c.get("/api/dues/compare", params={"a": real["a"], "b": real["a"], "as_on_a": "2026-03-31", "as_on_b": "2026-08-14"}).json()
    assert r["same_import"] and len(r["rows"]) >= 60 and r["bridge_residual"] < 0.01
    t = r["totals"]
    assert t["new_bills"] > 0 and t["collections"] < 0 and t["total_b"] > t["total_a"]
    assert abs(t["total_a"] + sum(b["value"] for b in r["bridge"]) - t["total_b"]) < 0.01
    # opening on 31 March is what the report function says for that date
    s = c.get(f"/api/batches/{real['a']}/total-outstanding", params={"as_on": "2026-03-31"}).json()
    assert abs(sum(x["total_outstanding"] for x in s["rows"]) - t["total_a"]) < 1.0


@pytestmark_real
def test_real_two_imports_of_the_same_file_match_line_for_line(real):
    c = real["client"]
    r = c.get("/api/dues/compare", params={"a": real["a"], "b": real["b"]}).json()
    assert not r["same_import"] and set(r["counts"]) == {"SAME"} and r["bridge_residual"] == 0
    aid = r["rows"][0]["account_id"]
    lines = c.get("/api/dues/compare/lines", params={"a": real["a"], "b": real["b"], "account_id": aid, "include_unchanged": True}).json()["lines"]
    assert lines and {x["category"] for x in lines} == {"UNCHANGED"}


@pytestmark_real
def test_real_movement_lines_export_and_errors(real):
    c = real["client"]
    q = {"a": real["a"], "b": real["a"], "as_on_a": "2026-03-31", "as_on_b": "2026-08-14"}
    rows = c.get("/api/dues/compare", params=q).json()["rows"]
    top = max(rows, key=lambda x: abs(x["change"]))
    lines = c.get("/api/dues/compare/lines", params={**q, "account_id": top["account_id"]}).json()["lines"]
    assert lines and all(x["category"] != "UNCHANGED" for x in lines)
    assert abs(sum(x["change"] for x in lines) - (top["change"] - top["tds_change"] - top["advance_change"])) < 0.01
    assert c.get("/api/dues/compare.xlsx", params=q).content[:2] == b"PK"
    assert c.get("/api/dues/compare", params={"a": 999999, "b": real["a"]}).status_code == 404
