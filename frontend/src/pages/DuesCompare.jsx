import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiUrl, useApi } from '../api.js'
import { useApp } from '../context.jsx'
import DataTable, { sumBy } from '../DataTable.jsx'
import { date, intf, money, UNITS } from '../format.js'

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const parse = (s) => new Date(String(s).slice(0, 10) + 'T00:00:00')
/** 31 March before the financial year that contains the date. */
const lastYearEnd = (s) => { const d = parse(s); const y = d.getMonth() < 3 ? d.getFullYear() - 1 : d.getFullYear(); return iso(new Date(y, 2, 31)) }
const monthEarlier = (s) => { const d = parse(s); const t = new Date(d.getFullYear(), d.getMonth() - 1, 1); const last = new Date(t.getFullYear(), t.getMonth() + 1, 0).getDate(); return iso(new Date(t.getFullYear(), t.getMonth(), Math.min(d.getDate(), last))) }
const money_ = (key, header) => ({ accessorKey: key, header, meta: { kind: 'money' } })
const importLabel = (b) => `#${b.batch_id} · ${b.source_file.replace(/\.xlsx$/i, '').slice(0, 34)} · ${date(b.imported_at)}`

function Side({ title, batchId, onBatch, asOn, onAsOn, batches, note }) {
  return (
    <div className="card side-card">
      <h2>{title}</h2>
      <label>Import
        <select value={batchId || ''} onChange={(e) => onBatch(Number(e.target.value))}>
          {batches.map((b) => <option key={b.batch_id} value={b.batch_id}>{importLabel(b)}</option>)}
        </select>
      </label>
      <label>As on
        <input type="date" value={asOn} onChange={(e) => onAsOn(e.target.value)} />
      </label>
      {note && <span className="muted">{note}</span>}
    </div>
  )
}

function Bridge({ data, units }) {
  const t = data.totals
  const steps = [{ label: 'Outstanding before', value: t.total_a, total: true }, ...data.bridge.filter((b) => Math.abs(b.value) >= 0.5).map((b) => ({ ...b })), { label: 'Outstanding after', value: t.total_b, total: true }]
  let run = 0
  const placed = steps.map((s) => {
    const start = s.total ? 0 : run
    run = s.total ? s.value : run + s.value
    return { ...s, start, end: s.total ? s.value : run }
  })
  const lo = Math.min(0, ...placed.map((p) => Math.min(p.start, p.end)))
  const hi = Math.max(...placed.map((p) => Math.max(p.start, p.end)), 1)
  const pos = (x) => ((x - lo) / (hi - lo)) * 100
  return (
    <div className="card">
      <h2>Where the change came from <small>amounts in {UNITS[units].label}</small></h2>
      <ul className="bridge">
        {placed.map((p) => {
          const left = pos(Math.min(p.start, p.end))
          const width = Math.max(pos(Math.max(p.start, p.end)) - left, 0.4)
          return (
            <li key={p.label}>
              <span className="bridge-label">{p.label}</span>
              <span className="bridge-track"><i className={p.total ? 'total' : p.value >= 0 ? 'up' : 'down'} style={{ left: `${left}%`, width: `${width}%` }} /></span>
              <b className={!p.total && p.value < 0 ? 'neg' : ''}>{p.total ? '' : p.value > 0 ? '+ ' : '− '}{money(p.total ? p.value : Math.abs(p.value), units)}</b>
            </li>
          )
        })}
      </ul>
      <p className="muted">
        Opening, plus bills raised, less payments and credits, adjusted for anything that moved on existing bills, equals closing. The columns of every account add up to its change to the paisa.
        {data.bridge_residual > 0.01 && <strong> Residual {data.bridge_residual.toFixed(2)}.</strong>}
      </p>
    </div>
  )
}

function Movement({ q, accountId, units }) {
  const st = useApi('/dues/compare/lines', { ...q, account_id: accountId }, !!accountId)
  const columns = useMemo(() => [
    { accessorKey: 'bill_no', header: 'Bill no.' },
    { accessorKey: 'category', header: 'What happened', meta: { kind: 'status' } },
    { accessorKey: 'bill_date', header: 'Bill date', meta: { kind: 'date' } },
    { accessorKey: 'due_date', header: 'Due date', meta: { kind: 'date' } },
    { accessorKey: 'bill_amount', header: 'Bill amount', meta: { kind: 'exact' } },
    { accessorKey: 'os_a', header: 'Outstanding before', meta: { kind: 'exact' } },
    { accessorKey: 'os_b', header: 'Outstanding after', meta: { kind: 'exact' } },
    { accessorKey: 'change', header: 'Change', meta: { kind: 'exact' } },
    { accessorKey: 'delay_days_a', header: 'Delay days before', meta: { kind: 'int' } },
    { accessorKey: 'delay_days_b', header: 'Delay days after', meta: { kind: 'int' } },
    { accessorKey: 'interest_a', header: 'Interest before', meta: { kind: 'exact' } },
    { accessorKey: 'interest_b', header: 'Interest after', meta: { kind: 'exact' } },
    { accessorKey: 'kind', header: 'Type' },
  ], [])
  if (st.error) return <div className="notice error">{st.error}</div>
  if (!st.data) return <p className="muted">Loading…</p>
  const lines = st.data.lines
  return (
    <div id="movement">
      <h2>{st.data.account.display_name} <small>{lines.length} bills moved · <Link to={`/accounts/${accountId}`}>open the full ledger</Link></small></h2>
      <DataTable columns={columns} data={lines} csvName={`movement_${st.data.account.account_key}`} initialSort={[{ id: 'change', desc: true }]} stickyFirst={false} maxHeight="50vh" placeholder="Search bill number…" />
    </div>
  )
}

export default function DuesCompare() {
  const { duesBatches, batchId, asOn, priorTds, units } = useApp()
  const [aBatch, setABatch] = useState(null)
  const [aDate, setADate] = useState('')
  const [bBatch, setBBatch] = useState(null)
  const [bDate, setBDate] = useState('')
  const [hide, setHide] = useState(new Set(['SAME']))
  const [picked, setPicked] = useState(null)

  // sensible start: this import as on its date, against the start of the financial year (or the previous import)
  useEffect(() => {
    if (!duesBatches || !duesBatches.length || bBatch) return
    const cur = duesBatches.find((b) => b.batch_id === batchId) || duesBatches[0]
    const prev = duesBatches.find((b) => b.batch_id !== cur.batch_id && (b.as_on_excel || '') < (cur.as_on_excel || '9999'))
    setBBatch(cur.batch_id); setBDate(asOn || cur.as_on_excel)
    if (prev) { setABatch(prev.batch_id); setADate(prev.as_on_excel) } else { setABatch(cur.batch_id); setADate(lastYearEnd(asOn || cur.as_on_excel)) }
  }, [duesBatches, batchId, asOn, bBatch])

  const ready = !!aBatch && !!bBatch && !!aDate && !!bDate
  const q = { a: aBatch, b: bBatch, as_on_a: aDate, as_on_b: bDate, prior_tds_in_outstanding: priorTds }
  const st = useApi('/dues/compare', q, ready)

  const columns = useMemo(() => [
    { accessorKey: 'account', header: 'Account', cell: (i) => <a href="#movement" onClick={(e) => { e.preventDefault(); setPicked(i.row.original.account_id); setTimeout(() => document.getElementById('movement')?.scrollIntoView({ behavior: 'smooth' }), 150) }}>{i.getValue()}</a> },
    { accessorKey: 'status', header: 'Status', meta: { kind: 'status' } },
    money_('total_a', 'Outstanding before'), money_('new_bills', '+ New bills'), money_('collections', '− Payments and credits'),
    { id: 'other', header: '± Other', accessorFn: (r) => r.increases + r.dropped + r.tds_change + r.advance_change, meta: { kind: 'money' } },
    money_('total_b', 'Outstanding after'), money_('change', 'Change'),
    { id: 'pct', header: 'Change %', accessorFn: (r) => (r.total_a ? r.change / Math.abs(r.total_a) : undefined), meta: { kind: 'pct', digits: 1 } },
    money_('interest_change', 'Interest change'),
    { id: 'open', header: 'Open bills', accessorFn: (r) => `${r.open_bills_a} → ${r.open_bills_b}` },
  ], [])

  if (!duesBatches) return null
  if (!duesBatches.length) return <div className="notice">Import a dues workbook first.</div>
  const sameImport = aBatch === bBatch
  const d = st.data
  const toggle = (s) => setHide((h) => { const n = new Set(h); n.has(s) ? n.delete(s) : n.add(s); return n })
  const preset = {
    year: () => { setABatch(bBatch); setADate(lastYearEnd(bDate)) },
    month: () => { setABatch(bBatch); setADate(monthEarlier(bDate)) },
    previous: () => { const cur = duesBatches.find((b) => b.batch_id === bBatch); const prev = duesBatches.find((b) => b.batch_id !== bBatch && (b.as_on_excel || '') < (cur?.as_on_excel || '9999')); if (prev) { setABatch(prev.batch_id); setADate(prev.as_on_excel) } },
  }
  const hasPrevious = duesBatches.some((b) => b.batch_id !== bBatch && (b.as_on_excel || '') < (duesBatches.find((x) => x.batch_id === bBatch)?.as_on_excel || '9999'))
  return (
    <>
      <p className="muted">
        What moved between two points: bills raised, payments and credits received, and anything adjusted. Compare one import as on two dates, or two imports against each other.
        {sameImport ? ' Both sides are the same import, so this shows the effect of time only: new bills and payments dated between the two dates.' : ' Two different imports: bills are matched by account, bill number and amount, so corrections made to the Excel file between the two imports show up as changes.'}
      </p>
      <div className="presets">
        <span className="muted">Quick comparisons:</span>
        <button className="btn small" onClick={preset.year}>Since the start of the financial year</button>
        <button className="btn small" onClick={preset.month}>Against a month earlier</button>
        {hasPrevious && <button className="btn small" onClick={preset.previous}>Against the previous import</button>}
      </div>
      <div className="two sides">
        <Side title="Before" batches={duesBatches} batchId={aBatch} onBatch={setABatch} asOn={aDate} onAsOn={setADate} />
        <Side title="After" batches={duesBatches} batchId={bBatch} onBatch={setBBatch} asOn={bDate} onAsOn={setBDate} />
      </div>
      {!ready ? null : st.error ? <div className="notice error">{st.error}</div> : !d ? <p className="muted">Comparing…</p> : (
        <>
          <section className="kpis">
            <div className="kpi small"><span className="kpi-label">Outstanding before · {date(d.a.as_on)}</span><span className="kpi-value">{money(d.totals.total_a, units)}</span></div>
            <div className="kpi small"><span className="kpi-label">Outstanding after · {date(d.b.as_on)}</span><span className="kpi-value">{money(d.totals.total_b, units)}</span></div>
            <div className="kpi small"><span className="kpi-label">Change</span><span className={`kpi-value ${d.totals.change > 0 ? 'warn-text' : ''}`}>{d.totals.change > 0 ? '+' : d.totals.change < 0 ? '−' : ''}{money(Math.abs(d.totals.change), units)}</span><span className="kpi-note">{d.totals.total_a ? `${((d.totals.change / Math.abs(d.totals.total_a)) * 100).toFixed(1)}% of before` : ''}</span></div>
            <div className="kpi small"><span className="kpi-label">Delay interest incl. GST</span><span className="kpi-value">{money(d.totals.interest_b, units)}</span><span className="kpi-note">{d.totals.interest_change >= 0 ? '+' : '−'}{money(Math.abs(d.totals.interest_change), units)} since before</span></div>
            <div className="kpi small"><span className="kpi-label">Bills raised / cleared</span><span className="kpi-value">{intf(d.totals.new_lines)} / {intf(d.totals.cleared_lines)}</span><span className="kpi-note">open bills {intf(d.totals.open_bills_a)} → {intf(d.totals.open_bills_b)}</span></div>
          </section>
          <Bridge data={d} units={units} />
          <div className="chips">
            {['CHANGED', 'NEW', 'GONE', 'SAME'].map((s) => (d.counts[s] ? (
              <button key={s} className={`chip ${hide.has(s) ? 'off' : ''}`} onClick={() => toggle(s)} aria-pressed={!hide.has(s)}><span className={`badge ${s.toLowerCase()}`}>{s}</span> {d.counts[s]}</button>
            ) : null))}
            <div className="spacer" />
            <a className="btn primary" href={apiUrl('/dues/compare.xlsx', q)}>Download Excel</a>
          </div>
          {(() => {
            const data = d.rows.filter((r) => !hide.has(r.status))
            return <DataTable columns={columns} data={data} totals={{ ...sumBy(data, ['total_a', 'new_bills', 'collections', 'total_b', 'change', 'interest_change']), other: data.reduce((s, r) => s + r.increases + r.dropped + r.tds_change + r.advance_change, 0) }} csvName="dues_compare" initialSort={[{ id: 'change', desc: true }]} maxHeight="56vh" placeholder="Search account…" />
          })()}
          {picked && <Movement q={{ a: aBatch, b: bBatch, as_on_a: aDate, as_on_b: bDate }} accountId={picked} units={units} />}
        </>
      )}
    </>
  )
}
