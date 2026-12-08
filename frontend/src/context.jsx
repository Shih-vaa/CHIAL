import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { get } from './api.js'
import { DEFAULT_CUTOFFS } from './format.js'

const Ctx = createContext(null)
export const useApp = () => useContext(Ctx)

const stored = (k, d) => {
  try { return localStorage.getItem(k) ?? d } catch { return d }
}
const store = (k, v) => {
  try { localStorage.setItem(k, v) } catch { /* private mode */ }
}

export function AppProvider({ children }) {
  const [batches, setBatches] = useState(null)
  const [snapshots, setSnapshots] = useState(null)
  const [error, setError] = useState(null)
  const [batchId, setBatchIdState] = useState(Number(stored('batchId', '')) || null)
  const [snapshotId, setSnapshotIdState] = useState(Number(stored('snapshotId', '')) || null)
  const [asOn, setAsOn] = useState('')
  const [misAsOn, setMisAsOn] = useState('')
  const [units, setUnitsState] = useState(stored('units', 'lakh'))
  const [priorTds, setPriorTds] = useState(true)
  const [settings, setSettings] = useState(null)   // the rules in force (Settings page); null until loaded

  const reload = useCallback(
    () => Promise.all([get('/batches'), get('/mis/snapshots')])
      .then(([b, s]) => { setBatches(b); setSnapshots(s); setError(null); return b })
      .catch((e) => setError(e.message)),
    [],
  )
  useEffect(() => { reload() }, [reload])

  const reloadSettings = useCallback(
    () => get('/settings/values').then((v) => { setSettings(v); return v }).catch(() => null),
    [],
  )
  useEffect(() => { reloadSettings() }, [reloadSettings])
  // the "count prior-year TDS" box on the reports starts from the rule in Settings; changing the rule resets it
  useEffect(() => { if (settings) setPriorTds(!!settings['tds.prior_in_outstanding']) }, [settings?.['tds.prior_in_outstanding']]) // eslint-disable-line react-hooks/exhaustive-deps
  const expiryDays = Number(settings?.['alerts.expiry_warning_days'] ?? 90)
  const cutoffs = settings?.['ageing.cutoffs'] ?? DEFAULT_CUTOFFS

  // the top-bar import selector is for the dues workbook only; contract sheets have their own selector on the MIS pages
  const duesBatches = batches ? batches.filter((b) => b.kind === 'dues') : null
  const batch = duesBatches?.find((b) => b.batch_id === batchId) || null
  const snapshot = snapshots?.find((s) => s.snapshot_id === snapshotId) || null

  useEffect(() => {
    if (duesBatches && duesBatches.length && !duesBatches.some((b) => b.batch_id === batchId)) setBatchIdState(duesBatches[0].batch_id)
  }, [batches, batchId]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (snapshots && snapshots.length && !snapshots.some((s) => s.snapshot_id === snapshotId)) setSnapshotIdState(snapshots[0].snapshot_id)
  }, [snapshots, snapshotId])

  // the as-on date follows the dues import (the date its Excel file was computed for) until the user changes it
  useEffect(() => {
    if (batch) setAsOn(batch.as_on_excel || new Date().toISOString().slice(0, 10))
  }, [batchId, batch?.as_on_excel]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setMisAsOn('') }, [snapshotId])

  const setBatchId = (id) => { store('batchId', id); setBatchIdState(id) }
  const setSnapshotId = (id) => { store('snapshotId', id); setSnapshotIdState(id) }
  const setUnits = (u) => { store('units', u); setUnitsState(u) }

  return (
    <Ctx.Provider value={{
      batches, duesBatches, batch, batchId, setBatchId, asOn, setAsOn, units, setUnits, priorTds, setPriorTds, reload, error,
      settings, reloadSettings, expiryDays, cutoffs,
      snapshots, snapshot, snapshotId, setSnapshotId, misAsOn, setMisAsOn,
    }}>
      {children}
    </Ctx.Provider>
  )
}
