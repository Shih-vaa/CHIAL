import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiUrl, upload } from '../api.js'
import { useApp } from '../context.jsx'
import { date, dateTime, intf } from '../format.js'

export default function Imports() {
  const { batches, batchId, setBatchId, reload, snapshots, setSnapshotId } = useApp()
  const file = useRef(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)

  const submit = async (e) => {
    e.preventDefault()
    const f = file.current?.files?.[0]
    if (!f) { setError('Choose the Outstanding Dues workbook (.xlsx) first.'); return }
    setBusy(true); setError(null); setResult(null)
    try {
      const r = await upload(f, note)
      setResult(r)
      await reload()
      if (r.kind === 'contracts') setSnapshotId(r.snapshots[0].snapshot_id)
      else setBatchId(r.batch_id)
      file.current.value = ''
      setNote('')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page">
      <h1>Imports</h1>
      <p className="muted">Upload the Outstanding Dues workbook or the Commercial MIS contract workbook. Each upload becomes a new import; earlier ones are kept so months can be compared. Hidden sheets are ignored. Nothing in Excel is changed.</p>

      <form className="card upload" onSubmit={submit}>
        <h2>Upload a workbook</h2>
        <p className="muted">Either workbook: the Outstanding Dues workbook, or the Revenue Contract Details (Commercial MIS) workbook. The app recognises which one it is.</p>
        <input ref={file} type="file" accept=".xlsx" disabled={busy} />
        <input type="text" placeholder="Note (optional), e.g. “Sept 2026 file”" value={note} onChange={(e) => setNote(e.target.value)} disabled={busy} />
        <button className="btn primary" disabled={busy}>{busy ? 'Importing… about 15 seconds' : 'Upload and import'}</button>
        {error && <div className="notice error">{error}</div>}
        {result && (
          <div className="notice ok">
            {result.kind === 'contracts' ? (
              <>Imported as #{result.batch_id}: {result.snapshots.length} MIS sheets ({result.snapshots.map((x) => `${x.sheet}: ${x.contracts} contracts`).join('; ')}), {intf(result.lines)} space lines.
                {' '}{intf(result.issues)} items recorded for review. <Link to="/mis/contracts">Open the Contract MIS</Link>.</>
            ) : (
              <>Imported as #{result.batch_id}: {intf(result.ledgers)} ledgers, {intf(result.lines)} bill lines, {intf(result.parties)} parties, {intf(result.invoices)} invoices.
                {' '}Excel was computed as on {date(result.as_on_excel)}. {intf(result.issues)} items recorded for review.</>
            )}
          </div>
        )}
      </form>

      <h2>Import history</h2>
      <div className="table-card">
        <div className="table-scroll">
          <table className="grid">
            <thead><tr><th>#</th><th>Kind</th><th>File</th><th>Computed as on</th><th>Imported</th><th className="num">Lines</th><th className="num">To review</th><th>Note</th><th /></tr></thead>
            <tbody>
              {(batches || []).map((b) => (
                <tr key={b.batch_id} className={b.kind === 'dues' && b.batch_id === batchId ? 'open-row' : ''}>
                  <td>{b.batch_id}</td><td>{b.kind === 'dues' ? 'Dues' : 'Contract MIS'}</td><td>{b.source_file}</td><td>{b.kind === 'contracts' ? (b.as_on_excel ? `MIS to ${date(b.as_on_excel).slice(3)}` : '—') : date(b.as_on_excel)}</td><td>{dateTime(b.imported_at)}</td>
                  <td className="num">{intf(b.lines)}</td><td className="num">{intf(b.open_issues)}</td><td>{b.note || ''}</td>
                  <td><div className="actions">
                    {b.kind === 'contracts'
                      ? <Link className="btn small" to="/mis/contracts" onClick={() => { const sn = (snapshots || []).find((x) => x.batch_id === b.batch_id); if (sn) setSnapshotId(sn.snapshot_id) }}>Open MIS</Link>
                      : b.batch_id === batchId ? <span className="badge match">In use</span> : <button className="btn small" onClick={() => setBatchId(b.batch_id)}>Use this</button>}
                    <a className="btn small" href={apiUrl(`/batches/${b.batch_id}/export/verification.xlsx`)}>Verification pack</a>
                  </div></td>
                </tr>
              ))}
              {batches && !batches.length && <tr><td colSpan={9} className="empty">No imports yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
      <p className="muted">The verification pack is one workbook for the client: the app’s figures beside Excel’s, every difference with its cause, every hard-coded or manual item, and the rules applied.</p>
    </div>
  )
}
