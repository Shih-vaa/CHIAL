"""Settings: the rules the client can change, with a preview of what a change does, a change log, interest policies
and facility groups. Nothing here edits imported data; every report simply recomputes with the new rules."""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException
from psycopg2.extras import Json
from pydantic import BaseModel

from .settings_registry import BY_KEY, GROUPS, SETTINGS, default_of, validate

router = APIRouter(prefix="/api/settings")


def _db():
    from . import main  # resolved at call time so tests can point main.DSN at another database
    return main.db()


def bad(msg: str, code: int = 400):
    raise HTTPException(code, msg)


# ------------------------------------------------------------------ values

def get_values(cur) -> dict:
    cur.execute("select key, value from setting")
    stored = {r["key"]: r["value"] for r in cur.fetchall()}
    return {s["key"]: stored.get(s["key"], s["default"]) for s in SETTINGS}


def _apply(cur, changes: dict, note: str | None, log: bool = True) -> list[str]:
    """Validate and write; returns the keys that really changed. Does not commit."""
    current = get_values(cur)
    clean = {}
    for k, v in changes.items():
        try:
            clean[k] = validate(k, v)
        except ValueError as e:
            bad(str(e))
    changed = []
    for k, v in clean.items():
        if v == current[k]:
            continue
        changed.append(k)
        if v == default_of(k):
            cur.execute("delete from setting where key = %s", (k,))
        else:
            cur.execute("insert into setting (key, value) values (%s, %s) on conflict (key) do update set value = excluded.value, updated_at = now()", (k, Json(v)))
        if log:
            cur.execute("insert into setting_log (key, old_value, new_value, note) values (%s, %s, %s, %s)", (k, Json(current[k]), Json(v), note))
    return changed


def _fmt(key: str, v) -> str:
    s = BY_KEY.get(key)
    if not s:
        return str(v)
    t = s["type"]
    if t == "choice":
        return next((o["label"] for o in s["options"] if o["value"] == v), str(v))
    if t == "bool":
        return "on" if v else "off"
    if t == "percent":
        return f"{float(v) * 100:g}%"
    if t == "cutoffs":
        return ", ".join(str(x) for x in v)
    return str(v)


def current_assumptions(cur) -> list[str]:
    """The rules in force, as sentences, for report footers and exports."""
    v = get_values(cur)
    cur.execute("select base_rate, gst_rate from interest_policy where code = 'STD18'")
    p = cur.fetchone() or dict(base_rate=0.18, gst_rate=0.18)
    changed = lambda k: v[k] != default_of(k)  # noqa: E731
    tag = lambda k: " (changed in Settings)" if changed(k) else " CONFIRM"  # noqa: E731
    src = ("each line's own rate where the ledger has one, otherwise the policy rate" if v["interest.rate_source"] == "ledger"
           else "the interest policy rate for every bill")
    lines = [f"Interest: simple, {float(p['base_rate']) * 100:g}% a year by default ({src}), plus {float(p['gst_rate']) * 100:g}% GST on the interest.{tag('interest.rate_source')}"]
    lines.append(("Part-paid bills are charged interest on the full bill up to the payment date, as Excel does." if v["interest.basis"] == "full_bill"
                  else "Part-paid bills are charged on the paid part up to its payment date and on the unpaid part up to the as-on date.") + tag("interest.basis"))
    if v["interest.current_year_only"]:
        lines.append("Interest is charged only on bills of the current financial year (changed in Settings).")
    lines.append(("Prior-year TDS not seen in 26AS is added to outstanding (Excel's roll-forward)." if v["tds.prior_in_outstanding"]
                  else "Prior-year TDS not seen in 26AS is shown as TDS outstanding, not added to outstanding.") + tag("tds.prior_in_outstanding"))
    c = v["ageing.cutoffs"]
    lines.append(f"Ageing cut-offs: {', '.join(str(x) for x in c)} days past due; not-yet-due bills show as NOT DUE.{tag('ageing.cutoffs')}")
    lines.append("A payment counts only if its realisation date is on or before the as-on date.")
    return lines


AGE_KEYS = ["age_not_due", "age_6m", "age_6m_1y", "age_1_2y", "age_2_3y", "age_3y"]
DEFAULT_CUTOFFS = [180, 365, 730, 1095]


def ageing_headings(cutoffs: list[int]) -> dict[str, str]:
    """Column headings for the six age buckets: Excel's own wording for the default cut-offs, day ranges once they are changed."""
    if list(cutoffs) == DEFAULT_CUTOFFS:
        names = ["NOT DUE", "6 Months", "6 Months - 1 Year", "1 - 2 Years", "2 - 3 Years", "3 Years"]
    else:
        a, b, c, d = (f"{x:,}" for x in cutoffs)
        names = ["NOT DUE", f"Up to {a} days", f"{a} - {b} days", f"{b} - {c} days", f"{c} - {d} days", f"Over {d} days"]
    return dict(zip(AGE_KEYS, names))


EXTRA_RULES = [
    "An unpaid listing of a bill that also appears fully paid elsewhere in the same ledger is treated as superseded and excluded.",
    "A positive amount typed in the Outstanding column of a row with no bill counts only where Excel's roll-forward counts it.",
    "Credit-note rows are kept as negative bills; payments typed without a bill reduce the account's outstanding.",
]


def current_mis_rules(cur) -> list[str]:
    v = get_values(cur)
    return [
        "Rent per space line = area x rate (+ any fixed part), or the typed / per-trip / per-passenger amount, taken from the sheet's own cell.",
        f"CAM follows each line's own rule: a percentage of rent, a rate per sq m, or a typed amount; {float(v['contracts.cam_default_pct']) * 100:g}% of rent where a line has none.",
        f"GST is {float(v['contracts.gst_pct']) * 100:g}% of rent + CAM. Monthly total = rent + CAM + GST. Annual = 12 x monthly.",
        "A contract's SD / BG total = space SD in cash + electricity SD in cash + bank guarantee amounts.",
        "The MIS month comes from the sheet title, not the tab name.",
    ]


# ------------------------------------------------------------------ headline numbers (for the impact preview)

def headline(cur) -> list[dict]:
    out = []
    cur.execute("select batch_id, as_on_excel from import_batch where kind = 'dues' order by batch_id desc limit 1")
    b = cur.fetchone()
    if b:
        cur.execute("""select sum(total_outstanding) os, sum(interest_incl_gst) interest, sum(tds_outstanding) tds, sum(age_not_due) a0, sum(age_6m) a1, sum(age_6m_1y) a2,
                              sum(age_1_2y) a3, sum(age_2_3y) a4, sum(age_3y) a5 from fn_account_summary(%s, %s)""", (b["batch_id"], b["as_on_excel"]))
        r = cur.fetchone()
        for k, label in (("os", "Dues: total outstanding"), ("interest", "Dues: delay interest incl. GST"), ("tds", "Dues: TDS not in 26AS"), ("a0", "Dues: not yet due"),
                         ("a1", "Dues: under the first cut-off"), ("a2", "Dues: first to second cut-off"), ("a3", "Dues: second to third"), ("a4", "Dues: third to fourth"), ("a5", "Dues: over the fourth")):
            out.append(dict(key=k, label=label, value=float(r[k] or 0), kind="money"))
        cur.execute("select metric, status, count(*) n from fn_reconcile(%s) where metric in ('total_outstanding', 'interest_incl_gst') and status not in ('NO EXCEL VALUE') group by 1, 2", (b["batch_id"],))
        rec = cur.fetchall()
        for metric, label in (("total_outstanding", "Total outstanding: accounts that match Excel"), ("interest_incl_gst", "Interest: accounts that match Excel")):
            out.append(dict(key="m_" + metric, label=label, value=float(sum(x["n"] for x in rec if x["metric"] == metric and x["status"] in ("MATCH", "EXPLAINED"))), kind="int"))
    cur.execute("""select snapshot_id, mis_month from mis_snapshot where kind = 'DETAIL' order by mis_month desc nulls last, snapshot_id desc limit 1""")
    sn = cur.fetchone()
    if sn and sn["mis_month"]:
        cur.execute("""select sum(monthly_rent) rent, sum(monthly_cam) cam, sum(monthly_gst) gst, sum(monthly_total) total
                       from fn_contract_mis(%s, %s)""", (sn["snapshot_id"], sn["mis_month"]))
        r = cur.fetchone()
        for k, label in (("rent", "Contracts: licence fee a month"), ("cam", "Contracts: CAM a month"), ("gst", "Contracts: GST a month"), ("total", "Contracts: rent + CAM + GST a month")):
            out.append(dict(key="c_" + k, label=label, value=float(r[k] or 0), kind="money"))
    return out


# ------------------------------------------------------------------ endpoints: values

class ChangeIn(BaseModel):
    values: dict
    note: str | None = None


class PreviewIn(BaseModel):
    values: dict


@router.get("")
def settings():
    with _db() as cur:
        vals = get_values(cur)
        cur.execute("select key, updated_at from setting")
        upd = {r["key"]: r["updated_at"] for r in cur.fetchall()}
        groups = []
        for g in GROUPS:
            items = []
            for s in (x for x in SETTINGS if x["group"] == g["key"]):
                items.append(dict(s, value=vals[s["key"]], changed=vals[s["key"]] != s["default"], updated_at=upd.get(s["key"])))
            groups.append(dict(g, settings=items))
        cur.execute("select policy_id, code, name, base_rate, gst_rate, note, (select count(*) from account a where a.policy_id = p.policy_id) as accounts from interest_policy p order by policy_id")
        policies = cur.fetchall()
        cur.execute("select rule_id, policy_id, due_from, due_to, rate from interest_policy_rule order by policy_id, due_from nulls first")
        rules = cur.fetchall()
        for p in policies:
            p["rules"] = [r for r in rules if r["policy_id"] == p["policy_id"]]
        cur.execute("select key, old_value, new_value, changed_at, note from setting_log order by log_id desc limit 40")
        log = [dict(r, label=BY_KEY[r["key"]]["label"] if r["key"] in BY_KEY else r["key"],
                    old_text=_fmt(r["key"], r["old_value"]), new_text=_fmt(r["key"], r["new_value"])) for r in cur.fetchall()]
        return dict(groups=groups, policies=policies, log=log, assumptions=current_assumptions(cur), other_rules=EXTRA_RULES, mis_rules=current_mis_rules(cur),
                    values=vals, interest_policies=policies)


@router.get("/values")
def values():
    with _db() as cur:
        return get_values(cur)


@router.put("/values")
def change(body: ChangeIn):
    with _db() as cur:
        changed = _apply(cur, body.values, (body.note or "").strip() or None)
        cur.connection.commit()
        return dict(changed=changed, values=get_values(cur))


@router.post("/reset")
def reset(body: dict):
    keys = body.get("keys") or [s["key"] for s in SETTINGS if s["group"] == body.get("group")]
    if not keys:
        bad("nothing to reset")
    with _db() as cur:
        changed = _apply(cur, {k: default_of(k) for k in keys if k in BY_KEY}, "reset to Excel's rule")
        cur.connection.commit()
        return dict(changed=changed, values=get_values(cur))


@router.post("/preview")
def preview(body: PreviewIn):
    """Headline numbers with the current rules and with the proposed ones. The proposal is applied inside a transaction that is rolled back."""
    with _db() as cur:
        before = headline(cur)
        changed = _apply(cur, body.values, None, log=False)
        after = headline(cur)
        cur.connection.rollback()
        rows = [dict(b, after=a["value"], change=a["value"] - b["value"]) for b, a in zip(before, after)]
        return dict(changed=changed, rows=rows)


# ------------------------------------------------------------------ interest policies

class PolicyIn(BaseModel):
    code: str | None = None
    name: str
    base_rate: float
    gst_rate: float
    note: str | None = None


class RuleIn(BaseModel):
    due_from: str | None = None
    due_to: str | None = None
    rate: float


class AssignIn(BaseModel):
    account_ids: list[int]
    policy_id: int


def _rate(x: float, what: str) -> float:
    if not (0 <= x <= 1):
        bad(f"{what} must be between 0% and 100%")
    return round(x, 6)


@router.post("/policies")
def policy_create(body: PolicyIn):
    code = (body.code or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_]{2,24}", code):
        bad("the code needs 2 to 24 capital letters, digits or underscores")
    with _db() as cur:
        cur.execute("select 1 from interest_policy where code = %s", (code,))
        if cur.fetchone():
            bad("a policy with this code already exists", 409)
        cur.execute("insert into interest_policy (code, name, base_rate, gst_rate, note) values (%s, %s, %s, %s, %s) returning policy_id",
                    (code, body.name.strip(), _rate(body.base_rate, "the rate"), _rate(body.gst_rate, "the GST rate"), body.note))
        pid = cur.fetchone()["policy_id"]
        cur.connection.commit()
        return dict(policy_id=pid)


@router.put("/policies/{policy_id}")
def policy_update(policy_id: int, body: PolicyIn):
    with _db() as cur:
        cur.execute("select base_rate, gst_rate, name from interest_policy where policy_id = %s", (policy_id,))
        old = cur.fetchone()
        if not old:
            bad("policy not found", 404)
        new = (_rate(body.base_rate, "the rate"), _rate(body.gst_rate, "the GST rate"))
        cur.execute("update interest_policy set name = %s, base_rate = %s, gst_rate = %s, note = %s where policy_id = %s", (body.name.strip(), new[0], new[1], body.note, policy_id))
        if (float(old["base_rate"]), float(old["gst_rate"])) != new:
            cur.execute("insert into setting_log (key, old_value, new_value, note) values (%s, %s, %s, %s)",
                        (f"policy:{policy_id}", Json(dict(rate=float(old["base_rate"]), gst=float(old["gst_rate"]))), Json(dict(rate=new[0], gst=new[1])), body.name))
        cur.connection.commit()
        return dict(ok=True)


@router.delete("/policies/{policy_id}")
def policy_delete(policy_id: int):
    with _db() as cur:
        cur.execute("select code, (select count(*) from account a where a.policy_id = p.policy_id) n from interest_policy p where policy_id = %s", (policy_id,))
        p = cur.fetchone()
        if not p:
            bad("policy not found", 404)
        if p["code"] == "STD18":
            bad("the standard policy is the one every import assigns, so it cannot be deleted; change its rate instead", 409)
        if p["n"]:
            bad(f"{p['n']} accounts use this policy; move them to another policy first", 409)
        cur.execute("delete from interest_policy where policy_id = %s", (policy_id,))
        cur.connection.commit()
        return dict(ok=True)


@router.post("/policies/{policy_id}/rules")
def rule_create(policy_id: int, body: RuleIn):
    with _db() as cur:
        cur.execute("select 1 from interest_policy where policy_id = %s", (policy_id,))
        if not cur.fetchone():
            bad("policy not found", 404)
        if not (body.due_from or body.due_to):
            bad("give a start date, an end date, or both")
        try:
            cur.execute("insert into interest_policy_rule (policy_id, due_from, due_to, rate) values (%s, %s, %s, %s) returning rule_id",
                        (policy_id, body.due_from or None, body.due_to or None, _rate(body.rate, "the rate")))
        except Exception:
            cur.connection.rollback()
            bad("those dates are not valid")
        rid = cur.fetchone()["rule_id"]
        cur.connection.commit()
        return dict(rule_id=rid)


@router.delete("/rules/{rule_id}")
def rule_delete(rule_id: int):
    with _db() as cur:
        cur.execute("delete from interest_policy_rule where rule_id = %s", (rule_id,))
        if not cur.rowcount:
            bad("rule not found", 404)
        cur.connection.commit()
        return dict(ok=True)


@router.get("/accounts")
def accounts(q: str = "", limit: int = 60):
    with _db() as cur:
        like = f"%{q.strip()}%"
        cur.execute("""select a.account_id, a.display_name, a.account_key, a.policy_id, p.code as policy
                       from account a left join interest_policy p on p.policy_id = a.policy_id
                       where %s = '' or a.display_name ilike %s or a.account_key ilike %s order by a.display_name limit %s""", (q.strip(), like, like, limit))
        return cur.fetchall()


@router.put("/accounts-policy")
def assign_policy(body: AssignIn):
    with _db() as cur:
        cur.execute("select 1 from interest_policy where policy_id = %s", (body.policy_id,))
        if not cur.fetchone():
            bad("policy not found", 404)
        cur.execute("update account set policy_id = %s where account_id = any(%s)", (body.policy_id, body.account_ids))
        n = cur.rowcount
        cur.connection.commit()
        return dict(updated=n)


# ------------------------------------------------------------------ facility groups

class GroupIn(BaseModel):
    name: str
    is_traffic: bool | None = None


class MapIn(BaseModel):
    assignments: list[dict]       # [{facility, group_id | null}]


@router.get("/facilities")
def facilities():
    with _db() as cur:
        cur.execute("""select g.group_id, g.name, g.is_traffic, (select count(*) from facility_group_map m where m.group_id = g.group_id) as facilities
                       from facility_group g order by g.name""")
        groups = cur.fetchall()
        cur.execute("select batch_id, as_on_excel from import_batch where kind = 'dues' order by batch_id desc limit 1")
        b = cur.fetchone()
        labels = []
        if b:
            cur.execute("""select t.facility, count(*)::int as accounts, coalesce(sum(t.total_outstanding), 0) as outstanding, m.group_id
                           from fn_total_outstanding(%s, %s) t left join facility_group_map m on m.facility = t.facility
                           where t.facility is not null and t.facility <> '' group by t.facility, m.group_id order by outstanding desc""", (b["batch_id"], b["as_on_excel"]))
            labels = cur.fetchall()
        return dict(groups=groups, facilities=labels)


@router.post("/facility-groups")
def group_create(body: GroupIn):
    name = body.name.strip()
    if not name:
        bad("give the group a name")
    with _db() as cur:
        cur.execute("select 1 from facility_group where lower(name) = lower(%s)", (name,))
        if cur.fetchone():
            bad("a group with this name already exists", 409)
        cur.execute("insert into facility_group (name, is_traffic) values (%s, %s) returning group_id", (name, body.is_traffic))
        gid = cur.fetchone()["group_id"]
        cur.connection.commit()
        return dict(group_id=gid)


@router.put("/facility-groups/{group_id}")
def group_update(group_id: int, body: GroupIn):
    with _db() as cur:
        cur.execute("select 1 from facility_group where lower(name) = lower(%s) and group_id <> %s", (body.name.strip(), group_id))
        if cur.fetchone():
            bad("another group already has this name", 409)
        cur.execute("update facility_group set name = %s, is_traffic = %s where group_id = %s", (body.name.strip(), body.is_traffic, group_id))
        if not cur.rowcount:
            bad("group not found", 404)
        cur.connection.commit()
        return dict(ok=True)


@router.delete("/facility-groups/{group_id}")
def group_delete(group_id: int):
    with _db() as cur:
        cur.execute("delete from facility_group where group_id = %s", (group_id,))
        if not cur.rowcount:
            bad("group not found", 404)
        cur.connection.commit()
        return dict(ok=True)


@router.put("/facility-map")
def facility_map(body: MapIn):
    with _db() as cur:
        n = 0
        for a in body.assignments:
            fac, gid = (a.get("facility") or "").strip(), a.get("group_id")
            if not fac:
                continue
            if gid is None:
                cur.execute("delete from facility_group_map where facility = %s", (fac,))
            else:
                cur.execute("select 1 from facility_group where group_id = %s", (gid,))
                if not cur.fetchone():
                    bad("group not found", 404)
                cur.execute("insert into facility_group_map (facility, group_id) values (%s, %s) on conflict (facility) do update set group_id = excluded.group_id", (fac, gid))
            n += 1
        cur.connection.commit()
        return dict(updated=n)
