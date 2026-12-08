import { useEffect, useMemo, useState } from 'react'
import { del, post, put, useApi } from '../api.js'
import { useApp } from '../context.jsx'
import { dateTime, intf, money, pct } from '../format.js'

const TABS = [['rules', 'Calculation rules'], ['policies', 'Interest policies'], ['groups', 'Facility groups'], ['log', 'Change log'], ['inforce', 'Rules in force']]
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)
const show = (v) => (typeof v === 'boolean' ? (v ? 'On' : 'Off') : Array.isArray(v) ? v.join(' / ') : String(v))
/** A setting's value in words: the option's own label for a choice, a percentage for a rate. */
const describe = (s, v) => (s.type === 'choice' ? (s.options.find((o) => o.value === v)?.label ?? show(v)) : s.type === 'percent' ? pct(v, 2) : s.type === 'int' ? `${v} days` : show(v))

export default function Settings() {
  const { reloadSettings } = useApp()
  const [tab, setTab] = useState('rules')
  const [tick, setTick] = useState(0)
  const st = useApi('/settings', {}, true, tick)
  const refresh = () => { setTick((t) => t + 1); reloadSettings() }
  if (st.error) return <div className="page"><div className="notice error">{st.error}</div></div>
  if (!st.data) return <div className="page"><p className="muted">Loading…</p></div>
  return (
    <div className="page">
      <h1>Settings</h1>
      <p className="muted">
        The rules behind every figure. They start at what Excel does, so the app reconciles to Excel until you change one. A change recalculates every report,
        export and saved report at once; imported data is never edited, and “reset” puts a rule back to Excel’s.
      </p>
      <div className="tabs" role="tablist" style={{ marginBottom: 14 }}>
        {TABS.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={`tab ${tab === k ? 'on' : ''}`} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      {tab === 'rules' && <Rules data={st.data} refresh={refresh} />}
      {tab === 'policies' && <Policies data={st.data} refresh={refresh} />}
      {tab === 'groups' && <Groups />}
      {tab === 'log' && <Log data={st.data} />}
      {tab === 'inforce' && <InForce data={st.data} />}
    </div>
  )
}

/* ------------------------------------------------------------------ rules */

function Control({ s, value, onChange }) {
  if (s.type === 'choice') {
    return (
      <div className="choices">
        {s.options.map((o) => (
          <label key={o.value} className="choice">
            <input type="radio" name={s.key} checked={value === o.value} onChange={() => onChange(o.value)} />
            <span><b>{o.label}</b>{o.value === s.default && <span className="badge match" style={{ marginLeft: 6 }}>Excel</span>}<br /><span className="muted small">{o.note}</span></span>
          </label>
        ))}
      </div>
    )
  }
  if (s.type === 'bool') {
    return <label className="check"><input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} /> {value ? 'On' : 'Off'} <span className="muted small">(Excel: {s.default ? 'on' : 'off'})</span></label>
  }
  if (s.type === 'percent') {
    return (
      <span className="inline-form">
        <input type="number" step="0.5" min={s.min * 100} max={s.max * 100} value={value === '' ? '' : Number((value * 100).toFixed(4))}
          onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value) / 100)} style={{ width: 90 }} /> %
        <span className="muted small">(Excel: {pct(s.default, 0)})</span>
      </span>
    )
  }
  if (s.type === 'int') {
    return (
      <span className="inline-form">
        <input type="number" step="1" min={s.min} max={s.max} value={value} onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))} style={{ width: 90 }} /> days
        <span className="muted small">(default {s.default})</span>
      </span>
    )
  }
  if (s.type === 'cutoffs') {
    return (
      <span className="inline-form">
        {value.map((c, i) => (
          <input key={i} type="number" min="1" step="1" value={c} aria-label={`cut-off ${i + 1}`} style={{ width: 80 }}
            onChange={(e) => onChange(value.map((x, j) => (j === i ? (e.target.value === '' ? '' : Number(e.target.value)) : x)))} />
        ))}
        <span className="muted small">days · Excel: {s.default.join(' / ')}</span>
      </span>
    )
  }
  return null
}

function Rules({ data, refresh }) {
  const { units } = useApp()
  const saved = data.values
  const [draft, setDraft] = useState(saved)
  const [note, setNote] = useState('')
  const [prev, setPrev] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  useEffect(() => { setDraft(data.values) }, [data.values])
  const all = data.groups.flatMap((g) => g.settings)
  const changes = Object.fromEntries(all.filter((s) => !same(draft[s.key], saved[s.key])).map((s) => [s.key, draft[s.key]]))
  const n = Object.keys(changes).length
  useEffect(() => { setPrev(null) }, [JSON.stringify(changes)]) // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (fn) => {
    setBusy(true); setMsg(null)
    try { await fn() } catch (e) { setMsg({ error: e.message }) } finally { setBusy(false) }
  }
  const preview = () => run(async () => setPrev(await post('/settings/preview', { values: changes })))
  const apply = () => run(async () => {
    const r = await put('/settings/values', { values: changes, note })
    setNote(''); setPrev(null)
    setMsg({ ok: `Saved ${r.changed.length} change${r.changed.length === 1 ? '' : 's'}. Every report now uses the new rules.` })
    refresh()
  })
  const reset = (group) => run(async () => {
    const r = await post('/settings/reset', { group })
    setMsg({ ok: r.changed.length ? 'Put back to Excel’s rule.' : 'Already at Excel’s rule.' })
    refresh()
  })
  const fmt = (r, v) => (r.kind === 'money' ? money(v, units) : intf(v))

  return (
    <>
      {msg?.error && <div className="notice error">{msg.error}</div>}
      {msg?.ok && <div className="notice ok">{msg.ok}</div>}
      {data.groups.map((g) => {
        const anyChanged = g.settings.some((s) => !same(saved[s.key], s.default))
        return (
          <div className="card" key={g.key}>
            <div className="result-head">
              <h2>{g.label}</h2>
              {anyChanged && <button className="btn small" disabled={busy} onClick={() => reset(g.key)}>Reset to Excel’s rule</button>}
            </div>
            <p className="muted small">{g.help}</p>
            <div className="settings-list">
              {g.settings.map((s) => (
                <div key={s.key} className={`setting ${same(draft[s.key], saved[s.key]) ? '' : 'edited'}`}>
                  <div className="setting-head">
                    <b>{s.label}</b>
                    {!same(saved[s.key], s.default) && <span className="badge warn" title={`Excel's rule: ${describe(s, s.default)}`}>changed from Excel</span>}
                    {!same(draft[s.key], saved[s.key]) && <span className="badge info">not saved</span>}
                  </div>
                  <Control s={s} value={draft[s.key]} onChange={(v) => setDraft({ ...draft, [s.key]: v })} />
                  <p className="muted small">{s.help}</p>
                </div>
              ))}
            </div>
          </div>
        )
      })}
      <div className="card savebar">
        <div className="result-head">
          <h2>{n ? `${n} unsaved change${n === 1 ? '' : 's'}` : 'No unsaved changes'}</h2>
        </div>
        {n > 0 && (
          <>
            <ul className="rules">
              {all.filter((s) => s.key in changes).map((s) => <li key={s.key}><b>{s.label}</b>: {describe(s, saved[s.key])} → <b>{describe(s, draft[s.key])}</b></li>)}
            </ul>
            <p className="inline-form">
              <button className="btn" disabled={busy} onClick={preview}>Preview the impact</button>
              <input type="text" placeholder="Why? (kept in the change log)" value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: '1 1 260px' }} />
              <button className="btn primary" disabled={busy} onClick={apply}>Apply to all reports</button>
              <button className="btn" disabled={busy} onClick={() => setDraft(saved)}>Discard</button>
            </p>
          </>
        )}
        {prev && (
          <>
            <h3>What these changes do (latest dues import, and the latest contract MIS)</h3>
            <table className="mini">
              <thead><tr><th>Figure</th><th className="num">Now</th><th className="num">With the change</th><th className="num">Difference</th></tr></thead>
              <tbody>
                {prev.rows.map((r) => (
                  <tr key={r.key} className={Math.abs(r.change) > 0.005 ? 'changed-row' : ''}>
                    <td>{r.label}</td><td className="num">{fmt(r, r.value)}</td><td className="num">{fmt(r, r.after)}</td>
                    <td className="num">{Math.abs(r.change) > 0.005 ? (r.change > 0 ? '+' : '−') + fmt(r, Math.abs(r.change)) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="muted small">Amounts in {units === 'rupees' ? 'rupees' : units === 'lakh' ? '₹ lakh' : '₹ crore'}. Nothing is saved until you press Apply; this was calculated and thrown away.</p>
          </>
        )}
      </div>
    </>
  )
}

/* ------------------------------------------------------------------ interest policies */

const pctIn = (v) => (v === '' || v == null ? '' : Number((v * 100).toFixed(4)))

function PolicyForm({ initial, onSave, onCancel, withCode, busy }) {
  const [f, setF] = useState({ code: '', name: '', base_rate: 0.18, gst_rate: 0.18, note: '', ...initial })
  return (
    <div className="inline-form" style={{ margin: '8px 0' }}>
      {withCode && <input type="text" placeholder="Code, e.g. NABARD9" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} style={{ width: 150 }} />}
      <input type="text" placeholder="Name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} style={{ width: 220 }} />
      <label className="inline-label">Rate a year <input type="number" step="0.5" min="0" max="100" value={pctIn(f.base_rate)} onChange={(e) => setF({ ...f, base_rate: Number(e.target.value) / 100 })} style={{ width: 80 }} /> %</label>
      <label className="inline-label">GST on interest <input type="number" step="0.5" min="0" max="100" value={pctIn(f.gst_rate)} onChange={(e) => setF({ ...f, gst_rate: Number(e.target.value) / 100 })} style={{ width: 80 }} /> %</label>
      <input type="text" placeholder="Note" value={f.note || ''} onChange={(e) => setF({ ...f, note: e.target.value })} style={{ flex: '1 1 200px' }} />
      <button className="btn primary small" disabled={busy || !f.name.trim()} onClick={() => onSave(f)}>Save</button>
      <button className="btn small" onClick={onCancel}>Cancel</button>
    </div>
  )
}

function RuleAdd({ policy, run }) {
  const [r, setR] = useState({ due_from: '', due_to: '', rate: 0.12 })
  return (
    <div className="inline-form" style={{ margin: '6px 0 0' }}>
      <span className="muted small">Add a date window:</span>
      <label className="inline-label">due from <input type="date" value={r.due_from} onChange={(e) => setR({ ...r, due_from: e.target.value })} /></label>
      <label className="inline-label">to <input type="date" value={r.due_to} onChange={(e) => setR({ ...r, due_to: e.target.value })} /></label>
      <label className="inline-label">rate <input type="number" step="0.5" min="0" max="100" value={pctIn(r.rate)} onChange={(e) => setR({ ...r, rate: Number(e.target.value) / 100 })} style={{ width: 70 }} /> %</label>
      <button className="btn small" disabled={!r.due_from && !r.due_to} onClick={() => run(() => post(`/settings/policies/${policy.policy_id}/rules`, { due_from: r.due_from || null, due_to: r.due_to || null, rate: r.rate }).then(() => setR({ due_from: '', due_to: '', rate: 0.12 })))}>Add window</button>
    </div>
  )
}

function Assign({ policies, run }) {
  const [q, setQ] = useState('')
  const [sel, setSel] = useState(new Set())
  const [target, setTarget] = useState(policies[0]?.policy_id)
  const [tick, setTick] = useState(0)
  const list = useApi('/settings/accounts', { q, limit: 80 }, true, tick)
  const toggle = (id) => setSel((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })
  return (
    <div className="card">
      <h2>Which accounts use which policy</h2>
      <p className="muted small">Every account starts on the standard policy. Pick accounts, choose a policy and move them. With “interest rate source = ledger”, a rate typed in a ledger line still wins over the policy’s base rate.</p>
      <div className="inline-form">
        <input type="search" placeholder="Search accounts" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 240 }} />
        <select value={target} onChange={(e) => setTarget(Number(e.target.value))}>{policies.map((p) => <option key={p.policy_id} value={p.policy_id}>{p.code} · {p.name}</option>)}</select>
        <button className="btn primary small" disabled={!sel.size} onClick={() => run(() => put('/settings/accounts-policy', { account_ids: [...sel], policy_id: target }).then(() => { setSel(new Set()); setTick((t) => t + 1) }))}>
          Move {sel.size || ''} selected
        </button>
      </div>
      <div className="scroll-box">
        <table className="mini">
          <tbody>
            {(list.data || []).map((a) => (
              <tr key={a.account_id}>
                <td style={{ width: 28 }}><input type="checkbox" checked={sel.has(a.account_id)} onChange={() => toggle(a.account_id)} aria-label={`select ${a.display_name}`} /></td>
                <td>{a.display_name}</td><td><span className={`badge ${a.policy === 'STD18' ? 'info' : 'warn'}`}>{a.policy}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Policies({ data, refresh }) {
  const [editing, setEditing] = useState(null)   // policy_id | 'new'
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const run = async (fn) => {
    setBusy(true); setMsg(null)
    try { await fn(); refresh() } catch (e) { setMsg({ error: e.message }) } finally { setBusy(false) }
  }
  const rate = (p) => `${pct(p.base_rate, 2)} + ${pct(p.gst_rate, 0)} GST`
  return (
    <>
      {msg?.error && <div className="notice error">{msg.error}</div>}
      <div className="card">
        <div className="result-head"><h2>Interest policies</h2><button className="btn small" onClick={() => setEditing('new')}>New policy</button></div>
        <p className="muted small">
          A policy is a yearly rate and the GST charged on the interest. Date windows change the rate for bills whose due date falls in the window
          (for example 12% from 1 April 2022, or NABARD’s 9% period). Changing a rate recalculates every account on that policy.
        </p>
        {editing === 'new' && <PolicyForm withCode busy={busy} onCancel={() => setEditing(null)} onSave={(f) => run(async () => { await post('/settings/policies', f); setEditing(null) })} />}
        {data.policies.map((p) => (
          <div key={p.policy_id} className="policy">
            <div className="result-head">
              <h3 style={{ margin: 0 }}>{p.code} · {p.name}</h3>
              <span className="muted small">{rate(p)} · {intf(p.accounts)} accounts</span>
              <span className="spacer" />
              <button className="btn small" onClick={() => setEditing(editing === p.policy_id ? null : p.policy_id)}>Edit</button>
              {p.code !== 'STD18' && <button className="btn small" disabled={busy || p.accounts > 0} title={p.accounts ? 'Move its accounts to another policy first' : ''}
                onClick={() => window.confirm(`Delete policy ${p.code}?`) && run(() => del(`/settings/policies/${p.policy_id}`))}>Delete</button>}
            </div>
            {p.note && <p className="muted small">{p.note}</p>}
            {editing === p.policy_id && <PolicyForm initial={p} busy={busy} onCancel={() => setEditing(null)} onSave={(f) => run(async () => { await put(`/settings/policies/${p.policy_id}`, f); setEditing(null) })} />}
            {p.rules.length > 0 && (
              <table className="mini"><thead><tr><th>Bills due from</th><th>to</th><th className="num">Rate a year</th><th /></tr></thead>
                <tbody>{p.rules.map((r) => (
                  <tr key={r.rule_id}><td>{r.due_from || 'any date'}</td><td>{r.due_to || 'any date'}</td><td className="num">{pct(r.rate, 2)}</td>
                    <td><button className="btn small" disabled={busy} onClick={() => run(() => del(`/settings/rules/${r.rule_id}`))}>Remove</button></td></tr>))}</tbody></table>
            )}
            <RuleAdd policy={p} run={run} />
          </div>
        ))}
      </div>
      <Assign policies={data.policies} run={run} />
    </>
  )
}

/* ------------------------------------------------------------------ facility groups */

const TRAFFIC = [['', 'Not classified'], ['true', 'Traffic'], ['false', 'Non-traffic']]
const toTraffic = (v) => (v === '' ? null : v === 'true')

function Groups() {
  const { units } = useApp()
  const [tick, setTick] = useState(0)
  const st = useApi('/settings/facilities', {}, true, tick)
  const [name, setName] = useState('')
  const [kind, setKind] = useState('')
  const [edits, setEdits] = useState({})   // facility -> group_id | null
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const run = async (fn) => {
    setBusy(true); setMsg(null)
    try { await fn(); setTick((t) => t + 1) } catch (e) { setMsg({ error: e.message }) } finally { setBusy(false) }
  }
  const facilities = useMemo(() => (st.data?.facilities || []).filter((f) => !q || f.facility.toLowerCase().includes(q.toLowerCase())), [st.data, q])
  if (st.error) return <div className="notice error">{st.error}</div>
  if (!st.data) return <p className="muted">Loading…</p>
  const groups = st.data.groups
  const current = (f) => (f.facility in edits ? edits[f.facility] : f.group_id)
  const pending = Object.entries(edits).filter(([fac, gid]) => gid !== ((st.data.facilities.find((x) => x.facility === fac) || {}).group_id ?? null))
  const unassigned = st.data.facilities.filter((f) => f.group_id == null).length

  return (
    <>
      {msg?.error && <div className="notice error">{msg.error}</div>}
      <div className="card">
        <h2>Groups</h2>
        <p className="muted small">
          A group collects facility labels (as typed in the Excel report) for the Facility-wise report and the report builder. Mark a group Traffic or Non-traffic once the client has
          said what those mean; leave it “not classified” until then.
        </p>
        <table className="mini">
          <thead><tr><th>Group</th><th>Counts as</th><th className="num">Facility labels</th><th /></tr></thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.group_id}>
                <td><input type="text" defaultValue={g.name} aria-label="group name" onBlur={(e) => e.target.value.trim() && e.target.value !== g.name && run(() => put(`/settings/facility-groups/${g.group_id}`, { name: e.target.value, is_traffic: g.is_traffic }))} /></td>
                <td><select value={g.is_traffic == null ? '' : String(g.is_traffic)} onChange={(e) => run(() => put(`/settings/facility-groups/${g.group_id}`, { name: g.name, is_traffic: toTraffic(e.target.value) }))}>
                  {TRAFFIC.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></td>
                <td className="num">{g.facilities}</td>
                <td><button className="btn small" disabled={busy} onClick={() => window.confirm(`Delete the group “${g.name}”? Its facility labels become ungrouped.`) && run(() => del(`/settings/facility-groups/${g.group_id}`))}>Delete</button></td>
              </tr>
            ))}
            {!groups.length && <tr><td colSpan={4} className="muted">No groups yet.</td></tr>}
          </tbody>
        </table>
        <div className="inline-form" style={{ marginTop: 8 }}>
          <input type="text" placeholder="New group, e.g. Airlines" value={name} onChange={(e) => setName(e.target.value)} />
          <select value={kind} onChange={(e) => setKind(e.target.value)}>{TRAFFIC.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
          <button className="btn primary small" disabled={busy || !name.trim()} onClick={() => run(async () => { await post('/settings/facility-groups', { name, is_traffic: toTraffic(kind) }); setName(''); setKind('') })}>Add group</button>
        </div>
      </div>

      <div className="card">
        <div className="result-head">
          <h2>Facility labels</h2>
          <span className="muted small">{unassigned} of {st.data.facilities.length} not in a group</span>
          <span className="spacer" />
          <input type="search" placeholder="Filter" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn primary small" disabled={busy || !pending.length}
            onClick={() => run(async () => { await put('/settings/facility-map', { assignments: pending.map(([facility, group_id]) => ({ facility, group_id })) }); setEdits({}) })}>
            Save {pending.length || ''} assignment{pending.length === 1 ? '' : 's'}
          </button>
        </div>
        <div className="scroll-box tall">
          <table className="mini">
            <thead><tr><th>Facility (as typed)</th><th className="num">Accounts</th><th className="num">Outstanding ({units === 'rupees' ? '₹' : units === 'lakh' ? '₹ lakh' : '₹ crore'})</th><th>Group</th></tr></thead>
            <tbody>
              {facilities.map((f) => (
                <tr key={f.facility} className={f.facility in edits ? 'changed-row' : ''}>
                  <td>{f.facility}</td><td className="num">{f.accounts}</td><td className="num">{money(f.outstanding, units)}</td>
                  <td><select value={current(f) ?? ''} onChange={(e) => setEdits({ ...edits, [f.facility]: e.target.value === '' ? null : Number(e.target.value) })} aria-label={`group of ${f.facility}`}>
                    <option value="">— not grouped —</option>{groups.map((g) => <option key={g.group_id} value={g.group_id}>{g.name}</option>)}</select></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}

/* ------------------------------------------------------------------ change log + rules in force */

function Log({ data }) {
  const policyText = (k, v) => (k.startsWith('policy:') && v ? `rate ${pct(v.rate, 2)}, GST ${pct(v.gst, 0)}` : null)
  return (
    <div className="card">
      <h2>Change log</h2>
      {data.log.length ? (
        <table className="mini">
          <thead><tr><th>When</th><th>Rule</th><th>From</th><th>To</th><th>Why</th></tr></thead>
          <tbody>
            {data.log.map((l, i) => (
              <tr key={i}><td>{dateTime(l.changed_at)}</td><td>{l.key.startsWith('policy:') ? `Interest policy ${l.key.slice(7)}` : l.label}</td>
                <td>{policyText(l.key, l.old_value) || l.old_text}</td><td>{policyText(l.key, l.new_value) || l.new_text}</td><td>{l.note || ''}</td></tr>
            ))}
          </tbody>
        </table>
      ) : <p className="muted">Nothing has been changed. Every figure follows Excel’s own rules.</p>}
    </div>
  )
}

function InForce({ data }) {
  return (
    <>
      <div className="card"><h2>Dues: how figures are worked out</h2><ul className="rules">{[...data.assumptions, ...data.other_rules].map((a) => <li key={a}>{a}</li>)}</ul></div>
      <div className="card"><h2>Contract MIS</h2><ul className="rules">{data.mis_rules.map((a) => <li key={a}>{a}</li>)}</ul></div>
      <p className="muted small">“CONFIRM” marks a rule still waiting for the client’s answer; once changed in Settings it reads “changed in Settings”. The same text prints in every export and verification pack.</p>
    </>
  )
}
