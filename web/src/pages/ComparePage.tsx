import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, type Comparison, type Metric, type ReportListItem, type Series } from '../api'
import { LineChart, type ChartSeries } from '../components/LineChart'
import { PageDrawer, type PageRef } from '../components/PageDrawer'
import { change, day, direction, number, yearLabel } from '../lib/format'
import { useApi } from '../lib/useApi'

const MAIN_METRICS: [string, string][] = [
  ['scope1', 'Scope 1'],
  ['scope2_market', 'Scope 2 market-based'],
  ['scope3', 'Scope 3'],
]

// A colour per company that stays the same on every chart; lines also differ in dash.
const STYLE: Record<string, { color: string; dash: string }> = {
  nvidia: { color: '#1b6b4a', dash: '' },
  alphabet: { color: '#b7791f', dash: '' },
  amazon: { color: '#2b4c6f', dash: '8 5' },
  microsoft: { color: '#6b4fa0', dash: '2 4' },
  apple: { color: '#4a5568', dash: '12 4 2 4' },
}

type View = 'log' | 'index'

/** "Alphabet" for "Alphabet (Google)". */
function shortName(s: { company_name: string }): string {
  return s.company_name.split(' (')[0]
}

/** The change from the year before to the latest year, in %. */
function lastChange(s: Series): number | null {
  const [before, last] = s.values.slice(-2)
  if (!before || !last || !before.value_std || last.value_std === null) return null
  return ((last.value_std - before.value_std) / Math.abs(before.value_std)) * 100
}

export function ComparePage() {
  const [params, setParams] = useSearchParams()
  const reports = useApi(api.reports, 'reports')
  const metrics = useApi(api.metrics, 'metrics')
  if (reports.state !== 'ready' || metrics.state !== 'ready') {
    const failed = [reports, metrics].find((r) => r.state === 'error')
    return failed && failed.state === 'error' ? (
      <p className="error">{failed.message}</p>
    ) : (
      <p className="loading">Loading…</p>
    )
  }
  const processed = reports.data.filter((r) => r.kpis > 0)
  const metric = params.get('metric') ?? 'scope1'
  const view: View = params.get('view') === 'index' ? 'index' : 'log'
  const docs = params.get('docs')?.split(',').filter((d) => processed.some((r) => r.doc_id === d)) ??
    processed.map((r) => r.doc_id)
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    next.set(key, value)
    setParams(next, { replace: true })
  }
  return (
    <CompareView
      reports={reports.data}
      processed={processed}
      metrics={metrics.data.filter((m) => m.role === 'kpi')}
      metric={metric}
      view={view}
      docs={docs}
      set={set}
    />
  )
}

function CompareView({
  reports,
  processed,
  metrics,
  metric,
  view,
  docs,
  set,
}: {
  reports: ReportListItem[]
  processed: ReportListItem[]
  metrics: Metric[]
  metric: string
  view: View
  docs: string[]
  set: (key: string, value: string) => void
}) {
  const data = useApi(() => api.compare(metric, docs), `${metric}|${docs.join(',')}`)
  const [page, setPage] = useState<PageRef | null>(null)
  const toggle = (docId: string) => {
    const next = docs.includes(docId) ? docs.filter((d) => d !== docId) : [...docs, docId]
    if (next.length > 0) set('docs', next.join(','))
  }
  const open = (s: Series, year: number) => {
    const v = s.values.find((x) => x.year === year)
    if (v) setPage({ docId: s.doc_id, page: v.page, boxes: v.bbox ? [v.bbox] : [], title: shortName(s) })
  }
  const others = metrics.filter((m) => !MAIN_METRICS.some(([key]) => key === m.key))
  const unprocessed = [...new Set(reports.filter((r) => r.kpis === 0).map((r) => r.company_name))].filter(
    (name) => !processed.some((r) => r.company_name === name),
  )
  return (
    <main className="page">
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-end', gap: 28 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span className="label">Metric</span>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <div role="group" aria-label="Main metrics" className="segmented">
              {MAIN_METRICS.map(([key, label]) => (
                <button key={key} type="button" aria-pressed={metric === key} onClick={() => set('metric', key)}>
                  {label}
                </button>
              ))}
            </div>
            <label className="sr-only" htmlFor="other-metric">
              Other metrics
            </label>
            <select
              id="other-metric"
              className="select"
              value={others.some((m) => m.key === metric) ? metric : ''}
              onChange={(e) => e.target.value && set('metric', e.target.value)}
            >
              <option value="">Other metrics…</option>
              {others.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.name}
                </option>
              ))}
            </select>
          </div>
        </div>
        <fieldset style={{ border: 0, padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: 6 }}>
          <legend className="label" style={{ padding: 0, marginBottom: 6 }}>
            Companies
          </legend>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {processed.map((r) => (
              <label key={r.doc_id} className="toggle">
                <input type="checkbox" checked={docs.includes(r.doc_id)} onChange={() => toggle(r.doc_id)} />
                <span style={{ width: 10, height: 10, background: STYLE[r.company]?.color ?? 'var(--line)' }} />
                {r.company_name} · {yearLabel(r.fiscal_year, r.calendar_year)}
              </label>
            ))}
            {unprocessed.map((name) => (
              <span key={name} className="toggle off" title="In the catalogue, not processed yet">
                {name} · not processed
              </span>
            ))}
          </div>
        </fieldset>
      </div>
      {data.state === 'loading' && <p className="loading">Loading…</p>}
      {data.state === 'error' && <p className="error">{data.message}</p>}
      {data.state === 'ready' && <Results data={data.data} view={view} set={set} open={open} />}
      {page && <PageDrawer at={page} onClose={() => setPage(null)} />}
    </main>
  )
}

function Results({
  data,
  view,
  set,
  open,
}: {
  data: Comparison
  view: View
  set: (key: string, value: string) => void
  open: (s: Series, year: number) => void
}) {
  const withValues = data.series.filter((s) => s.values.some((v) => v.value_std !== null))
  const missing = data.series.filter((s) => !withValues.includes(s))
  const allYears = [...new Set(withValues.flatMap((s) => s.values.map((v) => v.year)))].sort()
  const baseYear = Math.max(...withValues.map((s) => s.values[0].year))
  const chart: ChartSeries[] = withValues.map((s) => {
    const points = s.values.map((v) => ({ year: v.year, value: v.value_std ?? 0 }))
    const last = s.values[s.values.length - 1]
    if (view === 'index') {
      const base = points.find((p) => p.year === baseYear)?.value ?? 0
      const indexed = base ? points.map((p) => ({ year: p.year, value: (p.value / base) * 100 })) : []
      const end = indexed[indexed.length - 1]
      return {
        key: s.doc_id, name: shortName(s), ...STYLE[s.company], points: indexed,
        endLabel: end ? `${Math.round(end.value)} (${yearLabel(end.year, s.calendar_year)})` : '',
      }
    }
    return {
      key: s.doc_id, name: shortName(s), ...STYLE[s.company], points,
      endLabel: last.value_std === 0 ? `0 (${yearLabel(last.year, s.calendar_year)})`
        : `${number(last.value_std ?? 0)} ${data.unit}`,
    }
  })
  const zeroOnLog = view === 'log' && withValues.some((s) => s.values.some((v) => v.value_std === 0))
  const tableYears = allYears.slice(-3)
  return (
    <>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-end', justifyContent: 'space-between', gap: 16 }}>
        <h1 style={{ fontSize: 22, fontWeight: 600 }}>
          {data.name}, {allYears[0]}–{allYears[allYears.length - 1]}
        </h1>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span className="label">View</span>
          <div role="group" aria-label="View" className="segmented">
            <button type="button" aria-pressed={view === 'log'} onClick={() => set('view', 'log')}>
              Values, log scale
            </button>
            <button type="button" aria-pressed={view === 'index'} onClick={() => set('view', 'index')}>
              Change, {baseYear} = 100
            </button>
          </div>
        </div>
      </div>
      <figure className="figure">
        <figcaption className="muted" style={{ fontSize: 13 }}>
          {view === 'log'
            ? `In ${data.unit} on a log scale: each gridline is ten times the one below, so companies far apart in size fit one chart.`
            : `Each company’s value divided by its own ${baseYear} value: how fast it grew or fell, whatever its size.`}
        </figcaption>
        <LineChart
          series={chart}
          scale={view === 'log' ? 'log' : 'linear'}
          years={allYears}
          label={`${data.name} by company and year`}
          onPoint={(key, year) => {
            const s = withValues.find((x) => x.doc_id === key)
            if (s) open(s, year)
          }}
        />
        <span className="muted" style={{ fontSize: 12 }}>
          Values as reported, converted to {data.unit} by code. Select a point to see its cell on the page.
          {zeroOnLog && ' A value of 0 cannot be drawn on a log scale: its line stops the year before.'}
        </span>
      </figure>
      <div className="scroll">
        <table className="table">
          <thead>
            <tr>
              <th scope="col" style={{ width: '18%' }}>Company</th>
              <th scope="col" style={{ width: '24%' }}>Latest period</th>
              {tableYears.map((y) => (
                <th key={y} scope="col" className="right" style={{ width: '14%' }}>
                  {y}
                </th>
              ))}
              <th scope="col" className="right" style={{ width: '12%' }}>Change</th>
            </tr>
          </thead>
          <tbody>
            {withValues.map((s) => {
              const pct = lastChange(s)
              return (
                <tr key={s.doc_id}>
                  <th scope="row" style={{ fontWeight: 500 }}>
                    <Link to={`/reports/${s.doc_id}`}>{shortName(s)}</Link>
                  </th>
                  <td>
                    {yearLabel(s.fiscal_year, s.calendar_year)} · to {day(s.period_end)}
                  </td>
                  {tableYears.map((y) => {
                    const v = s.values.find((x) => x.year === y)
                    return (
                      <td key={y} className="num right">
                        {v ? (
                          <button type="button" className="cellbtn" onClick={() => open(s, y)} title={`As written: ${v.written} ${v.unit ?? ''} · p. ${v.page}`}>
                            {number(v.value_std ?? v.value)}
                          </button>
                        ) : (
                          '—'
                        )}
                      </td>
                    )
                  })}
                  <td className="num right" style={{ color: `var(--${direction(data.metric, pct) || 'muted'})` }}>
                    {change(pct)}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <section aria-label="Read before comparing" className="notes">
        <div>
          <b>Periods differ</b>
          {withValues.map((s) => (
            <span key={s.doc_id}>
              {shortName(s)}: {yearLabel(s.fiscal_year, s.calendar_year)} runs {day(s.period_start)} –{' '}
              {day(s.period_end)}.
            </span>
          ))}
        </div>
        <div>
          <b>Same method only</b>
          <span>Values on the GHG Protocol boundary; a company’s own boundary (such as Alphabet’s ambition-based Scope 3) is left out. Scope 2 is compared market-based unless chosen location-based.</span>
        </div>
        <div>
          <b>As reported</b>
          <span>
            The companies’ own values, read from their tables with page and cell.
            {missing.length > 0 && ` No value for this metric in ${missing.map(shortName).join(', ')}’s report.`}
          </span>
        </div>
      </section>
    </>
  )
}
