export const monthLabel = (d) => (d ? new Date(String(d).slice(0, 10) + 'T00:00:00').toLocaleDateString('en-GB', { month: 'short', year: 'numeric' }) : '—')
export const snapLabel = (s) => `${monthLabel(s.mis_month)} · ${s.sheet} (${s.kind === 'DETAIL' ? 'detailed' : 'summary'})`
