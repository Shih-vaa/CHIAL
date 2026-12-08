"""Ledger parsing rules on small hand-built sheets (formula, cached value) per cell."""
import datetime as dt

from chial_app.importer.dues_importer import parse_ledger, parse_terms
from chial_app.importer.xlsheet import SheetData, to_date, to_num

D = dt.datetime


def sheet(rows, merged=()):
    cells = {}
    for r, row in rows.items():
        for c, v in row.items():
            cells[(r, c)] = v if isinstance(v, tuple) else (v, v)
    return SheetData("T", cells, list(merged), max(rows) + 1, 20)


HDR = {1: "Bill No.", 2: "Bill Date", 3: "Bill Period", 4: "Due Date", 5: "Assessment", 6: "Realisation", 7: "Outstanding",
       8: "Realisation Date ", 9: "Net Payment Received", 10: "TDS Booked in Books", 11: "TDS Received in 26AS", 12: "TDS Not Received in 26AS",
       13: "Days", 14: "Ageing"}


def test_parse_terms():
    assert parse_terms("=E185-F185-4714191", 185) == [(1, ("ref", "E")), (-1, ("ref", "F")), (-1, ("const", 4714191.0))]
    assert parse_terms("=E5-F6", 5) is None          # different row
    assert parse_terms("=SUM(E5:E9)", 5) is None


def test_text_dates():
    assert to_date("28-Apr-2022") == (dt.date(2022, 4, 28), True)
    assert to_date("23.07.2026") == (dt.date(2026, 7, 23), True)
    assert to_date(D(2026, 1, 2)) == (dt.date(2026, 1, 2), False)
    assert to_date("credit note") == (None, False)
    assert to_num("1,234.5") == 1234.5


def test_hard_coded_amount_inside_outstanding_formula_becomes_manual_adj():
    rows = {9: HDR,
            10: {1: "NTR1000001", 2: D(2026, 4, 1), 4: D(2026, 4, 11), 5: 100.0, 6: (None, None), 7: ("=E10-F10-40", 60.0)},
            11: {5: ("=SUM(E10:E10)", 100.0), 7: ("=SUM(G10:G10)", 60.0)}}
    led = parse_ledger(sheet(rows))
    (ln,) = led.lines
    assert ln["manual_adj"] == -40.0 and "MANUAL_ADJ" in ln["flags"]
    assert any(i["code"] == "MANUAL_ADJUSTMENT" for i in led.issues)


def test_realised_comes_from_the_columns_the_outstanding_formula_subtracts():
    rows = {9: HDR,
            10: {1: "NTR1000001", 2: D(2026, 4, 1), 4: D(2026, 4, 11), 5: 100.0, 6: ("=I10+J10", 100.0), 7: ("=E10-I10-J10", 0.0),
                 8: D(2026, 4, 20), 9: 90.0, 10: 10.0},
            11: {5: ("=SUM(E10:E10)", 100.0)}}
    (ln,) = parse_ledger(sheet(rows)).lines
    assert ln["realised_amount"] == 100.0 and ln["net_payment"] == 90.0 and ln["tds_booked"] == 10.0


def test_merged_bill_number_carries_down():
    rows = {9: HDR,
            10: {1: "NTR1000009", 2: D(2026, 4, 1), 4: D(2026, 4, 11), 5: 60.0, 6: ("=E10", 60.0), 7: ("=E10-F10", 0.0)},
            11: {5: 40.0, 6: ("=E11", 40.0), 7: ("=E11-F11", 0.0)},
            12: {5: ("=SUM(E10:E11)", 100.0)}}
    led = parse_ledger(sheet(rows, merged=[(10, 1, 11, 1), (10, 2, 11, 2), (10, 4, 11, 4)]))
    assert [l["bill_no"] for l in led.lines] == ["NTR1000009", "NTR1000009"]
    assert led.lines[1]["due_date"] == dt.date(2026, 4, 11)


def test_summary_rows_and_credit_notes_and_payment_only_rows():
    rows = {9: HDR,
            10: {1: "NTR1000001", 2: D(2026, 4, 1), 4: D(2026, 4, 11), 5: 100.0, 7: ("=E10-F10", 100.0)},
            11: {3: "credit note", 5: ("=-E10", -100.0), 7: ("=E11-F11", -100.0)},                  # credit note row: kept as negative bill
            12: {7: -30.0, 8: D(2026, 7, 24)},                                                          # signed amount typed in Outstanding
            13: {5: ("=SUM(E10:E12)", 0.0), 7: ("=SUM(G10:G12)", -30.0)},
            14: {2: "Outstanding ", 5: ("=+G13", -30.0)}}                                               # summary row under the total: ignored
    led = parse_ledger(sheet(rows))
    kinds = [(l["row"], l["kind"]) for l in led.lines]
    assert kinds == [(10, "BILL"), (11, "BILL"), (12, "PAYMENT_ADJ")]
    assert "CREDIT_NOTE" in led.lines[1]["flags"]
    assert led.lines[2]["realised_amount"] == 30.0


def test_unpaid_listing_that_reappears_fully_paid_is_superseded():
    rows = {9: HDR,
            10: {1: "NTR1000001", 2: D(2026, 4, 1), 4: D(2026, 4, 11), 5: 500.0, 7: ("=E10-F10", 500.0)},
            11: {1: "NTR1000001", 2: D(2026, 4, 1), 4: D(2026, 4, 11), 5: 500.0, 6: ("=E11", 500.0), 7: ("=E11-F11", 0.0), 8: D(2026, 6, 1)},
            12: {5: ("=SUM(E10:E11)", 1000.0)}}
    a, b = parse_ledger(sheet(rows)).lines
    assert a["superseded_by_row"] == 11 and b["superseded_by_row"] is None
