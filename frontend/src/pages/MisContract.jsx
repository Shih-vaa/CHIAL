import { useMemo } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useApi } from '../api.js'
import { useApp } from '../context.jsx'
import DataTable from '../DataTable.jsx'
import { date, exact, money, UNITS } from '../format.js'
import { monthLabel, snapLabel } from '../misFormat.js'

const BASIS = { AREA_RATE: 'area × rate', PER_TRIP: 'trips × rate', FIXED: 'fixed amount', PER_PAX: 'per passenger', EXPR: 'typed formula', FORMULA: 'other formula', NONE: '—' }

function Stat({ label, value, note }) {
  return <div className="kpi small"><span className="kpi-label">{label}</span><span className="kpi-value">{value}</span>{note && <span className="kpi-note">{note}</span>}</div>
}

export default function MisContract() {
  const { cid } = useParams()
  const { snapshotId, snapshot, misAsOn, units, setSnapshotId } = useApp()
  const st = useApi(`/mis/${snapshotId}/contracts/${cid}`, { as_on: misAsOn }, !!snapshotId)

  const lineCols = useMemo(() => [
    { accessorKey: 'row_no', header: 'Sheet row', meta: { kind: 'int' } },
    { accessorKey: 'facility', header: 'Facility' },
    { accessorKey: 'location', header: 'Location' },
    { accessorKey: 'area', header: 'Area (sq m)', meta: { kind: 'exact' } },
    { accessorKey: 'period_from', header: 'From', meta: { kind: 'date' } },
    { accessorKey: 'period_to', header: 'To', meta: { kind: 'date' } },
    { id: 'basis', header: 'Rent basis', accessorFn: (r) => BASIS[r.rent_basis] || r.rent_basis },
    { accessorKey: 'rate', header: 'Rate', meta: { kind: 'exact' } },
    { accessorKey: 'rent', header: 'Licence fee', meta: { kind: 'exact' } },
    { accessorKey: 'cam', header: 'CAM', meta: { kind: 'exact' } },
    { accessorKey: 'gst', header: 'GST', meta: { kind: 'exact' } },
    { accessorKey: 'total_incl', header: 'Rent + CAM + GST', meta: { kind: 'exact' } },
    { accessorKey: 'incl_xl', header: 'Excel’s figure', meta: { kind: 'exact' } },
    { id: 'rule', header: 'CAM rule', meta: { wrap: true }, accessorFn: (r) => (r.cam_pct != null ? `${(r.cam_pct * 100).toFixed(0)}% of rent` : r.cam_rate != null ? `₹${r.cam_rate}/sq m` : r.cam_fixed != null ? 'typed amount' : '—') },
  ], [])

  if (st.error) return <div className="page"><div className="notice error">{st.error}</div></div>
  if (!st.data) return <div className="page"><p className="muted">Loading…</p></div>
  const { summary: s, contract, lines, bgs, recon, history, accounts, fact, aliases = [], party } = st.data
  const unit = UNITS[units].label
  return (
    <div className="page">
      <p className="crumbs"><Link to="/mis/contracts">Contract MIS</Link> / {s.category}</p>
      <h1>{contract.licensee_name.trim()} <small>{snapshot ? snapLabel(snapshot) : ''}</small></h1>
      <p className="muted">
        {s.first_facility ? `${s.first_facility} · ` : ''}Status as on {date(st.data.as_on)}: <span className={`badge ${s.status.toLowerCase().replace(/ /g, '-')}`}>{s.status}</span>
        {' '}· period {date(s.period_from)} to {date(s.period_to)}. Summary amounts in {unit}; lines in exact rupees.
      </p>

      <p className="muted">
        {aliases.length > 0 && <>Also known as: {aliases.map((a) => a.licensee_name.trim()).join('; ')}. </>}
        {party ? <>Party Master: {party.party_code} {party.legal_name}. </> : <>Not linked to a party in Party Master (<Link to="/mis/links">link it</Link>). </>}
      </p>

      <section className="kpis">
        <Stat label="Rent + CAM + GST / month" value={money(s.monthly_total, units)} note={`${money(s.annual_total, units)} a year`} />
        <Stat label="Licence fee / month" value={money(s.monthly_rent, units)} />
        <Stat label="CAM" value={money(s.monthly_cam, units)} />
        <Stat label="GST" value={money(s.monthly_gst, units)} />
        <Stat label="SD + BG held" value={money(s.total_sd_bg, units)} note={`space ${money(s.sd_space_cash, units)} · electricity ${money(s.sd_elec_cash, units)} · BG ${money(s.bg_amount, units)}`} />
        <Stat label="Area" value={s.area == null ? '—' : Number(s.area).toLocaleString('en-IN')} note="sq m" />
      </section>

      {recon.length > 0 && (
        <div className="card">
          <h2>App against Excel</h2>
          <table className="mini">
            <thead><tr><th>Figure</th><th className="num">App</th><th className="num">Excel</th><th className="num">Difference</th><th>Status</th><th>Why</th></tr></thead>
            <tbody>{recon.map((r) => (
              <tr key={r.metric}><td>{r.metric.replace(/_/g, ' ')}</td><td className="num">{exact(r.app_value)}</td><td className="num">{exact(r.excel_value)}</td><td className="num">{exact(r.diff)}</td>
                <td><span className={`badge ${r.status.toLowerCase()}`}>{r.status}</span></td><td>{r.reasons || ''}</td></tr>
            ))}</tbody>
          </table>
        </div>
      )}

      <div className="two">
        <div className="card">
          <h2>Across the imported sheets</h2>
          <table className="mini">
            <thead><tr><th>Sheet</th><th>Month</th><th className="num">Rent + CAM + GST / month</th><th className="num">SD / BG</th></tr></thead>
            <tbody>{history.map((h) => (
              <tr key={h.snapshot_id} className={h.snapshot_id === snapshotId ? 'open-row' : ''}>
                <td><a href="#" onClick={(e) => { e.preventDefault(); setSnapshotId(h.snapshot_id) }}>{h.sheet}</a></td><td>{monthLabel(h.mis_month)}</td>
                <td className="num">{money(h.monthly_total, 'rupees')}</td><td className="num">{money(h.total_sd_bg, 'rupees')}</td>
              </tr>
            ))}</tbody>
          </table>
          {accounts.length > 0 && <p>Dues ledgers for this party: {accounts.map((a, i) => <span key={a.account_id}>{i ? ', ' : ''}<Link to={`/accounts/${a.account_id}`}>{a.display_name}</Link></span>)}</p>}
        </div>
        <div className="card">
          <h2>Bank guarantees</h2>
          {bgs.length ? (
            <table className="mini">
              <thead><tr><th>BG no.</th><th className="num">Amount</th><th>Valid up to</th><th>Claim up to</th></tr></thead>
              <tbody>{bgs.map((b) => (
                <tr key={b.row_no}><td>{b.bg_no || '—'}</td><td className="num">{b.amount == null ? '—' : money(b.amount, 'rupees')}</td>
                  <td>{b.valid_upto ? date(b.valid_upto) : b.valid_raw ? <span className="warn-text">typed “{b.valid_raw}”</span> : '—'}</td><td>{date(b.claim_upto)}</td></tr>
              ))}</tbody>
            </table>
          ) : <p className="muted">No bank guarantee on this contract.</p>}
          {fact?.xl_sd_total != null && <p className="muted">Total SD / BG typed in Excel: {exact(fact.xl_sd_total)}</p>}
        </div>
      </div>

      <h2>Space lines</h2>
      <DataTable columns={lineCols} data={lines} csvName={`contract_${contract.contract_id}_lines`} initialSort={[{ id: 'row_no', desc: false }]} stickyFirst={false} placeholder="Search facility or location…" />
    </div>
  )
}
