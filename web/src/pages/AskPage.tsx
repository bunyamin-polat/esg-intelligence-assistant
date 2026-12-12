import { useSearchParams } from 'react-router'
import { api, type ReportListItem } from '../api'
import { AskBox } from '../components/AskBox'
import { shortName, yearLabel } from '../lib/format'
import { useApi } from '../lib/useApi'

const EXAMPLES = [
  'Which of NVIDIA, Alphabet and Amazon reported the highest Scope 1 emissions in its latest year?',
  "How did Alphabet's Scope 3 emissions change from 2019 to 2025?",
  "What are NVIDIA's climate targets, and has it met any?",
  "How does Amazon reduce the water used by its data centers?",
]

/** The start: one question over the reports in scope, answered with its sources. */
export function AskPage() {
  const [params, setParams] = useSearchParams()
  const reports = useApi(api.reports, 'reports')
  if (reports.state === 'loading') return <p className="loading">Loading…</p>
  if (reports.state === 'error') return <p className="error">{reports.message}</p>
  const ready = reports.data.filter((r) => r.indexed)
  const asked = params.get('docs')?.split(',').filter((d) => ready.some((r) => r.doc_id === d))
  const docs = asked && asked.length > 0 ? asked : ready.map((r) => r.doc_id)
  const names = Object.fromEntries(reports.data.map((r) => [r.doc_id, label(r)]))
  const toggle = (docId: string) => {
    const next = docs.includes(docId) ? docs.filter((d) => d !== docId) : [...docs, docId]
    if (next.length === 0) return
    setParams({ docs: next.join(',') }, { replace: true })
  }
  return (
    <main className="page" style={{ maxWidth: 920, paddingTop: 40 }}>
      <h1 style={{ fontSize: 28, fontWeight: 600 }}>Ask the reports</h1>
      <fieldset className="scope">
        <legend className="sr-only">Reports in scope</legend>
        <span className="muted">In</span>
        {ready.map((r) => (
          <label key={r.doc_id} className="toggle small">
            <input type="checkbox" checked={docs.includes(r.doc_id)} onChange={() => toggle(r.doc_id)} />
            {label(r)}
          </label>
        ))}
      </fieldset>
      <AskBox
        docIds={docs}
        names={names}
        placeholder={docs.length > 1 ? 'Ask about one company, or compare them…' : 'Ask about this report…'}
        examples={EXAMPLES}
        autoFocus
      />
    </main>
  )
}

function label(r: ReportListItem): string {
  return `${shortName(r)} · ${yearLabel(r.fiscal_year, r.calendar_year)}`
}
