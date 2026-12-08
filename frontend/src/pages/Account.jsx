import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useApi } from '../api.js'
import { useApp } from '../context.jsx'
import DataTable from '../DataTable.jsx'
import { date, exact, intf, money, UNITS } from '../format.js'

const FLAG_LABEL = {
  MANUAL_ADJ: 'hard-coded amount in Excel formula', OUTSIDE_EXCEL_SUM_RANGE: 'outside Excel total range', INTEREST_INVOICE: 'interest invoice',
  CREDIT_NOTE: 'credit note', TYPED_IN_OUTSTANDING: 'amount typed without a bill', TDS_TYPED_ON_TOTAL_ROW: 'TDS typed on total row', OUTSIDE_EXCEL_TDS_RANGE: 'outside Excel’s TDS total',
  OUTSTANDING_TYPED: 'outstanding typed, not a formula', PAYMENT_NO_DATE: 'paid, no payment date', TEXT_DATE: 'date was text', NO_DUE_DATE: 'no due date',
  UNLABELLED_AMOUNT: 'number in an unlabelled column', REAL_DATE_NOTE: 'note in payment-date cell', CONST_IN_REALISATION: 'typed amount in realisation',
}
const interesting = ['MANUAL_ADJ', 'OUTSIDE_EXCEL_SUM_RANGE', 'INTEREST_INVOICE', 'CREDIT_NOTE', 'TYPED_IN_OUTSTANDING', 'TDS_TYPED_ON_TOTAL_ROW', 'OUTSTANDING_TYPED', 'OUTSIDE_EXCEL_TDS_RANGE']

function Stat({ label, value, note }) {
  return <div className="kpi small"><span className="kpi-label">{label}</span><span className="kpi-value">{value}</span>{note && <span className="kpi-note">{note}</span>}</div>
}

export default function Account() {
  const { id } = useParams()
  const { batchId, asOn, units } = useApp()
  const [open, setOpen] = useState(true)
  const ready = !!batchId && !!asOn
  const led = useApi(`/batches/${batchId}/accounts/${id}/ledger`, { as_on: asOn }, ready)
  const rec = useApi(`/batches/${batchId}/reconcile`, {}, ready)

  const columns = useMemo(() => [
    { accessorKey: 'bill_no', header: 'Bill no.' },
    { accessorKey: 'kind', header: 'Type' },
    { accessorKey: 'bill_date', header: 'Bill date', meta: { kind: 'date' } },
    { accessorKey: 'due_date', header: 'Due date', meta: { kind: 'date' } },
    { accessorKey: 'real_date', header: 'Paid on', meta: { kind: 'date' } },
    { accessorKey: 'fy_kind', header: 'Year' },
    { accessorKey: 'bill_amount', header: 'Bill amount', meta: { kind: 'exact' } },
    { accessorKey: 'realised', header: 'Realised', meta: { kind: 'exact' } },
    { accessorKey: 'outstanding', header: 'Outstanding', meta: { kind: 'exact' } },
    { accessorKey: 'delay_days', header: 'Delay days', meta: { kind: 'int' } },
    { accessorKey: 'days_xl', header: 'Excel days', meta: { kind: 'int' },
      cell: (i) => { const r = i.row.original; const v = i.getValue(); return v == null ? <span className="muted">—</span> : <span className={Number(v) !== r.delay_days ? 'warn-text' : ''}>{intf(v)}</span> } },
    { accessorKey: 'rate', header: 'Rate', meta: { kind: 'pct', digits: 0 } },
    { accessorKey: 'interest', header: 'Interest', meta: { kind: 'exact' } },
    { accessorKey: 'interest_xl', header: 'Excel interest', meta: { kind: 'exact' } },
    { accessorKey: 'ageing', header: 'Age bucket' },
    { accessorKey: 'tds_due', header: 'TDS not in 26AS', meta: { kind: 'exact' } },
    { accessorKey: 'row_no', header: 'Sheet row', meta: { kind: 'int' } },
    { id: 'notes', accessorFn: (r) => (r.flags || []).filter((f) => interesting.includes(f)).map((f) => FLAG_LABEL[f] || f).join('; '), header: 'Notes', meta: { wrap: true } },
  ], [])

  if (!ready) return null
  if (led.error) return <div className="page"><div className="notice error">{led.error}</div></div>
  if (!led.data) return <div className="page"><p className="muted">Loading…</p></div>
  const { account, summary: s, lines } = led.data
  const data = open ? lines.filter((l) => Math.abs(l.outstanding) > 0.5 || Math.abs(l.tds_due) > 0.5) : lines
  const mine = (rec.data?.rows || []).filter((r) => String(r.account_id) === String(id) && ['total_outstanding', 'tds_outstanding', 'interest_incl_gst'].includes(r.metric))
  const unit = UNITS[units].label

  return (
    <div className="page">
      <p className="crumbs"><Link to="/reports/total-outstanding">Total outstanding</Link> / {account.account_key}</p>
      <h1>{account.display_name} <small>as on {date(asOn)}</small></h1>
      <p className="muted">Ledger sheet “{account.account_key}”{account.facility ? ` · ${account.facility}` : ''}. Amounts in the summary are in {unit}; the line table is in exact rupees.</p>

      {s && (
        <section className="kpis">
          <Stat label="Bills outstanding" value={money(s.bills_outstanding, units)} note={`${s.open_bills} open bills`} />
          <Stat label="+ Prior-year TDS not in 26AS" value={money(s.prior_tds_due, units)} />
          <Stat label="− Advance / excess payment" value={money(s.advance, units)} />
          <Stat label="= Total outstanding" value={money(s.total_outstanding, units)} />
          <Stat label="TDS not in 26AS (this year)" value={money(s.tds_outstanding, units)} />
          <Stat label="Delay interest incl. GST" value={money(s.interest_incl_gst, units)} note="rule to be confirmed" />
        </section>
      )}

      {mine.length > 0 && (
        <div className="card">
          <h2>App against Excel <small>at the date Excel was computed for</small></h2>
          <table className="mini">
            <thead><tr><th>Figure</th><th className="num">App</th><th className="num">Excel</th><th className="num">Difference</th><th>Status</th><th>Why</th></tr></thead>
            <tbody>
              {mine.map((r) => (
                <tr key={r.metric}>
                  <td>{r.metric.replace(/_/g, ' ')}</td><td className="num">{exact(r.app_value)}</td><td className="num">{exact(r.excel_value)}</td>
                  <td className="num">{exact(r.diff)}</td><td><span className={`badge ${r.status.toLowerCase().replace(/ /g, '-')}`}>{r.status}</span></td><td>{r.reasons || ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h2>Bill lines</h2>
      <DataTable columns={columns} data={data} csvName={`ledger_${account.account_key}_${asOn}`} initialSort={[{ id: 'row_no', desc: false }]} maxHeight="60vh" placeholder="Search bill number, note…"
        rowClass={(r) => (Math.abs(r.outstanding) > 0.5 ? 'open-row' : '')}
        toolbar={<label className="check"><input type="checkbox" checked={open} onChange={(e) => setOpen(e.target.checked)} /> Only open balances and TDS (untick to see every line, including bills paid late that carry interest)</label>} />
    </div>
  )
}
