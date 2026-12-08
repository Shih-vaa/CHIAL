import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { apiUrl, useApi } from '../api.js'
import { useApp } from '../context.jsx'
import DataTable, { sumBy } from '../DataTable.jsx'
import { ageingLabels, date, UNITS } from '../format.js'
import DuesCompare from './DuesCompare.jsx'
import InvoiceCheck from './InvoiceCheck.jsx'

export const REPORTS = [
  { key: 'total-outstanding', title: 'Total outstanding' },
  { key: 'ageing', title: 'Debtor ageing' },
  { key: 'facility', title: 'Facility-wise' },
  { key: 'sd-bg', title: 'SD cover & BG expiry' },
  { key: 'tds', title: 'TDS vs Form 26AS' },
  { key: 'interest', title: 'Delay interest' },
  { key: 'compare', title: 'Compare' },
  { key: 'invoice-check', title: 'Invoice check' },
  { key: 'reconciliation', title: 'Reconciliation' },
  { key: 'exceptions', title: 'Exceptions' },
]

const money_ = (key, header) => ({ accessorKey: key, header, meta: { kind: 'money' } })
const text_ = (key, header, wrap) => ({ accessorKey: key, header, meta: wrap ? { wrap: true } : undefined })
const accountLink = (key, header, idKey = 'account_id') => ({
  accessorKey: key,
  header,
  cell: (i) => <Link to={`/accounts/${i.row.original[idKey]}`}>{i.getValue()}</Link>,
})

function Loading({ state }) {
  if (state.error) return <div className="notice error">{state.error}</div>
  if (state.loading || !state.data) return <p className="muted">Loading…</p>
  return null
}

/* ---------------------------------------------------------------- total outstanding */
function TotalOutstanding() {
  const { batchId, asOn, priorTds, setPriorTds, units } = useApp()
  const st = useApi(`/batches/${batchId}/total-outstanding`, { as_on: asOn, prior_tds_in_outstanding: priorTds }, !!asOn)
  const columns = useMemo(() => [
    accountLink('party_name', 'Name of the party'),
    text_('facility', 'Facility'),
    money_('total_outstanding', 'Total outstanding bills (A)'),
    money_('interest_incl_gst', 'Provisional interest incl. GST (B)'),
    money_('os_plus_interest', 'A + B'),
    money_('tds_outstanding', 'TDS not in 26AS'),
    money_('total_sd', 'Total SD'),
    { accessorKey: 'os_to_sd_ratio', header: 'Dues ÷ SD', meta: { kind: 'pct', digits: 0 } },
    money_('age_not_due', 'Not due'), money_('age_6m', '< 6 mo'), money_('age_6m_1y', '6 mo–1 yr'),
    money_('age_1_2y', '1–2 yrs'), money_('age_2_3y', '2–3 yrs'), money_('age_3y', '3 yrs +'),
    money_('monthly_billing', 'Monthly billing'),
    text_('remarks', 'Remarks', true),
  ], [])
  if (st.error || !st.data) return <Loading state={st} />
  const main = st.data.rows.filter((r) => r.section === 'MAIN')
  const court = st.data.rows.filter((r) => r.section === 'COURT')
  const keys = ['total_outstanding', 'interest_incl_gst', 'os_plus_interest', 'tds_outstanding', 'total_sd', 'age_not_due', 'age_6m', 'age_6m_1y', 'age_1_2y', 'age_2_3y', 'age_3y', 'monthly_billing']
  return (
    <>
      <div className="report-actions">
        <label className="check">
          <input type="checkbox" checked={priorTds} onChange={(e) => setPriorTds(e.target.checked)} />
          Count prior-year TDS not in 26AS as outstanding <em>(Excel does; to be confirmed)</em>
        </label>
        <a className="btn primary" href={apiUrl(`/batches/${batchId}/export/total-outstanding.xlsx`, { as_on: asOn, prior_tds_in_outstanding: priorTds })}>Download Excel</a>
      </div>
      <DataTable columns={columns} data={main} totals={sumBy(main, keys)} csvName={`total_outstanding_${asOn}`} initialSort={[{ id: 'total_outstanding', desc: true }]} maxHeight="68vh" />
      {court.length > 0 && (
        <>
          <h3>Court case <small>reported separately, not in the total above</small></h3>
          <DataTable columns={columns.slice(0, 7)} data={court} csvName="court_case" placeholder="Search…" />
        </>
      )}
      <Assumptions items={st.data.assumptions} />
      <p className="muted">Amounts in {UNITS[units].label}. Hover the page title for the as-on date; change it in the bar above.</p>
    </>
  )
}

function Assumptions({ items }) {
  return (
    <details className="assumptions">
      <summary>Rules used for these figures</summary>
      <ul>{items.map((a) => <li key={a}>{a}</li>)}</ul>
    </details>
  )
}

/* ---------------------------------------------------------------- ageing */
function Ageing() {
  const { batchId, asOn, cutoffs } = useApp()
  const st = useApi(`/batches/${batchId}/ageing`, { as_on: asOn }, !!asOn)
  const labels = ageingLabels(cutoffs)
  const columns = useMemo(() => [
    accountLink('display_name', 'Party / account'),
    ...['age_not_due', 'age_6m', 'age_6m_1y', 'age_1_2y', 'age_2_3y', 'age_3y'].map((k, i) => money_(k, labels[i])),
    money_('age_no_due_date', 'No due date'), money_('age_credits', 'Credits & unapplied payments'),
    money_('bills_outstanding', 'Bills outstanding'),
    { accessorKey: 'open_bills', header: 'Open bills', meta: { kind: 'int' } },
  ], [labels.join('|')]) // eslint-disable-line react-hooks/exhaustive-deps
  if (st.error || !st.data) return <Loading state={st} />
  const keys = ['age_not_due', 'age_6m', 'age_6m_1y', 'age_1_2y', 'age_2_3y', 'age_3y', 'age_no_due_date', 'age_credits', 'bills_outstanding', 'open_bills']
  return (
    <>
      <p className="muted">Unpaid bill amounts by days past the due date as on the chosen date. Excludes TDS and interest. “No due date” holds amounts typed without a due date, which cannot be aged; “Credits & unapplied payments” holds credit notes and payments typed without a bill, which are not applied to any bucket. The columns add up to Bills outstanding. Cut-offs {cutoffs.map((c) => c.toLocaleString('en-IN')).join(' / ')} days{cutoffs.join() === '180,365,730,1095' ? ' (730 and 1,095 to be confirmed)' : ' (set in Settings)'}.</p>
      <DataTable columns={columns} data={st.data.rows} totals={sumBy(st.data.rows, keys)} csvName={`ageing_${asOn}`} initialSort={[{ id: 'bills_outstanding', desc: true }]} maxHeight="70vh" />
    </>
  )
}

/* ---------------------------------------------------------------- facility-wise */
function Facility() {
  const { batchId, asOn, priorTds } = useApp()
  const [by, setBy] = useState('facility')
  const st = useApi(`/batches/${batchId}/total-outstanding`, { as_on: asOn, prior_tds_in_outstanding: priorTds }, !!asOn)
  const key = (r) => {
    if (by === 'traffic') return r.facility_group_id == null ? '(not grouped yet)' : r.is_traffic == null ? '(group not classified)' : r.is_traffic ? 'Traffic' : 'Non-traffic'
    if (by === 'group') return r.facility_group || '(not grouped yet)'
    return r.facility || '(no facility given)'
  }
  const data = useMemo(() => {
    if (!st.data) return []
    const g = {}
    for (const r of st.data.rows.filter((x) => x.section === 'MAIN')) {
      const k = key(r)
      g[k] ||= { facility: k, parties: 0, total_outstanding: 0, interest_incl_gst: 0, tds_outstanding: 0, total_sd: 0 }
      g[k].parties += 1
      for (const f of ['total_outstanding', 'interest_incl_gst', 'tds_outstanding', 'total_sd']) g[k][f] += Number(r[f] || 0)
    }
    return Object.values(g)
  }, [st.data, by]) // eslint-disable-line react-hooks/exhaustive-deps
  const columns = useMemo(() => [
    text_('facility', by === 'facility' ? 'Facility' : by === 'group' ? 'Facility group' : 'Traffic / non-traffic'), { accessorKey: 'parties', header: 'Accounts', meta: { kind: 'int' } },
    money_('total_outstanding', 'Outstanding bills'), money_('interest_incl_gst', 'Interest incl. GST'),
    money_('tds_outstanding', 'TDS not in 26AS'), money_('total_sd', 'Total SD'),
  ], [by])
  if (st.error || !st.data) return <Loading state={st} />
  const ungrouped = st.data.rows.filter((x) => x.section === 'MAIN' && x.facility_group_id == null).length
  return (
    <>
      <p className="muted">
        Grouped by the facility typed against each party in the Excel report, or by the facility groups defined in <Link to="/settings">Settings</Link>.
        {ungrouped > 0 && by !== 'facility' && ` ${ungrouped} accounts have a facility that is not in any group yet.`}
      </p>
      <DataTable columns={columns} data={data} totals={sumBy(data, ['parties', 'total_outstanding', 'interest_incl_gst', 'tds_outstanding', 'total_sd'])} csvName={`facility_${asOn}_${by}`} initialSort={[{ id: 'total_outstanding', desc: true }]}
        toolbar={<span className="seg2" role="group" aria-label="Group by">
          {[['facility', 'Facility'], ['group', 'Facility group'], ['traffic', 'Traffic / non-traffic']].map(([k, l]) => (
            <button key={k} className={`tab ${by === k ? 'on' : ''}`} onClick={() => setBy(k)}>{l}</button>))}
        </span>} />
    </>
  )
}

/* ---------------------------------------------------------------- SD cover and BG expiry */
function SdBg() {
  const { batchId, asOn, priorTds, expiryDays } = useApp()
  const [onlyBg, setOnlyBg] = useState(false)
  const st = useApi(`/batches/${batchId}/total-outstanding`, { as_on: asOn, prior_tds_in_outstanding: priorTds }, !!asOn)
  const columns = useMemo(() => [
    accountLink('party_name', 'Party'),
    money_('os_plus_interest', 'Dues incl. interest'), money_('total_sd', 'Total SD'),
    { accessorKey: 'sd_cover_pct', header: 'SD cover', meta: { kind: 'pct', digits: 0 },
      cell: (i) => { const v = i.getValue(); return v == null ? <span className="muted">—</span> : <span className={v < 1 ? 'warn-text' : ''}>{(v * 100).toFixed(0)}%</span> } },
    money_('sd_bg', 'of which BG'), text_('bg_bank', 'Bank'),
    { accessorKey: 'bg_date', header: 'BG date', meta: { kind: 'date' } },
    { accessorKey: 'bg_valid_upto', header: 'Valid up to', meta: { kind: 'date' } },
    { accessorKey: 'bg_claim_upto', header: 'Claim up to', meta: { kind: 'date' } },
    { accessorKey: 'days_to_bg_expiry', header: 'Days to expiry', meta: { kind: 'int' },
      cell: (i) => { const v = i.getValue(); return v == null ? <span className="muted">—</span> : <span className={v < expiryDays ? 'warn-text' : ''}>{v}</span> } },
  ], [expiryDays])
  const data = useMemo(() => (st.data?.rows || [])
    .filter((r) => r.section === 'MAIN' && (r.total_sd > 0 || r.sd_bg > 0 || r.os_plus_interest > 0))
    .filter((r) => !onlyBg || r.sd_bg > 0 || r.bg_valid_upto)
    .map((r) => ({ ...r, days_to_bg_expiry: r.days_to_bg_expiry ?? undefined })), [st.data, onlyBg])
  if (st.error || !st.data) return <Loading state={st} />
  return (
    <>
      <p className="muted">SD cover = security deposit ÷ (outstanding + interest). Below 100% means the deposit does not cover the dues. Days to expiry counts from the as-on date; red means within {expiryDays} days (set in Settings).</p>
      <DataTable columns={columns} data={data} csvName={`sd_bg_${asOn}`} initialSort={[{ id: 'days_to_bg_expiry', desc: false }]} maxHeight="68vh"
        toolbar={<label className="check"><input type="checkbox" checked={onlyBg} onChange={(e) => setOnlyBg(e.target.checked)} /> Only parties with a bank guarantee</label>} />
    </>
  )
}

/* ---------------------------------------------------------------- TDS */
function Tds() {
  const { batchId, asOn } = useApp()
  const st = useApi(`/batches/${batchId}/tds`, { as_on: asOn }, !!asOn)
  const columns = useMemo(() => [
    accountLink('display_name', 'Party / account'),
    money_('booked_prior', 'Prior years: booked'), money_('in_26as_prior', 'in 26AS'), money_('due_prior', 'not in 26AS'),
    money_('booked_current', 'This year: booked'), money_('in_26as_current', 'in 26AS'), money_('due_current', 'not in 26AS'),
    money_('due_total', 'Total not in 26AS'),
  ], [])
  if (st.error || !st.data) return <Loading state={st} />
  return (
    <>
      <p className="muted">Tax deducted by customers and booked in the books, against what appears in Form 26AS. Prior-year TDS is only tracked where the ledger has a TDS-not-received entry; older rows without one are treated as settled.</p>
      <DataTable columns={columns} data={st.data.rows} totals={sumBy(st.data.rows, ['booked_prior', 'in_26as_prior', 'due_prior', 'booked_current', 'in_26as_current', 'due_current', 'due_total'])} csvName={`tds_${asOn}`} initialSort={[{ id: 'due_total', desc: true }]} maxHeight="70vh" />
    </>
  )
}

/* ---------------------------------------------------------------- reconciliation (and interest view) */
const METRICS = { total_outstanding: 'Total outstanding', tds_outstanding: 'TDS outstanding', interest_incl_gst: 'Interest incl. GST', age_not_due: 'Ageing: not due', age_6m: 'Ageing: < 6 months', age_6m_1y: 'Ageing: 6 mo–1 yr', age_1_2y: 'Ageing: 1–2 yrs', age_2_3y: 'Ageing: 2–3 yrs', age_3y: 'Ageing: 3 yrs +' }
const STATUSES = ['MATCH', 'EXPLAINED', 'NEAR', 'DIFF', 'NO EXCEL VALUE']

function Recon({ fixedMetric }) {
  const { batchId, batch, asOn } = useApp()
  const [metric, setMetric] = useState(fixedMetric || 'total_outstanding')
  const [hide, setHide] = useState(new Set(fixedMetric ? [] : ['MATCH']))
  const st = useApi(`/batches/${batchId}/reconcile`, {}, !!batchId)
  const columns = useMemo(() => [
    accountLink('account', 'Account'),
    { accessorKey: 'app_value', header: 'App', meta: { kind: 'exact' } },
    { accessorKey: 'excel_value', header: 'Excel', meta: { kind: 'exact' } },
    { accessorKey: 'diff', header: 'Difference', meta: { kind: 'exact' } },
    { accessorKey: 'explained', header: 'Explained', meta: { kind: 'exact' } },
    { accessorKey: 'unexplained', header: 'Unexplained', meta: { kind: 'exact' } },
    { accessorKey: 'status', header: 'Status', meta: { kind: 'status' } },
    text_('reasons', 'Why', true),
  ], [])
  const all = useMemo(() => (st.data?.rows || []).filter((r) => r.metric === metric), [st.data, metric])
  const counts = useMemo(() => STATUSES.map((s) => [s, all.filter((r) => r.status === s).length]), [all])
  const data = all.filter((r) => !hide.has(r.status))
  const causesShown = useMemo(() => {
    const used = new Set(data.flatMap((r) => (r.reasons || '').split('; ').map((x) => x.split(' (')[0])))
    return Object.entries(st.data?.causes || {}).filter(([code]) => used.has(code))
  }, [data, st.data])
  if (st.error || !st.data) return <Loading state={st} />
  const toggle = (s) => setHide((h) => { const n = new Set(h); n.has(s) ? n.delete(s) : n.add(s); return n })
  const moved = batch?.as_on_excel && asOn !== batch.as_on_excel
  return (
    <>
      <p className="muted">
        App against the figure Excel showed, as on {date(batch?.as_on_excel)} — the date the Excel file was computed for.
        {moved && <strong> The as-on date in the bar above is different; this page always uses the Excel date.</strong>}
        {' '}MATCH = within ₹1. EXPLAINED = the whole difference is accounted for by the cause in the last column.
        {fixedMetric && ' Excel builds its interest figure differently in different ledgers, so most accounts will differ until the client confirms one rule.'}
      </p>
      <div className="chips">
        {!fixedMetric && (
          <select value={metric} onChange={(e) => setMetric(e.target.value)}>
            {Object.entries(METRICS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        )}
        {counts.map(([s, n]) => (
          <button key={s} className={`chip ${hide.has(s) ? 'off' : ''}`} onClick={() => toggle(s)} aria-pressed={!hide.has(s)}>
            <span className={`badge ${s.toLowerCase().replace(/ /g, '-')}`}>{s}</span> {n}
          </button>
        ))}
      </div>
      <DataTable columns={columns} data={data} csvName={`reconciliation_${metric}`} initialSort={[{ id: 'diff', desc: true }]} maxHeight="64vh" />
      {causesShown.length > 0 && (
        <details className="card" open>
          <summary><b>What the causes mean</b> <span className="muted small">({causesShown.length} used in the rows above)</span></summary>
          <dl className="causes">
            {causesShown.map(([code, text]) => <div key={code}><dt>{code}</dt><dd>{text}</dd></div>)}
          </dl>
        </details>
      )}
    </>
  )
}

/* ---------------------------------------------------------------- exceptions */
export function Exceptions({ batchId: forced }) {
  const { batchId: ctxBatch } = useApp()
  const batchId = forced || ctxBatch
  const [code, setCode] = useState('')
  const [sev, setSev] = useState('')
  const st = useApi(`/batches/${batchId}/exceptions`, {}, !!batchId)
  const columns = useMemo(() => [
    { accessorKey: 'severity', header: 'Severity', meta: { kind: 'status' } },
    text_('code', 'Issue'), text_('account', 'Account'), text_('sheet', 'Sheet'),
    { accessorKey: 'row_no', header: 'Row', meta: { kind: 'int' } }, text_('message', 'What was found', true),
  ], [])
  if (st.error || !st.data) return <Loading state={st} />
  const counts = {}
  for (const c of st.data.counts) counts[c.code] = (counts[c.code] || 0) + Number(c.n)
  const data = st.data.rows.filter((r) => (!code || r.code === code) && (!sev || r.severity === sev))
  return (
    <>
      <p className="muted">Everything the importer had to interpret, flag or skip. <b>warn</b> items deserve a look; <b>info</b> items are recorded so every number can be traced back to its sheet and row.</p>
      <div className="chips">
        <button className={`chip ${!code ? '' : 'off'}`} onClick={() => setCode('')}>All {st.data.rows.length}</button>
        {Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([c, n]) => (
          <button key={c} className={`chip ${code === c ? '' : 'off'}`} onClick={() => setCode(code === c ? '' : c)}>{c} <b>{n}</b></button>
        ))}
        <select value={sev} onChange={(e) => setSev(e.target.value)}>
          <option value="">Any severity</option><option value="warn">warn</option><option value="info">info</option><option value="error">error</option>
        </select>
      </div>
      <DataTable columns={columns} data={data} csvName="exceptions" maxHeight="64vh" stickyFirst={false} />
    </>
  )
}

/* ---------------------------------------------------------------- page */
export default function Reports() {
  const { name } = useParams()
  const { batchId, asOn } = useApp()
  const report = REPORTS.find((r) => r.key === name)
  if (!batchId || !asOn) return null
  if (!report) return <div className="notice error">Unknown report.</div>
  const body = {
    'total-outstanding': <TotalOutstanding />, ageing: <Ageing />, facility: <Facility />, 'sd-bg': <SdBg />,
    tds: <Tds />, interest: <Recon fixedMetric="interest_incl_gst" />, compare: <DuesCompare />, 'invoice-check': <InvoiceCheck />, reconciliation: <Recon />, exceptions: <Exceptions />,
  }[name]
  const dated = !['reconciliation', 'exceptions', 'interest', 'compare'].includes(name)
  return (
    <div className="page">
      <h1>{report.title} {dated && <small>as on {date(asOn)}</small>}</h1>
      {body}
    </div>
  )
}
