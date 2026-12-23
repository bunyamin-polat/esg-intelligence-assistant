import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, type Job, type Rates, type ReportListItem } from '../api'
import { day, estimate, yearLabel } from '../lib/format'
import { forgetRates, useRates } from '../lib/rates'
import { useScope } from '../lib/scope'
import { useApi } from '../lib/useApi'

const WAITING: Job['state'][] = ['queued', 'running']

/** The catalogue by company: what is ready, and the reports to add. Adding a report puts it in
 * line: one not on disk yet is downloaded from its company's site, then built on this computer,
 * one report at a time. */
export function ReportsPage({ pollMs = 3000 }: { pollMs?: number }) {
  const scope = useScope()
  const status = useApi(api.status, 'status')
  const rates = useRates()
  const { jobs, refresh } = useJobs(pollMs, scope.reload)
  const [error, setError] = useState('')
  if (scope.state === 'loading') return <p className="loading">Loading the catalogue…</p>
  if (scope.state === 'error') return <p className="error">{scope.message}</p>
  const canAdd = status.state === 'ready' && status.data.key
  const jobOf = new Map(jobs.map((j) => [j.doc_id, j]))
  const waiting = (r: ReportListItem) => WAITING.includes(jobOf.get(r.doc_id)?.state ?? 'done')
  const ready = scope.reports.filter(isProcessed).length

  const add = async (docIds: string[]) => {
    setError('')
    try {
      for (const docId of docIds) await api.process(docId)
    } catch (e) {
      setError((e as Error).message)
    }
    refresh()
  }
  const cancel = async (docId: string) => {
    setError('')
    await api.cancel(docId).catch((e: Error) => setError(e.message))
    refresh()
  }

  return (
    <main className="page">
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 16, flexWrap: 'wrap' }}>
        <h1 style={{ fontSize: 26, fontWeight: 600 }}>Reports</h1>
        <span className="muted">
          {ready} of {scope.reports.length} ready
        </span>
      </div>
      {status.state === 'ready' && !status.data.key && (
        <p className="notice" role="alert">
          Adding a report needs an OpenRouter key: set OPENROUTER_API_KEY in the .env file of the project (see the
          README).
        </p>
      )}
      {ready === 0 && canAdd && (
        <p className="muted">
          Pick the reports to build. A report not on this computer yet is downloaded from its company’s site, then
          built here, one at a time: about 3–8 s and $0.002–0.006 a page on your OpenRouter key.
        </p>
      )}
      {error && <p className="error">{error}</p>}
      <div className="scroll">
        <table className="table catalogue">
          <thead>
            <tr>
              <th scope="col" style={{ width: '34%' }}>Report</th>
              <th scope="col" style={{ width: '24%' }}>Period</th>
              <th scope="col" style={{ width: '10%' }}>Covers</th>
              <th scope="col" style={{ width: '32%' }}>Status</th>
            </tr>
          </thead>
          {byCompany(scope.reports).map(([name, reports]) => {
            const toAdd = reports.filter((r) => !isProcessed(r) && !waiting(r))
            return (
              <tbody key={name}>
                <tr className="company">
                  <th scope="rowgroup" colSpan={3}>
                    {name} <span className="muted">{reports.filter(isProcessed).length} of {reports.length} ready</span>
                  </th>
                  <td>
                    {toAdd.length > 0 && (
                      <span className="adding">
                        <button className="btn small" disabled={!canAdd} onClick={() => add(toAdd.map((r) => r.doc_id))}>
                          Add all ({toAdd.length})
                        </button>
                        <span className="muted">{estimate(toAdd.map((r) => r.pages), rates)}</span>
                      </span>
                    )}
                  </td>
                </tr>
                {reports.map((r) => (
                  <tr key={r.doc_id}>
                    <th scope="row" style={{ fontWeight: 500 }}>
                      {isProcessed(r) ? <Link to={`/reports/${r.doc_id}`}>{r.report_title}</Link> : r.report_title}
                    </th>
                    <td>
                      {yearLabel(r.fiscal_year)} · {day(r.period_start)} – {day(r.period_end)}
                    </td>
                    <td>
                      <span style={{ display: 'inline-flex', gap: 4 }}>
                        {r.coverage.map((c) => (
                          <span key={c} className={`esg ${c}`}>{c}</span>
                        ))}
                      </span>
                    </td>
                    <td>
                      <ReportStatus
                        report={r}
                        job={jobOf.get(r.doc_id)}
                        canAdd={canAdd}
                        rates={rates}
                        add={() => add([r.doc_id])}
                        cancel={() => cancel(r.doc_id)}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            )
          })}
        </table>
      </div>
    </main>
  )
}

/** A report's state: ready with what was built, being built, waiting in line, or to add. */
function ReportStatus(props: {
  report: ReportListItem
  job?: Job
  canAdd: boolean
  rates: Rates
  add: () => void
  cancel: () => void
}) {
  const { report: r, job, canAdd } = props
  if (job?.state === 'running') {
    const running = job.stages.filter((s) => s.state === 'running').map((s) => s.name)
    return <span>Building · {running.join(', ') || 'starting'}</span>
  }
  if (job?.state === 'queued') {
    return (
      <span className="adding">
        <span>Queued</span>
        <button className="btn small" onClick={props.cancel}>
          Cancel
        </button>
      </span>
    )
  }
  if (isProcessed(r)) {
    return (
      <span className="muted" title={r.kpi_note ?? undefined}>
        {built(r)}
      </span>
    )
  }
  return (
    <span className="adding">
      {job?.state === 'failed' && <span className="error">Failed: {job.error}</span>}
      <button className="btn small" disabled={!canAdd} onClick={props.add}>
        Add
      </button>
      <span className="muted">{estimate([r.pages], props.rates)}</span>
    </span>
  )
}

/** The builds, asked for again every `pollMs` while one waits or runs. When a build ends, the
 * catalogue is loaded again, so its report shows as ready here and in the library. */
function useJobs(pollMs: number, reload: () => void) {
  const [jobs, setJobs] = useState<Job[]>([])
  const [tick, setTick] = useState(0)
  const ended = useRef<number | null>(null)
  useEffect(() => {
    let live = true
    api
      .jobs()
      .then((next) => {
        if (!live) return
        const count = next.filter((j) => !WAITING.includes(j.state)).length
        if (ended.current !== null && count > ended.current) {
          forgetRates() // a build ended: the next estimate counts it
          reload()
        }
        ended.current = count
        setJobs(next)
      })
      .catch(() => {}) // the builds are a hint; the catalogue still shows
    return () => {
      live = false
    }
  }, [tick, reload])
  const waiting = jobs.some((j) => WAITING.includes(j.state))
  useEffect(() => {
    if (!waiting) return
    const timer = setTimeout(() => setTick((t) => t + 1), pollMs)
    return () => clearTimeout(timer)
  }, [waiting, tick, pollMs])
  const refresh = useCallback(() => setTick((t) => t + 1), [])
  return { jobs, refresh }
}

/** The reports under their company, companies by name, each company's newest report first. */
function byCompany(reports: ReportListItem[]): [string, ReportListItem[]][] {
  const groups = new Map<string, ReportListItem[]>()
  for (const r of [...reports].sort((a, b) => b.fiscal_year - a.fiscal_year)) {
    groups.set(r.company_name, [...(groups.get(r.company_name) ?? []), r])
  }
  return [...groups].sort(([a], [b]) => a.localeCompare(b))
}

const isProcessed = (r: ReportListItem) => r.indexed || r.kpis > 0

/** What the pipeline built for a report: "63 KPIs · 168 entities · summary". */
function built(r: ReportListItem): string {
  const kpis = r.kpis > 0 ? `${r.kpis} KPIs` : 'No KPIs'
  return `${kpis} · ${r.entities} entities${r.has_summary ? ' · summary' : ''}`
}
