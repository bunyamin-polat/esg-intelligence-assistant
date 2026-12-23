import { useEffect, useState, type DragEvent, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, type Coverage, type Inspection, type Job, type ReportListItem, type UploadDetails } from '../api'
import { shortName, yearLabel } from '../lib/format'
import { useScope } from '../lib/scope'

// What each build stage does, in the reader's words.
const STAGES: Record<string, string> = {
  parse: 'Read the layout and tables of every page',
  clean: 'Clean the text',
  kpi: 'Read the KPI tables',
  index: 'Index the text for questions',
  entities: 'Find standards, organizations and places',
  summarize: 'Summarize each topic and collect the targets',
  build_db: 'Add it to the library',
}

const TYPES: [UploadDetails['report_type'], string][] = [
  ['sustainability', 'Sustainability report'],
  ['environmental', 'Environmental report'],
  ['corporate_responsibility', 'Corporate responsibility report'],
]

/** Add a report: upload its PDF, confirm what it is, and follow it being built. A catalogued
 * report not processed yet is built from here too (`?process=<doc_id>`). The report being
 * built is in the URL (`?job=<doc_id>`), so the page can be left and opened again. */
export function UploadPage({ pollMs = 2000 }: { pollMs?: number }) {
  const [params, setParams] = useSearchParams()
  const scope = useScope()
  const [seen, setSeen] = useState<Inspection | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const job = params.get('job')
  const process = scope.reports.find((r) => r.doc_id === params.get('process'))

  const read = async (file: File) => {
    setError('')
    setBusy(`Reading ${file.name}…`)
    try {
      setSeen(await api.upload(file))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy('')
    }
  }
  const started = (j: Job) => {
    setSeen(null)
    setParams({ job: j.doc_id })
    scope.reload() // the library lists the report while it is built
  }
  const build = async (run: () => Promise<Job>) => {
    setError('')
    try {
      started(await run())
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const duplicate = seen?.duplicate
  let body
  if (job) body = <Progress docId={job} pollMs={pollMs} />
  else if (process) body = <ProcessOne report={process} build={() => build(() => api.process(process.doc_id))} />
  else if (duplicate) body = <Duplicate report={duplicate} build={() => build(() => api.process(duplicate.doc_id))} />
  else if (seen) body = <Confirm seen={seen} cancel={() => setSeen(null)} add={(d) => build(() => api.addUpload(seen.upload_id, d))} />
  else body = <Drop read={read} busy={busy} />
  return (
    <main className="page" style={{ maxWidth: 880 }}>
      <h1 style={{ fontSize: 24, fontWeight: 600 }}>Add a report</h1>
      {error && (
        <p className="error" role="alert" style={{ padding: 0 }}>
          {error}
        </p>
      )}
      {body}
    </main>
  )
}

function Drop({ read, busy }: { read: (file: File) => void; busy: string }) {
  const [over, setOver] = useState(false)
  const drop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    const file = e.dataTransfer.files[0]
    if (file) read(file)
  }
  return (
    <>
      <label
        className={`dropzone${over ? ' over' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setOver(true)
        }}
        onDragLeave={() => setOver(false)}
        onDrop={drop}
      >
        <input
          type="file"
          accept="application/pdf,.pdf"
          className="sr-only"
          disabled={!!busy}
          onChange={(e) => e.target.files?.[0] && read(e.target.files[0])}
        />
        <b>{busy || 'Drop a report’s PDF here, or choose a file'}</b>
        <span className="muted">An ESG, sustainability or environmental report, up to 150 MB</span>
      </label>
      <p className="muted" style={{ fontSize: 13 }}>
        The app first checks whether the report is already in the library, then reads its cover to suggest what it
        is. Building it takes {duration(40)} for a 40-page report and sends its text to the language and embedding
        models the app uses.
      </p>
    </>
  )
}

function Duplicate({ report: r, build }: { report: ReportListItem; build: () => void }) {
  const processed = r.indexed || r.kpis > 0
  return (
    <section className="notice" aria-label="Already in the library">
      <p>
        <b>This report is already in the library:</b> {r.company_name} · {r.report_title} (
        {yearLabel(r.fiscal_year)}).
      </p>
      {processed ? (
        <Link className="btn primary" to={`/reports/${r.doc_id}`}>
          Open it
        </Link>
      ) : (
        <>
          <p className="muted">
            It is in the catalogue but not processed yet. Building it takes {r.pages ? duration(r.pages) : 'a few minutes'}.
          </p>
          <div>
            <button type="button" className="btn primary" onClick={build}>
              Process it now
            </button>
          </div>
        </>
      )}
    </section>
  )
}

function ProcessOne({ report: r, build }: { report: ReportListItem; build: () => void }) {
  return (
    <section className="notice" aria-label="Process a report">
      <p>
        <b>
          {shortName(r)} · {r.report_title}
        </b>{' '}
        ({yearLabel(r.fiscal_year)}, {r.pages ?? '?'} pages) is in the catalogue but not processed
        yet.
      </p>
      <p className="muted">
        Building it takes {r.pages ? duration(r.pages) : 'a few minutes'} and sends its text to the language and
        embedding models the app uses.
      </p>
      <div>
        <button type="button" className="btn primary" onClick={build}>
          Process it now
        </button>
      </div>
    </section>
  )
}

function Confirm({ seen, cancel, add }: { seen: Inspection; cancel: () => void; add: (d: UploadDetails) => void }) {
  const [d, setD] = useState<UploadDetails>(seen.guess)
  const set = <K extends keyof UploadDetails>(key: K, value: UploadDetails[K]) => setD((x) => ({ ...x, [key]: value }))
  const toggle = (c: Coverage) =>
    set('coverage', d.coverage.includes(c) ? d.coverage.filter((x) => x !== c) : [...d.coverage, c])
  const submit = (e: FormEvent) => {
    e.preventDefault()
    add(d)
  }
  return (
    <form className="details" onSubmit={submit} aria-label="What the report is">
      <p className="muted">
        {seen.pages} pages. Suggested from its cover{seen.company ? '' : '; the company is not in the library yet'}:
        check every field.
      </p>
      {seen.notes.map((n) => (
        <p key={n} className="warn">
          {n}
        </p>
      ))}
      <label>
        Company
        <input
          className="select"
          required
          value={d.company_name}
          onChange={(e) => set('company_name', e.target.value)}
        />
      </label>
      <label>
        Report title
        <input
          className="select"
          required
          value={d.report_title}
          onChange={(e) => set('report_title', e.target.value)}
        />
      </label>
      <div className="row">
        <label>
          Year
          <input
            className="select num"
            type="number"
            min={2000}
            max={2099}
            required
            value={d.fiscal_year}
            onChange={(e) => set('fiscal_year', Number(e.target.value))}
          />
        </label>
        <label>
          From
          <input
            className="select num"
            type="date"
            required
            value={d.period_start}
            onChange={(e) => set('period_start', e.target.value)}
          />
        </label>
        <label>
          To
          <input
            className="select num"
            type="date"
            required
            value={d.period_end}
            onChange={(e) => set('period_end', e.target.value)}
          />
        </label>
      </div>
      <p className="muted" style={{ fontSize: 12 }}>
        The year the report covers, not the year in its title: some companies title a report with the year after.
      </p>
      <div className="row">
        <label>
          Type
          <select
            className="select"
            value={d.report_type}
            onChange={(e) => set('report_type', e.target.value as UploadDetails['report_type'])}
          >
            {TYPES.map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <fieldset>
          <legend>Covers</legend>
          {(['E', 'S', 'G'] as Coverage[]).map((c) => (
            <label key={c} className="check">
              <input type="checkbox" checked={d.coverage.includes(c)} onChange={() => toggle(c)} />
              <span className={`esg ${c}`}>{c}</span>
            </label>
          ))}
        </fieldset>
      </div>
      <div className="row">
        <button type="submit" className="btn primary" disabled={d.coverage.length === 0}>
          Add and process
        </button>
        <button type="button" className="btn" onClick={cancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}

function Progress({ docId, pollMs }: { docId: string; pollMs: number }) {
  const scope = useScope()
  const [job, setJob] = useState<Job | null>(null)
  const [error, setError] = useState('')
  const { reload } = scope
  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const poll = async () => {
      try {
        const j = await api.job(docId)
        if (!live) return
        setJob(j)
        if (j.state === 'running') timer = setTimeout(poll, pollMs)
        else reload()
      } catch (e) {
        if (live) setError((e as Error).message)
      }
    }
    void poll()
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [docId, pollMs, reload])
  const report = scope.reports.find((r) => r.doc_id === docId)
  const name = report ? `${shortName(report)} · ${report.report_title}` : docId
  if (error) return <p className="error">{error}</p>
  if (!job) return <p className="loading">Loading…</p>
  return (
    <section aria-label="Building the report" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <p>
        <b>{name}</b>{' '}
        <span className="muted">
          {job.state === 'running' && `· ${minutes(job.seconds)} so far`}
          {job.state === 'done' && `· built in ${minutes(job.seconds)}`}
        </span>
      </p>
      <ol className="stages">
        {job.stages.map((s) => (
          <li key={s.name} className={s.state}>
            <span className="mark" aria-hidden="true">
              {{ pending: '○', running: '◐', done: '✓', failed: '✕' }[s.state]}
            </span>
            <span>{STAGES[s.name] ?? s.name}</span>
            <span className="num muted">{s.seconds !== null ? `${s.seconds} s` : s.state === 'running' ? '…' : ''}</span>
          </li>
        ))}
      </ol>
      {job.state === 'running' && (
        <p className="muted" style={{ fontSize: 13 }}>
          {report?.pages ? `Its ${report.pages} pages take ${duration(report.pages)}. ` : ''}You can leave this page:
          the report appears in the library when it is built.
        </p>
      )}
      {job.state === 'failed' && (
        <p className="error" style={{ padding: 0 }}>
          {job.error}
        </p>
      )}
      {job.state === 'done' && (
        <div>
          <Link className="btn primary" to={`/reports/${docId}`}>
            Open the report
          </Link>
        </div>
      )}
    </section>
  )
}

// With KPI, index, entities and the summary running at once, a build takes parsing plus the
// slowest of them: 2.3–8.5 s a page over the 28 built reports (median 3.8), and 383 s for the
// 102-page Intel report uploaded again; most of it finding entities and summarizing.
const SECONDS_PER_PAGE = [3, 8]

/** "about 2–5 minutes" for 40 pages. */
function duration(pages: number): string {
  const [lo, hi] = SECONDS_PER_PAGE.map((s) => Math.max(1, Math.round((pages * s) / 60)))
  return `about ${lo}–${hi} minutes`
}

function minutes(seconds: number): string {
  return seconds < 90 ? `${Math.round(seconds)} s` : `${(seconds / 60).toFixed(1)} min`
}
