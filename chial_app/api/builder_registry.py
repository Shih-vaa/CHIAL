"""What the report builder can report on.

Each dataset is a SQL source (always one of the app's own functions or tables, so every number comes from the same
engine as the fixed reports), plus the fields a report may group, filter or list, and the measures it may total.
Nothing here is built from user input: the builder only picks keys from these lists.

Field kinds drive formatting in the UI: text, date, money (rupees, scaled by the unit chosen), exact (rupees and paise),
int, pct (a fraction shown as a percentage), number.
"""
from __future__ import annotations


def F(key, label, kind, expr, group=True):
    return dict(key=key, label=label, kind=kind, expr=expr, group=group)


def M(key, label, kind, expr, additive=True):
    return dict(key=key, label=label, kind=kind, expr=expr, additive=additive)


TEXT_NONE = "'(none)'"

DATASETS: dict[str, dict] = {
    # ------------------------------------------------------------------------------------------ dues bills
    "dues_lines": dict(
        label="Dues: bills, line by line",
        description="Every bill line of the party ledgers as on a date, with its outstanding balance, delay days, interest and TDS. Group by party, facility, ageing, month, payment status and more.",
        params=["dues_batch", "as_on"],
        source="""
            select c.line_id, c.account_id, a.display_name as account, coalesce(pt.legal_name, a.display_name) as party,
                   coalesce(nullif(ai.facility, ''), nullif(a.facility, ''), '(none)') as facility,
                   c.kind, c.bill_no, c.bill_date, c.due_date, c.real_date, c.fy_kind, c.bill_amount, c.realised, c.outstanding,
                   c.tds_booked, c.tds_26as, c.tds_due, c.delay_days, c.rate, c.interest, c.interest_gst, c.days_past_due, c.ageing
            from fn_line_calc(%(batch_id)s, %(as_on)s) c
            join account a on a.account_id = c.account_id
            left join party pt on pt.party_id = a.party_id
            left join account_input ai on ai.batch_id = %(batch_id)s and ai.account_id = c.account_id""",
        fields=[
            F("party", "Party", "text", "party"),
            F("account", "Ledger / account", "text", "account"),
            F("facility", "Facility", "text", "facility"),
            F("kind", "Line type", "text", "case kind when 'BILL' then 'Bill' when 'PAYMENT_ADJ' then 'Payment or adjustment' when 'TDS_ADJ' then 'TDS adjustment' when 'INT_ADJ' then 'Interest adjustment' else kind end"),
            F("year_kind", "Prior / current financial year", "text", "case fy_kind when 'CURRENT' then 'Current year' else 'Prior years' end"),
            F("bill_fy", "Financial year of the bill", "text", "coalesce(fn_fy_label(bill_date), '(no date)')"),
            F("bill_month", "Bill month", "text", "coalesce(to_char(bill_date, 'YYYY-MM'), '(no date)')"),
            F("due_month", "Due month", "text", "coalesce(to_char(due_date, 'YYYY-MM'), '(no date)')"),
            F("ageing", "Ageing bucket", "text", "coalesce(ageing, case when outstanding > 0.5 then '(no due date)' else '(settled)' end)"),
            F("payment_status", "Payment status", "text",
              "case when kind <> 'BILL' then 'n/a' when outstanding > 0.5 then 'Open' when delay_days > 0 then 'Paid late' else 'Paid on time' end"),
            F("delay_band", "Delay days", "text",
              "case when kind <> 'BILL' then 'n/a' when delay_days = 0 then 'None' when delay_days <= 30 then '1-30 days' when delay_days <= 90 then '31-90 days' "
              "when delay_days <= 180 then '91-180 days' when delay_days <= 365 then '181-365 days' else 'Over a year' end"),
            F("rate_pct", "Interest rate", "text", "case when rate is null then '(none)' else round(rate * 100)::text || '%%' end"),
            F("bill_no", "Bill number", "text", "coalesce(bill_no, '(none)')", group=False),
            F("bill_date", "Bill date", "date", "bill_date", group=False),
            F("due_date", "Due date", "date", "due_date", group=False),
            F("real_date", "Paid on", "date", "real_date", group=False),
            F("bill_amount", "Bill amount", "exact", "bill_amount", group=False),
            F("realised", "Realised", "exact", "realised", group=False),
            F("outstanding", "Outstanding", "exact", "outstanding", group=False),
            F("delay_days", "Delay days", "int", "delay_days", group=False),
            F("interest", "Interest (ex GST)", "exact", "interest", group=False),
            F("tds_due", "TDS not in 26AS", "exact", "tds_due", group=False),
        ],
        measures=[
            M("bills", "Bills", "int", "count(*) filter (where kind = 'BILL')"),
            M("open_bills", "Open bills", "int", "count(*) filter (where kind = 'BILL' and outstanding > 0.5)"),
            M("bill_amount", "Bill amount", "money", "coalesce(sum(bill_amount), 0)"),
            M("realised", "Realised", "money", "coalesce(sum(realised), 0)"),
            M("outstanding", "Outstanding", "money", "coalesce(sum(outstanding), 0)"),
            M("interest", "Delay interest (ex GST)", "money", "coalesce(sum(interest), 0)"),
            M("interest_incl_gst", "Delay interest incl. GST", "money", "coalesce(sum(interest + interest_gst), 0)"),
            M("tds_due", "TDS not in 26AS", "money", "coalesce(sum(tds_due), 0)"),
            M("avg_delay_days", "Average delay days", "number", "round(avg(delay_days) filter (where kind = 'BILL')::numeric, 1)", additive=False),
            M("max_delay_days", "Longest delay (days)", "int", "max(delay_days) filter (where kind = 'BILL')", additive=False),
            M("outstanding_share", "Outstanding as % of billed", "pct", "sum(outstanding) / nullif(sum(bill_amount), 0)", additive=False),
        ],
    ),
    # ------------------------------------------------------------------------------------------ dues accounts
    "accounts": dict(
        label="Dues: accounts (the Total Outstanding report)",
        description="One row per account as on a date: outstanding, interest, TDS, deposits, ageing buckets, billing and bank guarantee. Group by facility, party, bank, guarantee expiry and more.",
        params=["dues_batch", "as_on", "prior_tds"],
        source="select t.* from fn_total_outstanding(%(batch_id)s, %(as_on)s, %(prior_tds)s) t",
        fields=[
            F("party_name", "Party / account", "text", "party_name"),
            F("facility", "Facility", "text", "coalesce(nullif(facility, ''), '(none)')"),
            F("section", "Report section", "text", "case section when 'COURT' then 'Court case' else 'Main report' end"),
            F("bg_bank", "Bank guarantee bank", "text", "coalesce(bg_bank, '(no guarantee)')"),
            F("bg_expiry_year", "Guarantee expires in", "text", "coalesce(extract(year from bg_valid_upto)::int::text, '(none)')"),
            F("bg_status", "Guarantee status (warning window from Settings)", "text",
              "case when bg_valid_upto is null then 'No guarantee' when bg_valid_upto < %(as_on)s then 'Expired' "
              "when bg_valid_upto < %(as_on)s + fn_setting_num('alerts.expiry_warning_days', 90)::int then 'Expiring soon' else 'Valid beyond the warning window' end"),
            F("sd_status", "Deposit cover", "text",
              "case when total_sd <= 0 then 'No deposit' when os_plus_interest <= 0 then 'No dues' when total_sd >= os_plus_interest then 'Dues covered' else 'Not covered' end"),
            F("has_dues", "Has dues", "text", "case when os_plus_interest > 0.5 then 'Dues outstanding' else 'No dues' end"),
            F("remarks", "Remarks", "text", "coalesce(remarks, '(none)')"),
            F("total_outstanding", "Outstanding bills", "exact", "total_outstanding", group=False),
            F("interest_incl_gst", "Interest incl. GST", "exact", "interest_incl_gst", group=False),
            F("os_plus_interest", "Outstanding + interest", "exact", "os_plus_interest", group=False),
            F("tds_outstanding", "TDS not in 26AS", "exact", "tds_outstanding", group=False),
            F("total_sd", "Total deposits", "exact", "total_sd", group=False),
            F("monthly_billing", "Monthly billing", "exact", "monthly_billing", group=False),
            F("bg_valid_upto", "Guarantee valid up to", "date", "bg_valid_upto", group=False),
        ],
        measures=[
            M("accounts", "Accounts", "int", "count(*)"),
            M("total_outstanding", "Outstanding bills", "money", "coalesce(sum(total_outstanding), 0)"),
            M("interest_incl_gst", "Interest incl. GST", "money", "coalesce(sum(interest_incl_gst), 0)"),
            M("os_plus_interest", "Outstanding + interest", "money", "coalesce(sum(os_plus_interest), 0)"),
            M("tds_outstanding", "TDS not in 26AS", "money", "coalesce(sum(tds_outstanding), 0)"),
            M("total_sd", "Total deposits", "money", "coalesce(sum(total_sd), 0)"),
            M("sd_bg", "of which bank guarantees", "money", "coalesce(sum(sd_bg), 0)"),
            M("age_not_due", "Not due", "money", "coalesce(sum(age_not_due), 0)"),
            M("age_6m", "Under 6 months", "money", "coalesce(sum(age_6m), 0)"),
            M("age_6m_1y", "6 months to 1 year", "money", "coalesce(sum(age_6m_1y), 0)"),
            M("age_1_2y", "1 to 2 years", "money", "coalesce(sum(age_1_2y), 0)"),
            M("age_2_3y", "2 to 3 years", "money", "coalesce(sum(age_2_3y), 0)"),
            M("age_3y", "3 years and over", "money", "coalesce(sum(age_3y), 0)"),
            M("monthly_billing", "Monthly billing", "money", "coalesce(sum(monthly_billing), 0)"),
            M("yearly_billing", "Yearly billing", "money", "coalesce(sum(yearly_billing), 0)"),
            M("sd_cover", "Deposits as % of dues", "pct", "sum(total_sd) / nullif(sum(os_plus_interest), 0)", additive=False),
        ],
    ),
    # ------------------------------------------------------------------------------------------ invoices
    "invoices": dict(
        label="Invoices: register checked against ledgers",
        description="Every invoice in the register with the result of the invoice check. Group by result, party, invoice type, month or ledger.",
        params=["dues_batch", "as_on"],
        source="select r.* from fn_invoice_recon(%(batch_id)s, %(as_on)s) r",
        fields=[
            F("status", "Check result", "text", "status"),
            F("party", "Party", "text", "coalesce(party, '(unknown)')"),
            F("invoice_type", "Invoice type", "text", "coalesce(invoice_type, '(none)')"),
            F("invoice_month", "Invoice month", "text", "coalesce(to_char(invoice_date, 'YYYY-MM'), '(no date)')"),
            F("invoice_fy", "Financial year", "text", "coalesce(fn_fy_label(invoice_date), '(no date)')"),
            F("ledger_account", "Found in ledger", "text", "coalesce(ledger_account, '(not found)')"),
            F("listed_twice", "Listed in several ledgers", "text", "case when also_in > 0 then 'Yes' else 'No' end"),
            F("invoice_no", "Invoice number", "text", "invoice_no", group=False),
            F("invoice_date", "Invoice date", "date", "invoice_date", group=False),
            F("total", "Invoice total", "exact", "total", group=False),
            F("ledger_amount", "Ledger amount", "exact", "ledger_amount", group=False),
            F("diff", "Difference", "exact", "diff", group=False),
        ],
        measures=[
            M("invoices", "Invoices", "int", "count(*)"),
            M("total", "Invoice total", "money", "coalesce(sum(total), 0)"),
            M("amount", "Before GST", "money", "coalesce(sum(amount), 0)"),
            M("gst", "GST", "money", "coalesce(sum(gst), 0)"),
            M("tcs", "TCS", "money", "coalesce(sum(tcs), 0)"),
            M("ledger_amount", "Ledger amount", "money", "coalesce(sum(ledger_amount), 0)"),
            M("gap", "Total gap (absolute)", "money", "coalesce(sum(abs(diff)), 0)"),
        ],
    ),
    # ------------------------------------------------------------------------------------------ deposits
    "deposits": dict(
        label="Dues: security deposits by type",
        description="Security deposits and bank-guarantee amounts typed in the Total Outstanding report, by party and type.",
        params=["dues_batch"],
        source="""select a.display_name as account, coalesce(pt.legal_name, a.display_name) as party, a.account_id,
                         coalesce(nullif(ai.facility, ''), nullif(a.facility, ''), '(none)') as facility, d.sd_type, d.amount
                  from security_deposit d
                  join account a on a.account_id = d.account_id
                  left join party pt on pt.party_id = a.party_id
                  left join account_input ai on ai.batch_id = d.batch_id and ai.account_id = d.account_id
                  where d.batch_id = %(batch_id)s and d.source = 'REPORT'""",
        fields=[
            F("sd_type", "Deposit type", "text",
              "case sd_type when 'SPACE' then 'Cash: space' when 'ELECTRICITY' then 'Cash: electricity' when 'UDF' then 'Cash: UDF' when 'CARGO' then 'Cash: cargo' "
              "when 'NIGHT_PARKING' then 'Cash: night parking' when 'BG' then 'Bank guarantee' else sd_type end"),
            F("party", "Party", "text", "party"),
            F("account", "Account", "text", "account"),
            F("facility", "Facility", "text", "facility"),
            F("amount", "Amount", "exact", "amount", group=False),
        ],
        measures=[
            M("amount", "Amount", "money", "coalesce(sum(amount), 0)"),
            M("accounts", "Accounts", "int", "count(distinct account_id)", additive=False),
            M("entries", "Entries", "int", "count(*)"),
        ],
    ),
    # ------------------------------------------------------------------------------------------ contracts
    "contracts": dict(
        label="Contract MIS: contracts",
        description="One row per licensee contract in a Commercial MIS sheet: area, rent, CAM, GST, annual value, deposits and guarantees. Group by category, status, facility, expiry year and more.",
        params=["snapshot", "as_on"],
        source="select m.* from fn_contract_mis(%(snapshot_id)s, %(as_on)s) m",
        fields=[
            F("category", "Category", "text", "coalesce(category, '(none)')"),
            F("status", "Contract status", "text", "status"),
            F("licensee_name", "Licensee", "text", "btrim(licensee_name)"),
            F("first_facility", "Facility", "text", "coalesce(first_facility, '(none)')"),
            F("expiry_year", "Contract ends in", "text", "coalesce(extract(year from period_to)::int::text, '(unknown)')"),
            F("start_year", "Contract started in", "text", "coalesce(extract(year from period_from)::int::text, '(unknown)')"),
            F("party_linked", "Linked to a party", "text", "case when party_id is null then 'Not linked' else 'Linked' end"),
            F("bg_state", "Bank guarantee", "text",
              "case when bg_amount is null or bg_amount = 0 then 'No guarantee' when bg_valid_upto is null then 'No expiry date' when bg_valid_upto < %(as_on)s then 'Expired' else 'Valid' end"),
            F("area", "Area (sq m)", "number", "area", group=False),
            F("monthly_total", "Rent + CAM + GST / month", "exact", "monthly_total", group=False),
            F("annual_total", "Annual", "exact", "annual_total", group=False),
            F("total_sd_bg", "Total SD / BG", "exact", "total_sd_bg", group=False),
            F("period_to", "Ends on", "date", "period_to", group=False),
        ],
        measures=[
            M("contracts", "Contracts", "int", "count(*)"),
            M("area", "Area (sq m)", "number", "coalesce(sum(area), 0)"),
            M("monthly_rent", "Licence fee / month", "money", "coalesce(sum(monthly_rent), 0)"),
            M("monthly_cam", "CAM / month", "money", "coalesce(sum(monthly_cam), 0)"),
            M("monthly_gst", "GST / month", "money", "coalesce(sum(monthly_gst), 0)"),
            M("monthly_total", "Rent + CAM + GST / month", "money", "coalesce(sum(monthly_total), 0)"),
            M("annual_total", "Annual value", "money", "coalesce(sum(annual_total), 0)"),
            M("sd_space_cash", "SD space (cash)", "money", "coalesce(sum(sd_space_cash), 0)"),
            M("sd_elec_cash", "SD electricity (cash)", "money", "coalesce(sum(sd_elec_cash), 0)"),
            M("bg_amount", "Bank guarantees", "money", "coalesce(sum(bg_amount), 0)"),
            M("total_sd_bg", "Total SD / BG", "money", "coalesce(sum(total_sd_bg), 0)"),
            M("avg_monthly", "Average monthly total per contract", "money", "avg(monthly_total)", additive=False),
        ],
    ),
    # ------------------------------------------------------------------------------------------ contract space lines
    "contract_lines": dict(
        label="Contract MIS: space lines",
        description="Every space line of a Commercial MIS sheet with its rent, CAM and GST. Group by category, licensee, facility, location or rent basis.",
        params=["snapshot", "as_on"],
        source="""select f.category, btrim(c.licensee_name) as licensee, sp.facility, sp.location, l.rent_basis, l.area, l.period_from, l.period_to,
                         l.rent, l.cam, l.gst, l.total_incl
                  from fn_contract_lines(%(snapshot_id)s) l
                  join v_contract_fact f on f.snapshot_id = %(snapshot_id)s and f.contract_id = l.contract_id
                  join contract c on c.contract_id = l.contract_id
                  left join contract_space sp on sp.space_id = l.space_id""",
        fields=[
            F("category", "Category", "text", "coalesce(category, '(none)')"),
            F("licensee", "Licensee", "text", "licensee"),
            F("facility", "Facility", "text", "coalesce(btrim(facility), '(none)')"),
            F("location", "Location", "text", "coalesce(btrim(location), '(none)')"),
            F("rent_basis", "Rent basis", "text",
              "case rent_basis when 'AREA_RATE' then 'Area x rate' when 'PER_TRIP' then 'Trips x rate' when 'FIXED' then 'Fixed amount' when 'PER_PAX' then 'Per passenger' "
              "when 'EXPR' then 'Typed formula' when 'FORMULA' then 'Other formula' else 'No rent' end"),
            F("ends_year", "Line ends in", "text", "coalesce(extract(year from period_to)::int::text, '(unknown)')"),
            F("area", "Area (sq m)", "number", "area", group=False),
            F("rent", "Licence fee", "exact", "rent", group=False),
            F("cam", "CAM", "exact", "cam", group=False),
            F("gst", "GST", "exact", "gst", group=False),
            F("total_incl", "Rent + CAM + GST", "exact", "total_incl", group=False),
            F("period_to", "Ends on", "date", "period_to", group=False),
        ],
        measures=[
            M("lines", "Space lines", "int", "count(*)"),
            M("area", "Area (sq m)", "number", "coalesce(sum(area), 0)"),
            M("rent", "Licence fee / month", "money", "coalesce(sum(rent), 0)"),
            M("cam", "CAM / month", "money", "coalesce(sum(cam), 0)"),
            M("gst", "GST / month", "money", "coalesce(sum(gst), 0)"),
            M("total_incl", "Rent + CAM + GST / month", "money", "coalesce(sum(total_incl), 0)"),
            M("rate_per_sqm", "Licence fee per sq m", "money", "sum(rent) / nullif(sum(area), 0)", additive=False),
        ],
    ),
}

# Starting points. Parameters (which import, which date) are chosen on the page, so none are stored here.
# Facility groups (Traffic / Non-traffic or any grouping defined in Settings) are joined to every dues dataset by facility label.
_GROUP_SQL = (
    "select s.*, coalesce(fg.group_name, '(not grouped)') as facility_group, "
    "case when fg.group_id is null then '(not grouped)' when fg.is_traffic is true then 'Traffic' when fg.is_traffic is false then 'Non-traffic' "
    "else '(not classified)' end as traffic "
    "from ({src}) s left join v_facility_group fg on fg.facility = coalesce(nullif(s.facility, ''), '(none)')"
)
for _k in ("dues_lines", "accounts", "deposits"):
    _ds = DATASETS[_k]
    _ds["source"] = _GROUP_SQL.format(src=_ds["source"])
    _at = next(i for i, f in enumerate(_ds["fields"]) if f["key"] == "facility") + 1
    _ds["fields"][_at:_at] = [F("facility_group", "Facility group (Settings)", "text", "facility_group"),
                              F("traffic", "Traffic / Non-traffic (Settings)", "text", "traffic")]

STARTERS = [
    dict(id="starter-os-facility", name="Outstanding by facility", description="Which facilities hold the dues, with ageing.",
         spec=dict(dataset="accounts", group_by=["facility"], measures=["accounts", "total_outstanding", "interest_incl_gst", "tds_outstanding", "total_sd"],
                   filters=[], sort=dict(field="total_outstanding", dir="desc"), limit=100)),
    dict(id="starter-ageing-party", name="Ageing by party (open bills)", description="Open bill balances by party and ageing bucket.",
         spec=dict(dataset="dues_lines", group_by=["party"], pivot=dict(column="ageing", measure="outstanding"), measures=["outstanding"],
                   filters=[dict(field="payment_status", op="eq", value="Open")], sort=dict(field="outstanding", dir="desc"), limit=50)),
    dict(id="starter-interest-year", name="Delay interest by financial year of the bill", description="Where the delay interest comes from.",
         spec=dict(dataset="dues_lines", group_by=["bill_fy"], measures=["bills", "bill_amount", "interest_incl_gst", "avg_delay_days"],
                   filters=[dict(field="kind", op="eq", value="Bill")], sort=dict(field="bill_fy", dir="asc"), limit=100)),
    dict(id="starter-late-payers", name="Late payers", description="Parties ranked by how late their bills were paid.",
         spec=dict(dataset="dues_lines", group_by=["party"], measures=["bills", "avg_delay_days", "max_delay_days", "interest_incl_gst", "outstanding"],
                   filters=[dict(field="kind", op="eq", value="Bill")], sort=dict(field="interest_incl_gst", dir="desc"), limit=25)),
    dict(id="starter-inv-notledger", name="Invoices not in a ledger, by party", description="Invoices missing from the ledger of a party that has one.",
         spec=dict(dataset="invoices", group_by=["party"], measures=["invoices", "total"], filters=[dict(field="status", op="eq", value="NOT IN LEDGER")],
                   sort=dict(field="total", dir="desc"), limit=50)),
    dict(id="starter-inv-month", name="Invoices by month and type", description="Monthly invoicing across invoice types.",
         spec=dict(dataset="invoices", group_by=["invoice_month"], pivot=dict(column="invoice_type", measure="total"), measures=["total"], filters=[],
                   sort=dict(field="invoice_month", dir="asc"), limit=100)),
    dict(id="starter-os-traffic", name="Outstanding by facility group", description="Dues by Traffic / Non-traffic or the groups set in Settings.",
         spec=dict(dataset="accounts", group_by=["facility_group"], pivot=dict(column="traffic", measure="total_outstanding"), measures=["total_outstanding"], filters=[],
                   sort=dict(field="total_outstanding", dir="desc"), limit=50)),
    dict(id="starter-deposits", name="Deposits by type", description="Cash deposits and bank guarantees held.",
         spec=dict(dataset="deposits", group_by=["sd_type"], measures=["amount", "accounts"], filters=[], sort=dict(field="amount", dir="desc"), limit=20)),
    dict(id="starter-mis-category", name="Contract MIS by category", description="Monthly and annual value by category of licensee.",
         spec=dict(dataset="contracts", group_by=["category"], measures=["contracts", "area", "monthly_total", "annual_total", "total_sd_bg"], filters=[],
                   sort=dict(field="monthly_total", dir="desc"), limit=50)),
    dict(id="starter-mis-expiry", name="Contracts by year of expiry", description="How much contract value ends in each year.",
         spec=dict(dataset="contracts", group_by=["expiry_year"], measures=["contracts", "monthly_total", "annual_total"], filters=[],
                   sort=dict(field="expiry_year", dir="asc"), limit=50)),
    dict(id="starter-mis-basis", name="Rent basis across space lines", description="How rent is worked out, by category.",
         spec=dict(dataset="contract_lines", group_by=["category"], pivot=dict(column="rent_basis", measure="rent"), measures=["rent"], filters=[],
                   sort=dict(field="category", dir="asc"), limit=50)),
]


# Natural order for fields whose values have one (used for pivot columns and sorting).
ORDERS = {
    "dues_lines": {
        "ageing": ["(settled)", "(no due date)", "NOT DUE", "6 Months", "6 Months - 1 Year", "1 - 2 Years", "2 - 3 Years", "3 Years"],
        "delay_band": ["n/a", "None", "1-30 days", "31-90 days", "91-180 days", "181-365 days", "Over a year"],
        "payment_status": ["Open", "Paid late", "Paid on time", "n/a"],
        "year_kind": ["Prior years", "Current year"],
    },
    "accounts": {"bg_status": ["No guarantee", "Expired", "Expiring soon", "Valid beyond the warning window"], "sd_status": ["No deposit", "No dues", "Dues covered", "Not covered"]},
    "invoices": {"status": ["MATCH", "AMOUNT DIFFERS", "WRONG PARTY", "NOT IN LEDGER", "PARTY HAS NO LEDGER", "COUNTER SALE", "CREDIT NOTE"]},
    "contracts": {"status": ["ACTIVE", "EXPIRED", "NOT STARTED", "UNKNOWN"]},
}

for _k in ("dues_lines", "accounts", "deposits"):
    ORDERS.setdefault(_k, {})["traffic"] = ["Traffic", "Non-traffic", "(not classified)", "(not grouped)"]
