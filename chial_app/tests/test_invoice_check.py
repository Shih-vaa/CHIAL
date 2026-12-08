"""Invoice check: every register invoice against the party ledgers, and the ledger bills the register lacks."""
import datetime as dt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

D = dt.date
XLSX = Path(__file__).resolve().parents[2] / "data" / "Outstanding Dues Sheet from 01.08.2026 update.xlsx"


def line(cur, aid, bid, row, bill_no, amount, **kw):
    cur.execute("""insert into chial.bill_line (batch_id, account_id, sheet, row_no, block_no, header_row, kind, bill_no, bill_date, due_date, bill_amount, realised_amount,
                       superseded_by_row) values (%s,%s,'S',%s,1,1,'BILL',%s,%s,%s,%s,0,%s)""",
                (bid, aid, row, bill_no, kw.get("bill_date", D(2026, 5, 1)), D(2026, 5, 11), amount, kw.get("superseded_by_row")))


@pytest.fixture()
def world(db):
    conn, cur, aid, bid = db
    cur.execute("truncate chial.invoice")                                  # (the db fixture has already emptied parties and accounts)
    ids = {}
    for code, name in (("P1", "Alpha Airlines Private Limited"), ("P2", "Beta Retail Ltd"), ("P3", "BETA RETAIL LIMITED."), ("P4", "Gamma Services")):
        cur.execute("insert into chial.party (party_code, legal_name) values (%s, %s) returning party_id", (code, name))
        ids[code] = cur.fetchone()[0]
    cur.execute("update chial.account set party_id = %s where account_id = %s", (ids["P1"], aid))                       # ledger A1 belongs to Alpha
    cur.execute("insert into chial.account (account_key, display_name, party_id) values ('B2', 'Beta ledger', %s) returning account_id", (ids["P3"],))
    bid2 = cur.fetchone()[0]
    cur.execute("insert into chial.account (account_key, display_name, party_id) values ('A3', 'Alpha second ledger', %s) returning account_id", (ids["P1"],))
    aid3 = cur.fetchone()[0]
    return dict(conn=conn, cur=cur, a=aid, b=bid2, a2=aid3, batch=bid, p=ids)


def invoice(cur, no, party, total, typ="CONTRACT BILL", on=D(2026, 5, 1), amount=None, gst=None, tcs=0):
    amount = amount if amount is not None else round(total / 1.18, 2)
    gst = gst if gst is not None else round(total - amount, 2)
    cur.execute("""insert into chial.invoice (invoice_no, party_id, invoice_type, invoice_date, amount, cgst, sgst, igst, tcs, total, status)
                   values (%s, %s, %s, %s, %s, %s, %s, 0, %s, %s, 'FINALIZED')""", (no, party, typ, on, amount, gst / 2, gst / 2, tcs, total))


def result(cur, batch, **kw):
    cur.execute("select invoice_no, status, note, diff, also_in from chial.fn_invoice_recon(%s, %s)", (batch, kw.get("as_on")))
    return {r[0]: dict(status=r[1], note=r[2], diff=r[3], also_in=r[4]) for r in cur.fetchall()}


def test_name_key_and_bill_key(db):
    conn, cur, _a, _b = db
    cur.execute("select chial.fn_name_key('M/s Parcom Enterprises.'), chial.fn_name_key('PARCOM ENTERPRISES PRIVATE LIMITED'), chial.fn_bill_key(' ntr 2025 600 ')")
    assert cur.fetchone() == ("PARCOM ENTERPRISES", "PARCOM ENTERPRISES", "NTR2025600")


def test_every_result_kind(world):
    w = world
    cur, p = w["cur"], w["p"]
    line(cur, w["a"], w["batch"], 1, "NTR001", 11800)                       # matches
    line(cur, w["a"], w["batch"], 2, "NTR002", 5000)                        # ledger 5,000 against invoice 11,800
    line(cur, w["b"], w["batch"], 3, "NTR003", 2360)                        # Beta's ledger; invoice is for Beta under the other party record
    line(cur, w["a"], w["batch"], 4, "NTR004", 9999)                        # in Alpha's ledger, invoice says Gamma
    line(cur, w["a"], w["batch"], 5, "ntr 005 ", 1180)                      # bill number typed with spaces and lower case
    line(cur, w["a"], w["batch"], 6, "NTR006", 700, superseded_by_row=7)    # superseded listing: must not count
    invoice(cur, "NTR001", p["P1"], 11800)
    invoice(cur, "NTR002", p["P1"], 11800)
    invoice(cur, "NTR003", p["P2"], 2360)                                   # party record P2 vs ledger party P3: same company by name
    invoice(cur, "NTR004", p["P4"], 9999)
    invoice(cur, "NTR005", p["P1"], 1180)
    invoice(cur, "NTR006", p["P1"], 700)                                    # only a superseded listing exists
    invoice(cur, "NTR007", p["P1"], 4000)                                   # Alpha has a ledger, bill nowhere
    invoice(cur, "NTR008", p["P4"], 4000)                                   # Gamma has no ledger of its own... (but see NTR004 above)
    invoice(cur, "CC001", p["P1"], 500, typ="Cash & Carry")
    invoice(cur, "CN001", p["P1"], 800, typ="CREDIT NOTE")
    got = result(cur, w["batch"])
    assert got["NTR001"]["status"] == "MATCH"
    assert got["NTR002"]["status"] == "AMOUNT DIFFERS" and float(got["NTR002"]["diff"]) == 5000 - 11800
    assert got["NTR003"]["status"] == "MATCH"                               # 'Beta Retail Ltd' and 'BETA RETAIL LIMITED.' are one company
    assert got["NTR004"]["status"] == "WRONG PARTY" and "Test party" in got["NTR004"]["note"]
    assert got["NTR005"]["status"] == "MATCH"
    assert got["NTR006"]["status"] == "NOT IN LEDGER"
    assert got["NTR007"]["status"] == "NOT IN LEDGER"
    assert got["NTR008"]["status"] == "PARTY HAS NO LEDGER"
    assert got["CC001"]["status"] == "COUNTER SALE" and got["CN001"]["status"] == "CREDIT NOTE"


def test_bill_listed_in_two_ledgers_still_matches_and_says_so(world):
    w = world
    cur, p = w["cur"], w["p"]
    line(cur, w["a"], w["batch"], 1, "NTR100", 11800)
    line(cur, w["a2"], w["batch"], 1, "NTR100", 11800)                      # the same bill listed again in the party's second ledger
    invoice(cur, "NTR100", p["P1"], 11800)
    r = result(cur, w["batch"])["NTR100"]
    assert r["status"] == "MATCH" and r["also_in"] == 1 and "also listed in 1 other ledger" in r["note"]


def test_several_lines_of_one_bill_add_up_and_tcs_counts_in_the_total(world):
    w = world
    cur, p = w["cur"], w["p"]
    line(cur, w["a"], w["batch"], 1, "NTR200", 6000)
    line(cur, w["a"], w["batch"], 2, "NTR200", 5800)
    invoice(cur, "NTR200", p["P1"], 11800)
    invoice(cur, "NTR201", p["P1"], 10100, amount=10000, gst=0, tcs=100)    # total = amount + GST + TCS
    line(cur, w["a"], w["batch"], 3, "NTR201", 10100)
    r = result(cur, w["batch"])
    assert r["NTR200"]["status"] == "MATCH" and r["NTR201"]["status"] == "MATCH"


def test_as_on_date_limits_the_register_and_reverse_check(world):
    w = world
    cur, p = w["cur"], w["p"]
    line(cur, w["a"], w["batch"], 1, "NTR300", 1000, bill_date=D(2026, 6, 1))     # in the ledger, dated inside the register's range, not in it
    line(cur, w["a"], w["batch"], 2, "NTR301", 2000, bill_date=D(2020, 1, 1))     # far older than the register: not expected there
    invoice(cur, "NTR302", p["P1"], 3000, on=D(2026, 5, 1))
    invoice(cur, "NTR303", p["P1"], 4000, on=D(2026, 7, 1))
    assert set(result(cur, w["batch"], as_on=D(2026, 6, 30))) == {"NTR302"}
    cur.execute("select bill_no from chial.fn_ledger_not_in_register(%s, date '2026-07-31')", (w["batch"],))
    assert [r[0] for r in cur.fetchall()] == ["NTR300"]


# ------------------------------------------------------------------ real workbook

real_only = pytest.mark.skipif(not XLSX.exists(), reason="real dues workbook not in data/")


@pytest.fixture(scope="module")
def real(test_db):
    import chial_app.api.main as m
    from chial_app.importer.loader import import_dues
    m.DSN = test_db
    bid = import_dues(XLSX, test_db, progress=lambda *_: None)["batch_id"]
    return dict(client=TestClient(m.app), batch=bid)


@real_only
def test_real_every_invoice_gets_one_result_and_most_are_found(real):
    r = real["client"].get(f"/api/batches/{real['batch']}/invoice-check").json()
    assert r["register"]["invoices"] == 4139 and len(r["rows"]) == 4139
    counts = {s["status"]: s["invoices"] for s in r["statuses"]}
    assert sum(counts.values()) == 4139
    assert counts["MATCH"] > 2000 and counts.get("WRONG PARTY", 0) == 0
    assert counts["NOT IN LEDGER"] > 0 and counts["AMOUNT DIFFERS"] > 0
    assert r["excel_check"]["says_available"] < 100                      # the register's own check searches one sheet only
    assert r["excel_check"]["app_matches"] == counts["MATCH"]


@real_only
def test_real_ledger_bills_missing_from_the_register_and_export(real):
    c, b = real["client"], real["batch"]
    r = c.get(f"/api/batches/{b}/invoice-check").json()
    assert "NTR20262700925" in {x["bill_no"] for x in r["ledger_only"]}
    assert c.get(f"/api/batches/{b}/invoice-check.xlsx").content[:2] == b"PK"
    early = c.get(f"/api/batches/{b}/invoice-check", params={"as_on": "2025-06-30"}).json()
    assert 0 < early["register"]["checked"] < r["register"]["checked"]
    assert c.get("/api/batches/999999/invoice-check").status_code == 404
