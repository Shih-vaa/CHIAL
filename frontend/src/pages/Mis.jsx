import { useMemo, useState } from 'react'
import { Link, Navigate, useParams } from 'react-router-dom'
import { apiUrl, useApi } from '../api.js'
import { useApp } from '../context.jsx'
import DataTable, { sumBy } from '../DataTable.jsx'
import { date, money, UNITS } from '../format.js'
import { Exceptions } from './Reports.jsx'
import { monthLabel, snapLabel } from '../misFormat.js'
import MisLinks from './MisLinks.jsx'

export const MIS_TABS = [
  { key: 'contracts', title: 'Contracts' },
  { key: 'categories', title: 'Category totals' },
  { key: 'reconciliation', title: 'Reconciliation' },
  { key: 'cross-check', title: 'Detail vs summary' },
  { key: 'compare', title: 'Month on month' },
  { key: 'links', title: 'Names & links' },
  { key: 'exceptions', title: 'Exceptions' },
]

export { monthLabel, snapLabel }
const monthEnd = (d) => {
  if (!d) return ''
  const x = new Date(String(d).slice(0, 10) + 'T00:00:00')
  const e = new Date(x.getFullYear(), x.getMonth() + 1, 0)
  return `${e.getFullYear()}-${String(e.getMonth() + 1).padStart(2, '0')}-${String(e.getDate()).padStart(2, '0')}`
}
const METRIC = { monthly_rent: 'Monthly licence fee', monthly_total: 'Rent + CAM + GST', area: 'Area (sq m)', sd_total: 'Total SD / BG' }
const money_ = (key, header) => ({ accessorKey: key, header, meta: { kind: 'money' } })
const contractLink = (key, header) => ({
  accessorKey: key, header,
  cell: (i) => <Link to={`/mis/contract/${i.row.original.contract_id}`}>{i.getValue()}</Link>,
})

function Loading({ state }) {
  if (state.error) return <div className="notice error">{state.error}</div>
  if (state.loading || !state.data) return <p className="muted">Loading…</p>
  return null
}

function SnapshotBar({ exportHref }) {
  const { snapshots, snapshot, snapshotId, setSnapshotId, misAsOn, setMisAsOn } = useApp()
  if (!snapshots || !snapshot) return null
  const shown = misAsOn || monthEnd(snapshot.mis_month)
  const mismatch = snapshot.tab_hint && snapshot.mis_month && String(snapshot.tab_hint) !== String(snapshot.mis_month)
  return (
    <div className="snapbar">
      <label>Sheet
        <select value={snapshotId || ''} onChange={(e) => setSnapshotId(Number(e.target.value))}>
          {snapshots.map((s) => <option key={s.snapshot_id} value={s.snapshot_id}>{snapLabel(s)}</option>)}
        </select>
      </label>
      <label>As on
        <input type="date" value={shown} onChange={(e) => setMisAsOn(e.target.value)} />
      </label>
      {misAsOn && <button className="btn small" onClick={() => setMisAsOn('')}>Month end</button>}
      <div className="spacer" />
      {exportHref && <a className="btn primary" href={exportHref(misAsOn)}>Download Excel</a>}
      {mismatch && <div className="notice inline">The tab name suggests {monthLabel(snapshot.tab_hint)} but the sheet title says {monthLabel(snapshot.mis_month)}. The title is used.</div>}
    </div>
  )
}

/* ---------------------------------------------------------------- contracts */
function Contracts() {
  const { snapshotId, snapshot, misAsOn, units, expiryDays } = useApp()
  const [hide, setHide] = useState(new Set())
  const st = useApi(`/mis/${snapshotId}/contracts`, { as_on: misAsOn }, !!snapshotId)
  const columns = useMemo(() => [
    contractLink('licensee_name', 'Name of the licensee'),
    { accessorKey: 'category', header: 'Category' },
    { accessorKey: 'first_facility', header: 'Facility' },
    { accessorKey: 'status', header: 'Status', meta: { kind: 'status' } },
    { accessorKey: 'area', header: 'Area (sq m)', meta: { kind: 'exact' } },
    { accessorKey: 'period_from', header: 'From', meta: { kind: 'date' } },
    { accessorKey: 'period_to', header: 'To', meta: { kind: 'date' } },
    money_('monthly_rent', 'Licence fee / month'), money_('monthly_cam', 'CAM'), money_('monthly_gst', 'GST'),
    money_('monthly_total', 'Rent + CAM + GST / month'), money_('annual_total', 'Annual'),
    money_('sd_space_cash', 'SD space'), money_('sd_elec_cash', 'SD electricity'), money_('bg_amount', 'Bank guarantee'), money_('total_sd_bg', 'Total SD / BG'),
    { accessorKey: 'bg_valid_upto', header: 'BG valid up to', meta: { kind: 'date' } },
    { accessorKey: 'days_to_bg_expiry', header: 'Days to BG expiry', meta: { kind: 'int' },
      cell: (i) => { const v = i.getValue(); return v == null ? <span className="muted">—</span> : <span className={v < expiryDays ? 'warn-text' : ''}>{v < 0 ? `expired ${-v} d ago` : v}</span> } },
  ], [expiryDays])
  if (st.error || !st.data) return <Loading state={st} />
  const rows = st.data.rows
  const statuses = ['ACTIVE', 'EXPIRED', 'NOT STARTED', 'UNKNOWN']
  const data = rows.filter((r) => !hide.has(r.status)).map((r) => ({ ...r, days_to_bg_expiry: r.days_to_bg_expiry ?? undefined }))
  const keys = ['area', 'monthly_rent', 'monthly_cam', 'monthly_gst', 'monthly_total', 'annual_total', 'sd_space_cash', 'sd_elec_cash', 'bg_amount', 'total_sd_bg']
  const toggle = (s) => setHide((h) => { const n = new Set(h); n.has(s) ? n.delete(s) : n.add(s); return n })
  return (
    <>
      <p className="muted">
        {rows.length} licensee contracts, sheet “{snapshot.sheet}”, status as on {date(st.data.as_on)}. Amounts in {UNITS[units].label}; area in sq m.
        {snapshot.kind === 'SUMMARY' && ' This is the condensed summary sheet: its totals were pasted in Excel, so rent, CAM and GST are not broken out.'}
      </p>
      <div className="chips">
        {statuses.map((s) => {
          const n = rows.filter((r) => r.status === s).length
          return n ? <button key={s} className={`chip ${hide.has(s) ? 'off' : ''}`} onClick={() => toggle(s)} aria-pressed={!hide.has(s)}><span className={`badge ${s.toLowerCase().replace(/ /g, '-')}`}>{s}</span> {n}</button> : null
        })}
      </div>
      <DataTable columns={columns} data={data} totals={sumBy(data, keys)} csvName={`contract_mis_${snapshot.sheet}`} initialSort={[{ id: 'monthly_total', desc: true }]} maxHeight="66vh" placeholder="Search licensee, category, facility…" />
      <details className="assumptions"><summary>Rules used for these figures</summary><ul>{st.data.rules.map((a) => <li key={a}>{a}</li>)}</ul></details>
    </>
  )
}

/* ---------------------------------------------------------------- category totals */
function Categories() {
  const { snapshotId, misAsOn, units } = useApp()
  const st = useApi(`/mis/${snapshotId}/contracts`, { as_on: misAsOn }, !!snapshotId)
  const columns = useMemo(() => [
    { accessorKey: 'category', header: 'Category' },
    { accessorKey: 'contracts', header: 'Contracts', meta: { kind: 'int' } },
    { accessorKey: 'area', header: 'Area (sq m)', meta: { kind: 'exact' } },
    money_('monthly_total', 'Rent + CAM + GST / month'), money_('annual_total', 'Annual'), money_('total_sd_bg', 'Total SD / BG'),
    { id: 'share', header: 'Share of monthly', accessorFn: (r) => r.share, meta: { kind: 'pct', digits: 1 },
      cell: (i) => <span className="inline-bar"><i style={{ width: `${Math.min(100, (i.getValue() || 0) * 100)}%` }} />{((i.getValue() || 0) * 100).toFixed(1)}%</span> },
  ], [])
  if (st.error || !st.data) return <Loading state={st} />
  const total = st.data.totals.monthly_total || 1
  const data = st.data.categories.map((c) => ({ ...c, share: Number(c.monthly_total || 0) / total }))
  return (
    <>
      <p className="muted">Category subtotals for the sheet, amounts in {UNITS[units].label}.</p>
      <DataTable columns={columns} data={data} totals={sumBy(data, ['contracts', 'area', 'monthly_total', 'annual_total', 'total_sd_bg'])} csvName="contract_categories" initialSort={[{ id: 'monthly_total', desc: true }]} stickyFirst={false} />
    </>
  )
}

/* ---------------------------------------------------------------- reconciliation */
const STATUSES = ['MATCH', 'EXPLAINED', 'DIFF']
function MisRecon() {
  const { snapshotId, snapshot } = useApp()
  const [metric, setMetric] = useState('')
  const [hide, setHide] = useState(new Set(['MATCH']))
  const st = useApi(`/mis/${snapshotId}/reconcile`, {}, !!snapshotId)
  const columns = useMemo(() => [
    contractLink('licensee_name', 'Licensee'),
    { accessorKey: 'metric', header: 'Figure', accessorFn: (r) => METRIC[r.metric] || r.metric },
    { accessorKey: 'app_value', header: 'App', meta: { kind: 'exact' } },
    { accessorKey: 'excel_value', header: 'Excel', meta: { kind: 'exact' } },
    { accessorKey: 'diff', header: 'Difference', meta: { kind: 'exact' } },
    { accessorKey: 'explained', header: 'Explained', meta: { kind: 'exact' } },
    { accessorKey: 'unexplained', header: 'Unexplained', meta: { kind: 'exact' } },
    { accessorKey: 'status', header: 'Status', meta: { kind: 'status' } },
    { accessorKey: 'reasons', header: 'Why', meta: { wrap: true } },
  ], [])
  if (st.error || !st.data) return <Loading state={st} />
  const all = st.data.rows.filter((r) => !metric || r.metric === metric)
  const data = all.filter((r) => !hide.has(r.status))
  const toggle = (s) => setHide((h) => { const n = new Set(h); n.has(s) ? n.delete(s) : n.add(s); return n })
  return (
    <>
      <p className="muted">
        The app’s figure for each contract (worked out from rent, CAM and GST inputs on every space line) against what the sheet’s own total rows and typed totals say.
        MATCH = within ₹1. {snapshot?.kind === 'SUMMARY' && 'The summary sheet only has pasted totals, so only deposits and area can be checked here; use “Detail vs summary” for the rest.'}
      </p>
      <div className="chips">
        <select value={metric} onChange={(e) => setMetric(e.target.value)}>
          <option value="">All figures</option>
          {Object.entries(METRIC).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        {STATUSES.map((s) => (
          <button key={s} className={`chip ${hide.has(s) ? 'off' : ''}`} onClick={() => toggle(s)} aria-pressed={!hide.has(s)}>
            <span className={`badge ${s.toLowerCase()}`}>{s}</span> {all.filter((r) => r.status === s).length}
          </button>
        ))}
      </div>
      <DataTable columns={columns} data={data} csvName="contract_reconciliation" initialSort={[{ id: 'diff', desc: true }]} maxHeight="62vh" />
    </>
  )
}

/* ---------------------------------------------------------------- detail vs summary */
function CrossCheck() {
  const { snapshotId, snapshot } = useApp()
  const [hide, setHide] = useState(new Set(['MATCH']))
  const st = useApi(`/mis/${snapshotId}/cross-check`, {}, !!snapshotId)
  const columns = useMemo(() => [
    contractLink('licensee_name', 'Licensee'),
    { accessorKey: 'metric', header: 'Figure', accessorFn: (r) => METRIC[r.metric] || r.metric },
    { accessorKey: 'detail_value', header: 'Detailed sheet', meta: { kind: 'exact' } },
    { accessorKey: 'summary_value', header: 'Summary sheet', meta: { kind: 'exact' } },
    { accessorKey: 'diff', header: 'Difference', meta: { kind: 'exact' } },
    { accessorKey: 'status', header: 'Status', meta: { kind: 'status' } },
  ], [])
  if (st.error || !st.data) return <Loading state={st} />
  if (!st.data.rows.length) return <div className="notice">There is no second sheet for {monthLabel(snapshot?.mis_month)} to compare with. Pick the {snapshot?.kind === 'DETAIL' ? 'summary' : 'detailed'} sheet of the same month, e.g. “July 2026”.</div>
  const statuses = [...new Set(st.data.rows.map((r) => r.status))]
  const data = st.data.rows.filter((r) => !hide.has(r.status))
  const toggle = (s) => setHide((h) => { const n = new Set(h); n.has(s) ? n.delete(s) : n.add(s); return n })
  return (
    <>
      <p className="muted">
        “{st.data.detail.sheet}” (worked out from every space line) against “{st.data.summary_sheet.sheet}” (values pasted into Excel, not linked).
        A difference means the summary was not refreshed after the detailed sheet changed, or a contract is missing from one of them.
      </p>
      <div className="chips">
        {statuses.map((s) => (
          <button key={s} className={`chip ${hide.has(s) ? 'off' : ''}`} onClick={() => toggle(s)} aria-pressed={!hide.has(s)}>
            <span className={`badge ${s.toLowerCase().replace(/ /g, '-')}`}>{s}</span> {st.data.rows.filter((r) => r.status === s).length}
          </button>
        ))}
      </div>
      <DataTable columns={columns} data={data} csvName="detail_vs_summary" maxHeight="62vh" />
    </>
  )
}

/* ---------------------------------------------------------------- month on month */
function Compare() {
  const { snapshots, snapshot, snapshotId } = useApp()
  const earlier = useMemo(() => (snapshots || []).find((s) => snapshot && s.mis_month < snapshot.mis_month && s.kind === 'DETAIL') || snapshot, [snapshots, snapshot])
  const [a, setA] = useState(null)
  const [hide, setHide] = useState(new Set(['SAME']))
  const aId = a ?? earlier?.snapshot_id
  const st = useApi('/mis/compare', { a: aId, b: snapshotId }, !!aId && !!snapshotId)
  const columns = useMemo(() => [
    contractLink('licensee_name', 'Licensee'),
    { accessorKey: 'category', header: 'Category' },
    { accessorKey: 'status', header: 'Change', meta: { kind: 'status' } },
    money_('monthly_total_a', 'Before: rent + CAM + GST'), money_('monthly_total_b', 'After'), money_('change', 'Change'),
    { accessorKey: 'change_pct', header: 'Change %', meta: { kind: 'pct', digits: 1 } },
    { accessorKey: 'area_a', header: 'Area before', meta: { kind: 'exact' } }, { accessorKey: 'area_b', header: 'Area after', meta: { kind: 'exact' } },
    money_('sd_a', 'SD / BG before'), money_('sd_b', 'SD / BG after'),
  ], [])
  if (!snapshots || !snapshot) return null
  const toggle = (s) => setHide((h) => { const n = new Set(h); n.has(s) ? n.delete(s) : n.add(s); return n })
  return (
    <>
      <p className="muted">Which contracts were added, removed or changed between two sheets. Contracts are matched by licensee and facility; a renamed licensee shows up as one removed and one added until you link the two names under <Link to="/mis/links">Names &amp; links</Link>.</p>
      <div className="snapbar">
        <label>Before
          <select value={aId || ''} onChange={(e) => setA(Number(e.target.value))}>
            {snapshots.map((s) => <option key={s.snapshot_id} value={s.snapshot_id}>{snapLabel(s)}</option>)}
          </select>
        </label>
        <span className="muted">compared with the sheet selected above:</span>
        <b>{snapLabel(snapshot)}</b>
      </div>
      {st.error || !st.data ? <Loading state={st} /> : (
        <>
          <section className="kpis">
            <div className="kpi small"><span className="kpi-label">Monthly total before</span><span className="kpi-value">{money(st.data.total_a, 'crore')}</span><span className="kpi-note">₹ crore</span></div>
            <div className="kpi small"><span className="kpi-label">Monthly total after</span><span className="kpi-value">{money(st.data.total_b, 'crore')}</span><span className="kpi-note">₹ crore</span></div>
            <div className="kpi small"><span className="kpi-label">Change</span><span className="kpi-value">{money(st.data.total_b - st.data.total_a, 'crore')}</span><span className="kpi-note">₹ crore per month</span></div>
          </section>
          <div className="chips">
            {['ADDED', 'REMOVED', 'CHANGED', 'SAME'].map((s) => (
              <button key={s} className={`chip ${hide.has(s) ? 'off' : ''}`} onClick={() => toggle(s)} aria-pressed={!hide.has(s)}>
                <span className={`badge cmp-${s.toLowerCase()}`}>{s}</span> {st.data.counts[s] || 0}
              </button>
            ))}
          </div>
          <DataTable columns={columns} data={st.data.rows.filter((r) => !hide.has(r.status))} csvName="month_on_month" initialSort={[{ id: 'change', desc: true }]} maxHeight="56vh" />
        </>
      )}
    </>
  )
}

/* ---------------------------------------------------------------- page */
export default function Mis() {
  const { tab } = useParams()
  const { snapshots, snapshot, snapshotId } = useApp()
  const t = MIS_TABS.find((x) => x.key === tab)
  if (!t) return <Navigate to="/mis/contracts" replace />
  if (snapshots && !snapshots.length) {
    return <div className="page"><h1>Contract MIS</h1><div className="notice">No contract workbook imported yet. <Link to="/imports">Upload the Commercial MIS workbook</Link> (“REVENUE CONTRACT DETAILS”).</div></div>
  }
  if (!snapshot) return null
  const body = {
    contracts: <Contracts />, categories: <Categories />, reconciliation: <MisRecon />, 'cross-check': <CrossCheck />, compare: <Compare />,
    links: <MisLinks />,
    exceptions: <Exceptions batchId={snapshot.batch_id} />,
  }[tab]
  const exportHref = tab === 'contracts' || tab === 'categories' ? (asOn) => apiUrl(`/mis/${snapshotId}/export.xlsx`, { as_on: asOn }) : null
  return (
    <div className="page">
      <h1>Contract MIS · {t.title} <small>{monthLabel(snapshot.mis_month)}</small></h1>
      <SnapshotBar exportHref={exportHref} />
      {body}
    </div>
  )
}
