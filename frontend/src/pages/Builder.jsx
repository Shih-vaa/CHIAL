import { useEffect, useMemo, useRef, useState } from 'react'
import { del, get, post, useApi } from '../api.js'
import { useApp } from '../context.jsx'
import DataTable from '../DataTable.jsx'
import { exact, money, UNITS } from '../format.js'
import { snapLabel } from '../misFormat.js'

const OP_LABEL = {
  eq: 'is', ne: 'is not', in: 'is one of', not_in: 'is none of', contains: 'contains',
  gt: 'is above', ge: 'is at least', lt: 'is below', le: 'is at most', between: 'is between',
}
const DATE_OP_LABEL = { eq: 'is on', gt: 'is after', lt: 'is before', between: 'is between' }
const LIMITS = [10, 25, 50, 100, 500, 1000, 5000]
const monthEnd = (iso) => { const d = new Date(String(iso).slice(0, 10) + 'T00:00:00'); const e = new Date(d.getFullYear(), d.getMonth() + 1, 0); return `${e.getFullYear()}-${String(e.getMonth() + 1).padStart(2, '0')}-${String(e.getDate()).padStart(2, '0')}` }

const blankSpec = (ds) => ({
  mode: 'grouped', group_by: ds.fields.filter((f) => f.group).slice(0, 1).map((f) => f.key), measures: ds.measures.slice(0, 2).map((m) => m.key),
  columns: ds.fields.slice(0, 6).map((f) => f.key), filters: [], sort: null, limit: 100, pivot: null,
})

function Chips({ items, selected, onToggle, ordered, empty }) {
  return (
    <div className="pickchips">
      {items.map((it) => {
        const i = selected.indexOf(it.key)
        return (
          <button key={it.key} className={`pick ${i >= 0 ? 'on' : ''}`} onClick={() => onToggle(it.key)} aria-pressed={i >= 0}>
            {ordered && i >= 0 && <b>{i + 1}</b>}{it.label}
          </button>
        )
      })}
      {!items.length && <span className="muted">{empty}</span>}
    </div>
  )
}

function FilterRow({ f, fields, measures, ds, params, onChange, onRemove }) {
  const lookup = (field) => (String(field).startsWith('total:') ? measures.find((x) => x.key === field.slice(6)) : fields.find((x) => x.key === field))
  const item = lookup(f.field)
  const kind = item?.kind || 'text'
  const ops = (ds.ops[kind === 'text' || kind === 'date' ? kind : 'int'] || []).slice().sort((a, b) => Object.keys(OP_LABEL).indexOf(a) - Object.keys(OP_LABEL).indexOf(b))
  const labels = kind === 'date' ? DATE_OP_LABEL : OP_LABEL
  const [sugg, setSugg] = useState([])
  const loaded = useRef(null)
  const needSuggestions = () => {
    if (kind !== 'text' || loaded.current === f.field) return
    loaded.current = f.field
    get('/builder/values', { dataset: ds.key, field: f.field, batch_id: params.batch_id, snapshot_id: params.snapshot_id, as_on: params.as_on, prior_tds: params.prior_tds }).then(setSugg).catch(() => {})
  }
  const set = (patch) => onChange({ ...f, ...patch })
  const inputType = kind === 'date' ? 'date' : 'text'
  const listId = `sugg-${f.field}`
  const setField = (field) => {
    const it = lookup(field)
    const k = it?.kind || 'text'
    onChange({ field, op: k === 'text' ? 'eq' : 'gt', value: '' })
  }
  return (
    <div className="filter-row">
      <select value={f.field} onChange={(e) => setField(e.target.value)}>
        <optgroup label="Fields">{fields.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</optgroup>
        <optgroup label="Totals of each group">{measures.map((x) => <option key={x.key} value={`total:${x.key}`}>{x.label} (total)</option>)}</optgroup>
      </select>
      <select value={f.op} onChange={(e) => set({ op: e.target.value, value: e.target.value === 'between' ? ['', ''] : '' })}>
        {ops.map((o) => <option key={o} value={o}>{labels[o] || o}</option>)}
      </select>
      {f.op === 'between' ? (
        <>
          <input type={inputType} value={(f.value || [])[0] || ''} onChange={(e) => set({ value: [e.target.value, (f.value || [])[1] || ''] })} />
          <span className="muted">and</span>
          <input type={inputType} value={(f.value || [])[1] || ''} onChange={(e) => set({ value: [(f.value || [])[0] || '', e.target.value] })} />
        </>
      ) : (
        <>
          <input type={inputType} list={kind === 'text' ? listId : undefined} placeholder={f.op === 'in' || f.op === 'not_in' ? 'value, value, …' : kind === 'pct' ? 'percent' : 'value'}
            value={Array.isArray(f.value) ? f.value.join(', ') : f.value ?? ''} onFocus={needSuggestions} onChange={(e) => set({ value: e.target.value })} />
          {kind === 'text' && <datalist id={listId}>{sugg.map((v) => <option key={v} value={v} />)}</datalist>}
        </>
      )}
      <button className="btn small" onClick={onRemove} aria-label="Remove filter">✕</button>
    </div>
  )
}

function Bars({ result, units }) {
  const cols = result.columns
  const label = cols.filter((c) => c.role === 'dimension' && c.key !== result.meta?.pivot?.column).map((c) => c.key)
  const val = result.meta?.pivot ? cols.find((c) => c.key === 'row_total') : cols.find((c) => c.role === 'measure')
  if (!val || !label.length) return null
  const rows = result.rows.slice(0, 20)
  const max = Math.max(...rows.map((r) => Math.abs(Number(r[val.key]) || 0)), 1)
  const fmt = (v) => (val.kind === 'money' ? money(v, units) : val.kind === 'pct' ? `${(v * 100).toFixed(1)}%` : exact(v).replace(/\.00$/, ''))
  return (
    <div className="card">
      <h2>{val.label} <small>top {rows.length}</small></h2>
      <ul className="bars wide">
        {rows.map((r, i) => (
          <li key={i}><span className="bar-label" title={label.map((k) => r[k]).join(' · ')}>{label.map((k) => r[k]).join(' · ')}</span>
            <span className="bar"><i style={{ width: `${(Math.abs(Number(r[val.key]) || 0) / max) * 100}%` }} /></span><b>{fmt(Number(r[val.key]) || 0)}</b></li>
        ))}
      </ul>
    </div>
  )
}

export default function Builder() {
  const { duesBatches, batchId, asOn, snapshots, snapshotId, units, priorTds } = useApp()
  const dsList = useApi('/builder/datasets', {})
  const [tick, setTick] = useState(0)
  const reports = useApi('/builder/reports', {}, true, tick)
  const [dsKey, setDsKey] = useState('accounts')
  const [spec, setSpec] = useState(null)
  const [params, setParams] = useState({ batch_id: null, snapshot_id: null, as_on: '', prior_tds: priorTds })
  const [openId, setOpenId] = useState('')
  useEffect(() => { setParams((q) => ({ ...q, prior_tds: priorTds })) }, [priorTds])   // follows the rule in Settings
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(null)
  const [msg, setMsg] = useState(null)
  const [showChart, setShowChart] = useState(true)
  const seq = useRef(0)

  const ds = useMemo(() => dsList.data?.find((d) => d.key === dsKey), [dsList.data, dsKey])

  // start from the first dataset's defaults and the app's current import / sheet
  useEffect(() => { if (ds && !spec) setSpec(blankSpec(ds)) }, [ds, spec])
  useEffect(() => {
    setParams((p) => ({ ...p, batch_id: p.batch_id ?? batchId, snapshot_id: p.snapshot_id ?? snapshotId, as_on: p.as_on || (ds?.params.includes('snapshot') ? '' : asOn || '') }))
  }, [batchId, snapshotId, asOn, ds])

  const dues = ds?.params.includes('dues_batch')
  const needsParams = ds && (!dues || params.batch_id) && (!ds.params.includes('snapshot') || params.snapshot_id)

  // run whenever the definition or the data choice changes
  useEffect(() => {
    if (!ds || !spec || !needsParams) return undefined
    const my = ++seq.current
    setBusy(true)
    const t = setTimeout(() => {
      post('/builder/run', { dataset: dsKey, ...spec, params })
        .then((r) => { if (my === seq.current) { setResult(r); setError(null) } })
        .catch((e) => { if (my === seq.current) { setError(e.message); setResult(null) } })
        .finally(() => { if (my === seq.current) setBusy(false) })
    }, 350)
    return () => clearTimeout(t)
  }, [dsKey, spec, params, ds, needsParams])

  const change = (patch) => setSpec((s) => ({ ...s, ...patch }))
  const toggleIn = (key, item) => change({ [key]: spec[key].includes(item) ? spec[key].filter((x) => x !== item) : [...spec[key], item] })
  const switchDataset = (key) => {
    const next = dsList.data.find((d) => d.key === key)
    setDsKey(key); setSpec(blankSpec(next)); setResult(null); setOpenId('')
    setParams((p) => ({ ...p, as_on: next.params.includes('snapshot') ? '' : asOn || p.as_on }))
  }

  const fieldsAll = ds?.fields || []
  const measuresAll = ds?.measures || []
  const groupFields = fieldsAll.filter((f) => f.group)
  const outCols = result?.columns || []

  const columns = useMemo(() => outCols.map((c) => ({ accessorKey: c.key, header: c.label, meta: { kind: c.kind === 'text' ? 'text' : c.kind } })), [outCols])

  const open = (id) => {
    setOpenId(id)
    if (!id || !reports.data) return
    const all = [...reports.data.starters, ...reports.data.saved]
    const r = all.find((x) => String(x.id) === String(id))
    if (!r) return
    const next = dsList.data.find((d) => d.key === r.spec.dataset)
    if (!next) return
    setDsKey(next.key)
    setSpec({ ...blankSpec(next), ...r.spec, mode: r.spec.mode || 'grouped', filters: r.spec.filters || [], pivot: r.spec.pivot || null })
    setParams((p) => ({ ...p, as_on: next.params.includes('snapshot') ? '' : asOn || p.as_on }))
    setMsg(null)
  }
  const isSaved = openId && !String(openId).startsWith('starter')
  const savedNow = reports.data?.saved.find((r) => String(r.id) === String(openId))

  const doSave = async (asNew) => {
    setMsg(null)
    try {
      if (asNew || !isSaved) {
        const r = await post('/builder/reports', { name: saving.name, description: saving.description, spec: { dataset: dsKey, ...spec } })
        setOpenId(String(r.id))
      } else {
        const res = await fetch(`/api/builder/reports/${openId}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: savedNow.name, description: savedNow.description, spec: { dataset: dsKey, ...spec } }) })
        if (!res.ok) throw new Error((await res.json()).detail)
      }
      setSaving(null); setTick((t) => t + 1); setMsg('Saved.')
    } catch (e) { setMsg(e.message) }
  }
  const doDelete = async () => {
    if (!isSaved || !window.confirm(`Delete the saved report “${savedNow?.name}”?`)) return
    await del(`/builder/reports/${openId}`)
    setOpenId(''); setTick((t) => t + 1); setMsg('Deleted.')
  }
  const download = async () => {
    const res = await fetch('/api/builder/export.xlsx', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ dataset: dsKey, ...spec, params }) })
    if (!res.ok) { setMsg((await res.json()).detail); return }
    const url = URL.createObjectURL(await res.blob())
    const a = document.createElement('a'); a.href = url; a.download = `report_${dsKey}.xlsx`; a.click(); URL.revokeObjectURL(url)
  }

  if (dsList.error) return <div className="page"><div className="notice error">{dsList.error}</div></div>
  if (!ds || !spec) return <div className="page"><p className="muted">Loading…</p></div>

  return (
    <div className="page">
      <h1>Report builder</h1>
      <p className="muted">Choose the data, how to group and total it, and any filters. The figures come from the same calculations as the fixed reports, for any import and date. Save a definition to run it again on next month’s import.</p>

      <div className="card builder-bar">
        <label>Open a report
          <select value={openId} onChange={(e) => open(e.target.value)}>
            <option value="">— start from scratch —</option>
            <optgroup label="Starting points">{(reports.data?.starters || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</optgroup>
            {(reports.data?.saved || []).length > 0 && <optgroup label="Your saved reports">{reports.data.saved.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</optgroup>}
          </select>
        </label>
        <div className="spacer" />
        {saving ? (
          <div className="inline-form">
            <input type="text" placeholder="Name this report" value={saving.name} onChange={(e) => setSaving({ ...saving, name: e.target.value })} autoFocus />
            <input type="text" placeholder="What it shows (optional)" value={saving.description} onChange={(e) => setSaving({ ...saving, description: e.target.value })} />
            <button className="btn primary" disabled={!saving.name.trim()} onClick={() => doSave(true)}>Save</button>
            <button className="btn" onClick={() => setSaving(null)}>Cancel</button>
          </div>
        ) : (
          <>
            {isSaved && <button className="btn" onClick={() => doSave(false)}>Save changes</button>}
            <button className="btn" onClick={() => setSaving({ name: '', description: '' })}>Save as new…</button>
            {isSaved && <button className="btn" onClick={doDelete}>Delete</button>}
          </>
        )}
        {msg && <span className="muted">{msg}</span>}
      </div>

      <div className="builder">
        <div className="card config">
          <h2>1 · Data</h2>
          <label>Dataset
            <select value={dsKey} onChange={(e) => switchDataset(e.target.value)}>
              {dsList.data.map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
            </select>
          </label>
          <p className="muted small">{ds.description}</p>
          <div className="param-row">
            {dues && (
              <label>Import
                <select value={params.batch_id || ''} onChange={(e) => setParams({ ...params, batch_id: Number(e.target.value) })}>
                  {(duesBatches || []).map((b) => <option key={b.batch_id} value={b.batch_id}>#{b.batch_id} · {b.source_file.replace(/\.xlsx$/i, '').slice(0, 30)}</option>)}
                </select>
              </label>
            )}
            {ds.params.includes('snapshot') && (
              <label>Contract sheet
                <select value={params.snapshot_id || ''} onChange={(e) => setParams({ ...params, snapshot_id: Number(e.target.value) })}>
                  {(snapshots || []).map((s) => <option key={s.snapshot_id} value={s.snapshot_id}>{snapLabel(s)}</option>)}
                </select>
              </label>
            )}
            {ds.params.includes('as_on') && (
              <label>As on
                <input type="date" value={params.as_on} onChange={(e) => setParams({ ...params, as_on: e.target.value })} />
              </label>
            )}
          </div>
          {ds.params.includes('prior_tds') && (
            <label className="check"><input type="checkbox" checked={params.prior_tds} onChange={(e) => setParams({ ...params, prior_tds: e.target.checked })} /> Count prior-year TDS not in 26AS as outstanding</label>
          )}
          {ds.key === 'dues_lines' && <p className="muted small">Line totals are bills only. The Total Outstanding figure also adds prior-year TDS and subtracts advances: use “Dues: accounts” for that.</p>}

          <h2>2 · Shape</h2>
          <div className="seg2">
            {[['grouped', 'Group and total'], ['detail', 'List rows']].map(([k, l]) => (
              <button key={k} className={`tab ${spec.mode === k ? 'on' : ''}`} onClick={() => change({ mode: k, sort: null, pivot: null })}>{l}</button>
            ))}
          </div>
          {spec.mode === 'grouped' ? (
            <>
              <h3>Group by <small>in the order you click; up to 4</small></h3>
              <Chips items={groupFields} selected={spec.group_by} ordered onToggle={(k) => change({ group_by: spec.group_by.includes(k) ? spec.group_by.filter((x) => x !== k) : [...spec.group_by, k].slice(0, 4), pivot: spec.pivot && spec.pivot.column === k ? null : spec.pivot })} />
              <h3>Totals to show</h3>
              <Chips items={measuresAll} selected={spec.measures} onToggle={(k) => change({ measures: spec.measures.includes(k) ? spec.measures.filter((x) => x !== k) : [...spec.measures, k] })} />
              {spec.group_by.length > 0 && (
                <>
                  <h3>Spread across columns <small>optional</small></h3>
                  <div className="param-row">
                    <select value={spec.pivot?.column || ''} onChange={(e) => change({ pivot: e.target.value ? { column: e.target.value, measure: spec.pivot?.measure || spec.measures[0] } : null })}>
                      <option value="">No: one column per total</option>
                      {groupFields.filter((f) => !spec.group_by.includes(f.key)).map((f) => <option key={f.key} value={f.key}>{f.label}</option>)}
                    </select>
                    {spec.pivot && spec.measures.length > 1 && (
                      <select value={spec.pivot.measure} onChange={(e) => change({ pivot: { ...spec.pivot, measure: e.target.value } })}>
                        {spec.measures.map((k) => <option key={k} value={k}>{measuresAll.find((m) => m.key === k)?.label}</option>)}
                      </select>
                    )}
                  </div>
                </>
              )}
            </>
          ) : (
            <>
              <h3>Columns</h3>
              <Chips items={fieldsAll} selected={spec.columns} ordered onToggle={(k) => change({ columns: spec.columns.includes(k) ? spec.columns.filter((x) => x !== k) : [...spec.columns, k].slice(0, 14) })} />
            </>
          )}

          <h2>3 · Filters</h2>
          {spec.filters.map((f, i) => (
            <FilterRow key={i} f={f} ds={ds} params={params} fields={fieldsAll} measures={spec.mode === 'grouped' ? measuresAll : []}
              onChange={(nf) => change({ filters: spec.filters.map((x, j) => (j === i ? nf : x)) })} onRemove={() => change({ filters: spec.filters.filter((_, j) => j !== i) })} />
          ))}
          <button className="btn small" disabled={spec.filters.length >= 8} onClick={() => change({ filters: [...spec.filters, { field: (spec.mode === 'grouped' ? groupFields : fieldsAll)[0].key, op: 'eq', value: '' }] })}>+ Add a filter</button>

          <h2>4 · Order and size</h2>
          <div className="param-row">
            <label>Sort by
              <select value={spec.sort?.field || ''} onChange={(e) => change({ sort: e.target.value ? { field: e.target.value, dir: spec.sort?.dir || 'desc' } : null })}>
                <option value="">Largest first</option>
                {(spec.mode === 'grouped' ? [...spec.group_by.map((k) => fieldsAll.find((f) => f.key === k)), ...spec.measures.map((k) => measuresAll.find((m) => m.key === k))] : spec.columns.map((k) => fieldsAll.find((f) => f.key === k))).filter(Boolean).map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
              </select>
            </label>
            <label>Direction
              <select value={spec.sort?.dir || 'desc'} onChange={(e) => spec.sort && change({ sort: { ...spec.sort, dir: e.target.value } })} disabled={!spec.sort}>
                <option value="desc">High to low</option><option value="asc">Low to high</option>
              </select>
            </label>
            <label>Rows
              <select value={spec.limit} onChange={(e) => change({ limit: Number(e.target.value) })}>
                {LIMITS.map((n) => <option key={n} value={n}>top {n}</option>)}
              </select>
            </label>
          </div>
        </div>

        <div className="results">
          <div className="result-head">
            <h2>Result {busy && <small>working…</small>}</h2>
            <div className="spacer" />
            {result && spec.mode === 'grouped' && spec.group_by.length > 0 && <label className="check"><input type="checkbox" checked={showChart} onChange={(e) => setShowChart(e.target.checked)} /> Chart</label>}
            <button className="btn primary" onClick={download} disabled={!result}>Download Excel</button>
          </div>
          {error && <div className="notice error">{error}</div>}
          {result && (
            <>
              <p className="muted">
                {result.meta.rows} rows{result.meta.truncated ? ', top rows only (more exist: raise the row limit or add a filter)' : ''} · {result.meta.ms} ms ·
                {' '}{result.meta.label}{result.meta.params.as_on ? ` as on ${result.meta.params.as_on}` : ''} · amounts in {UNITS[units].label}
                {result.totals && ' · the total row covers all matching rows, not just the rows shown'}
              </p>
              {showChart && spec.mode === 'grouped' && spec.group_by.length > 0 && <Bars result={result} units={units} />}
              <DataTable columns={columns} data={result.rows} totals={result.totals || undefined} csvName={`report_${dsKey}`} stickyFirst={false} maxHeight="62vh" placeholder="Search the result…" />
            </>
          )}
          {!result && !error && !busy && <p className="muted">Choose the data on the left.</p>}
        </div>
      </div>
    </div>
  )
}
