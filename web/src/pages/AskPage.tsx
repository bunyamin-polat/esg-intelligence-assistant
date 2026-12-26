import { useState } from 'react'
import { Navigate } from 'react-router'
import { api, type ReportListItem } from '../api'
import { AskBox } from '../components/AskBox'
import { ContextPanel } from '../components/ContextPanel'
import { examples } from '../lib/examples'
import { shortName, yearLabel } from '../lib/format'
import { useScope } from '../lib/scope'
import { useApi } from '../lib/useApi'

/** The start: a conversation with the reports ticked in the library, each answer with its sources.
 * With one report in scope, a panel beside it shows what that report is and its key figures. */
export function AskPage() {
  const scope = useScope()
  const [metric, setMetric] = useState('scope1')
  const metrics = useApi(() => api.metrics(scope.docIds), `metrics|${scope.docIds.join(',')}`)
  if (scope.state === 'loading') return <p className="loading">Loading…</p>
  if (scope.state === 'error') return <p className="error">{scope.message}</p>
  if (!scope.reports.some((r) => r.indexed)) return <Navigate to="/reports" replace /> // add reports first
  const inScope = scope.reports.filter((r) => scope.docIds.includes(r.doc_id))
  if (inScope.length === 0) return <p className="loading">No report is indexed yet: run the pipeline.</p>
  const giving = Object.fromEntries(
    (metrics.state === 'ready' ? metrics.data : []).map((m) => [
      m.key,
      companyNames(inScope.filter((r) => m.docs_with_values?.includes(r.doc_id))),
    ]),
  )
  const names = Object.fromEntries(scope.reports.map((r) => [r.doc_id, label(r)]))
  const one = inScope.length === 1 ? inScope[0] : null
  return (
    <div className={`askpage${one ? ' withpanel' : ''}`}>
      <main className="askmain">
        <header className="askhead">
          <h1>Ask the reports</h1>
          <p className="muted">
            {one ? 'Asking ' : `Asking ${inScope.length} reports: `}
            {inScope.map(label).join(', ')}. Tick reports in the library to change this.
          </p>
        </header>
        <AskBox
          chat
          storageKey="chat:reports"
          docIds={scope.docIds}
          names={names}
          placeholder={one ? `Ask anything about ${shortName(one)}’s report…` : 'Ask about one company, or compare them…'}
          examples={examples(companyNames(inScope), giving)}
          autoFocus
          onAnswer={(a) => {
            const asked = a.route?.metrics[0]
            if (asked) setMetric(asked)
          }}
        />
      </main>
      {one && <ContextPanel report={one} metric={metric} />}
    </div>
  )
}

const companyNames = (reports: ReportListItem[]) => [...new Set(reports.map(shortName))]

function label(r: ReportListItem): string {
  return `${shortName(r)} · ${yearLabel(r.fiscal_year)}`
}
