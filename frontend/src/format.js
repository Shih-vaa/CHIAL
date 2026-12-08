export const UNITS = {
  rupees: { div: 1, label: '₹' },
  lakh: { div: 1e5, label: '₹ lakh' },
  crore: { div: 1e7, label: '₹ crore' },
}

/** Indian digit grouping; amounts scaled to the chosen unit. */
export function money(v, units = 'rupees') {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  const { div } = UNITS[units] || UNITS.rupees
  let x = Number(v) / div
  if (Math.abs(x) < (div === 1 ? 0.5 : 0.005)) x = 0 // no "-0.00"
  return x.toLocaleString('en-IN', {
    minimumFractionDigits: div === 1 ? 0 : 2,
    maximumFractionDigits: div === 1 ? 0 : 2,
  })
}

/** Exact rupees and paise, for reconciliation. */
export function exact(v) {
  if (v === null || v === undefined) return '—'
  if (Math.abs(Number(v)) < 0.005) v = 0 // no "-0.00"
  return Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export const pct = (v, d = 1) => {
  if (v === null || v === undefined) return '—'
  const x = Number(v) * 100
  return Math.abs(x) >= 1000 ? (x < 0 ? '< -999%' : '> 999%') : x.toFixed(d) + '%'
}
export const intf = (v) => (v === null || v === undefined ? '—' : Number(v).toLocaleString('en-IN'))

export function date(s) {
  if (!s) return '—'
  const d = new Date(String(s).slice(0, 10) + 'T00:00:00')
  return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })
}

export function dateTime(s) {
  if (!s) return '—'
  return new Date(s).toLocaleString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export const DEFAULT_CUTOFFS = [180, 365, 730, 1095]

/** Headings for the six age buckets: Excel's familiar wording for the default cut-offs, day ranges once the client has changed them. */
export function ageingLabels(cutoffs = DEFAULT_CUTOFFS, short = false) {
  const same = cutoffs.length === 4 && cutoffs.every((c, i) => c === DEFAULT_CUTOFFS[i])
  if (same) return short ? ['Not due', '< 6 months', '6 mo – 1 yr', '1 – 2 yrs', '2 – 3 yrs', '3 yrs +'] : ['Not due', '< 6 months', '6 months – 1 year', '1 – 2 years', '2 – 3 years', '3 years +']
  const [a, b, c, d] = cutoffs.map((x) => Number(x).toLocaleString('en-IN'))
  return ['Not due', `Up to ${a} days`, `${a} – ${b} days`, `${b} – ${c} days`, `${c} – ${d} days`, `Over ${d} days`]
}
