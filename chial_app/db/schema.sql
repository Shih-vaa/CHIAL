-- CHIAL Commercial Reports App: schema (rebuilt from the build brief), PostgreSQL 15+.
--
-- Design rules (from the brief):
--  1. Masters (party, account, facility group, interest policy) are upserted by stable keys.
--  2. Every fact row belongs to an import batch. A re-import is a NEW batch, never an edit.
--  3. Derived numbers (outstanding, delay days, ageing, interest, SD cover) are never stored:
--     they come from fn_* functions that take the as-on date the user picks. No CURRENT_DATE.
--  4. Raw cell values and original formulas are kept (bill_line.raw_cells, xl_figure.formula),
--     so every number traces back to sheet + row.
--
-- Everything Excel itself showed is stored as xl_* / xl_figure for reconciliation ONLY.
-- Assumptions that need the client's confirmation are marked CONFIRM.

create schema if not exists chial;
set search_path = chial, public;

-- ------------------------------------------------------------------ settings / masters

create table if not exists interest_policy (
    policy_id   serial primary key,
    code        text unique not null,
    name        text not null,
    base_rate   numeric not null default 0.18,         -- p.a., simple interest
    gst_rate    numeric not null default 0.18,         -- GST charged on the interest. CONFIRM (Excel varies by ledger)
    note        text
);
-- Date-window overrides, e.g. 12% for bills due on/after 1-Apr-2022 for a few customers.
create table if not exists interest_policy_rule (
    rule_id     serial primary key,
    policy_id   int not null references interest_policy,
    due_from    date,
    due_to      date,
    rate        numeric not null
);

create table if not exists facility_group (
    group_id    serial primary key,
    name        text unique not null,
    is_traffic  boolean                               -- NULL = not decided. CONFIRM meaning of Traffic / Non-traffic
);

create table if not exists party (
    party_id      serial primary key,
    party_code    text unique not null,               -- PAR001...
    legal_name    text not null,
    address       text,
    gstin         text,
    pan           text,
    tan           text,
    state         text,
    city          text,
    pincode       text,
    status        text,
    contact_name  text,
    contact_phone text,
    contact_email text,
    placeholder_ids boolean not null default false    -- GST/PAN like AAAAA1111A
);
create table if not exists party_alias (
    alias_id    serial primary key,
    party_id    int not null references party,
    alias_norm  text not null unique,                 -- see importer xlsheet.norm_name
    source      text
);

-- One account = one ledger (a customer can have several: Air India Space+Elec, UDF+Cargo ...)
create table if not exists account (
    account_id   serial primary key,
    account_key  text unique not null,                -- ledger sheet name (+ ' (COURT CASE)' for split sections)
    party_id     int references party,
    display_name text not null,
    facility     text,
    group_id     int references facility_group,
    policy_id    int references interest_policy
);

-- ------------------------------------------------------------------ imports

create table if not exists import_batch (
    batch_id     serial primary key,
    kind         text not null check (kind in ('dues', 'contracts')),
    source_file  text not null,
    file_sha256  text not null,
    as_on_excel  date,                                -- the date the Excel file itself was computed for (its TODAY())
    imported_at  timestamptz not null default now(),
    status       text not null default 'loaded',
    note         text
);

create table if not exists import_issue (
    issue_id   bigserial primary key,
    batch_id   int not null references import_batch on delete cascade,
    account_id int references account,
    sheet      text,
    row_no     int,
    col        text,
    code       text not null,
    severity   text not null default 'warn' check (severity in ('info', 'warn', 'error')),
    message    text,
    detail     jsonb
);
create index if not exists ix_issue_batch on import_issue (batch_id, code);

-- ------------------------------------------------------------------ dues facts

create table if not exists bill_line (
    line_id          bigserial primary key,
    batch_id         int not null references import_batch on delete cascade,
    account_id       int not null references account,
    sheet            text not null,
    row_no           int not null,
    block_no         int not null,
    header_row       int not null,
    fy_label         text,                            -- e.g. '2026-27' when the block header names a financial year
    kind             text not null check (kind in ('BILL', 'TDS_ADJ', 'INT_ADJ', 'PAYMENT_ADJ')),
    bill_no          text,
    bill_date        date,
    period           text,
    due_date         date,
    real_date        date,                            -- realisation date (typed)
    real_note        text,                            -- text typed in the date cell: 'credit note', 'adjusted with advance'
    bill_amount      numeric,
    realised_amount  numeric,                         -- sum of the columns the row's own outstanding formula subtracts
    manual_adj       numeric not null default 0,      -- constants hard-coded in the outstanding formula (signed, added to outstanding)
    net_payment      numeric,
    tds_booked       numeric,
    tds_26as         numeric,
    tds_tracked      boolean not null default false,  -- the 'TDS Not Received' cell is filled on this row
    tds_due_override numeric,                         -- typed TDS-not-received (when not =booked-26AS)
    rate             numeric,                         -- per-line interest rate (cell or literal in the formula); beats policy
    rate_rule        jsonb,                           -- {"days_lt":31,"lo":0.09,"hi":0.18} (NABARD style)
    interest_override numeric,                        -- interest invoices: typed interest adjustment instead of delay interest
    facility         text,
    remarks          text,
    -- what Excel showed (reconciliation only)
    outstanding_xl   numeric,
    realisation_xl   numeric,
    days_xl          numeric,
    ageing_xl        text,
    interest_xl      numeric,
    interest_total_xl numeric,
    flags            text[] not null default '{}',
    raw_cells        jsonb,
    superseded_by_row int                              -- unpaid listing re-listed later; excluded from every number
);
create index if not exists ix_line_batch_acc on bill_line (batch_id, account_id);

-- Excel's own block totals and summary cells, per account: the roll-forward components.
create table if not exists xl_figure (
    batch_id   int not null references import_batch on delete cascade,
    account_id int not null references account,
    metric     text not null,
    value      numeric,
    text_value text,
    src_ref    text,                                  -- 'SHEET'!B370
    formula    text,
    primary key (batch_id, account_id, metric)
);

-- Typed-only inputs from the ledger bottom block and the TOTAL OUTSTANDING report.
create table if not exists account_input (
    batch_id        int not null references import_batch on delete cascade,
    account_id      int not null references account,
    report_row      int,
    report_name     text,
    facility        text,
    monthly_billing numeric,
    remarks         text,
    advance         numeric,                          -- 'Advance & Excess Payment Received'
    nature_of_work  text,
    agreement_period text,
    increment_date  date,
    increment_pct   numeric,
    billing_start   date,
    billing_end     date,
    section         text not null default 'MAIN',      -- MAIN | COURT (the court-case block of the report)
    primary key (batch_id, account_id)
);

create table if not exists security_deposit (
    sd_id      bigserial primary key,
    batch_id   int not null references import_batch on delete cascade,
    account_id int not null references account,
    sd_type    text not null check (sd_type in ('SPACE', 'ELECTRICITY', 'UDF', 'CARGO', 'NIGHT_PARKING', 'BG')),
    amount     numeric not null,
    source     text not null,                         -- REPORT | LEDGER
    src_ref    text,
    formula    text
);
create index if not exists ix_sd on security_deposit (batch_id, account_id);

create table if not exists bank_guarantee (
    bg_id      bigserial primary key,
    batch_id   int not null references import_batch on delete cascade,
    account_id int not null references account,
    amount     numeric,
    bank       text,
    bg_date    date,
    valid_upto date,
    claim_upto date,
    src_ref    text
);
create index if not exists ix_bg on bank_guarantee (batch_id, account_id);

-- Invoice register ('All Invoice' sheet). Master by invoice number; latest batch wins.
create table if not exists invoice (
    invoice_no   text primary key,
    party_id     int references party,
    party_name_raw text,
    invoice_type text,
    invoice_date date,
    period       text,
    due_date     date,
    status       text,
    amount       numeric,
    cgst         numeric,
    sgst         numeric,
    igst         numeric,
    tcs          numeric,
    total        numeric,
    excel_check  numeric,                          -- what the register's own 'available in workbook' formula showed (it searches one sheet only)
    last_batch_id int references import_batch on delete set null
);
alter table invoice add column if not exists excel_check numeric;

-- Why app and Excel differ, found at import time from the sheet's own formulas and cells.
-- effect = the part of (app - excel) this cause accounts for.
create table if not exists recon_explanation (
    expl_id    bigserial primary key,
    batch_id   int not null references import_batch on delete cascade,
    account_id int not null references account,
    metric     text not null,
    code       text not null,
    effect     numeric not null,
    note       text,
    detail     jsonb
);
create index if not exists ix_expl on recon_explanation (batch_id, account_id, metric);

-- ------------------------------------------------------------------ settings
-- Rules the engine follows that the client may change. Only values that differ from the default are stored
-- (the defaults reproduce Excel's own rules and live at each fn_setting_* call below and in api/settings_registry.py;
-- a test keeps the two in step). Every change is logged.
create table if not exists setting (
    key        text primary key,
    value      jsonb not null,
    updated_at timestamptz not null default now()
);
create table if not exists setting_log (
    log_id     bigserial primary key,
    key        text not null,
    old_value  jsonb,
    new_value  jsonb,
    changed_at timestamptz not null default now(),
    note       text
);

create or replace function fn_setting(p_key text, p_default jsonb) returns jsonb
language sql stable as $$ select coalesce((select s.value from setting s where s.key = p_key), p_default) $$;
create or replace function fn_setting_text(p_key text, p_default text) returns text
language sql stable as $$ select fn_setting(p_key, to_jsonb(p_default)) #>> '{}' $$;
create or replace function fn_setting_num(p_key text, p_default numeric) returns numeric
language sql stable as $$ select (fn_setting(p_key, to_jsonb(p_default)) #>> '{}')::numeric $$;
create or replace function fn_setting_bool(p_key text, p_default boolean) returns boolean
language sql stable as $$ select (fn_setting(p_key, to_jsonb(p_default)) #>> '{}')::boolean $$;

-- Which facility group a facility label belongs to (Traffic / Non-traffic or any grouping the client defines).
create table if not exists facility_group_map (
    facility text primary key,
    group_id int not null references facility_group on delete cascade
);
create or replace view v_facility_group as
select m.facility, g.group_id, g.name as group_name, g.is_traffic
from facility_group_map m join facility_group g on g.group_id = m.group_id;

-- ------------------------------------------------------------------ calculation engine

create or replace function fn_fy_start(d date) returns date
language sql immutable as $$
    select make_date(extract(year from d)::int - case when extract(month from d) < 4 then 1 else 0 end, 4, 1)
$$;

create or replace function fn_fy_label(d date) returns text
language sql immutable as $$
    select (extract(year from fn_fy_start(d))::int)::text || '-' ||
           lpad(((extract(year from fn_fy_start(d))::int + 1) % 100)::text, 2, '0')
$$;

-- Ageing bucket from days past due and four cut-offs (default 180 / 365 / 730 / 1095; 730 and 1095 are assumed. CONFIRM).
create or replace function fn_ageing_bucket(days_past_due int, c1 int, c2 int, c3 int, c4 int) returns text
language sql immutable as $$
    select case when days_past_due <= 0  then 'NOT DUE'
                when days_past_due < c1  then '6 Months'
                when days_past_due < c2  then '6 Months - 1 Year'
                when days_past_due < c3  then '1 - 2 Years'
                when days_past_due < c4  then '2 - 3 Years'
                else '3 Years' end
$$;
create or replace function fn_ageing_bucket(days_past_due int) returns text
language sql stable as $$
    select fn_ageing_bucket(days_past_due, (v->>0)::int, (v->>1)::int, (v->>2)::int, (v->>3)::int)
    from (select fn_setting('ageing.cutoffs', '[180, 365, 730, 1095]'::jsonb) as v) c
$$;

-- Simple interest on the full bill for the delay days, rounded only at presentation.
create or replace function fn_interest(bill numeric, rate numeric, days int) returns numeric
language sql immutable as $$ select bill * rate * days / 365.0 $$;

-- Per-line state as on a date.
--  * A payment counts only if its realisation date is on/before p_as_on.
--  * Delay days: paid line = realisation date - due date; unpaid line = p_as_on - due date.
--    Part-paid lines use the realisation date on the FULL bill, as Excel does. CONFIRM.
--  * Rate: days-dependent rule > per-line rate > policy date-window rule > policy base rate.
--  * Prior / current financial year follows p_as_on (1 Apr - 31 Mar).
create or replace function fn_line_calc(p_batch int, p_as_on date)
returns table (
    line_id bigint, account_id int, kind text, sheet text, row_no int, bill_no text,
    bill_date date, due_date date, real_date date, fy_kind text,
    bill_amount numeric, realised numeric, manual_adj numeric, outstanding numeric,
    tds_booked numeric, tds_26as numeric, tds_due numeric,
    delay_days int, rate numeric, interest numeric, interest_gst numeric,
    days_past_due int, ageing text
)
language sql stable as $$
with cfg as (
    select fn_setting_text('interest.rate_source', 'ledger') as rate_source,
           fn_setting_text('interest.basis', 'full_bill') as basis,
           fn_setting_bool('interest.current_year_only', false) as cur_only,
           fn_setting('ageing.cutoffs', '[180, 365, 730, 1095]'::jsonb) as cut
),
src as (
    select l.*, coalesce(p.gst_rate, 0.18) as gst_rate, p.policy_id, p.base_rate,
           fn_fy_start(p_as_on) as fy_start,
           (l.real_date is null or l.real_date <= p_as_on) as paid_by_as_on
    from bill_line l
    join account a on a.account_id = l.account_id
    left join interest_policy p on p.policy_id = a.policy_id
    where l.batch_id = p_batch
      and l.superseded_by_row is null
      and (l.bill_date is null or l.bill_date <= p_as_on)
      and (l.kind <> 'PAYMENT_ADJ' or l.real_date is null or l.real_date <= p_as_on)
), step1 as (
    select s.*,
           case when s.kind = 'BILL'
                then coalesce(s.bill_amount, 0)
                     - case when s.paid_by_as_on then coalesce(s.realised_amount, 0) else 0 end
                     + s.manual_adj
                when s.kind = 'PAYMENT_ADJ' then -coalesce(s.realised_amount, 0)
                else 0 end as os,
           case when s.paid_by_as_on then coalesce(s.realised_amount, 0) else 0 end as realised_ason,
           case when s.bill_date is not null then s.bill_date >= s.fy_start
                else s.fy_label = fn_fy_label(p_as_on) end as is_current
    from src s
), step2 as (
    select s.*,
           case when s.kind <> 'BILL' or s.due_date is null then 0
                when s.real_date is not null and s.real_date <= p_as_on then greatest(0, s.real_date - s.due_date)
                when s.os > 0.5 then greatest(0, p_as_on - s.due_date)
                else 0 end as dd
    from step1 s
), step3 as (
    select s.*,
           coalesce(
               case when cfg.rate_source = 'ledger' then
                    coalesce(case when s.rate_rule is not null
                                  then case when s.dd < (s.rate_rule->>'days_lt')::int then (s.rate_rule->>'lo')::numeric
                                            else (s.rate_rule->>'hi')::numeric end end,
                             s.rate) end,
               (select r.rate from interest_policy_rule r
                 where r.policy_id = s.policy_id
                   and (r.due_from is null or s.due_date >= r.due_from)
                   and (r.due_to is null or s.due_date <= r.due_to)
                 order by r.due_from desc nulls last limit 1),
               s.base_rate, 0.18) as rt
    from step2 s cross join cfg
), step4 as (
    -- interest before GST. Settings: current_year_only drops interest on bills of earlier years (and typed adjustments
    -- of earlier years); basis 'split' charges the paid part to its payment date and the unpaid remainder to the as-on date.
    select s.*,
           case when cfg.cur_only and not s.is_current then 0
                when s.interest_override is not null then s.interest_override
                when s.kind = 'INT_ADJ' then coalesce(s.interest_xl, 0)
                when s.kind <> 'BILL' then 0
                when cfg.basis = 'split' and s.due_date is not null and s.real_date is not null and s.real_date <= p_as_on and s.os > 0.5
                     then s.rt * (s.realised_ason * greatest(0, s.real_date - s.due_date) + s.os * greatest(0, p_as_on - s.due_date)) / 365.0
                else fn_interest(coalesce(s.bill_amount, 0), s.rt, s.dd) end as int_calc
    from step3 s cross join cfg
)
select s.line_id, s.account_id, s.kind, s.sheet, s.row_no, s.bill_no,
       s.bill_date, s.due_date, s.real_date,
       case when s.is_current then 'CURRENT' else 'PRIOR' end,
       s.bill_amount, s.realised_ason, s.manual_adj, s.os,
       s.tds_booked, s.tds_26as,
       case when s.tds_tracked and (s.paid_by_as_on)
            then coalesce(s.tds_due_override, coalesce(s.tds_booked, 0) - coalesce(s.tds_26as, 0))
            else 0 end,
       s.dd::int, s.rt,
       s.int_calc,
       s.int_calc * s.gst_rate,
       case when s.kind = 'BILL' and s.os > 0.5 and s.due_date is not null then (p_as_on - s.due_date) end,
       case when s.kind = 'BILL' and s.os > 0.5 and s.due_date is not null
            then fn_ageing_bucket(p_as_on - s.due_date, (cfg.cut->>0)::int, (cfg.cut->>1)::int, (cfg.cut->>2)::int, (cfg.cut->>3)::int) end
from step4 s cross join cfg
$$;

-- Account roll-forward as on a date. Mirrors Excel's roll-forward:
--   Total outstanding = bill outstanding (all years) + prior-year TDS not in 26AS - advance
--   TDS outstanding   = current-year TDS not in 26AS
-- p_prior_tds_in_os switches the first rule off. CONFIRM with the client.
-- The six age buckets hold open bills that have a due date. Two more columns hold the rest of bills_outstanding so that
--   age_not_due + age_6m + age_6m_1y + age_1_2y + age_2_3y + age_3y + age_no_due_date + age_credits = bills_outstanding:
--   age_no_due_date = open amounts typed with no due date (they cannot be aged); age_credits = credit notes and payments typed
--   without a bill (negative lines; not applied to any particular bill, so no assumption is made about which bucket they reduce).
drop function if exists fn_account_summary(int, date, boolean);
create function fn_account_summary(p_batch int, p_as_on date, p_prior_tds_in_os boolean default null)
returns table (
    account_id int,
    bills_outstanding numeric, prior_tds_due numeric, advance numeric, total_outstanding numeric,
    tds_outstanding numeric,
    interest numeric, interest_gst numeric, interest_incl_gst numeric,
    os_plus_interest numeric,
    age_not_due numeric, age_6m numeric, age_6m_1y numeric, age_1_2y numeric, age_2_3y numeric, age_3y numeric,
    open_bills int,
    age_no_due_date numeric, age_credits numeric
)
language sql stable as $$
with cfg as (select coalesce(p_prior_tds_in_os, fn_setting_bool('tds.prior_in_outstanding', true)) as prior_tds),
c as (select * from fn_line_calc(p_batch, p_as_on)),
agg as (
    select account_id,
           sum(outstanding) as bills_os,
           sum(tds_due) filter (where fy_kind = 'PRIOR')   as tds_prior,
           sum(tds_due) filter (where fy_kind = 'CURRENT') as tds_curr,
           sum(interest) as int_ex, sum(interest_gst) as int_gst,
           sum(outstanding) filter (where ageing = 'NOT DUE')           as a0,
           sum(outstanding) filter (where ageing = '6 Months')          as a1,
           sum(outstanding) filter (where ageing = '6 Months - 1 Year') as a2,
           sum(outstanding) filter (where ageing = '1 - 2 Years')       as a3,
           sum(outstanding) filter (where ageing = '2 - 3 Years')       as a4,
           sum(outstanding) filter (where ageing = '3 Years')           as a5,
           count(*) filter (where outstanding > 0.5)::int as nb,
           sum(outstanding) filter (where ageing is null and outstanding > 0) as no_due,
           sum(outstanding) filter (where ageing is null and outstanding < 0) as credits
    from c group by account_id
)
select a.account_id,
       coalesce(g.bills_os, 0),
       case when (select prior_tds from cfg) then coalesce(g.tds_prior, 0) else 0 end,
       coalesce(i.advance, 0),
       coalesce(g.bills_os, 0) + case when (select prior_tds from cfg) then coalesce(g.tds_prior, 0) else 0 end - coalesce(i.advance, 0),
       coalesce(g.tds_curr, 0) + case when (select prior_tds from cfg) then 0 else coalesce(g.tds_prior, 0) end,
       coalesce(g.int_ex, 0), coalesce(g.int_gst, 0), coalesce(g.int_ex, 0) + coalesce(g.int_gst, 0),
       coalesce(g.bills_os, 0) + case when (select prior_tds from cfg) then coalesce(g.tds_prior, 0) else 0 end - coalesce(i.advance, 0)
           + coalesce(g.int_ex, 0) + coalesce(g.int_gst, 0),
       coalesce(g.a0, 0), coalesce(g.a1, 0), coalesce(g.a2, 0), coalesce(g.a3, 0), coalesce(g.a4, 0), coalesce(g.a5, 0),
       coalesce(g.nb, 0), coalesce(g.no_due, 0), coalesce(g.credits, 0)
from account a
join (select account_id from bill_line where batch_id = p_batch
      union select account_id from account_input where batch_id = p_batch) b on b.account_id = a.account_id
left join agg g on g.account_id = a.account_id
left join account_input i on i.batch_id = p_batch and i.account_id = a.account_id
$$;

-- The 'TOTAL OUTSTANDING' report: one row per account, as on a date.
create or replace function fn_total_outstanding(p_batch int, p_as_on date, p_prior_tds_in_os boolean default null)
returns table (
    account_id int, report_row int, section text, party_name text, facility text,
    total_outstanding numeric, interest_incl_gst numeric, os_plus_interest numeric, tds_outstanding numeric,
    sd_space numeric, sd_electricity numeric, sd_udf numeric, sd_cargo numeric, sd_night_parking numeric, sd_bg numeric,
    total_sd numeric, os_to_sd_ratio numeric, sd_cover_pct numeric,
    age_not_due numeric, age_6m numeric, age_6m_1y numeric, age_1_2y numeric, age_2_3y numeric, age_3y numeric,
    monthly_billing numeric, yearly_billing numeric, remarks text,
    bg_date date, bg_bank text, bg_valid_upto date, bg_claim_upto date, days_to_bg_expiry int
)
language sql stable as $$
with s as (select * from fn_account_summary(p_batch, p_as_on, p_prior_tds_in_os)),
sd as (
    select account_id,
           sum(amount) filter (where sd_type = 'SPACE')         as space,
           sum(amount) filter (where sd_type = 'ELECTRICITY')   as elec,
           sum(amount) filter (where sd_type = 'UDF')           as udf,
           sum(amount) filter (where sd_type = 'CARGO')         as cargo,
           sum(amount) filter (where sd_type = 'NIGHT_PARKING') as night,
           sum(amount) filter (where sd_type = 'BG')            as bg
    from security_deposit where batch_id = p_batch and source = 'REPORT' group by account_id
),
bgd as (
    select distinct on (account_id) account_id, bg_date, bank, valid_upto, claim_upto
    from bank_guarantee where batch_id = p_batch order by account_id, valid_upto desc nulls last
)
select s.account_id, i.report_row, coalesce(i.section, 'MAIN'), coalesce(i.report_name, a.display_name), coalesce(i.facility, a.facility),
       s.total_outstanding, s.interest_incl_gst, s.os_plus_interest, s.tds_outstanding,
       coalesce(sd.space, 0), coalesce(sd.elec, 0), coalesce(sd.udf, 0), coalesce(sd.cargo, 0), coalesce(sd.night, 0), coalesce(sd.bg, 0),
       coalesce(sd.space, 0) + coalesce(sd.elec, 0) + coalesce(sd.udf, 0) + coalesce(sd.cargo, 0) + coalesce(sd.night, 0) + coalesce(sd.bg, 0),
       case when coalesce(sd.space, 0) + coalesce(sd.elec, 0) + coalesce(sd.udf, 0) + coalesce(sd.cargo, 0) + coalesce(sd.night, 0) + coalesce(sd.bg, 0) > 0
            then s.os_plus_interest / (coalesce(sd.space, 0) + coalesce(sd.elec, 0) + coalesce(sd.udf, 0) + coalesce(sd.cargo, 0) + coalesce(sd.night, 0) + coalesce(sd.bg, 0)) end,
       case when s.os_plus_interest > 0
            then (coalesce(sd.space, 0) + coalesce(sd.elec, 0) + coalesce(sd.udf, 0) + coalesce(sd.cargo, 0) + coalesce(sd.night, 0) + coalesce(sd.bg, 0)) / s.os_plus_interest end,
       s.age_not_due, s.age_6m, s.age_6m_1y, s.age_1_2y, s.age_2_3y, s.age_3y,
       i.monthly_billing, i.monthly_billing * 12, i.remarks,
       b.bg_date, b.bank, b.valid_upto, b.claim_upto,
       case when b.valid_upto is not null and b.valid_upto >= p_as_on then b.valid_upto - p_as_on end
from s
join account a on a.account_id = s.account_id
left join account_input i on i.batch_id = p_batch and i.account_id = s.account_id
left join sd on sd.account_id = s.account_id
left join bgd b on b.account_id = s.account_id
order by (coalesce(i.section, 'MAIN') = 'COURT'), i.report_row nulls last, a.display_name
$$;

-- Where the app's interest and Excel's interest part ways, per account, as a decomposition that sums to (app - excel):
--   not_charged  : lines where Excel's interest cell is blank/zero but the delay days give interest (waived or never filled)
--   days_or_rate : lines where both have interest but days/rate differ
--   built_differently : Excel's account figure vs the sum of its own line interest x (1 + GST): different blocks/columns/GST added
create or replace function fn_interest_breakdown(p_batch int)
returns table (account_id int, app_incl_gst numeric, excel_cell numeric, lines_sum_xl numeric,
               not_charged numeric, days_or_rate numeric, built_differently numeric)
language sql stable as $$
with b as (select as_on_excel d from import_batch where batch_id = p_batch),
lc as (
    select c.account_id, c.interest + c.interest_gst as app_i, l.interest_xl, coalesce(p.gst_rate, 0.18) g
    from fn_line_calc(p_batch, (select d from b)) c
    join bill_line l on l.line_id = c.line_id
    join account a on a.account_id = c.account_id
    left join interest_policy p on p.policy_id = a.policy_id
),
agg as (
    select account_id,
           sum(app_i) app_i,
           sum(coalesce(interest_xl, 0) * (1 + g)) xl_i,
           sum(app_i) filter (where coalesce(interest_xl, 0) = 0) nc,
           sum(app_i - coalesce(interest_xl, 0) * (1 + g)) filter (where coalesce(interest_xl, 0) <> 0) dr
    from lc group by account_id
)
select g.account_id, g.app_i, x.value, g.xl_i, coalesce(g.nc, 0), coalesce(g.dr, 0), g.xl_i - x.value
from agg g
left join xl_figure x on x.batch_id = p_batch and x.account_id = g.account_id and x.metric = 'report.interest_incl_gst'
$$;

-- App vs Excel at the date Excel was computed for, per account and metric.
-- Excel numbers come from xl_figure; they are never copied into the app's numbers.
-- Status: MATCH (within 1 rupee), EXPLAINED (the rest is accounted for in recon_explanation), NEAR (unexplained < 1000), DIFF.
-- Why Excel's ageing columns differ from the app's. Excel's report ageing cells are SUMIF(ledger!N:N, bucket label, ledger!G:G) over a fixed
-- row range of one ledger sheet. This replays that formula from the per-line values stored at import (bill_line.ageing_xl / outstanding_xl)
-- and sets it against the app's own lines, so every difference is traced to a cause:
--   AGEING_OUTSIDE_EXCEL_RANGE   the formula's rows stop before bills the ledger has (the range was never extended)
--   AGEING_READS_OTHER_LEDGER    the formula reads a different ledger sheet from the account's own
--   AGEING_LEDGER_NOT_IMPORTED   the formula reads a sheet that was not imported (hidden)
--   HARD_CODED_AMOUNT_IN_AGEING_FORMULA   a typed amount is added inside the formula
--   AGEING_BUCKET_DIFFERS        same bill, Excel's label puts it in another bucket (Excel ages by its Days column, 0 when no payment date)
--   AGEING_CREDIT_IN_EXCEL_BUCKET   Excel nets a credit / unapplied payment row inside a bucket; the app shows credits in their own column
--   AGEING_AMOUNT_DIFFERS        same bill and bucket, different amount
--   SUPERSEDED_LISTING           a listing the app excluded as superseded
-- effect = (app - Excel) accounted for by the cause, so effects add up to the reconciliation difference.
create or replace function fn_ageing_explain(p_batch int)
returns table (account_id int, metric text, code text, effect numeric)
language sql stable as $$
with lab(metric, label) as (values ('age_not_due', 'NOT DUE'), ('age_6m', '6 Months'), ('age_6m_1y', '6 Months - 1 Year'),
                                   ('age_1_2y', '1 - 2 Years'), ('age_2_3y', '2 - 3 Years'), ('age_3y', '3 Years')),
fx as (
    select x.account_id, l.metric, l.label, coalesce(x.value, 0) as xl, (z.m)[1] as sh, (z.m)[2]::int as r0, (z.m)[3]::int as r1,
           coalesce((z.ad)[1]::numeric, 0) as addend
    from xl_figure x
    join lab l on 'report.' || l.metric = x.metric
    cross join lateral (select regexp_match(x.formula, $re$SUMIF\(\s*'?([^'!]+)'?!\$[A-Z]+\$(\d+):\$[A-Z]+\$(\d+)$re$) as m,
                               regexp_match(x.formula, $re$\)\s*([+-]\s*\d+(?:\.\d+)?)\s*\Z$re$) as ad) z
    where x.batch_id = p_batch and x.formula is not null and z.m is not null
),
app as (
    select c.line_id, c.account_id, c.sheet, c.row_no, c.outstanding, c.ageing, bl.superseded_by_row
    from fn_line_calc(p_batch, (select as_on_excel from import_batch where batch_id = p_batch)) c
    join bill_line bl on bl.line_id = c.line_id
),
appside as (
    select a.account_id, l.metric, a.line_id, a.sheet, a.row_no, a.outstanding as amt
    from app a join lab l on l.label = a.ageing
    where coalesce(a.outstanding, 0) <> 0 and exists (select 1 from fx f where f.account_id = a.account_id)
),
xlside as (
    select f.account_id, f.metric, bl.line_id, bl.sheet, bl.row_no, bl.outstanding_xl as amt, bl.superseded_by_row
    from fx f join bill_line bl on bl.batch_id = p_batch and bl.sheet = f.sh and bl.row_no between f.r0 and f.r1 and bl.ageing_xl = f.label
    where coalesce(bl.outstanding_xl, 0) <> 0
),
j as (
    select coalesce(s.account_id, x.account_id) as account_id, coalesce(s.metric, x.metric) as metric, coalesce(s.line_id, x.line_id) as line_id,
           s.amt as app_amt, x.amt as xl_amt, s.sheet as a_sheet, s.row_no as a_row, x.superseded_by_row as x_sup
    from appside s full join xlside x on x.account_id = s.account_id and x.metric = s.metric and x.line_id = s.line_id
),
classified as (
    select j.account_id, j.metric,
           case
             when j.app_amt is not null and j.xl_amt is not null then
                  case when abs(j.app_amt - j.xl_amt) > 0.005 then 'AGEING_AMOUNT_DIFFERS' end
             when j.app_amt is not null then      -- the app has it in this bucket, Excel does not
                  case when not (j.a_sheet = f.sh and j.a_row between f.r0 and f.r1) then
                            case when j.a_sheet = f.sh then 'AGEING_OUTSIDE_EXCEL_RANGE' else 'AGEING_READS_OTHER_LEDGER' end
                       when exists (select 1 from xlside o where o.account_id = j.account_id and o.line_id = j.line_id and o.metric <> j.metric) then 'AGEING_BUCKET_DIFFERS'
                       else 'AGEING_AMOUNT_DIFFERS' end
             else                                 -- Excel has it in this bucket, the app does not
                  case when not exists (select 1 from app a where a.account_id = j.account_id and a.line_id = j.line_id) then 'AGEING_READS_OTHER_LEDGER'
                       when j.x_sup is not null then 'SUPERSEDED_LISTING'
                       when exists (select 1 from appside o where o.account_id = j.account_id and o.line_id = j.line_id and o.metric <> j.metric) then 'AGEING_BUCKET_DIFFERS'
                       when j.xl_amt < 0 then 'AGEING_CREDIT_IN_EXCEL_BUCKET'
                       else 'AGEING_AMOUNT_DIFFERS' end
           end as code,
           coalesce(j.app_amt, 0) - coalesce(j.xl_amt, 0) as effect
    from j join fx f on f.account_id = j.account_id and f.metric = j.metric
),
rest as (
    select f.account_id, f.metric, 'HARD_CODED_AMOUNT_IN_AGEING_FORMULA' as code, -f.addend as effect from fx f where f.addend <> 0
    union all
    select f.account_id, f.metric, 'AGEING_LEDGER_NOT_IMPORTED', -(f.xl - f.addend) from fx f
    where abs(f.xl - f.addend) > 0.005 and not exists (select 1 from bill_line b where b.batch_id = p_batch and b.sheet = f.sh)
)
select account_id, metric, code, sum(effect) from (select * from classified where code is not null union all select * from rest) u
group by account_id, metric, code having abs(sum(effect)) > 0.005
$$;

create or replace function fn_reconcile(p_batch int, p_prior_tds_in_os boolean default null)
returns table (
    account_id int, account text, metric text, app_value numeric, excel_value numeric, diff numeric,
    explained numeric, unexplained numeric, status text, reasons text
)
language sql stable as $$
with b as (select as_on_excel as d from import_batch where batch_id = p_batch),
-- causes of a TDS-outstanding difference that sit in Excel, found live from what the import stored:
--   the report's TDS cell is the same cell as its total-outstanding cell (Air Charter: both read B93);
--   the ledger cell it reads is blank (Civil Aviation Haryana: B161 never filled);
--   the ledger's TDS-not-received SUM stops short of the block's last lines (HPCL: SUM(L352:L354) over rows 352-360).
tds_same_cell as (
    select t.account_id from xl_figure t
    join xl_figure o on o.batch_id = t.batch_id and o.account_id = t.account_id and o.metric = 'report.total_outstanding' and o.formula = t.formula
    where t.batch_id = p_batch and t.metric = 'report.tds_outstanding' and t.formula is not null
),
tds_blank as (
    select account_id from xl_figure where batch_id = p_batch and metric = 'ledger.tds_outstanding' and value is null
),
-- Indus Tower types a few paise into each line's Realisation formula (=I+J+0.31). The line shows it, but Excel's roll-forward uses the
-- column totals of Net Payment and TDS, which leave it out, so the two totals differ by the sum of those typed amounts.
const_real as (
    select c.account_id, -sum(c.realised - (coalesce(bl.net_payment, 0) + coalesce(bl.tds_booked, 0))) as eff
    from fn_line_calc(p_batch, (select d from b)) c join bill_line bl on bl.line_id = c.line_id
    where c.fy_kind = 'CURRENT' and c.kind = 'BILL' and 'CONST_IN_REALISATION' = any(bl.flags)
      and not exists (select 1 from recon_explanation e where e.batch_id = p_batch and e.account_id = c.account_id and e.code = 'ROLLFORWARD_CELLS_EMPTY')
    group by 1
),
tds_short as (
    select c.account_id, sum(c.tds_due) filter (where c.fy_kind = 'CURRENT' or not coalesce(p_prior_tds_in_os, fn_setting_bool('tds.prior_in_outstanding', true))) as v
    from fn_line_calc(p_batch, (select d from b)) c join bill_line bl on bl.line_id = c.line_id
    where 'OUTSIDE_EXCEL_TDS_RANGE' = any(bl.flags) group by 1
),
s as (select * from fn_account_summary(p_batch, (select d from b), p_prior_tds_in_os)),
pairs as (
    select account_id, 'total_outstanding' as metric, total_outstanding as app from s
    union all select account_id, 'tds_outstanding', tds_outstanding from s
    union all select account_id, 'interest_incl_gst', interest_incl_gst from s
    union all select account_id, 'age_not_due', age_not_due from s
    union all select account_id, 'age_6m', age_6m from s
    union all select account_id, 'age_6m_1y', age_6m_1y from s
    union all select account_id, 'age_1_2y', age_1_2y from s
    union all select account_id, 'age_2_3y', age_2_3y from s
    union all select account_id, 'age_3y', age_3y from s
),
ex as (
    select account_id, metric, sum(effect) eff, string_agg(code || ' (' || round(effect)::text || ')', '; ' order by code) why
    from (select e.account_id, e.metric, e.code, e.effect from recon_explanation e where e.batch_id = p_batch
          union all select a.account_id, a.metric, a.code, a.effect from fn_ageing_explain(p_batch) a) u
    group by 1, 2
),
calc as (
    select p.account_id, p.metric, p.app, x.value as xl, p.app - x.value as diff,
           coalesce(e.eff, 0)
             + case when p.metric = 'total_outstanding' and t.value is not null
                    then -(t.value - s.prior_tds_due) else 0 end
             + case when p.metric = 'total_outstanding' then coalesce((select cr.eff from const_real cr where cr.account_id = p.account_id), 0) else 0 end
             + case when p.metric = 'tds_outstanding' then
                         coalesce((select v from tds_short ts where ts.account_id = p.account_id), 0)
                         + case when p.account_id in (select account_id from tds_same_cell) or p.account_id in (select account_id from tds_blank)
                                then p.app - coalesce(x.value, 0) else 0 end
                    else 0 end as eff,
           concat_ws('; ', e.why, case when p.metric = 'total_outstanding' and t.value is not null and abs(t.value - s.prior_tds_due) > 1
                                       then 'TDS_DUE_CELL_DIFFERS (' || round(-(t.value - s.prior_tds_due))::text || ')' end,
                     case when p.metric = 'total_outstanding' and coalesce((select cr.eff from const_real cr where cr.account_id = p.account_id), 0) <> 0
                          then 'CONST_IN_REALISATION (' || round((select cr.eff from const_real cr where cr.account_id = p.account_id))::text || ')' end,
                     case when p.metric = 'tds_outstanding' and p.account_id in (select account_id from tds_same_cell) and abs(p.app - coalesce(x.value, 0)) > 1
                          then 'EXCEL_TDS_CELL_IS_THE_TOTAL_OUTSTANDING_CELL (' || round(p.app - coalesce(x.value, 0))::text || ')' end,
                     case when p.metric = 'tds_outstanding' and p.account_id in (select account_id from tds_blank) and abs(p.app - coalesce(x.value, 0)) > 1
                          then 'TDS_CELL_EMPTY_IN_LEDGER (' || round(p.app - coalesce(x.value, 0))::text || ')' end,
                     case when p.metric = 'tds_outstanding' and coalesce((select v from tds_short ts where ts.account_id = p.account_id), 0) <> 0
                          then 'OUTSIDE_EXCEL_TDS_RANGE (' || round((select v from tds_short ts where ts.account_id = p.account_id))::text || ')' end) as why
    from pairs p
    join s on s.account_id = p.account_id
    left join xl_figure x on x.batch_id = p_batch and x.account_id = p.account_id and x.metric = 'report.' || p.metric
    left join xl_figure t on t.batch_id = p_batch and t.account_id = p.account_id and t.metric = 'ledger.tds_due_prior'
    left join ex e on e.account_id = p.account_id and e.metric = p.metric
),
ib as (select * from fn_interest_breakdown(p_batch))
select c.account_id, a.display_name, c.metric, c.app, c.xl, c.diff,
       case when c.diff is null or abs(c.diff) <= 1 then 0 else c.eff end,
       case when c.diff is null then null when abs(c.diff) <= 1 then 0 else c.diff - c.eff end,
       case when c.xl is null then 'NO EXCEL VALUE'
            when abs(c.diff) <= 1 then 'MATCH'
            when abs(c.diff - c.eff) <= 2 then 'EXPLAINED'
            when abs(c.diff - c.eff) <= 1000 then 'NEAR'
            else 'DIFF' end,
       case when c.metric = 'interest_incl_gst' and i.account_id is not null and abs(c.diff) > 1 then
            concat_ws('; ',
              case when abs(i.not_charged) >= 1 then 'EXCEL_INTEREST_BLANK_OR_ZERO (' || round(i.not_charged)::text || ')' end,
              case when abs(i.days_or_rate) >= 1 then 'DAYS_OR_RATE_DIFFER (' || round(i.days_or_rate)::text || ')' end,
              case when i.built_differently is not null and abs(i.built_differently) >= 1 then 'EXCEL_TOTAL_BUILT_DIFFERENTLY (' || round(-i.built_differently)::text || ')' end)
            else nullif(c.why, '') end
from calc c join account a on a.account_id = c.account_id
left join ib i on i.account_id = c.account_id
order by a.display_name, c.metric
$$;

-- ====================================================================================================================
-- Contracts: the Revenue Contract Details (Commercial MIS) workbook
-- Masters are upserted by stable keys (contract_key, space key); every number belongs to a snapshot (one sheet of one import).
-- Rent is derived by fn_contract_lines from its inputs (area, rate, fixed part, CAM rule); Excel's own cells are kept as *_xl.
-- ====================================================================================================================

create table if not exists contract (
    contract_id    serial primary key,
    contract_key   text unique not null,           -- normalised licensee name | normalised first facility
    licensee_name  text not null,
    licensee_norm  text not null,
    first_facility text,
    party_id       int references party,           -- matched through party_alias when the name is known
    canonical_id   int references contract,        -- set when this contract is the same one as another under a different name
    canonical_at   timestamptz,
    canonical_note text
);
alter table contract add column if not exists canonical_id int references contract;
alter table contract add column if not exists canonical_at timestamptz;
alter table contract add column if not exists canonical_note text;
do $$ begin
    if not exists (select 1 from pg_constraint where conname = 'contract_canonical_not_self') then
        alter table contract add constraint contract_canonical_not_self check (canonical_id is null or canonical_id <> contract_id);
    end if;
end $$;

create table if not exists contract_space (
    space_id    serial primary key,
    contract_id int not null references contract,
    space_key   text not null,                     -- normalised facility | normalised location (not area or rate)
    dup_seq     int not null default 1,
    facility    text,
    location    text,
    unique (contract_id, space_key, dup_seq)
);

create table if not exists mis_snapshot (
    snapshot_id  serial primary key,
    batch_id     int not null references import_batch on delete cascade,
    sheet        text not null,
    kind         text not null check (kind in ('DETAIL', 'SUMMARY')),
    layout       text,
    mis_month    date,                             -- from the sheet title, not the tab name
    title        text,
    tab_hint     date,
    n_contracts  int,
    n_lines      int,
    unique (batch_id, sheet)
);

create table if not exists contract_fact (
    snapshot_id      int not null references mis_snapshot on delete cascade,
    contract_id      int not null references contract,
    category         text,
    sno              numeric,
    row_no           int,
    period_from      date,
    period_to        date,
    sd_space_cash    numeric,
    sd_elec_cash     numeric,
    xl_sd_total      numeric,                      -- the 'Total SD/BG Amount' typed in Excel
    xl_area_total    numeric,
    xl_rent_total    numeric,                      -- total row, as Excel showed
    xl_incl_total    numeric,                      -- total row (detail) or pasted value (summary), incl. CAM and GST
    xl_total_row     int,
    xl_total_formula text,
    outside_total_rows int[] not null default '{}', -- rent rows the total row's SUM() does not cover
    flags            text[] not null default '{}',
    primary key (snapshot_id, contract_id)
);

create table if not exists contract_line_fact (
    line_id      bigserial primary key,
    snapshot_id  int not null references mis_snapshot on delete cascade,
    contract_id  int not null references contract,
    space_id     int references contract_space,
    row_no       int not null,
    seq          int not null,
    area         numeric,
    period_from  date,
    period_to    date,
    rent_basis   text not null,                    -- AREA_RATE | PER_TRIP | FIXED | PER_PAX | EXPR | FORMULA | NONE
    rate         numeric,
    rate_area    numeric,                          -- area the formula used when it points at another row
    fixed_add    numeric,
    trips        numeric,
    rent_input   numeric,                          -- typed / evaluated amount for the bases that have no area x rate
    per_pax_rate numeric,
    cam_pct      numeric,                          -- CAM as a percentage of rent (=H7*10%), or
    cam_rate     numeric,                          -- CAM as a rate per sq m of area (=E120*461), or
    cam_fixed    numeric,                          -- CAM typed as an amount
    rent_xl      numeric,
    cam_xl       numeric,
    gst_xl       numeric,
    incl_xl      numeric,
    formula      text,
    flags        text[] not null default '{}'
);
create index if not exists ix_cl_snap on contract_line_fact (snapshot_id, contract_id);

create table if not exists contract_bg_fact (
    bg_id       bigserial primary key,
    snapshot_id int not null references mis_snapshot on delete cascade,
    contract_id int not null references contract,
    row_no      int,
    bg_no       text,
    amount      numeric,
    valid_upto  date,
    claim_upto  date,
    valid_raw   text                               -- text typed where a date was expected
);
create index if not exists ix_cbg_snap on contract_bg_fact (snapshot_id, contract_id);

-- Facts as seen through contract aliases: a contract that is "the same as" another reports under the other's id.
-- All contract functions read these views, so linking or unlinking names changes every report at once and is undoable.
create or replace view v_contract_fact as
select f.snapshot_id, coalesce(c.canonical_id, f.contract_id) as contract_id, f.category, f.sno, f.row_no, f.period_from, f.period_to,
       f.sd_space_cash, f.sd_elec_cash, f.xl_sd_total, f.xl_area_total, f.xl_rent_total, f.xl_incl_total, f.xl_total_row, f.xl_total_formula,
       f.outside_total_rows, f.flags
from contract_fact f join contract c on c.contract_id = f.contract_id;

create or replace view v_contract_line_fact as
select l.line_id, l.snapshot_id, coalesce(c.canonical_id, l.contract_id) as contract_id, l.space_id, l.row_no, l.seq, l.area, l.period_from, l.period_to,
       l.rent_basis, l.rate, l.rate_area, l.fixed_add, l.trips, l.rent_input, l.per_pax_rate, l.cam_pct, l.cam_rate, l.cam_fixed,
       l.rent_xl, l.cam_xl, l.gst_xl, l.incl_xl, l.formula, l.flags
from contract_line_fact l join contract c on c.contract_id = l.contract_id;

create or replace view v_contract_bg_fact as
select b.bg_id, b.snapshot_id, coalesce(c.canonical_id, b.contract_id) as contract_id, b.row_no, b.bg_no, b.amount, b.valid_upto, b.claim_upto, b.valid_raw
from contract_bg_fact b join contract c on c.contract_id = b.contract_id;

-- Rent, CAM, GST and total per space line. CAM follows the line's own rule (% of rent, rate per sq m, or a typed amount); GST on rent + CAM.
create or replace function fn_contract_lines(p_snapshot int, p_gst numeric default null, p_default_cam numeric default null)
returns table (line_id bigint, contract_id int, space_id int, row_no int, seq int, area numeric, period_from date, period_to date,
               rent_basis text, rent numeric, cam numeric, gst numeric, total_incl numeric, rent_xl numeric, incl_xl numeric, flags text[])
language sql stable as $$
with cfg as (select coalesce(p_gst, fn_setting_num('contracts.gst_pct', 0.18)) as gst, coalesce(p_default_cam, fn_setting_num('contracts.cam_default_pct', 0.10)) as cam),
b as (
    select l.*,
           case l.rent_basis
                when 'AREA_RATE' then coalesce(l.rate_area, l.area) * l.rate + coalesce(l.fixed_add, 0)
                when 'PER_TRIP'  then l.trips * l.rate
                when 'NONE'      then null
                else l.rent_input end as rent_calc
    from v_contract_line_fact l where l.snapshot_id = p_snapshot
), c as (
    select b.*, case when b.rent_calc is null then null
                     else coalesce(b.rent_calc * b.cam_pct, coalesce(b.rate_area, b.area) * b.cam_rate, b.cam_fixed, b.rent_calc * (select cam from cfg)) end as cam_calc
    from b
)
select c.line_id, c.contract_id, c.space_id, c.row_no, c.seq, c.area, c.period_from, c.period_to, c.rent_basis,
       c.rent_calc, c.cam_calc, (c.rent_calc + c.cam_calc) * (select gst from cfg), (c.rent_calc + c.cam_calc) * (1 + (select gst from cfg)),
       c.rent_xl, c.incl_xl, c.flags
from c
$$;

-- One row per contract: the Contract MIS. As-on date drives status and days to BG expiry.
create or replace function fn_contract_mis(p_snapshot int, p_as_on date, p_gst numeric default null, p_default_cam numeric default null)
returns table (
    contract_id int, category text, sno numeric, licensee_name text, first_facility text, party_id int, status text, n_lines int,
    area numeric, period_from date, period_to date,
    monthly_rent numeric, monthly_cam numeric, monthly_gst numeric, monthly_total numeric, annual_total numeric,
    sd_space_cash numeric, sd_elec_cash numeric, bg_amount numeric, total_sd_bg numeric, bg_valid_upto date, days_to_bg_expiry int,
    xl_monthly_total numeric, xl_sd_total numeric
)
language sql stable as $$
with s as (select kind from mis_snapshot where snapshot_id = p_snapshot),
l as (select * from fn_contract_lines(p_snapshot, p_gst, p_default_cam)),
la as (
    select contract_id, count(*)::int n, sum(area) area, sum(rent) rent, sum(cam) cam, sum(gst) gst, sum(total_incl) incl, sum(incl_xl) incl_xl,
           min(period_from) pf, max(period_to) pt
    from l group by contract_id
),
bg as (
    select contract_id, sum(amount) amt, min(valid_upto) filter (where amount > 0) valid
    from v_contract_bg_fact where snapshot_id = p_snapshot group by contract_id
)
select f.contract_id, f.category, f.sno, c.licensee_name, c.first_facility, c.party_id,
       case when coalesce(la.pt, f.period_to) is null and coalesce(la.pf, f.period_from) is null then 'UNKNOWN'
            when coalesce(la.pt, f.period_to) < p_as_on then 'EXPIRED'
            when coalesce(la.pf, f.period_from) > p_as_on then 'NOT STARTED' else 'ACTIVE' end,
       coalesce(la.n, 0), la.area, coalesce(la.pf, f.period_from), coalesce(la.pt, f.period_to),
       la.rent, la.cam, la.gst,
       case when (select kind from s) = 'SUMMARY' then f.xl_incl_total else la.incl end,
       case when (select kind from s) = 'SUMMARY' then f.xl_incl_total * 12 else la.incl * 12 end,
       f.sd_space_cash, f.sd_elec_cash, bg.amt,
       coalesce(f.sd_space_cash, 0) + coalesce(f.sd_elec_cash, 0) + coalesce(bg.amt, 0),
       bg.valid, case when bg.valid is not null then bg.valid - p_as_on end,
       coalesce(f.xl_incl_total, la.incl_xl), f.xl_sd_total
from v_contract_fact f
join contract c on c.contract_id = f.contract_id
left join la on la.contract_id = f.contract_id
left join bg on bg.contract_id = f.contract_id
where f.snapshot_id = p_snapshot
order by f.row_no
$$;

create or replace function fn_contract_category_summary(p_snapshot int, p_as_on date)
returns table (category text, contracts int, area numeric, monthly_total numeric, annual_total numeric, total_sd_bg numeric)
language sql stable as $$
select m.category, count(*)::int, sum(m.area), sum(m.monthly_total), sum(m.annual_total), sum(m.total_sd_bg)
from fn_contract_mis(p_snapshot, p_as_on) m
group by m.category order by min(m.sno), 1
$$;

-- App vs Excel inside one snapshot. Excel totals come from the sheet's own total rows and typed total columns.
create or replace function fn_contract_recon(p_snapshot int)
returns table (contract_id int, licensee_name text, metric text, app_value numeric, excel_value numeric, diff numeric,
               explained numeric, unexplained numeric, status text, reasons text)
language sql stable as $$
with s as (select kind, mis_month from mis_snapshot where snapshot_id = p_snapshot),
m as (select * from fn_contract_mis(p_snapshot, (select coalesce(mis_month, current_date) from s))),
l as (select * from fn_contract_lines(p_snapshot)),
f as (select * from v_contract_fact where snapshot_id = p_snapshot),
skip as (
    select f.contract_id, sum(l.rent) rent, sum(l.total_incl) incl, sum(l.area) area,
           string_agg(l.row_no::text, ', ' order by l.row_no) rows
    from f join l on l.contract_id = f.contract_id and l.row_no = any(f.outside_total_rows) group by f.contract_id
),
typed as (   -- lines whose typed 'rent + CAM + GST' differs from rent + CAM + GST worked out from their own inputs
    select l.contract_id, sum(l.total_incl - l.incl_xl) incl, string_agg(l.row_no::text, ', ' order by l.row_no) rows
    from l where l.incl_xl is not null and l.total_incl is not null and abs(l.total_incl - l.incl_xl) > 1 group by l.contract_id
),
a as (
    select m.contract_id, m.licensee_name, x.metric, x.app, x.xl, x.tol,
           k.rent, coalesce(k.incl, 0) + coalesce(t.incl, 0) as incl, k.area,
           concat_ws('; ', case when k.rows is not null then 'TOTAL_RANGE_SKIPS_ROW (row ' || k.rows || ')' end,
                           case when t.rows is not null then 'LINE_TOTAL_TYPED_OVER_FORMULA (row ' || t.rows || ')' end) as rows
    from m
    join f on f.contract_id = m.contract_id
    left join skip k on k.contract_id = m.contract_id
    left join typed t on t.contract_id = m.contract_id
    cross join lateral (values
        ('monthly_rent'::text,  case when (select kind from s) = 'DETAIL' then m.monthly_rent end,  f.xl_rent_total, 1::numeric),
        ('monthly_total',       case when (select kind from s) = 'DETAIL' then m.monthly_total end, f.xl_incl_total, 1),
        ('area',                m.area,                                                           f.xl_area_total, 0.01),
        ('sd_total',            m.total_sd_bg,                                                    f.xl_sd_total,   1)
    ) as x(metric, app, xl, tol)
    where x.app is not null and x.xl is not null
)
select a.contract_id, a.licensee_name, a.metric, a.app, a.xl, a.app - a.xl,
       case when abs(a.app - a.xl) <= a.tol then 0 else coalesce(case a.metric when 'monthly_rent' then a.rent when 'monthly_total' then a.incl when 'area' then a.area end, 0) end,
       case when abs(a.app - a.xl) <= a.tol then 0
            else a.app - a.xl - coalesce(case a.metric when 'monthly_rent' then a.rent when 'monthly_total' then a.incl when 'area' then a.area end, 0) end,
       case when abs(a.app - a.xl) <= a.tol then 'MATCH'
            when abs(a.app - a.xl - coalesce(case a.metric when 'monthly_rent' then a.rent when 'monthly_total' then a.incl when 'area' then a.area end, 0)) <= a.tol * 2 then 'EXPLAINED'
            else 'DIFF' end,
       case when nullif(a.rows, '') is not null and a.metric in ('monthly_rent', 'monthly_total', 'area') and abs(a.app - a.xl) > a.tol
            then a.rows end
from a order by 2, 3
$$;

-- Detail sheet vs the pasted summary sheet of the same month.
create or replace function fn_contract_cross_check(p_detail int, p_summary int)
returns table (contract_id int, licensee_name text, metric text, detail_value numeric, summary_value numeric, diff numeric, status text)
language sql stable as $$
with d as (select * from fn_contract_mis(p_detail, (select mis_month from mis_snapshot where snapshot_id = p_detail))),
s as (select * from fn_contract_mis(p_summary, (select mis_month from mis_snapshot where snapshot_id = p_summary)))
select coalesce(d.contract_id, s.contract_id), coalesce(d.licensee_name, s.licensee_name), x.metric, x.dv, x.sv, x.dv - x.sv,
       case when d.contract_id is null then 'ONLY IN SUMMARY' when s.contract_id is null then 'ONLY IN DETAIL'
            when x.dv is null then 'BLANK IN DETAIL' when x.sv is null then 'BLANK IN SUMMARY'
            when abs(x.dv - x.sv) <= x.tol then 'MATCH' else 'DIFF' end
from d full join s on s.contract_id = d.contract_id
cross join lateral (values
    ('monthly_total'::text, d.monthly_total, s.monthly_total, 1::numeric),
    ('area', d.area, s.area, 0.01),
    ('sd_total', d.total_sd_bg, s.total_sd_bg, 1)
) as x(metric, dv, sv, tol)
where (d.contract_id is not null or s.contract_id is not null) and (x.dv is not null or x.sv is not null or d.contract_id is null or s.contract_id is null)
order by 2, 3
$$;

-- Month on month: what was added, removed or changed between two snapshots.
create or replace function fn_contract_compare(p_a int, p_b int)
returns table (contract_id int, licensee_name text, category text, status text,
               monthly_total_a numeric, monthly_total_b numeric, change numeric, change_pct numeric,
               area_a numeric, area_b numeric, sd_a numeric, sd_b numeric)
language sql stable as $$
with a as (select * from fn_contract_mis(p_a, (select mis_month from mis_snapshot where snapshot_id = p_a))),
b as (select * from fn_contract_mis(p_b, (select mis_month from mis_snapshot where snapshot_id = p_b)))
select coalesce(a.contract_id, b.contract_id), coalesce(b.licensee_name, a.licensee_name), coalesce(b.category, a.category),
       case when a.contract_id is null then 'ADDED' when b.contract_id is null then 'REMOVED'
            when abs(coalesce(b.monthly_total, 0) - coalesce(a.monthly_total, 0)) > 1
              or abs(coalesce(b.total_sd_bg, 0) - coalesce(a.total_sd_bg, 0)) > 1 then 'CHANGED' else 'SAME' end,
       a.monthly_total, b.monthly_total, coalesce(b.monthly_total, 0) - coalesce(a.monthly_total, 0),
       case when coalesce(a.monthly_total, 0) <> 0 then (coalesce(b.monthly_total, 0) - a.monthly_total) / a.monthly_total end,
       a.area, b.area, a.total_sd_bg, b.total_sd_bg
from a full join b on b.contract_id = a.contract_id
order by 4, 2
$$;

-- ====================================================================================================================
-- Dues compare: one batch as on two dates, or two batches (two imports of the dues workbook).
-- Lines are matched across the two sides by account + type + bill number + bill amount + occurrence, so the same bill
-- listed twice (several lines of one bill) pairs up in order. Account ids are stable across imports (account_key).
-- ====================================================================================================================

create or replace function fn_dues_compare_lines(p_a int, p_as_on_a date, p_b int, p_as_on_b date)
returns table (
    account_id int, kind text, bill_no text, bill_date date, due_date date, bill_amount numeric,
    os_a numeric, os_b numeric, change numeric, category text,
    delay_days_a int, delay_days_b int, interest_a numeric, interest_b numeric, row_a int, row_b int
)
language sql stable as $$
with ca as (
    select c.*, row_number() over (partition by c.account_id, c.kind, coalesce(c.bill_no, ''), round(coalesce(c.bill_amount, 0), 2) order by c.row_no) as n
    from fn_line_calc(p_a, p_as_on_a) c
), cb as (
    select c.*, row_number() over (partition by c.account_id, c.kind, coalesce(c.bill_no, ''), round(coalesce(c.bill_amount, 0), 2) order by c.row_no) as n
    from fn_line_calc(p_b, p_as_on_b) c
)
select coalesce(a.account_id, b.account_id), coalesce(b.kind, a.kind), coalesce(b.bill_no, a.bill_no), coalesce(b.bill_date, a.bill_date),
       coalesce(b.due_date, a.due_date), coalesce(b.bill_amount, a.bill_amount),
       a.outstanding, b.outstanding, coalesce(b.outstanding, 0) - coalesce(a.outstanding, 0),
       case when a.line_id is null then case when b.outstanding > 0.5 then 'NEW' else 'NEW, PAID' end
            when b.line_id is null then 'DROPPED'
            when b.outstanding - a.outstanding < -0.5 then case when b.outstanding <= 0.5 then 'CLEARED' else 'PART PAID' end
            when b.outstanding - a.outstanding > 0.5 then 'INCREASED'
            else 'UNCHANGED' end,
       a.delay_days, b.delay_days, a.interest + a.interest_gst, b.interest + b.interest_gst, a.row_no, b.row_no
from ca a
full join cb b on a.account_id = b.account_id and a.kind = b.kind and coalesce(a.bill_no, '') = coalesce(b.bill_no, '')
              and round(coalesce(a.bill_amount, 0), 2) = round(coalesce(b.bill_amount, 0), 2) and a.n = b.n
$$;

-- Per account: opening, what moved, closing. The bridge columns add up exactly:
--   total_b = total_a + new_bills + collections + increases + dropped + tds_change + advance_change
--   new_bills   bills raised since side A            collections  payments and credits (negative), incl. those on new bills
--   increases   upward changes on existing lines     dropped      lines on side A that are gone from side B (negative)
--   tds_change  prior-year TDS counted as outstanding   advance_change  advance / excess payment (negative when it grew)
create or replace function fn_dues_compare(p_a int, p_as_on_a date, p_b int, p_as_on_b date, p_prior_tds_in_os boolean default null)
returns table (
    account_id int, account text, status text,
    total_a numeric, total_b numeric, change numeric,
    new_bills numeric, collections numeric, increases numeric, dropped numeric, tds_change numeric, advance_change numeric,
    interest_a numeric, interest_b numeric, interest_change numeric, tds_out_a numeric, tds_out_b numeric,
    open_bills_a int, open_bills_b int, new_lines int, cleared_lines int
)
language sql stable as $$
with sa as (select * from fn_account_summary(p_a, p_as_on_a, p_prior_tds_in_os)),
sb as (select * from fn_account_summary(p_b, p_as_on_b, p_prior_tds_in_os)),
l as (select * from fn_dues_compare_lines(p_a, p_as_on_a, p_b, p_as_on_b)),
la as (
    select account_id,
           sum(case when category like 'NEW%' then coalesce(bill_amount, 0) else 0 end) as new_bills,
           sum(case when category like 'NEW%' then coalesce(os_b, 0) - coalesce(bill_amount, 0)
                    when category = 'DROPPED' then 0
                    else least(coalesce(os_b, 0) - coalesce(os_a, 0), 0) end) as collections,
           sum(case when category not like 'NEW%' and category <> 'DROPPED' then greatest(coalesce(os_b, 0) - coalesce(os_a, 0), 0) else 0 end) as increases,
           sum(case when category = 'DROPPED' then -coalesce(os_a, 0) else 0 end) as dropped,
           count(*) filter (where category like 'NEW%')::int as new_lines,
           count(*) filter (where category = 'CLEARED')::int as cleared_lines
    from l group by account_id
)
select coalesce(sa.account_id, sb.account_id), ac.display_name,
       case when sa.account_id is null then 'NEW' when sb.account_id is null then 'GONE'
            when abs(coalesce(sb.total_outstanding, 0) - coalesce(sa.total_outstanding, 0)) <= 1
             and abs(coalesce(sb.interest_incl_gst, 0) - coalesce(sa.interest_incl_gst, 0)) <= 1
             and abs(coalesce(sb.tds_outstanding, 0) - coalesce(sa.tds_outstanding, 0)) <= 1 then 'SAME' else 'CHANGED' end,
       coalesce(sa.total_outstanding, 0), coalesce(sb.total_outstanding, 0), coalesce(sb.total_outstanding, 0) - coalesce(sa.total_outstanding, 0),
       coalesce(la.new_bills, 0), coalesce(la.collections, 0), coalesce(la.increases, 0), coalesce(la.dropped, 0),
       coalesce(sb.prior_tds_due, 0) - coalesce(sa.prior_tds_due, 0), -(coalesce(sb.advance, 0) - coalesce(sa.advance, 0)),
       coalesce(sa.interest_incl_gst, 0), coalesce(sb.interest_incl_gst, 0), coalesce(sb.interest_incl_gst, 0) - coalesce(sa.interest_incl_gst, 0),
       coalesce(sa.tds_outstanding, 0), coalesce(sb.tds_outstanding, 0),
       coalesce(sa.open_bills, 0), coalesce(sb.open_bills, 0), coalesce(la.new_lines, 0), coalesce(la.cleared_lines, 0)
from sa
full join sb on sb.account_id = sa.account_id
join account ac on ac.account_id = coalesce(sa.account_id, sb.account_id)
left join la on la.account_id = coalesce(sa.account_id, sb.account_id)
order by ac.display_name
$$;


-- ====================================================================================================================
-- Invoice check: is every invoice in the register in its party's ledger, at the same amount?
-- (The register's own check only searches the Zenith sheet.) And the other way round: ledger bills the register lacks.
-- ====================================================================================================================

-- Company name with legal-form words and punctuation removed, so 'PARCOM ENTERPRISES.' and 'M/s Parcom Enterprises' agree.
create or replace function fn_name_key(t text) returns text
language sql immutable as $$
    select btrim(regexp_replace(regexp_replace(regexp_replace(regexp_replace(upper(coalesce(t, '')), '\yM\s*/+\s*S\y\.?', ' ', 'g'),
           '[^A-Z0-9& ]+', ' ', 'g'), '\m(PRIVATE|PVT|LIMITED|LTD|THE|CO|COMPANY|CORPORATION|CORP)\M', ' ', 'g'), '\s+', ' ', 'g'))
$$;

create or replace function fn_bill_key(t text) returns text
language sql immutable as $$ select upper(regexp_replace(coalesce(t, ''), '\s+', '', 'g')) $$;

-- One row per register invoice dated up to the as-on date (default: the date the Excel file was computed for).
--   MATCH             in a ledger of the right company, the lines add up to the invoice total (within Rs 1)
--   AMOUNT DIFFERS    found in the right ledger but the lines add up to something else
--   WRONG PARTY       found only in the ledger of a different company
--   NOT IN LEDGER     the invoice's party has a ledger, but this bill is not in any ledger
--   PARTY HAS NO LEDGER   the party has no ledger in this workbook, so nothing to check against
--   COUNTER SALE / CREDIT NOTE   kinds that are not listed bill by bill in the party ledgers; not checked
create or replace function fn_invoice_recon(p_batch int, p_as_on date default null)
returns table (
    invoice_no text, party_id int, party text, invoice_type text, invoice_date date, due_date date,
    amount numeric, gst numeric, tcs numeric, total numeric,
    ledger_account_id int, ledger_account text, ledger_amount numeric, ledger_lines int, ledger_bill_date date, ledger_due_date date,
    diff numeric, also_in int, status text, note text, excel_check numeric
)
language sql stable as $$
with lim as (select coalesce(p_as_on, as_on_excel, current_date) as d from import_batch where batch_id = p_batch),
l as (
    select fn_bill_key(b.bill_no) as bk, b.account_id, a.display_name, a.party_id as lparty, fn_name_key(p.legal_name) as lkey,
           sum(b.bill_amount) as amt, count(*)::int as n, min(b.bill_date) as bdate, min(b.due_date) as ddate
    from bill_line b join account a on a.account_id = b.account_id left join party p on p.party_id = a.party_id
    where b.batch_id = p_batch and b.kind = 'BILL' and b.superseded_by_row is null and b.bill_no is not null
    group by 1, 2, 3, 4, 5
),
parties_with_ledger as (
    select distinct a.party_id from account a where a.party_id is not null and a.account_id in (select account_id from bill_line where batch_id = p_batch)
),
inv as (
    select i.*, p.legal_name, fn_name_key(p.legal_name) as ikey, fn_bill_key(i.invoice_no) as bk
    from invoice i left join party p on p.party_id = i.party_id
    where i.invoice_date is null or i.invoice_date <= (select d from lim)
),
cand as (
    select i.invoice_no, i.bk, c.account_id, c.display_name, c.amt, c.n, c.bdate, c.ddate,
           (c.lparty is null or c.lparty = i.party_id or c.lkey = i.ikey) as same_company,
           row_number() over (partition by i.invoice_no
                              order by (c.lparty is null or c.lparty = i.party_id or c.lkey = i.ikey) desc, abs(c.amt - i.total), c.account_id) as rk,
           count(*) over (partition by i.invoice_no) as ncand
    from inv i join l c on c.bk = i.bk
)
select i.invoice_no, i.party_id, i.legal_name, i.invoice_type, i.invoice_date, i.due_date, i.amount, coalesce(i.cgst, 0) + coalesce(i.sgst, 0) + coalesce(i.igst, 0), i.tcs, i.total,
       c.account_id, c.display_name, c.amt, c.n, c.bdate, c.ddate, c.amt - i.total, coalesce(c.ncand, 0)::int - case when c.account_id is null then 0 else 1 end,
       case when c.account_id is not null then
                 case when not c.same_company then 'WRONG PARTY'
                      when abs(c.amt - i.total) <= 1 then 'MATCH' else 'AMOUNT DIFFERS' end
            when i.invoice_type ilike 'cash%' then 'COUNTER SALE'
            when i.invoice_type ilike 'credit note' then 'CREDIT NOTE'
            when i.party_id is null or i.party_id not in (select party_id from parties_with_ledger) then 'PARTY HAS NO LEDGER'
            else 'NOT IN LEDGER' end,
       concat_ws('; ',
           case when c.account_id is not null and c.same_company and abs(c.amt - i.total) > 1 and c.n > 1 then 'ledger lists ' || c.n || ' lines for this bill' end,
           case when c.account_id is not null and not c.same_company then 'found in the ledger of ' || c.display_name end,
           case when c.account_id is not null and coalesce(c.ncand, 1) > 1 then 'also listed in ' || (c.ncand - 1) || ' other ledger(s)' end,
           case when c.account_id is not null and c.bdate is not null and i.invoice_date is not null and c.bdate <> i.invoice_date
                then 'ledger bill date ' || to_char(c.bdate, 'DD-Mon-YYYY') || ' vs invoice ' || to_char(i.invoice_date, 'DD-Mon-YYYY') end),
       i.excel_check
from inv i
left join cand c on c.invoice_no = i.invoice_no and c.rk = 1
order by i.invoice_date, i.invoice_no
$$;

-- Ledger bills dated inside the register's date range that the register does not contain.
create or replace function fn_ledger_not_in_register(p_batch int, p_as_on date default null)
returns table (account_id int, account text, bill_no text, bill_date date, due_date date, bill_amount numeric, sheet text, row_no int)
language sql stable as $$
with lim as (select coalesce(p_as_on, as_on_excel, current_date) as d from import_batch where batch_id = p_batch),
rng as (select min(invoice_date) as lo, max(invoice_date) as hi from invoice)
select b.account_id, a.display_name, b.bill_no, b.bill_date, b.due_date, b.bill_amount, b.sheet, b.row_no
from bill_line b join account a using (account_id), rng
where b.batch_id = p_batch and b.kind = 'BILL' and b.superseded_by_row is null and b.bill_no is not null and b.bill_amount > 0
  and b.bill_date between rng.lo and least(rng.hi, (select d from lim))
  and not exists (select 1 from invoice i where fn_bill_key(i.invoice_no) = fn_bill_key(b.bill_no))
order by a.display_name, b.bill_date
$$;

-- ====================================================================================================================
-- Report builder: saved report definitions (what to group, total and filter). They hold no data and no import /
-- date choices, so a saved report can be run on any import or month.
-- ====================================================================================================================
create table if not exists saved_report (
    report_id   serial primary key,
    name        text not null unique,
    description text,
    spec        jsonb not null,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);
