import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiUrl, useApi } from '../api.js'
import { useApp } from '../context.jsx'
import DataTable from '../DataTable.jsx'
import { date, intf, money } from '../format.js'

const ATTENTION = ['AMOUNT DIFFERS', 'WRONG PARTY', 'NOT IN LEDGER']
const slug = (s) => s.toLowerCase().replace(/[^a-z]+/g, '-')
const money_ = (key, header) => ({ accessorKey: key, header, meta: { kind: 'money' } })

export default function InvoiceCheck() {
  const { batchId, asOn, units } = useApp()
  const [view, setView] = useState('invoices')
  const [show, setShow] = useState(new Set(ATTENTION))
  const [type, setType] = useState('')
  const [party, setParty] = useState('')
  const st = useApi(`/batches/${batchId}/invoice-check`, { as_on: asOn }, !!batchId && !!asOn)

  const invCols = useMemo(() => [
    { accessorKey: 'invoice_no', header: 'Invoice no.' },
    { accessorKey: 'status', header: 'Result', meta: { kind: 'status' } },
    { accessorKey: 'party', header: 'Party' },
    { accessorKey: 'invoice_type', header: 'Type' },
    { accessorKey: 'invoice_date', header: 'Invoice date', meta: { kind: 'date' } },
    { accessorKey: 'total', header: 'Invoice total', meta: { kind: 'exact' } },
    { accessorKey: 'ledger_account', header: 'Found in ledger' },
    { accessorKey: 'ledger_amount', header: 'Ledger amount', meta: { kind: 'exact' } },
    { accessorKey: 'diff', header: 'Difference', meta: { kind: 'exact' } },
    { accessorKey: 'ledger_lines', header: 'Lines', meta: { kind: 'int' } },
    { id: 'xl', header: 'Register says found', accessorFn: (r) => ((r.excel_check || 0) > 0 ? 'yes' : 'no') },
    { accessorKey: 'note', header: 'Note', meta: { wrap: true } },
  ], [])
  const partyCols = useMemo(() => [
    { accessorKey: 'party', header: 'Party', cell: (i) => <a href="#invoices" onClick={(e) => { e.preventDefault(); setParty(i.getValue()); setView('invoices') }}>{i.getValue()}</a> },
    { accessorKey: 'not_in_ledger', header: 'Invoices not in ledger', meta: { kind: 'int' } },
    money_('not_in_ledger_total', 'Value not in ledger'),
    { accessorKey: 'differs', header: 'Amounts differ', meta: { kind: 'int' } },
    money_('differs_total', 'Total gap'),
    { accessorKey: 'wrong_party', header: 'Wrong party', meta: { kind: 'int' } },
  ], [])
  const onlyCols = useMemo(() => [
    { accessorKey: 'account', header: 'Ledger' },
    { accessorKey: 'bill_no', header: 'Bill no.' },
    { accessorKey: 'bill_date', header: 'Bill date', meta: { kind: 'date' } },
    { accessorKey: 'due_date', header: 'Due date', meta: { kind: 'date' } },
    { accessorKey: 'bill_amount', header: 'Amount', meta: { kind: 'exact' } },
    { accessorKey: 'sheet', header: 'Sheet' },
    { accessorKey: 'row_no', header: 'Row', meta: { kind: 'int' } },
  ], [])

  if (st.error) return <div className="notice error">{st.error}</div>
  if (!st.data) return <p className="muted">Checking {intf(4139)} invoices…</p>
  const d = st.data
  const by = (s) => d.statuses.find((x) => x.status === s) || { invoices: 0, total: 0 }
  const attn = ATTENTION.reduce((a, s) => ({ invoices: a.invoices + by(s).invoices, total: a.total + by(s).total }), { invoices: 0, total: 0 })
  const types = [...new Set(d.rows.map((r) => r.invoice_type).filter(Boolean))].sort()
  const rows = d.rows.filter((r) => show.has(r.status) && (!type || r.invoice_type === type) && (!party || r.party === party))
  const toggle = (s) => setShow((h) => { const n = new Set(h); n.has(s) ? n.delete(s) : n.add(s); return n })

  return (
    <>
      <p className="muted">
        Every invoice in the register ({intf(d.register.invoices)}, {date(d.register.first)} to {date(d.register.last)}) is looked up by bill number in the party ledgers and its amount compared.
        The register’s own “available in workbook” column only searches the Zenith sheet, so it confirms {intf(d.excel_check.says_available)} invoices; this check confirms {intf(d.excel_check.app_matches)}.
      </p>
      <section className="kpis">
        <div className="kpi small"><span className="kpi-label">Invoices checked</span><span className="kpi-value">{intf(d.register.checked)}</span><span className="kpi-note">dated up to {date(d.as_on)}</span></div>
        <div className="kpi small"><span className="kpi-label">In the ledger at the same amount</span><span className="kpi-value">{intf(by('MATCH').invoices)}</span><span className="kpi-note">{money(by('MATCH').total, 'crore')} ₹ crore</span></div>
        <div className="kpi small"><span className="kpi-label">Need a look</span><span className="kpi-value warn-text">{intf(attn.invoices)}</span><span className="kpi-note">{money(attn.total, 'crore')} ₹ crore · not in ledger or amount differs</span></div>
        <div className="kpi small"><span className="kpi-label">Ledger bills the register lacks</span><span className="kpi-value">{intf(d.ledger_only.length)}</span><span className="kpi-note">{money(d.ledger_only.reduce((s, r) => s + Number(r.bill_amount || 0), 0), 'lakh')} ₹ lakh</span></div>
      </section>

      <div className="chips">
        {d.statuses.map((s) => (
          <button key={s.status} className={`chip ${show.has(s.status) ? '' : 'off'}`} onClick={() => toggle(s.status)} aria-pressed={show.has(s.status)} title={s.help}>
            <span className={`badge ${slug(s.status)}`}>{s.status}</span> {intf(s.invoices)}
          </button>
        ))}
        <div className="spacer" />
        <a className="btn primary" href={apiUrl(`/batches/${batchId}/invoice-check.xlsx`, { as_on: asOn })}>Download Excel</a>
      </div>
      <div className="chips">
        <div className="tabs">
          {[['invoices', `Invoices (${intf(rows.length)})`], ['parties', 'By party'], ['ledger', `Ledger bills not in register (${d.ledger_only.length})`]].map(([k, label]) => (
            <button key={k} className={`tab ${view === k ? 'on' : ''}`} onClick={() => setView(k)}>{label}</button>
          ))}
        </div>
        {view === 'invoices' && (
          <>
            <select value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">All invoice types</option>
              {types.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
            {party && <button className="chip" onClick={() => setParty('')}>{party} ✕</button>}
          </>
        )}
      </div>

      {view === 'invoices' && <DataTable columns={invCols} data={rows} csvName="invoice_check" initialSort={[{ id: 'total', desc: true }]} maxHeight="60vh" stickyFirst={false} placeholder="Search invoice, party, ledger…" />}
      {view === 'parties' && (
        <>
          <p className="muted">Parties with invoices that are missing from their ledger, or whose ledger amount differs. Click a party to see its invoices.</p>
          <DataTable columns={partyCols} data={d.by_party} csvName="invoice_check_by_party" initialSort={[{ id: 'not_in_ledger_total', desc: true }]} maxHeight="62vh" stickyFirst={false} />
        </>
      )}
      {view === 'ledger' && (
        <>
          <p className="muted">Bills in a party ledger, dated inside the register’s date range, that are not in the invoice register. A bill number mistyped in the ledger (one digit short) shows up here too.</p>
          <DataTable columns={onlyCols} data={d.ledger_only} csvName="ledger_bills_not_in_register" stickyFirst={false} />
        </>
      )}
      <details className="assumptions"><summary>How each result is decided</summary>
        <ul>{d.statuses.map((s) => <li key={s.status}><b>{s.status}</b>: {s.help}.</li>)}<li>Amounts agree when the ledger lines for the bill add up to the invoice total (amount + GST + TCS) within ₹1. Superseded ledger listings are ignored. Parties are the same company when Party Master names agree after punctuation and legal-form words are removed.</li></ul>
      </details>
    </>
  )
}
