import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { del, get, post, useApi } from '../api.js'
import { useApp } from '../context.jsx'
import { money, date, dateTime } from '../format.js'
import { monthLabel, snapLabel } from '../misFormat.js'

const pctText = (x) => `${Math.round(x * 100)}%`

function PartyPicker({ onPick, disabled }) {
  const [q, setQ] = useState('')
  const [results, setResults] = useState([])
  useEffect(() => {
    if (q.trim().length < 2) { setResults([]); return undefined }
    let live = true
    const t = setTimeout(() => get('/parties', { q }).then((r) => live && setResults(r)).catch(() => {}), 250)
    return () => { live = false; clearTimeout(t) }
  }, [q])
  return (
    <div className="picker">
      <input type="search" placeholder="Search Party Master by name or code…" value={q} onChange={(e) => setQ(e.target.value)} disabled={disabled} />
      {results.length > 0 && (
        <ul>
          {results.map((p) => (
            <li key={p.party_id}><button className="btn small" disabled={disabled} onClick={() => { onPick(p); setQ(''); setResults([]) }}>
              {p.party_code} · {p.legal_name}{p.city ? ` · ${p.city}` : ''}
            </button></li>
          ))}
        </ul>
      )}
    </div>
  )
}

export default function MisLinks() {
  const { snapshots, snapshot, snapshotId } = useApp()
  const [tick, setTick] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [a, setA] = useState(null)
  const [manual, setManual] = useState({ from: '', into: '' })
  const earlier = (snapshots || []).find((s) => snapshot && s.mis_month < snapshot.mis_month && s.kind === 'DETAIL') || snapshot
  const aId = a ?? earlier?.snapshot_id
  const ready = !!aId && !!snapshotId
  const sug = useApi('/mis/suggestions/renames', { a: aId, b: snapshotId }, ready, tick)
  const links = useApi('/mis/links', {}, true, tick)
  const unl = useApi('/mis/unlinked', { snapshot_id: snapshotId }, !!snapshotId, tick)

  const act = async (fn) => {
    setBusy(true); setError(null)
    try { await fn(); setTick((t) => t + 1) } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const merge = (fromId, intoId) => act(() => post('/mis/merge', { from_id: fromId, into_id: intoId }))

  if (!snapshots || !snapshot) return null
  const d = sug.data
  return (
    <>
      <p className="muted">
        Two kinds of link, both undoable. <b>Same contract under another name</b> joins a contract that was renamed between sheets (BSNL / Bharat Sanchar Nigam Limited), so it counts as one contract in every report and in future imports.
        <b> Party links</b> tie a contract to its party in Party Master, which brings its dues ledgers into view. Nothing is deleted: unlinking restores both names.
      </p>
      {error && <div className="notice error">{error}</div>}

      <div className="card">
        <h2>Same contract under a different name?</h2>
        <div className="snapbar">
          <label>Before
            <select value={aId || ''} onChange={(e) => setA(Number(e.target.value))}>
              {snapshots.map((s) => <option key={s.snapshot_id} value={s.snapshot_id}>{snapLabel(s)}</option>)}
            </select>
          </label>
          <span className="muted">against the sheet selected above:</span> <b>{snapLabel(snapshot)}</b>
        </div>
        {sug.error ? <div className="notice error">{sug.error}</div> : !d ? <p className="muted">Looking…</p> : (
          <>
            <p className="muted">{d.removed.length} contracts are only in the earlier sheet and {d.added.length} only in the later one. The closest pairs, judged on name, facility wording and category:</p>
            {d.pairs.length ? (
              <table className="mini">
                <thead><tr><th>Match</th><th>In the earlier sheet</th><th>In the later sheet</th><th>Why they look alike</th><th /></tr></thead>
                <tbody>
                  {d.pairs.map((p) => (
                    <tr key={`${p.removed.contract_id}-${p.added.contract_id}`}>
                      <td><span className={`badge ${p.score >= 0.85 ? 'match' : p.score >= 0.65 ? 'explained' : 'near'}`}>{pctText(p.score)}</span></td>
                      <td><b>{p.removed.licensee_name.trim()}</b><br /><span className="muted">{p.removed.first_facility} · {p.removed.category} · {money(p.removed.monthly_total_a, 'rupees')} / month</span></td>
                      <td><b>{p.added.licensee_name.trim()}</b><br /><span className="muted">{p.added.first_facility} · {p.added.category} · {money(p.added.monthly_total_b, 'rupees')} / month</span></td>
                      <td>{p.why.join(', ') || '—'}</td>
                      <td><button className="btn small primary" disabled={busy} onClick={() => merge(p.removed.contract_id, p.added.contract_id)}>Same contract</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <p className="muted">No likely renames found.</p>}
            <p className="muted">Check each pair before linking: different companies can have alike names (for example Air India and Air India Express).</p>
            {d.removed.length > 0 && d.added.length > 0 && (
              <div className="manual">
                <b>Or pick the two names yourself:</b>
                <select value={manual.from} onChange={(e) => setManual({ ...manual, from: e.target.value })}>
                  <option value="">Earlier name…</option>
                  {d.removed.map((r) => <option key={r.contract_id} value={r.contract_id}>{r.licensee_name.trim()} · {r.first_facility}</option>)}
                </select>
                <span>is the same as</span>
                <select value={manual.into} onChange={(e) => setManual({ ...manual, into: e.target.value })}>
                  <option value="">Later name…</option>
                  {d.added.map((r) => <option key={r.contract_id} value={r.contract_id}>{r.licensee_name.trim()} · {r.first_facility}</option>)}
                </select>
                <button className="btn small primary" disabled={busy || !manual.from || !manual.into} onClick={() => merge(Number(manual.from), Number(manual.into)).then(() => setManual({ from: '', into: '' }))}>Link as one contract</button>
              </div>
            )}
          </>
        )}
      </div>

      <div className="card">
        <h2>Names you have linked</h2>
        {links.error ? <div className="notice error">{links.error}</div> : !links.data ? <p className="muted">Loading…</p> : links.data.merges.length ? (
          <table className="mini">
            <thead><tr><th>Earlier name</th><th>Counted as</th><th>Seen in</th><th>Linked</th><th /></tr></thead>
            <tbody>
              {links.data.merges.map((m) => (
                <tr key={m.contract_id}>
                  <td>{m.licensee_name.trim()}<br /><span className="muted">{m.first_facility}</span></td>
                  <td><Link to={`/mis/contract/${m.canonical_id}`}>{m.canonical_name.trim()}</Link><br /><span className="muted">{m.canonical_facility}</span></td>
                  <td>{(m.seen_in || []).join(', ')}</td>
                  <td>{dateTime(m.canonical_at)}</td>
                  <td><button className="btn small" disabled={busy} onClick={() => act(() => del(`/mis/merge/${m.contract_id}`))}>Undo</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="muted">None yet.</p>}
      </div>

      <div className="card">
        <h2>Contracts not linked to a party <small>{monthLabel(snapshot.mis_month)} · {snapshot.sheet}</small></h2>
        <p className="muted">Link a contract to its party in Party Master to see that party’s dues ledgers beside it. The link is remembered for future imports.</p>
        {unl.error ? <div className="notice error">{unl.error}</div> : !unl.data ? <p className="muted">Loading…</p> : unl.data.rows.length ? (
          <table className="mini">
            <thead><tr><th>Licensee in the sheet</th><th>Closest names in Party Master</th><th>Or search</th></tr></thead>
            <tbody>
              {unl.data.rows.map((r) => (
                <tr key={r.contract_id}>
                  <td><Link to={`/mis/contract/${r.contract_id}`}>{r.licensee_name.trim()}</Link><br /><span className="muted">{r.category} · {r.first_facility}</span></td>
                  <td>
                    {r.suggestions.length ? r.suggestions.map((s) => (
                      <button key={s.party_id} className="btn small stack-btn" disabled={busy} onClick={() => act(() => post('/mis/party-link', { contract_id: r.contract_id, party_id: s.party_id }))}>
                        {s.party_code} · {s.legal_name} <em>{pctText(s.score)}</em>
                      </button>
                    )) : <span className="muted">no close name</span>}
                  </td>
                  <td><PartyPicker disabled={busy} onPick={(p) => act(() => post('/mis/party-link', { contract_id: r.contract_id, party_id: p.party_id }))} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="muted">Every contract in this sheet is linked to a party.</p>}
      </div>

      <div className="card">
        <h2>Party links you made</h2>
        {!links.data ? <p className="muted">Loading…</p> : links.data.party_links.length ? (
          <table className="mini">
            <thead><tr><th>Licensee</th><th>Party Master</th><th /></tr></thead>
            <tbody>
              {links.data.party_links.map((p) => (
                <tr key={p.contract_id}>
                  <td><Link to={`/mis/contract/${p.contract_id}`}>{p.licensee_name.trim()}</Link></td>
                  <td>{p.party_code} · {p.legal_name}</td>
                  <td><button className="btn small" disabled={busy} onClick={() => act(() => del(`/mis/party-link/${p.contract_id}`))}>Unlink</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="muted">None yet. Links found automatically from matching names are not listed here.</p>}
      </div>
    </>
  )
}
