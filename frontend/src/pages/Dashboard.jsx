import { Link } from 'react-router-dom'
import { useApi } from '../api.js'
import { useApp } from '../context.jsx'
import { ageingLabels, date, intf, money, UNITS } from '../format.js'

const BUCKET_KEYS = ['age_not_due', 'age_6m', 'age_6m_1y', 'age_1_2y', 'age_2_3y', 'age_3y']

function Kpi({ label, value, note, to }) {
  const body = (
    <>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {note && <span className="kpi-note">{note}</span>}
    </>
  )
  return to ? <Link className="kpi" to={to}>{body}</Link> : <div className="kpi">{body}</div>
}

export default function Dashboard() {
  const { batchId, asOn, units, batch, cutoffs } = useApp()
  const BUCKETS = BUCKET_KEYS.map((k, i) => [k, ageingLabels(cutoffs, true)[i]])
  const ready = !!batchId && !!asOn
  const dash = useApi(`/batches/${batchId}/dashboard`, { as_on: asOn }, ready)
  const to = useApi(`/batches/${batchId}/total-outstanding`, { as_on: asOn }, ready)
  const rec = useApi(`/batches/${batchId}/reconcile`, { metric: 'total_outstanding' }, ready)
  if (!ready) return null
  if (dash.error) return <div className="notice error">{dash.error}</div>
  const d = dash.data
  const t = to.data?.totals
  const status = rec.data?.summary?.total_outstanding || {}
  const compared = Object.entries(status).filter(([k]) => k !== 'NO EXCEL VALUE').reduce((s, [, n]) => s + n, 0)
  const unit = UNITS[units].label
  const maxBar = d ? Math.max(...d.top_outstanding.map((r) => r.total_outstanding || 0), 1) : 1
  const ageTotal = t ? BUCKETS.reduce((s, [k]) => s + (t[k] || 0), 0) : 0

  return (
    <div className="page">
      <h1>Dashboard <small>as on {date(asOn)} · amounts in {unit}</small></h1>
      {!d ? <p className="muted">Loading…</p> : (
        <>
          <section className="kpis">
            <Kpi label="Outstanding bills" value={money(d.outstanding, units)} note="incl. prior-year TDS not in 26AS" to="/reports/total-outstanding" />
            <Kpi label="Provisional delay interest" value={money(d.interest, units)} note="incl. GST · rule to be confirmed" to="/reports/interest" />
            <Kpi label="TDS not in 26AS" value={money(d.tds_outstanding, units)} note="current financial year" to="/reports/tds" />
            <Kpi label="Security deposits held" value={money(d.total_sd, units)} note="cash + bank guarantees" to="/reports/sd-bg" />
            <Kpi label="Monthly billing" value={money(d.monthly_billing, units)} note="as typed in Excel" />
            <Kpi label="Court case" value={money(d.court_case_outstanding, units)} note="reported separately" />
          </section>

          <section className="two">
            <div className="card">
              <h2>Outstanding by age</h2>
              {t && (
                <>
                  <div className="stack" role="img" aria-label="Outstanding by age bucket">
                    {BUCKETS.map(([k, label], i) => {
                      const v = t[k] || 0
                      return v > 0 ? <div key={k} className={`seg s${i}`} style={{ flexGrow: v }} title={`${label}: ${money(v, units)}`} /> : null
                    })}
                  </div>
                  <ul className="legend">
                    {BUCKETS.map(([k, label], i) => (
                      <li key={k}><i className={`dot s${i}`} />{label}<b>{money(t[k], units)}</b><em>{ageTotal ? ((t[k] / ageTotal) * 100).toFixed(1) : 0}%</em></li>
                    ))}
                  </ul>
                </>
              )}
            </div>

            <div className="card">
              <h2>Largest balances</h2>
              <ul className="bars">
                {d.top_outstanding.map((r) => (
                  <li key={r.account_id}>
                    <Link to={`/accounts/${r.account_id}`}>{r.party_name}</Link>
                    <span className="bar"><i style={{ width: `${((r.total_outstanding || 0) / maxBar) * 100}%` }} /></span>
                    <b>{money(r.total_outstanding, units)}</b>
                  </li>
                ))}
              </ul>
            </div>
          </section>

          <section className="two">
            <div className="card">
              <h2>Bank guarantees expiring next</h2>
              {d.bg_expiring.length ? (
                <table className="mini">
                  <thead><tr><th>Party</th><th>Bank</th><th>Valid up to</th><th className="num">Days</th></tr></thead>
                  <tbody>
                    {d.bg_expiring.map((r) => (
                      <tr key={r.account_id}>
                        <td><Link to={`/accounts/${r.account_id}`}>{r.party_name}</Link></td>
                        <td>{r.bg_bank || '—'}</td>
                        <td>{date(r.bg_valid_upto)}</td>
                        <td className={`num ${r.days_to_bg_expiry < (d.expiry_warning_days ?? 90) ? 'warn-text' : ''}`}>{intf(r.days_to_bg_expiry)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : <p className="muted">No bank guarantee with a future expiry date.</p>}
              <p><Link to="/reports/sd-bg">All deposits and guarantees →</Link></p>
            </div>

            <div className="card">
              <h2>How closely the app agrees with Excel</h2>
              <p className="muted">Total outstanding per account, as on {date(batch?.as_on_excel)} (the date Excel was computed for).</p>
              {compared ? (
                <ul className="legend plain">
                  {[['MATCH', 'Within ₹1'], ['EXPLAINED', 'Difference fully explained'], ['NEAR', 'Unexplained, under ₹1,000'], ['DIFF', 'Unexplained']].map(([k, label]) => (
                    <li key={k}><span className={`badge ${k.toLowerCase()}`}>{k}</span>{label}<b>{status[k] || 0}</b></li>
                  ))}
                </ul>
              ) : <p className="muted">Loading…</p>}
              <p><Link to="/reports/reconciliation">Open the reconciliation →</Link></p>
            </div>
          </section>
        </>
      )}
    </div>
  )
}
