import { useEffect, useState } from 'react'

export async function get(path, params) {
  const qs = new URLSearchParams(
    Object.entries(params || {}).filter(([, v]) => v !== undefined && v !== null && v !== ''),
  ).toString()
  const res = await fetch('/api' + path + (qs ? '?' + qs : ''))
  if (!res.ok) {
    let msg = res.statusText
    try { msg = (await res.json()).detail || msg } catch { /* not json */ }
    throw new Error(msg)
  }
  return res.json()
}

export async function upload(file, note) {
  const body = new FormData()
  body.append('file', file)
  const res = await fetch('/api/imports' + (note ? '?note=' + encodeURIComponent(note) : ''), { method: 'POST', body })
  const json = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(json.detail || res.statusText)
  return json
}

async function send(method, path, body) {
  const res = await fetch('/api' + path, { method, headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined })
  const json = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(json.detail || res.statusText)
  return json
}
export const post = (path, body) => send('POST', path, body)
export const put = (path, body) => send('PUT', path, body)
export const del = (path) => send('DELETE', path)

export function apiUrl(path, params) {
  const qs = new URLSearchParams(
    Object.entries(params || {}).filter(([, v]) => v !== undefined && v !== null && v !== ''),
  ).toString()
  return '/api' + path + (qs ? '?' + qs : '')
}

/** Fetch on mount and whenever path/params change. */
export function useApi(path, params, enabled = true, tick = 0) {
  const key = path + JSON.stringify(params || {}) + '#' + tick
  const [state, setState] = useState({ data: null, loading: true, error: null })
  useEffect(() => {
    if (!enabled || !path) return undefined
    let live = true
    setState((s) => ({ ...s, loading: true, error: null }))
    get(path, params)
      .then((data) => live && setState({ data, loading: false, error: null }))
      .catch((e) => live && setState({ data: null, loading: false, error: e.message }))
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, enabled])
  return state
}
