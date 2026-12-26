import { Link } from 'react-router'
import { api, type ReportListItem, type Series } from '../api'
import { changeBetween, day, direction, kpiChange, number, shortName, yearLabel } from '../lib/format'
import { keyKpis } from '../lib/metrics'
import { useApi } from '../lib/useApi'
import { Flagged } from './Flagged'

/** Beside a conversation with one report: what the report is, its key figures, and the yearly
 * values of the metric asked about last (Scope 1 until then). */
export function ContextPanel({ report: r, metric }: { report: ReportListItem; metric: string }) {
  const detail = useApi(() => api.report(r.doc_id), r.doc_id)
  const compared = useApi(() => api.compare(metric, [r.doc_id]), `${metric}|${r.doc_id}`)
  const kpis = detail.state === 'ready' ? keyKpis(detail.data.kpis_latest, 4) : []
  const series = compared.state === 'ready' ? compared.data.series[0] : undefined
  const standards =
    detail.state === 'ready'
      ? [...detail.data.standards].sort((a, b) => b.mentions - a.mentions).slice(0, 5).map((e) => e.name)
      : []
  return (
    <aside className="context" aria-label="The report in scope">
      <section className="ctxcard">
        <span className="label">In scope</span>
        <h2>
          {shortName(r)} <span className="num">{yearLabel(r.fiscal_year)}</span>
        </h2>
        <p>{r.report_title}</p>
        <p className="muted">
          {day(r.period_start)} – {day(r.period_end)}
        </p>
        <p className="ctxmeta">
          {r.coverage.map((c) => (
            <span key={c} className={`esg ${c}`}>
              {c}
            </span>
          ))}
          {r.pages && <span className="muted">{r.pages} pages</span>}
        </p>
        {standards.length > 0 && (
          <p className="ctxstandards">
            <span className="muted">Standards named: </span>
            {standards.join(', ')}
          </p>
        )}
        <Link to={`/reports/${r.doc_id}`}>Open the report →</Link>
      </section>
      {kpis.length > 0 && (
        <section className="ctxkpis" aria-label="Key figures">
          <span className="label">Key figures · {yearLabel(kpis[0].year)}</span>
          <dl>
            {kpis.map((k) => {
              const [text, delta] = kpiChange(k)
              return (
                <div key={k.metric}>
                  <dt>{k.name}</dt>
                  <dd>
                    <span className="num">{k.written}</span> <span className="muted">{k.unit}</span>
                    <Flagged warnings={k.warnings} />
                    <span className="num" style={{ color: `var(--${direction(k.metric, delta) || 'muted'})` }}>
                      {text}
                    </span>
                  </dd>
                </div>
              )
            })}
          </dl>
        </section>
      )}
      {series && compared.state === 'ready' && series.values.length >= 2 && (
        <Sparkline series={series} name={compared.data.name} unit={compared.data.unit} metric={metric} />
      )}
    </aside>
  )
}

const W = 260
const H = 64

function Sparkline({ series: s, name, unit, metric }: { series: Series; name: string; unit: string; metric: string }) {
  const values = s.values.filter((v) => v.value_std !== null)
  const ys = values.map((v) => v.value_std as number)
  const [lo, hi] = [Math.min(...ys), Math.max(...ys)]
  const x = (i: number) => 4 + (i / Math.max(values.length - 1, 1)) * (W - 8)
  const y = (v: number) => (hi === lo ? H / 2 : 6 + (1 - (v - lo) / (hi - lo)) * (H - 12))
  const first = values[0]
  const last = values[values.length - 1]
  const [since, delta] = changeBetween(first.value_std, last.value_std, unit)
  return (
    <section className="ctxspark" aria-label={`${name} over the years`}>
      <span className="label">{name}</span>
      <svg width="100%" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${name}, ${first.year}–${last.year}`}>
        <polyline
          fill="none"
          stroke="var(--accent)"
          strokeWidth="2"
          points={values.map((v, i) => `${x(i)},${y(v.value_std as number)}`).join(' ')}
        />
        {values.map((v, i) => (
          <circle key={v.year} cx={x(i)} cy={y(v.value_std as number)} r="2.5" fill="var(--accent)" />
        ))}
      </svg>
      <span className="sparkaxis num">
        <span>{first.year}</span>
        <span>{last.year}</span>
      </span>
      <p>
        <span className="num">{number(last.value_std ?? 0)}</span> {unit} in {last.year}
        {delta !== null && (
          <>
            {', '}
            <span className="num" style={{ color: `var(--${direction(metric, delta) || 'muted'})` }}>
              {since}
            </span>{' '}
            since {first.year}
          </>
        )}
      </p>
      <Link to={`/compare?metric=${metric}`}>See it on the Compare chart →</Link>
    </section>
  )
}
