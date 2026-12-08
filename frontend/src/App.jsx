import { NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useApp } from './context.jsx'
import { date } from './format.js'
import Dashboard from './pages/Dashboard.jsx'
import Reports, { REPORTS } from './pages/Reports.jsx'
import Account from './pages/Account.jsx'
import Imports from './pages/Imports.jsx'
import Settings from './pages/Settings.jsx'
import Mis, { MIS_TABS } from './pages/Mis.jsx'
import MisContract from './pages/MisContract.jsx'
import Builder from './pages/Builder.jsx'

function ControlBar() {
  const { duesBatches: batches, batch, batchId, setBatchId, asOn, setAsOn, units, setUnits } = useApp()
  const path = useLocation().pathname
  const onMis = path.startsWith('/mis')
  const onBuilder = path.startsWith('/builder')
  if (!batches || onMis || onBuilder) return onMis || onBuilder ? <header className="controls"><span className="muted">{onMis ? 'Contract MIS: choose the sheet and date on the page below.' : 'Report builder: choose the data on the page below.'}</span><div className="spacer" /><label>Amounts in<select value={units} onChange={(e) => setUnits(e.target.value)}><option value="rupees">Rupees</option><option value="lakh">₹ lakh</option><option value="crore">₹ crore</option></select></label></header> : null
  const moved = batch && asOn && batch.as_on_excel && asOn !== batch.as_on_excel
  return (
    <header className="controls">
      <label>
        Import
        <select value={batchId || ''} onChange={(e) => setBatchId(Number(e.target.value))}>
          {batches.map((b) => (
            <option key={b.batch_id} value={b.batch_id}>#{b.batch_id} · {b.source_file.replace(/\.xlsx$/i, '').slice(0, 42)}</option>
          ))}
        </select>
      </label>
      <label>
        As on
        <input type="date" value={asOn} onChange={(e) => setAsOn(e.target.value)} />
      </label>
      {moved && <button className="btn small" onClick={() => setAsOn(batch.as_on_excel)}>Back to Excel date ({date(batch.as_on_excel)})</button>}
      <div className="spacer" />
      <label>
        Amounts in
        <select value={units} onChange={(e) => setUnits(e.target.value)}>
          <option value="rupees">Rupees</option>
          <option value="lakh">₹ lakh</option>
          <option value="crore">₹ crore</option>
        </select>
      </label>
    </header>
  )
}

export default function App() {
  const { batches, duesBatches, error } = useApp()
  const onMis = useLocation().pathname.startsWith('/mis')
  return (
    <div className="shell">
      <nav className="side">
        <div className="brand">
          <strong>CHIAL</strong>
          <span>Commercial Reports</span>
        </div>
        <NavLink to="/dashboard">Dashboard</NavLink>
        <NavLink to="/builder">Report builder</NavLink>
        <div className="nav-group">Reports</div>
        {REPORTS.map((r) => (
          <NavLink key={r.key} to={`/reports/${r.key}`} className="sub">{r.title}</NavLink>
        ))}
        <div className="nav-group">Contract MIS</div>
        {MIS_TABS.map((t) => (
          <NavLink key={t.key} to={`/mis/${t.key}`} className="sub">{t.title}</NavLink>
        ))}
        <NavLink to="/imports">Imports</NavLink>
        <NavLink to="/settings">Settings</NavLink>
      </nav>
      <div className="main">
        <ControlBar />
        <main>
          {error && <div className="notice error">Cannot reach the API: {error}. Start it with <code>uvicorn chial_app.api.main:app</code>.</div>}
          {duesBatches && !duesBatches.length && !onMis && (
            <div className="notice">No dues workbook imported yet. <NavLink to="/imports">Upload the Outstanding Dues workbook</NavLink> to begin.</div>
          )}
          <Routes>
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/reports" element={<Navigate to="/reports/total-outstanding" replace />} />
            <Route path="/reports/:name" element={<Reports />} />
            <Route path="/accounts/:id" element={<Account />} />
            <Route path="/builder" element={<Builder />} />
            <Route path="/mis" element={<Navigate to="/mis/contracts" replace />} />
            <Route path="/mis/contract/:cid" element={<MisContract />} />
            <Route path="/mis/:tab" element={<Mis />} />
            <Route path="/imports" element={<Imports />} />
            <Route path="/settings" element={<Settings />} />
          </Routes>
        </main>
      </div>
    </div>
  )
}
