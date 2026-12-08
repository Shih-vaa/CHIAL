"""Calculation engine: hand-checked numbers from the brief plus the as-on-date rules."""
import datetime as dt
import json

from psycopg2.extras import Json

D = dt.date


def add_line(cur, aid, bid, row, **kw):
    f = dict(kind="BILL", bill_no=f"B{row}", bill_date=D(2026, 4, 1), due_date=D(2026, 4, 11), real_date=None, bill_amount=100000.0,
             realised_amount=0.0, manual_adj=0.0, net_payment=None, tds_booked=None, tds_26as=None, tds_tracked=False, tds_due_override=None,
             rate=None, rate_rule=None, interest_xl=None, interest_override=None, fy_label=None, superseded_by_row=None)
    f.update(kw)
    cur.execute("""insert into chial.bill_line (batch_id, account_id, sheet, row_no, block_no, header_row, kind, bill_no, bill_date, due_date, real_date,
                       bill_amount, realised_amount, manual_adj, net_payment, tds_booked, tds_26as, tds_tracked, tds_due_override, rate, rate_rule,
                       interest_xl, interest_override, fy_label, superseded_by_row)
                   values (%s,%s,'S',%s,1,1,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (bid, aid, row, f["kind"], f["bill_no"], f["bill_date"], f["due_date"], f["real_date"], f["bill_amount"], f["realised_amount"],
                 f["manual_adj"], f["net_payment"], f["tds_booked"], f["tds_26as"], f["tds_tracked"], f["tds_due_override"], f["rate"],
                 Json(f["rate_rule"]) if f["rate_rule"] else None, f["interest_xl"], f["interest_override"], f["fy_label"], f["superseded_by_row"]))


def calc(cur, bid, as_on):
    cur.execute("select * from chial.fn_line_calc(%s, %s) order by row_no", (bid, as_on))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def test_hand_checked_interest_40_days_on_one_lakh(db):
    conn, cur, aid, bid = db
    # due 11-Apr-2026, paid 21-May-2026 = 40 days late
    add_line(cur, aid, bid, 1, realised_amount=100000.0, real_date=D(2026, 5, 21))
    r = calc(cur, bid, D(2026, 8, 14))[0]
    assert r["delay_days"] == 40
    assert round(float(r["interest"]), 2) == 1972.60
    assert round(float(r["interest_gst"]), 2) == 355.07
    assert round(float(r["interest"] + r["interest_gst"]), 2) == 2327.67


def test_nabard_9_percent_up_to_30_days_else_18(db):
    conn, cur, aid, bid = db
    rule = {"days_lt": 31, "lo": 0.09, "hi": 0.18}
    add_line(cur, aid, bid, 1, bill_amount=118000.0, realised_amount=118000.0, real_date=D(2026, 5, 1), rate_rule=rule)   # 20 days
    add_line(cur, aid, bid, 2, bill_amount=118000.0, realised_amount=118000.0, real_date=D(2026, 6, 10), rate_rule=rule)  # 60 days
    a, b = calc(cur, bid, D(2026, 8, 14))
    assert (a["delay_days"], round(float(a["interest"]), 2)) == (20, 581.92)
    # exact value is 3,491.5068; the brief quotes 3,491.50 (truncated). We round half-up at presentation only.
    assert (b["delay_days"], round(float(b["interest"]), 2)) == (60, 3491.51)


def test_unpaid_line_accrues_to_as_on_date_and_ages(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1)  # due 11-Apr-2026, unpaid
    r = calc(cur, bid, D(2026, 8, 14))[0]
    assert r["delay_days"] == 125 and r["days_past_due"] == 125 and r["ageing"] == "6 Months"
    assert float(r["outstanding"]) == 100000.0
    r2 = calc(cur, bid, D(2026, 4, 5))[0]          # as on a date before the due date
    assert r2["ageing"] == "NOT DUE" and r2["delay_days"] == 0 and float(r2["interest"]) == 0


def test_ageing_cutoffs(db):
    conn, cur, aid, bid = db
    cur.execute("select chial.fn_ageing_bucket(x) from unnest(array[0, 1, 179, 180, 364, 365, 729, 730, 1094, 1095]) x")
    assert [r[0] for r in cur.fetchall()] == ["NOT DUE", "6 Months", "6 Months", "6 Months - 1 Year", "6 Months - 1 Year",
                                              "1 - 2 Years", "1 - 2 Years", "2 - 3 Years", "2 - 3 Years", "3 Years"]


def test_payment_after_as_on_does_not_count(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, realised_amount=100000.0, real_date=D(2026, 7, 1))
    assert float(calc(cur, bid, D(2026, 8, 14))[0]["outstanding"]) == 0
    r = calc(cur, bid, D(2026, 6, 1))[0]            # payment not yet made on 1 Jun
    assert float(r["outstanding"]) == 100000.0 and r["delay_days"] == 51


def test_bills_raised_after_as_on_are_excluded(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, bill_date=D(2026, 7, 1), due_date=D(2026, 7, 11))
    assert calc(cur, bid, D(2026, 6, 30)) == []


def test_manual_adjustment_superseded_and_unallocated_payment(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1, bill_amount=500000.0, manual_adj=-47141.0)
    add_line(cur, aid, bid, 2, bill_amount=999999.0, superseded_by_row=3)
    add_line(cur, aid, bid, 4, kind="PAYMENT_ADJ", bill_amount=None, bill_date=None, due_date=None, realised_amount=25000.0)
    rows = {r["row_no"]: r for r in calc(cur, bid, D(2026, 8, 14))}
    assert float(rows[1]["outstanding"]) == 452859.0
    assert 2 not in rows
    assert float(rows[4]["outstanding"]) == -25000.0


def test_roll_forward_prior_tds_counts_current_tds_is_separate(db):
    conn, cur, aid, bid = db
    # prior-year bill: paid, TDS 10,000 booked but not in 26AS -> adds to outstanding (Excel's roll-forward)
    add_line(cur, aid, bid, 1, bill_date=D(2026, 2, 1), due_date=D(2026, 2, 11), realised_amount=100000.0, real_date=D(2026, 2, 11),
             tds_booked=10000.0, tds_26as=0.0, tds_tracked=True)
    # current-year bill: paid, TDS 5,000 not in 26AS -> shown as TDS outstanding only
    add_line(cur, aid, bid, 2, realised_amount=100000.0, real_date=D(2026, 4, 11), tds_booked=5000.0, tds_26as=0.0, tds_tracked=True)
    cur.execute("insert into chial.account_input (batch_id, account_id, advance) values (%s, %s, 2000)", (bid, aid))
    cur.execute("select * from chial.fn_account_summary(%s, date '2026-08-14')", (bid,))
    cols = [c[0] for c in cur.description]
    s = dict(zip(cols, cur.fetchone()))
    assert float(s["prior_tds_due"]) == 10000.0 and float(s["tds_outstanding"]) == 5000.0
    assert float(s["total_outstanding"]) == 0 + 10000.0 - 2000.0
    cur.execute("select total_outstanding, tds_outstanding from chial.fn_account_summary(%s, date '2026-08-14', false)", (bid,))
    assert [float(x) for x in cur.fetchone()] == [-2000.0, 15000.0]


def test_financial_year_helpers(db):
    conn, cur, aid, bid = db
    cur.execute("select chial.fn_fy_start(date '2026-03-31'), chial.fn_fy_start(date '2026-04-01'), chial.fn_fy_label(date '2026-08-14')")
    assert cur.fetchone() == (D(2025, 4, 1), D(2026, 4, 1), "2026-27")
