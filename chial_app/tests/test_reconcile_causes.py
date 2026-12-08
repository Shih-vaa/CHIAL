"""Reconciliation causes and the ageing tie-out, on small hand-built ledgers."""
import datetime as dt

from test_engine import add_line

D = dt.date
AS_ON = "date '2026-08-14'"
ROW = "'TOTAL OUTSTANDING (Update)'"


def xl(cur, bid, aid, metric, value, formula=None):
    cur.execute("insert into chial.xl_figure (batch_id, account_id, metric, value, formula) values (%s, %s, %s, %s, %s)", (bid, aid, metric, value, formula))


def xl_line(cur, bid, row, label, amount):
    cur.execute("update chial.bill_line set ageing_xl = %s, outstanding_xl = %s where batch_id = %s and row_no = %s", (label, amount, bid, row))


def recon(cur, bid, metric):
    cur.execute("select status, round(diff, 2), round(unexplained, 2), reasons from chial.fn_reconcile(%s) where metric = %s", (bid, metric))
    return cur.fetchone()


def sumif(label_cell, first, last, sheet="S", ncol="N"):
    return f"=SUMIF({sheet}!${ncol}${first}:${ncol}${last},{ROW}!{label_cell},{sheet}!$G${first}:$G${last})"


# ------------------------------------------------------------------ ageing buckets tie out to the account's outstanding

def test_ageing_buckets_credits_and_undated_amounts_add_up_to_bills_outstanding(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 1)                                                                       # 100,000, due 11-Apr: 125 days, '6 Months'
    add_line(cur, aid, bid, 2, bill_no=None, bill_date=None, due_date=None, bill_amount=40000.0)    # typed amount with no dates: cannot be aged
    add_line(cur, aid, bid, 3, kind="PAYMENT_ADJ", bill_no=None, bill_date=None, due_date=None, bill_amount=None, realised_amount=25000.0)   # payment with no bill
    add_line(cur, aid, bid, 4, bill_amount=-10000.0)                                                 # credit note
    cur.execute("select * from chial.fn_account_summary(%s, date '2026-08-14')", (bid,))
    s = dict(zip([c[0] for c in cur.description], cur.fetchone()))
    assert float(s["age_6m"]) == 100000.0
    assert float(s["age_no_due_date"]) == 40000.0
    assert float(s["age_credits"]) == -35000.0                        # the payment and the credit note are not applied to any bucket
    assert float(s["bills_outstanding"]) == 105000.0
    buckets = sum(float(s[k]) for k in ("age_not_due", "age_6m", "age_6m_1y", "age_1_2y", "age_2_3y", "age_3y", "age_no_due_date", "age_credits"))
    assert buckets == float(s["bills_outstanding"])


# ------------------------------------------------------------------ Excel's ageing formulas, replayed line by line

def test_ageing_difference_is_traced_to_range_bucket_label_and_typed_amount(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 11)                                                                      # 100,000: '6 Months' in the app
    add_line(cur, aid, bid, 12, bill_amount=50000.0, due_date=D(2026, 2, 1))                         # 194 days: '6 Months - 1 Year' in the app
    add_line(cur, aid, bid, 13, bill_amount=7000.0, due_date=D(2026, 5, 1))                          # '6 Months', but below Excel's range
    xl_line(cur, bid, 11, "6 Months", 100000.0)
    xl_line(cur, bid, 12, "6 Months", 50000.0)                                                       # Excel's own label puts it in the first bucket
    xl_line(cur, bid, 13, "6 Months", 7000.0)
    # Excel's formulas cover rows 11-12 only; the first has a 250 typed on the end
    xl(cur, bid, aid, "report.age_6m", 150250.0, sumif("Q3", 11, 12) + "+250")
    xl(cur, bid, aid, "report.age_6m_1y", 0.0, sumif("R3", 11, 12))
    cur.execute("select metric, code, round(effect, 2) from chial.fn_ageing_explain(%s) order by 1, 2", (bid,))
    got = {(m, c): float(e) for m, c, e in cur.fetchall()}
    assert got == {("age_6m", "AGEING_OUTSIDE_EXCEL_RANGE"): 7000.0, ("age_6m", "AGEING_BUCKET_DIFFERS"): -50000.0,
                   ("age_6m", "HARD_CODED_AMOUNT_IN_AGEING_FORMULA"): -250.0, ("age_6m_1y", "AGEING_BUCKET_DIFFERS"): 50000.0}
    assert recon(cur, bid, "age_6m")[0:3] == ("EXPLAINED", -43250.0, -43250.0 + 43250.0)              # diff 107,000 - 150,250, fully accounted for
    assert recon(cur, bid, "age_6m_1y")[0] == "EXPLAINED"


def test_ageing_formula_on_a_sheet_that_was_not_imported(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 11)
    xl_line(cur, bid, 11, "6 Months", 100000.0)
    xl(cur, bid, aid, "report.age_3y", 5000.0, sumif("U3", 4, 19, sheet="'HIDDEN LEDGER'", ncol="K"))
    cur.execute("select code, round(effect, 2) from chial.fn_ageing_explain(%s) where metric = 'age_3y'", (bid,))
    assert [(c, float(e)) for c, e in cur.fetchall()] == [("AGEING_LEDGER_NOT_IMPORTED", -5000.0)]
    assert recon(cur, bid, "age_3y")[0] == "EXPLAINED"


def test_a_credit_row_netted_by_excel_inside_a_bucket(db):
    conn, cur, aid, bid = db
    add_line(cur, aid, bid, 11, bill_amount=100000.0, due_date=D(2022, 10, 12))                      # 3 Years in the app
    add_line(cur, aid, bid, 12, bill_amount=-100000.0, bill_no=None, due_date=None)                  # its credit note
    xl_line(cur, bid, 11, "6 Months", 100000.0)                                                      # Excel: both rows land in '6 Months' (Days column is 0)
    xl_line(cur, bid, 12, "6 Months", -100000.0)
    xl(cur, bid, aid, "report.age_6m", 0.0, sumif("Q3", 11, 12))
    xl(cur, bid, aid, "report.age_3y", 0.0, sumif("U3", 11, 12))
    cur.execute("select metric, code, round(effect, 2) from chial.fn_ageing_explain(%s) order by 1, 2", (bid,))
    got = {(m, c): float(e) for m, c, e in cur.fetchall()}
    assert got == {("age_3y", "AGEING_BUCKET_DIFFERS"): 100000.0,                                    # the app ages the bill; Excel filed it under '6 Months'
                   ("age_6m", "AGEING_BUCKET_DIFFERS"): -100000.0,
                   ("age_6m", "AGEING_CREDIT_IN_EXCEL_BUCKET"): 100000.0}                            # Excel's bucket also holds the credit; the app keeps it apart
    assert recon(cur, bid, "age_3y")[0] == "EXPLAINED" and recon(cur, bid, "age_6m")[0] == "MATCH"


# ------------------------------------------------------------------ TDS outstanding

def tds_line(cur, aid, bid, row, **kw):
    add_line(cur, aid, bid, row, realised_amount=100000.0, real_date=D(2026, 4, 11), tds_booked=1433.36, tds_26as=0.0, tds_tracked=True, **kw)


def test_tds_cell_that_reads_the_total_outstanding_cell(db):
    conn, cur, aid, bid = db
    tds_line(cur, aid, bid, 1)
    xl(cur, bid, aid, "report.total_outstanding", 9224.0, "='S'!B93")
    xl(cur, bid, aid, "report.tds_outstanding", 9224.0, "='S'!B93")                                   # both columns point at the same cell
    st, diff, unexpl, why = recon(cur, bid, "tds_outstanding")
    assert st == "EXPLAINED" and float(diff) == 1433.36 - 9224.0 and "EXCEL_TDS_CELL_IS_THE_TOTAL_OUTSTANDING_CELL" in why


def test_tds_cell_left_blank_in_the_ledger(db):
    conn, cur, aid, bid = db
    tds_line(cur, aid, bid, 1)
    xl(cur, bid, aid, "ledger.tds_outstanding", None)                                                # the ledger's B161 was never filled
    xl(cur, bid, aid, "report.tds_outstanding", 0.0, "='S'!B161")
    st, diff, unexpl, why = recon(cur, bid, "tds_outstanding")
    assert st == "EXPLAINED" and float(diff) == 1433.36 and "TDS_CELL_EMPTY_IN_LEDGER" in why


def test_tds_total_whose_sum_stops_short_of_the_last_lines(db):
    conn, cur, aid, bid = db
    tds_line(cur, aid, bid, 1)
    tds_line(cur, aid, bid, 2)
    cur.execute("update chial.bill_line set flags = array['OUTSIDE_EXCEL_TDS_RANGE'] where batch_id = %s and row_no = 2", (bid,))
    xl(cur, bid, aid, "report.tds_outstanding", 1433.36, "='S'!B391")                                # Excel summed row 1 only
    st, diff, unexpl, why = recon(cur, bid, "tds_outstanding")
    assert st == "EXPLAINED" and float(diff) == 1433.36 and "OUTSIDE_EXCEL_TDS_RANGE" in why


def test_paise_typed_into_realisation_formulas_explain_a_small_total_difference(db):
    conn, cur, aid, bid = db
    for row in (1, 2):                                                       # Realisation cell = Net payment + TDS + 1.55 typed in the formula
        add_line(cur, aid, bid, row, realised_amount=100001.55, net_payment=98566.64, tds_booked=1433.36, tds_26as=1433.36, tds_tracked=True,
                 real_date=D(2026, 4, 11))
    cur.execute("update chial.bill_line set flags = array['CONST_IN_REALISATION'] where batch_id = %s", (bid,))
    xl(cur, bid, aid, "report.total_outstanding", 0.0, "='S'!B472")          # Excel's roll-forward uses the Net payment and TDS column totals: no 1.55s
    st, diff, unexpl, why = recon(cur, bid, "total_outstanding")
    assert float(diff) == -3.10 and st == "EXPLAINED" and float(unexpl) == 0 and "CONST_IN_REALISATION (-3)" in why
