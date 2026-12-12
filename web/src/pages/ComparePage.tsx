import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, type Comparison, type Metric, type ReportListItem, type Series } from '../api'
import { LineChart, type ChartSeries } from '../components/LineChart'
import { PageDrawer, type PageRef } from '../components/PageDrawer'
import { changeBetween, day, direction, number, shortName, yearLabel } from '../lib/format'
import { useScope } from '../lib/scope'
import { useApi } from '../lib/useApi'

const MAIN_METRICS: [string, string][] = [
  ['scope1', 'Scope 1'],
  ['scope2_market', 'Scope 2 market-based'],
  ['scope3', 'Scope 3'],
]

// A colour per company that stays the same on every chart; lines also differ in dash.
const STYLE: Record<string, { color: string; dash: string }> = {
  nvidia: { color: '#1b6b4a', dash: '' },
  amazon: { color: '#2b4c6f', dash: '8 5' },
  amd: { color: '#b42318', dash: '' },
  micron: { color: '#6b4fa0', dash: '2 4' },
  equinix: { color: '#b7791f', dash: '12 4 2 4' },
  alphabet: { color: '#4a5568', dash: '' },
}

type View = 'log' | 'index'

/** The change from the year before to the latest year: in points for a share, else in %. */
function lastChange(s: Series, unit: string): [string, number | null] {
  const [before, last] = s.values.slice(-2)
  return changeBetween(before?.value_std ?? null, last?.value_std ?? null, unit)
}

/** A line's name: the company, and its report's year when another report of it is drawn too. */
function seriesName(s: Series, all: Series[]): string {
  const twice = all.some((o) => o.company === s.company && o.doc_id !== s.doc_id)
  return twice ? `${shortName(s)} · ${yearLabel(s.fiscal_year, s.calendar_year)} report` : shortName(s)
}

/** An older report of a company also drawn from a newer report: dotted, so the two differ. */
function older(s: Series, all: Series[]): boolean {
  return all.some((o) => o.company === s.company && o.fiscal_year > s.fiscal_year)
}

/** One metric of the reports ticked in the library, on one chart and in a table. */
export function ComparePage() {
  const [params, setParams] = useSearchParams()
  const scope = useScope()
  if (scope.state === 'loading') return <p className="loading">Loading…</p>
  if (scope.state === 'error') return <p className="error">{scope.message}</p>
  const processed = scope.reports.filter((r) => r.kpis > 0)
  const metric = params.get('metric') ?? 'scope1'
  const view: View = params.get('view') === 'index' ? 'index' : 'log'
  const ticked = scope.docIds.filter((d) => processed.some((r) => r.doc_id === d))
  const docs = ticked.length > 0 ? ticked : processed.map((r) => r.doc_id)
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    next.set(key, value)
    setParams(next, { replace: true })
  }
  return (
    <CompareView
      reports={scope.reports}
      processed={processed}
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
  metric,
  view,
  docs,
  set,
}: {
  reports: ReportListItem[]
  processed: ReportListItem[]
  metric: string
  view: View
  docs: string[]
  set: (key: string, value: string) => void
}) {
  const data = useApi(() => api.compare(metric, docs), `${metric}|${docs.join(',')}`)
  const listed = useApi(() => api.metrics(docs), `metrics|${docs.join(',')}`)
  const metrics: Metric[] = listed.state === 'ready' ? listed.data.filter((m) => m.role === 'kpi') : []
  const coverage = (m: Metric) => `${m.docs_with_values?.length ?? 0} of ${docs.length}`
  const [page, setPage] = useState<PageRef | null>(null)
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
                  {m.name} · {coverage(m)}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span className="label">Companies · tick them in the library</span>
          <ul className="legend">
            {processed
              .filter((r) => docs.includes(r.doc_id))
              .map((r) => (
                <li key={r.doc_id}>
                  <span className="swatch" style={{ background: STYLE[r.company]?.color ?? 'var(--line)' }} />
                  {shortName(r)} · {yearLabel(r.fiscal_year, r.calendar_year)}
                </li>
              ))}
            {docs.length === 1 && processed.length > 1 && <li className="off">tick another report to compare</li>}
            {unprocessed.map((name) => (
              <li key={name} className="off" title="In the catalogue, not processed yet">
                {name} · not processed
              </li>
            ))}
          </ul>
        </div>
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
  const twice = [...new Set(withValues.filter((s) => older(s, withValues)).map(shortName))]
  const chart: ChartSeries[] = withValues.map((s) => {
    const points = s.values.map((v) => ({ year: v.year, value: v.value_std ?? 0 }))
    const last = s.values[s.values.length - 1]
    const style = { ...STYLE[s.company], ...(older(s, withValues) ? { dash: '2 4' } : {}) }
    const name = seriesName(s, withValues)
    if (view === 'index') {
      const base = points.find((p) => p.year === baseYear)?.value ?? 0
      const indexed = base ? points.map((p) => ({ year: p.year, value: (p.value / base) * 100 })) : []
      const end = indexed[indexed.length - 1]
      return {
        key: s.doc_id, name, ...style, points: indexed,
        endLabel: end ? `${Math.round(end.value)} (${yearLabel(end.year, s.calendar_year)})` : '',
      }
    }
    return {
      key: s.doc_id, name, ...style, points,
      endLabel: last.value_std === 0 || last.year < allYears[allYears.length - 1]
        ? `${number(last.value_std ?? 0)} (${yearLabel(last.year, s.calendar_year)})`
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
              const [text, delta] = lastChange(s, data.unit)
              return (
                <tr key={s.doc_id}>
                  <th scope="row" style={{ fontWeight: 500 }}>
                    <Link to={`/reports/${s.doc_id}`}>{seriesName(s, withValues)}</Link>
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
                  <td className="num right" style={{ color: `var(--${direction(data.metric, delta) || 'muted'})` }}>
                    {text}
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
        {twice.length > 0 && (
          <div>
            <b>Two reports of {twice.join(', ')}</b>
            <span>
              A later report can restate earlier years, so the two lines can differ for the same year. Each line is
              as reported in its own report; the older report’s line is dotted.
            </span>
          </div>
        )}
      </section>
    </>
  )
}
