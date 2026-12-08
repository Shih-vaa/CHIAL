import { useMemo, useState } from 'react'
import { flexRender, getCoreRowModel, getFilteredRowModel, getSortedRowModel, useReactTable } from '@tanstack/react-table'
import { useApp } from './context.jsx'
import { date, exact, intf, money, pct } from './format.js'

export function renderValue(v, meta, units) {
  const kind = meta?.kind || 'text'
  if (v === null || v === undefined || v === '') return <span className="muted">—</span>
  switch (kind) {
    case 'money': return money(v, units)
    case 'exact': return exact(v)
    case 'int': return intf(v)
    case 'number': return Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 })
    case 'pct': return pct(v, meta?.digits ?? 1)
    case 'date': return date(v)
    case 'status': return <span className={`badge ${String(v).toLowerCase().replace(/[^a-z]+/g, '-')}`}>{v}</span>
    default: return String(v)
  }
}

const isNum = (meta) => ['money', 'exact', 'int', 'pct', 'number'].includes(meta?.kind)

function toCsv(table, columns) {
  const cols = columns.filter((c) => c.accessorKey)
  const esc = (x) => `"${String(x ?? '').replace(/"/g, '""')}"`
  const head = cols.map((c) => esc(typeof c.header === 'string' ? c.header : c.accessorKey)).join(',')
  const rows = table.getRowModel().rows.map((r) => cols.map((c) => esc(r.original[c.accessorKey])).join(','))
  return [head, ...rows].join('\n')
}

/**
 * Sortable, searchable grid (TanStack Table v8) with an optional totals row and CSV export.
 * columns: TanStack column defs; set `meta: { kind: 'money' | 'exact' | 'int' | 'pct' | 'date' | 'status' | 'text' }`.
 */
export default function DataTable({ columns, data, totals, initialSort, csvName, onRowClick, rowClass, placeholder = 'Search…', toolbar, stickyFirst = true, maxHeight }) {
  const { units } = useApp()
  const [sorting, setSorting] = useState(initialSort || [])
  const [filter, setFilter] = useState('')

  const cols = useMemo(
    () => columns.map((c) => ({ ...c, cell: c.cell || ((info) => renderValue(info.getValue(), c.meta, units)) })),
    [columns, units],
  )
  const table = useReactTable({
    data,
    columns: cols,
    state: { sorting, globalFilter: filter },
    onSortingChange: setSorting,
    onGlobalFilterChange: setFilter,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    globalFilterFn: 'includesString',
    sortUndefined: 'last',
  })

  const download = () => {
    const blob = new Blob([toCsv(table, columns)], { type: 'text/csv;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = (csvName || 'export') + '.csv'
    a.click()
    URL.revokeObjectURL(a.href)
  }

  const rows = table.getRowModel().rows
  return (
    <div className="table-card">
      <div className="table-toolbar">
        <input className="search" type="search" placeholder={placeholder} value={filter} onChange={(e) => setFilter(e.target.value)} />
        <span className="muted count">{rows.length} of {data.length} rows</span>
        <div className="spacer" />
        {toolbar}
        <button className="btn" onClick={download}>Export CSV</button>
      </div>
      <div className="table-scroll" style={maxHeight ? { maxHeight } : undefined}>
        <table className={stickyFirst ? 'grid sticky-first' : 'grid'}>
          <thead>
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id}>
                {hg.headers.map((h) => {
                  const dir = h.column.getIsSorted()
                  return (
                    <th key={h.id} className={isNum(h.column.columnDef.meta) ? 'num' : ''} onClick={h.column.getToggleSortingHandler()} aria-sort={dir ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}>
                      {flexRender(h.column.columnDef.header, h.getContext())}
                      <span className="sort">{dir === 'asc' ? ' ▲' : dir === 'desc' ? ' ▼' : ''}</span>
                    </th>
                  )
                })}
              </tr>
            ))}
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className={[rowClass ? rowClass(r.original) : '', onRowClick ? 'clickable' : ''].join(' ')} onClick={onRowClick ? () => onRowClick(r.original) : undefined}>
                {r.getVisibleCells().map((c) => (
                  <td key={c.id} className={isNum(c.column.columnDef.meta) ? 'num' : c.column.columnDef.meta?.wrap ? 'wrap' : 'txt'}
                    title={typeof c.getValue() === 'string' ? c.getValue() : undefined}>
                    {flexRender(c.column.columnDef.cell, c.getContext())}
                  </td>
                ))}
              </tr>
            ))}
            {!rows.length && (
              <tr><td className="empty" colSpan={cols.length}>Nothing to show.</td></tr>
            )}
          </tbody>
          {totals && (
            <tfoot>
              <tr>
                {table.getAllLeafColumns().map((c, i) => {
                  const id = c.id
                  const v = totals[id]
                  return (
                    <td key={id} className={isNum(c.columnDef.meta) ? 'num' : ''}>
                      {i === 0 && v === undefined ? 'Total' : v === undefined ? '' : renderValue(v, c.columnDef.meta, units)}
                    </td>
                  )
                })}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </div>
  )
}

export const sumBy = (rows, keys) => Object.fromEntries(keys.map((k) => [k, rows.reduce((s, r) => s + (Number(r[k]) || 0), 0)]))
