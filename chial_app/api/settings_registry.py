"""The rules the client can change, with their defaults.

The defaults reproduce Excel's own behaviour, so a fresh install reconciles to Excel as before. The same defaults appear
at the fn_setting_* calls in db/schema.sql (a test keeps the two in step). Only values that differ from the default are stored.
"""
from __future__ import annotations

GROUPS = [
    dict(key="interest", label="Delay interest", help="How late-payment interest is worked out. These answer open question 1 for the client. The rate and GST on interest themselves are on the Interest policies tab."),
    dict(key="tds", label="Roll-forward and TDS", help="How the Total Outstanding figure is built from the ledger."),
    dict(key="ageing", label="Ageing", help="Where the age buckets of unpaid bills change."),
    dict(key="contracts", label="Contract MIS", help="How rent, CAM and GST are worked out for the licensee contracts."),
    dict(key="alerts", label="Alerts", help="When something is flagged as expiring soon."),
]

SETTINGS = [
    dict(key="interest.rate_source", group="interest", label="Interest rate source", type="choice", default="ledger",
         options=[
             dict(value="ledger", label="The rate typed in each ledger line, falling back to the policy rate", note="What Excel does: some ledgers charge 12% or 9% on some bills."),
             dict(value="policy", label="The interest policy rate for every bill", note="One rule everywhere, ignoring rates typed in the ledgers."),
         ],
         help="Excel's ledgers carry the rate on each line (usually 18%, sometimes 12% or NABARD's 9% up to 30 days)."),
    dict(key="interest.basis", group="interest", label="Interest on part-paid bills", type="choice", default="full_bill",
         options=[
             dict(value="full_bill", label="On the full bill up to the payment date", note="What Excel does: a part-paid bill is charged as if it were paid in full on the payment date."),
             dict(value="split", label="Paid part up to its payment date, unpaid part up to the as-on date", note="Charges the part still unpaid for as long as it is unpaid."),
         ],
         help="Matters only for bills paid in part."),
    dict(key="interest.current_year_only", group="interest", label="Charge interest only on bills of the current financial year", type="bool", default=False,
         help="Off: interest on bills of every year, as Excel's totals do in most ledgers. On: interest and typed interest adjustments for earlier years are left out."),
    dict(key="tds.prior_in_outstanding", group="tds", label="Count prior-year TDS not in Form 26AS as outstanding", type="bool", default=True,
         help="On: what Excel's roll-forward does. Off: only the current year's TDS shows as TDS outstanding. Each report can still override this for the view."),
    dict(key="ageing.cutoffs", group="ageing", label="Ageing cut-offs (days past the due date)", type="cutoffs", default=[180, 365, 730, 1095],
         help="Buckets: not due, under the 1st, 1st to 2nd, 2nd to 3rd, 3rd to 4th, and over the 4th cut-off. 180 and 365 are in Excel's formula; 730 and 1,095 are assumed."),
    dict(key="contracts.gst_pct", group="contracts", label="GST on rent and CAM", type="percent", default=0.18, min=0, max=0.5,
         help="Applied to licence fee + CAM for every space line."),
    dict(key="contracts.cam_default_pct", group="contracts", label="CAM when a line has no CAM rule", type="percent", default=0.10, min=0, max=1,
         help="Lines normally carry their own CAM (10% of rent, a rate per sq m, or a typed amount); this fills the gaps."),
    dict(key="alerts.expiry_warning_days", group="alerts", label="Warn when a bank guarantee or contract expires within (days)", type="int", default=90, min=1, max=730,
         help="Shown in red on the dashboard, the deposit report and the contract pages."),
]
BY_KEY = {s["key"]: s for s in SETTINGS}


def default_of(key: str):
    return BY_KEY[key]["default"]


def validate(key: str, value):
    """Return the value in its stored form, or raise ValueError with a plain message."""
    s = BY_KEY.get(key)
    if not s:
        raise ValueError(f"unknown setting '{key}'")
    t = s["type"]
    if t == "choice":
        if value not in {o["value"] for o in s["options"]}:
            raise ValueError(f"{s['label']}: choose one of the listed options")
        return value
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{s['label']}: must be on or off")
        return value
    if t in ("percent", "int"):
        try:
            x = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{s['label']}: must be a number")
        if not (s["min"] <= x <= s["max"]):
            lim = (f"{s['min'] * 100:g}% to {s['max'] * 100:g}%" if t == "percent" else f"{s['min']} to {s['max']}")
            raise ValueError(f"{s['label']}: must be between {lim}")
        return round(x, 6) if t == "percent" else int(x)
    if t == "cutoffs":
        try:
            v = [int(float(x)) for x in value]
        except (TypeError, ValueError):
            raise ValueError(f"{s['label']}: give four whole numbers of days")
        if len(v) != 4 or v[0] < 1 or any(a >= b for a, b in zip(v, v[1:])) or v[-1] > 10000:
            raise ValueError(f"{s['label']}: give four increasing numbers of days, for example 180, 365, 730, 1095")
        return v
    raise ValueError("unsupported setting type")
