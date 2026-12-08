"""Report builder: pick a dataset, what to group by, what to total, and filters; get a table you can export and save.

Safety: a report is a *spec* (keys picked from builder_registry). Identifiers and expressions in the generated SQL come
only from the registry; every value from the user is a bound parameter. Queries run read-only with a time limit.
"""
from __future__ import annotations

import datetime as dt
import io
import time

import xlsxwriter
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .builder_registry import DATASETS, ORDERS, STARTERS

router = APIRouter(prefix="/api/builder")

MAX_GROUPS, MAX_MEASURES, MAX_FILTERS, MAX_PIVOT_COLUMNS = 4, 12, 8, 24
DEFAULT_LIMIT, MAX_LIMIT, PIVOT_FETCH = 500, 5000, 20000
NUMERIC = {"money", "exact", "int", "number", "pct"}
OPS_BY_KIND = {
    "text": {"eq", "ne", "in", "not_in", "contains"},
    "date": {"eq", "gt", "lt", "between"},
    **{k: {"eq", "ne", "gt", "ge", "lt", "le", "between"} for k in NUMERIC},
}
SQL_OPS = {"eq": "=", "ne": "<>", "gt": ">", "ge": ">=", "lt": "<", "le": "<="}


def _db():
    from . import main  # resolved at call time so tests can point main.DSN at another database
    return main.db()


class Spec(BaseModel):
    dataset: str
    mode: str = "grouped"                       # grouped | detail
    group_by: list[str] = []
    measures: list[str] = []
    columns: list[str] = []                     # detail mode
    filters: list[dict] = []
    sort: dict | None = None
    limit: int | None = None
    pivot: dict | None = None
    params: dict = {}


class ReportIn(BaseModel):
    name: str
    description: str | None = None
    spec: dict


def bad(msg: str, code: int = 400):
    raise HTTPException(code, msg)


# ------------------------------------------------------------------ validation

def _lookup(ds: dict):
    fields = {f["key"]: f for f in ds["fields"]}
    measures = {m["key"]: m for m in ds["measures"]}
    return fields, measures


def _coerce(kind: str, op: str, value):
    def one(v):
        if kind == "text":
            return str(v)
        if kind == "date":
            try:
                return dt.date.fromisoformat(str(v)[:10])
            except ValueError:
                bad(f"'{v}' is not a date (use YYYY-MM-DD)")
        try:
            x = float(str(v).replace(",", ""))
        except ValueError:
            bad(f"'{v}' is not a number")
        return x / 100 if kind == "pct" else x
    if op in ("in", "not_in"):
        vals = value if isinstance(value, list) else [x for x in str(value).split(",")]
        vals = [one(str(x).strip()) for x in vals if str(x).strip() != ""]
        if not vals:
            bad("give at least one value")
        return vals
    if op == "between":
        if not isinstance(value, (list, tuple)) or len(value) != 2 or any(str(x).strip() == "" for x in value):
            bad("'between' needs two values")
        return [one(value[0]), one(value[1])]
    if value is None or str(value).strip() == "":
        bad("a filter value is missing")
    return one(value)


def validate_params(cur, ds: dict, raw: dict) -> dict:
    out: dict = {}
    need = ds["params"]
    if "dues_batch" in need:
        try:
            bid = int(raw.get("batch_id"))
        except (TypeError, ValueError):
            bad("choose a dues import")
        cur.execute("select kind, as_on_excel from import_batch where batch_id = %s", (bid,))
        r = cur.fetchone()
        if not r or r["kind"] != "dues":
            bad(f"import {bid} is not a dues import", 404)
        out["batch_id"] = bid
        default_on = r["as_on_excel"]
    else:
        default_on = None
    if "snapshot" in need:
        try:
            sid = int(raw.get("snapshot_id"))
        except (TypeError, ValueError):
            bad("choose a contract sheet")
        cur.execute("select mis_month from mis_snapshot where snapshot_id = %s", (sid,))
        r = cur.fetchone()
        if not r:
            bad(f"contract sheet {sid} not found", 404)
        out["snapshot_id"] = sid
        if r["mis_month"]:
            nxt = (r["mis_month"].replace(day=28) + dt.timedelta(days=4)).replace(day=1)
            default_on = nxt - dt.timedelta(days=1)
    if "as_on" in need:
        v = raw.get("as_on")
        try:
            out["as_on"] = dt.date.fromisoformat(str(v)[:10]) if v else (default_on or dt.date.today())
        except ValueError:
            bad("the as-on date is not a date")
    if "prior_tds" in need:
        out["prior_tds"] = None if raw.get("prior_tds") is None else bool(raw["prior_tds"])   # None = use the setting
    return out


def validate_spec(spec: Spec):
    ds = DATASETS.get(spec.dataset)
    if not ds:
        bad(f"unknown dataset '{spec.dataset}'", 404)
    fields, measures = _lookup(ds)
    if spec.mode not in ("grouped", "detail"):
        bad("mode must be grouped or detail")
    group_by = list(dict.fromkeys(spec.group_by))
    if spec.mode == "grouped":
        if len(group_by) > MAX_GROUPS:
            bad(f"group by at most {MAX_GROUPS} fields")
        for k in group_by:
            if k not in fields or not fields[k]["group"]:
                bad(f"'{k}' cannot be used to group this dataset")
        ms = list(dict.fromkeys(spec.measures)) or [ds["measures"][0]["key"]]
        if len(ms) > MAX_MEASURES:
            bad(f"show at most {MAX_MEASURES} measures")
        for k in ms:
            if k not in measures:
                bad(f"'{k}' is not a measure of this dataset")
        cols: list[str] = []
    else:
        group_by, ms = [], []
        cols = list(dict.fromkeys(spec.columns)) or [f["key"] for f in ds["fields"][:6]]
        if len(cols) > 14:
            bad("list at most 14 columns")
        for k in cols:
            if k not in fields:
                bad(f"'{k}' is not a field of this dataset")
    filters = []
    if len(spec.filters) > MAX_FILTERS:
        bad(f"at most {MAX_FILTERS} filters")
    for f in spec.filters:
        key, op = f.get("field"), f.get("op")
        is_measure = isinstance(key, str) and key.startswith("total:")        # "total:outstanding" filters the group totals; "outstanding" filters each row
        item = measures.get(key[6:]) if is_measure else fields.get(key)
        if not item:
            bad(f"unknown filter field '{key}'")
        if is_measure and spec.mode != "grouped":
            bad("filters on totals only work in a grouped report")
        if op not in OPS_BY_KIND.get(item["kind"], set()):
            bad(f"'{op}' cannot be used on {item['label']}")
        filters.append(dict(field=key, op=op, value=_coerce(item["kind"], op, f.get("value")), having=is_measure, item=item))
    pivot = None
    if spec.pivot:
        if spec.mode != "grouped" or not group_by:
            bad("spreading across columns needs a grouped report with at least one group-by")
        col = spec.pivot.get("column")
        if col not in fields or not fields[col]["group"] or col in group_by:
            bad("choose a different field to spread across columns")
        pm = spec.pivot.get("measure") or ms[0]
        if pm not in ms:
            bad("the measure to spread must be one of the measures shown")
        pivot = dict(column=col, measure=pm)
    limit = max(1, min(int(spec.limit or DEFAULT_LIMIT), MAX_LIMIT))
    out_keys = group_by + ms if spec.mode == "grouped" else cols
    sort = None
    if spec.sort and spec.sort.get("field"):
        if spec.sort["field"] not in out_keys:
            bad("sort by one of the columns shown")
        sort = dict(field=spec.sort["field"], dir="asc" if spec.sort.get("dir") == "asc" else "desc")
    return ds, fields, measures, dict(group_by=group_by, measures=ms, columns=cols, filters=filters, pivot=pivot, limit=limit, sort=sort, mode=spec.mode)


# ------------------------------------------------------------------ query building

def _where(v, params):
    clauses = []
    for i, f in enumerate(v["filters"]):
        if f["having"]:
            continue
        expr, op, val, key = f["item"]["expr"], f["op"], f["value"], f"f{i}"
        if op in SQL_OPS:
            clauses.append(f"({expr}) {SQL_OPS[op]} %({key})s"); params[key] = val
        elif op == "in":
            clauses.append(f"({expr})::text = any(%({key})s)" if f["item"]["kind"] == "text" else f"({expr}) = any(%({key})s)"); params[key] = val
        elif op == "not_in":
            clauses.append(f"not (({expr})::text = any(%({key})s))" if f["item"]["kind"] == "text" else f"not (({expr}) = any(%({key})s))"); params[key] = val
        elif op == "contains":
            clauses.append(f"({expr}) ilike %({key})s"); params[key] = f"%{val}%"
        elif op == "between":
            clauses.append(f"({expr}) between %({key}a)s and %({key}b)s"); params[key + "a"], params[key + "b"] = val
    return clauses


def _having(v, params):
    clauses = []
    for i, f in enumerate(v["filters"]):
        if not f["having"]:
            continue
        expr, op, val, key = f["item"]["expr"], f["op"], f["value"], f"h{i}"
        if op in SQL_OPS:
            clauses.append(f"({expr}) {SQL_OPS[op]} %({key})s"); params[key] = val
        elif op == "between":
            clauses.append(f"({expr}) between %({key}a)s and %({key}b)s"); params[key + "a"], params[key + "b"] = val
    return clauses


def build_sql(ds, fields, measures, v, params, extra_dim: str | None = None, limit: int | None = None, order=True):
    """Returns (sql, columns). All identifiers and expressions come from the registry."""
    sel, cols, dims = [], [], []
    if v["mode"] == "grouped":
        for k in v["group_by"] + ([extra_dim] if extra_dim else []):
            sel.append(f'{fields[k]["expr"]} as "{k}"'); dims.append(len(sel))
            cols.append(dict(key=k, label=fields[k]["label"], kind=fields[k]["kind"], role="dimension"))
        for k in v["measures"]:
            sel.append(f'{measures[k]["expr"]} as "{k}"')
            cols.append(dict(key=k, label=measures[k]["label"], kind=measures[k]["kind"], role="measure", additive=measures[k]["additive"]))
    else:
        for k in v["columns"]:
            sel.append(f'{fields[k]["expr"]} as "{k}"')
            cols.append(dict(key=k, label=fields[k]["label"], kind=fields[k]["kind"], role="dimension"))
    where = _where(v, params)
    sql = f"select {', '.join(sel)} from ({ds['source']}) s"
    if where:
        sql += " where " + " and ".join(where)
    if dims:
        sql += " group by " + ", ".join(str(i) for i in dims)
        having = _having(v, params)
        if having:
            sql += " having " + " and ".join(having)
    if order:
        s = v["sort"]
        if s and not extra_dim:
            sql += f' order by "{s["field"]}" {s["dir"]} nulls last'
            others = [c["key"] for c in cols if c["key"] != s["field"]][:1]
            if others:
                sql += f', "{others[0]}"'
        elif cols:
            first_measure = next((c["key"] for c in cols if c["role"] == "measure"), None)
            sql += f' order by "{first_measure}" desc nulls last, 1' if first_measure and not extra_dim else " order by 1"
    if limit:
        sql += f" limit {int(limit)}"
    return sql, cols


def _pivot(rows, cols, v, fields, ds_key):
    """Spread one group-by field across columns."""
    p = v["pivot"]
    row_keys = v["group_by"]
    measure = p["measure"]
    mcol = next(c for c in cols if c["key"] == measure)
    values = sorted({r[p["column"]] for r in rows}, key=lambda x: (str(x)))
    order = ORDERS.get(ds_key, {}).get(p["column"])
    if order:
        values = sorted(values, key=lambda x: (order.index(x) if x in order else len(order), str(x)))
    if len(values) > MAX_PIVOT_COLUMNS:
        bad(f"{fields[p['column']]['label']} has {len(values)} different values; filter it down to at most {MAX_PIVOT_COLUMNS} to spread it across columns")
    table: dict = {}
    for r in rows:
        key = tuple(r[k] for k in row_keys)
        t = table.setdefault(key, dict({k: r[k] for k in row_keys}))
        t[f"pv{values.index(r[p['column']])}"] = r[measure]
    out_cols = [c for c in cols if c["role"] == "dimension" and c["key"] != p["column"]]
    for i, val in enumerate(values):
        out_cols.append(dict(key=f"pv{i}", label=str(val), kind=mcol["kind"], role="measure", additive=mcol.get("additive", True), pivot_value=val))
    additive = mcol.get("additive", True)
    out_rows = list(table.values())
    if additive:
        out_cols.append(dict(key="row_total", label="Total", kind=mcol["kind"], role="measure", additive=True))
        for t in out_rows:
            t["row_total"] = sum(float(t.get(f"pv{i}") or 0) for i in range(len(values)))
    totals = {}
    if additive:
        for i in range(len(values)):
            totals[f"pv{i}"] = sum(float(t.get(f"pv{i}") or 0) for t in out_rows)
        totals["row_total"] = sum(float(t["row_total"]) for t in out_rows)
    return out_cols, out_rows, totals


def run_spec(cur, spec: Spec):
    ds, fields, measures, v = validate_spec(spec)
    params = validate_params(cur, ds, spec.params)
    cur.execute("set transaction read only")
    cur.execute("set local statement_timeout = '25s'")
    t0 = time.time()
    meta: dict = dict(dataset=spec.dataset, label=ds["label"], mode=v["mode"], params={k: str(x) for k, x in params.items()})
    if v["pivot"]:
        sql, cols = build_sql(ds, fields, measures, dict(v, measures=[v["pivot"]["measure"]]), params, extra_dim=v["pivot"]["column"], limit=PIVOT_FETCH, order=False)
        cur.execute(sql, params)
        rows = cur.fetchall()
        if len(rows) >= PIVOT_FETCH:
            bad("too many groups to spread across columns; add a filter")
        ocols, orows, totals = _pivot(rows, cols, v, fields, spec.dataset)
        s = v["sort"]
        if s and s["field"] in v["group_by"]:
            orows.sort(key=lambda r: (r.get(s["field"]) is None, str(r.get(s["field"]))), reverse=(s["dir"] == "desc"))
        elif "row_total" in {c["key"] for c in ocols}:
            orows.sort(key=lambda r: float(r.get("row_total") or 0), reverse=not (s and s["dir"] == "asc"))
        else:
            orows.sort(key=lambda r: tuple(str(r.get(k)) for k in v["group_by"]))
        truncated = len(orows) > v["limit"]
        orows = orows[: v["limit"]]
        meta["pivot"] = v["pivot"]
        meta.update(rows=len(orows), truncated=truncated, ms=int((time.time() - t0) * 1000))
        return dict(meta=meta, columns=ocols, rows=orows, totals=totals or None)
    sql, cols = build_sql(ds, fields, measures, v, params, limit=v["limit"] + 1)
    cur.execute(sql, params)
    rows = cur.fetchall()
    truncated = len(rows) > v["limit"]
    rows = rows[: v["limit"]]
    totals = None
    if v["mode"] == "grouped":
        tparams = dict(params)
        tv = dict(v, group_by=[], filters=[f for f in v["filters"] if not f["having"]])
        tsql, tcols = build_sql(ds, fields, measures, tv, tparams, order=False)
        cur.execute(tsql, tparams)
        totals = cur.fetchone()
    meta.update(rows=len(rows), truncated=truncated, ms=int((time.time() - t0) * 1000))
    return dict(meta=meta, columns=cols, rows=rows, totals=totals)


# ------------------------------------------------------------------ endpoints

@router.get("/datasets")
def datasets():
    return [dict(key=k, label=d["label"], description=d["description"], params=d["params"],
                 fields=[dict(key=f["key"], label=f["label"], kind=f["kind"], group=f["group"]) for f in d["fields"]],
                 measures=[dict(key=m["key"], label=m["label"], kind=m["kind"], additive=m["additive"]) for m in d["measures"]],
                 orders=ORDERS.get(k, {}), ops=dict({k2: sorted(v) for k2, v in OPS_BY_KIND.items()}))
            for k, d in DATASETS.items()]


@router.post("/run")
def run(spec: Spec):
    with _db() as cur:
        return run_spec(cur, spec)


@router.get("/values")
def values(dataset: str, field: str, batch_id: int | None = None, snapshot_id: int | None = None, as_on: dt.date | None = None, prior_tds: bool | None = None):
    ds = DATASETS.get(dataset)
    if not ds:
        bad("unknown dataset", 404)
    fields, _m = _lookup(ds)
    if field not in fields or fields[field]["kind"] != "text":
        bad("suggestions are only available for text fields")
    with _db() as cur:
        params = validate_params(cur, ds, dict(batch_id=batch_id, snapshot_id=snapshot_id, as_on=as_on.isoformat() if as_on else None, prior_tds=prior_tds))
        cur.execute("set transaction read only")
        cur.execute("set local statement_timeout = '15s'")
        cur.execute(f'select {fields[field]["expr"]} as v, count(*) as n from ({ds["source"]}) s group by 1 order by 2 desc, 1 limit 80', params)
        return [r["v"] for r in cur.fetchall() if r["v"] is not None]


def _describe(spec: Spec, ds: dict) -> list[str]:
    fields, measures = _lookup(ds)
    lines = [f"Dataset: {ds['label']}"]
    if spec.mode == "grouped":
        lines.append("Grouped by: " + (", ".join(fields[k]["label"] for k in spec.group_by) or "nothing (one total row)"))
        lines.append("Totals shown: " + ", ".join(measures[k]["label"] for k in (spec.measures or [ds["measures"][0]["key"]])))
        if spec.pivot:
            lines.append(f"Spread across columns: {fields[spec.pivot['column']]['label']}")
    else:
        lines.append("Listed columns: " + ", ".join(fields[k]["label"] for k in spec.columns))
    OPW = dict(eq="is", ne="is not", gt="is above", ge="is at least", lt="is below", le="is at most", **{"in": "is one of", "not_in": "is none of"}, contains="contains", between="is between")
    for f in spec.filters:
        total = str(f["field"]).startswith("total:")
        item = measures.get(f["field"][6:]) if total else fields.get(f["field"])
        lines.append(f"Filter: {'total of ' if total else ''}{item['label']} {OPW.get(f['op'], f['op'])} {f.get('value')}")
    return lines


@router.post("/export.xlsx")
def export(spec: Spec):
    with _db() as cur:
        res = run_spec(cur, spec)
    ds = DATASETS[spec.dataset]
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    title = wb.add_format({"bold": True, "font_size": 13}); head = wb.add_format({"bold": True, "text_wrap": True, "valign": "top", "border": 1, "bg_color": "#DDEBF7"})
    fmt = {"money": wb.add_format({"num_format": "#,##0", "border": 1}), "exact": wb.add_format({"num_format": "#,##0.00", "border": 1}), "int": wb.add_format({"num_format": "#,##0", "border": 1}),
           "number": wb.add_format({"num_format": "#,##0.00", "border": 1}), "pct": wb.add_format({"num_format": "0.0%", "border": 1}), "date": wb.add_format({"num_format": "dd-mmm-yyyy", "border": 1}),
           "text": wb.add_format({"border": 1})}
    bold = {k: wb.add_format({"num_format": f.num_format, "bold": True, "border": 1, "top": 2}) for k, f in fmt.items() if k != "text"}
    ws = wb.add_worksheet("Report")
    meta = res["meta"]
    ws.write(0, 0, f"{ds['label']}  ·  {', '.join(f'{k}: {x}' for k, x in meta['params'].items() if k in ('as_on',))}", title)
    ws.write(1, 0, "Amounts in rupees. " + ("Top rows only; more exist. " if meta["truncated"] else "") + f"{meta['rows']} rows.")
    cols = res["columns"]
    for c, col in enumerate(cols):
        ws.write(3, c, col["label"], head)
    for i, r in enumerate(res["rows"], start=4):
        for c, col in enumerate(cols):
            v = r.get(col["key"])
            k = col["kind"] if col["kind"] in fmt else "text"
            if v is None:
                ws.write_blank(i, c, None, fmt[k])
            elif isinstance(v, dt.date):
                ws.write_datetime(i, c, dt.datetime.combine(v, dt.time()), fmt["date"])
            elif k != "text" and isinstance(v, (int, float)) or hasattr(v, "as_tuple"):
                ws.write_number(i, c, float(v), fmt[k])
            else:
                ws.write(i, c, v, fmt["text"])
    if res["totals"]:
        n = 4 + len(res["rows"])
        ws.write(n, 0, "TOTAL (all matching rows)", head)
        for c, col in enumerate(cols):
            if col["role"] == "measure" and res["totals"].get(col["key"]) is not None:
                ws.write_number(n, c, float(res["totals"][col["key"]]), bold.get(col["kind"], bold["exact"]))
    ws.set_column(0, 0, 38); ws.set_column(1, max(len(cols) - 1, 1), 18); ws.freeze_panes(4, 1)
    d = wb.add_worksheet("Definition")
    d.set_column(0, 0, 110)
    for i, line in enumerate(_describe(spec, ds)):
        d.write(i, 0, line)
    wb.close()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="report_{spec.dataset}.xlsx"'})


# ------------------------------------------------------------------ saved reports

def _clean_spec(spec: dict) -> dict:
    spec = {k: v for k, v in spec.items() if k != "params"}
    try:
        parsed = Spec(**spec, params={})  # shape check
    except Exception as e:  # pydantic.ValidationError
        bad(f"this is not a report definition: {str(e).splitlines()[0]}")
    validate_spec(parsed)    # unknown fields, bad operators etc. are refused at save time too
    return spec


@router.get("/reports")
def reports():
    with _db() as cur:
        cur.execute("select report_id, name, description, spec, created_at, updated_at from saved_report order by name")
        saved = [dict(r, id=r["report_id"], builtin=False) for r in cur.fetchall()]
    return dict(starters=[dict(s, builtin=True) for s in STARTERS], saved=saved)


@router.post("/reports")
def save(body: ReportIn):
    name = body.name.strip()
    if not name:
        bad("give the report a name")
    from psycopg2.extras import Json
    spec = _clean_spec(body.spec)
    with _db() as cur:
        cur.execute("select 1 from saved_report where lower(name) = lower(%s)", (name,))
        if cur.fetchone():
            bad("a saved report with this name already exists", 409)
        cur.execute("insert into saved_report (name, description, spec) values (%s, %s, %s) returning report_id", (name, body.description, Json(spec)))
        rid = cur.fetchone()["report_id"]
        cur.connection.commit()
        return dict(id=rid, name=name)


@router.put("/reports/{report_id}")
def update(report_id: int, body: ReportIn):
    from psycopg2.extras import Json
    spec = _clean_spec(body.spec)
    with _db() as cur:
        cur.execute("select 1 from saved_report where report_id = %s", (report_id,))
        if not cur.fetchone():
            bad("report not found", 404)
        cur.execute("select 1 from saved_report where lower(name) = lower(%s) and report_id <> %s", (body.name.strip(), report_id))
        if cur.fetchone():
            bad("another saved report already has this name", 409)
        cur.execute("update saved_report set name = %s, description = %s, spec = %s, updated_at = now() where report_id = %s", (body.name.strip(), body.description, Json(spec), report_id))
        cur.connection.commit()
        return dict(ok=True)


@router.delete("/reports/{report_id}")
def delete(report_id: int):
    with _db() as cur:
        cur.execute("delete from saved_report where report_id = %s", (report_id,))
        if not cur.rowcount:
            bad("report not found", 404)
        cur.connection.commit()
        return dict(ok=True)
