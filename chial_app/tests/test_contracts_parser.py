"""Contract MIS parsing: rent / CAM classification and the sheet layout rules, on small hand-built sheets."""
import datetime as dt

from chial_app.importer.contracts_importer import parse_amount, parse_cam, parse_month, parse_rent, parse_snapshot
from chial_app.importer.xlsheet import SheetData, col_idx


def sheet(rows, merged=()):
    cells = {}
    for r, row in rows.items():
        for c, v in row.items():
            cells[(r, col_idx(c) if isinstance(c, str) else c)] = v if isinstance(v, tuple) else (v, v)
    return SheetData("T", cells, list(merged), max(rows) + 1, 20)


def rent(raw, val=None, area=10.0, facility="Office"):
    sh = sheet({7: {"E": area, "H": (raw, val if val is not None else raw)}, 63: {"E": 900.0}})
    return parse_rent(sh, 7, col_idx("H"), col_idx("E"), facility)


def test_area_times_rate_formulas():
    r = rent("=E7*4610", 46100.0)
    assert (r["rent_basis"], r["rate"], r["fixed_add"], r["rate_area"]) == ("AREA_RATE", 4610.0, None, None)
    r = rent("=(E7*2015.83)+12650", 32808.3)
    assert (r["rent_basis"], r["rate"], r["fixed_add"]) == ("AREA_RATE", 2015.83, 12650.0)
    r = rent("=+E7*4610/2", 23050.0)
    assert (r["rent_basis"], r["rate"]) == ("AREA_RATE", 2305.0)


def test_rate_applied_to_another_rows_area_is_kept_and_flagged():
    r = rent("=(+E63*1680)", 1512000.0)
    assert r["rent_basis"] == "AREA_RATE" and r["rate_area"] == 900.0 and "RENT_AREA_FROM_OTHER_ROW" in r["flags"]


def test_trips_fixed_per_pax_and_expressions():
    assert rent("=1741*68", 118388.0, facility="Monthly License Fees ( Trip Bases)")["rent_basis"] == "PER_TRIP"
    assert rent("=17.95*2305", 41374.75)["rent_basis"] == "EXPR"
    assert rent(5700072.07)["rent_basis"] == "FIXED"
    p = rent("7902432.53 (27.36 per pax)")
    assert (p["rent_basis"], p["per_pax_rate"], p["rent_input"]) == ("PER_PAX", 27.36, 7902432.53)
    assert rent("=H1+H2", 5.0)["rent_basis"] == "FORMULA"


def test_cam_rules():
    rc, ac = col_idx("H"), col_idx("E")
    assert parse_cam("=+H7*10%", 10.0, rc, ac) == (0.1, None, None)
    assert parse_cam("=E120*461", 7837.0, rc, ac) == (None, 461.0, None)
    assert parse_cam(7837.0, 7837.0, rc, ac) == (None, None, 7837.0)
    assert parse_cam(None, None, rc, ac) == (None, None, 0.0)
    assert parse_cam("=+H7*1%", 1.0, rc, ac)[0] == 0.01


def test_amounts_and_month():
    assert parse_amount("NIL") is None and parse_amount("Nil") is None
    assert parse_amount("4,30,75,316/-") == 43075316.0
    assert parse_amount("=32976951+4664803") is None   # cached values are read, never the formula text
    assert parse_month("MIS Report ... for the Month of July 2026") == dt.date(2026, 7, 1)
    assert parse_month("MIS report ... for the Month of JULY-2025") == dt.date(2025, 7, 1)


HEAD = {2: {"A": "MIS Report for the Month of July 2026"},
        3: {"A": "S.\n No.", "B": "Name of the Licensee", "C": "Name of the facility", "D": "Location", "E": "Area in\n sq mtr", "F": "Period",
            "H": "License Fee/\n space \nrent per month ", "I": "CAM Charges", "J": "Total", "K": "GST @18%",
            "L": "License Fee/ space rent per month +CAM Charges+18% GST ( In Rs. )", "M": " SD for Space in Cash", "N": " BG for Space",
            "O": "BG No.", "P": "BG Valid Upto ", "R": "Available SD for Electricity in Cash", "S": "Total SD/BG Amount "},
        4: {"F": "From ", "G": "To"}}


def sectioned():
    rows = dict(HEAD)
    rows[6] = {"A": "Airlines "}
    rows[7] = {"A": 1, "B": "M/s Alpha Air Ltd", "C": "Counter", "D": "Lower", "E": 10.0, "F": "01.04.2025", "G": "31.03.2028",
               "H": ("=E7*4610", 46100.0), "I": ("=+H7*10%", 4610.0), "K": ("=+J7*18%", 9128.0), "L": ("=+J7+K7", 59838.0),
               "M": 500000.0, "N": "NIL", "O": "NIL", "P": "NIL", "R": 50000.0, "S": ("=+M7+R7", 550000.0)}
    rows[8] = {"C": "Office", "D": "Upper", "E": 5.0, "H": ("=E8*4610", 23050.0), "I": ("=+H8*10%", 2305.0), "L": ("=+J8+K8", 29919.0)}
    rows[9] = {"C": "Hangar", "D": "Ramp", "E": 20.0, "H": ("=E9*100", 2000.0), "I": ("=+H9*10%", 200.0), "L": ("=+J9+K9", 2596.0)}
    rows[10] = {"D": "Total ", "E": ("=SUM(E7:E9)", 35.0), "H": ("=SUM(H7:H8)", 69150.0), "L": ("=SUM(L7:L8)", 89757.0)}   # SUM skips row 9
    rows[12] = {"A": "Retail Shops"}
    rows[13] = {"A": 1, "B": "Beta Retail", "C": "Shop R-1", "D": "SHA", "E": 9.0, "H": 230660.16, "I": ("=E13*461", 4149.0), "L": 277075.0,
                "M": 1000000.0, "N": 2000000.0, "O": "BG123", "P": "31.03.2027", "R": 200000.0, "S": 3200000.0}
    return sheet(rows)


def test_sectioned_layout_contracts_categories_totals_sd_bg():
    snap = parse_snapshot(sectioned())
    assert (snap.kind, snap.layout, snap.mis_month) == ("DETAIL", "sectioned", dt.date(2026, 7, 1))
    a, b = snap.contracts
    assert (a["licensee"], a["category"], len(a["lines"])) == ("M/s Alpha Air Ltd", "Airlines", 3)
    assert (b["licensee"], b["category"]) == ("Beta Retail", "Retail Shops")
    assert a["sd_space"] == 500000.0 and a["sd_elec"] == 50000.0 and a["bgs"] == []     # NIL is no BG
    assert b["bgs"][0]["amount"] == 2000000.0 and b["bgs"][0]["valid_upto"] == dt.date(2027, 3, 31)
    assert a["xl_total"]["row"] == 10 and a["xl_total"]["area"] == 35.0
    assert a["lines"][0]["period_from"] == dt.date(2025, 4, 1) and a["lines"][0]["period_to"] == dt.date(2028, 3, 31)


def test_total_row_that_skips_a_rent_row_is_reported():
    snap = parse_snapshot(sectioned())
    assert snap.contracts[0]["outside_total_range"] == [9]
    assert any(i["code"] == "TOTAL_RANGE_SKIPS_ROW" for i in snap.issues)


def test_cam_per_sq_m_and_percent_are_both_captured():
    snap = parse_snapshot(sectioned())
    a, b = snap.contracts
    assert a["lines"][0]["cam_pct"] == 0.1
    assert b["lines"][0]["cam_rate"] == 461.0 and b["lines"][0]["cam_pct"] is None


def test_rent_typed_only_on_the_total_row_is_carried_to_the_first_line():
    rows = dict(HEAD)
    rows[7] = {"A": 1, "B": "Gamma Cabs", "C": "Counter", "D": "VCA", "E": 5.0, "F": "06.07.2026", "G": "05.07.2029", "H": None, "L": ("=J7+K7", 0.0)}
    rows[8] = {"D": "Total", "E": ("=SUM(E7:E7)", 5.0), "H": 2070000.0, "I": 3435.5, "L": ("=J8+K8", 2446653.89)}
    rows[7].pop("H")
    snap = parse_snapshot(sheet(rows))
    (c,) = snap.contracts
    first = c["lines"][0]
    assert first["rent_basis"] == "FIXED" and first["rent_input"] == 2070000.0 and first["cam_fixed"] == 3435.5
    assert "RENT_ON_TOTAL_ROW" in first["flags"]


def test_category_column_layout_and_summary_kind():
    rows = {2: {"B": "MIS report ... for the Month of JULY-2025"},
            3: {"A": "S.\n No.", "C": "Name of the Licensee", "D": "Name of the facility", "E": "Location", "F": "Area in\n sq mtr",
                "G": "Period from", "H": "Period to", "I": "License Fee/\n space \nrent per month ", "J": "CAM Charges"},
            4: {"A": 1, "B": "Airlines", "C": "Alpha Air", "D": "Counter", "E": "Lower", "F": 8.0, "G": "01.04.2025", "H": "31.03.2028", "I": 1000.0, "J": 100.0}}
    snap = parse_snapshot(sheet(rows))      # data starts directly under the header here (no From/To sub-row)
    assert (snap.layout, snap.kind) == ("category_column", "DETAIL")
    assert snap.contracts[0]["category"] == "Airlines" and len(snap.contracts[0]["lines"]) == 1
