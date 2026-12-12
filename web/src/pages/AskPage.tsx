import { useState } from 'react'
import type { ReportListItem } from '../api'
import { AskBox } from '../components/AskBox'
import { ContextPanel } from '../components/ContextPanel'
import { shortName, yearLabel } from '../lib/format'
import { useScope } from '../lib/scope'

/** The start: a conversation with the reports ticked in the library, each answer with its sources.
 * With one report in scope, a panel beside it shows what that report is and its key figures. */
export function AskPage() {
  const scope = useScope()
  const [metric, setMetric] = useState('scope1')
  if (scope.state === 'loading') return <p className="loading">Loading…</p>
  if (scope.state === 'error') return <p className="error">{scope.message}</p>
  const inScope = scope.reports.filter((r) => scope.docIds.includes(r.doc_id))
  if (inScope.length === 0) return <p className="loading">No report is indexed yet: run the pipeline.</p>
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
          docIds={scope.docIds}
          names={names}
          placeholder={one ? `Ask anything about ${shortName(one)}’s report…` : 'Ask about one company, or compare them…'}
          examples={examples(inScope.map(shortName))}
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

function label(r: ReportListItem): string {
  return `${shortName(r)} · ${yearLabel(r.fiscal_year, r.calendar_year)}`
}

/** Questions to start with, worded for the companies in scope. */
function examples(companies: string[]): string[] {
  const [first] = companies
  const own = [
    `What are ${first}’s climate targets, and has it met any?`,
    `How did ${first}’s Scope 1 emissions change over the years?`,
  ]
  if (companies.length === 1) {
    return [...own, `How does ${first} reduce the water it uses?`, `Which reporting standards does ${first} follow?`]
  }
  const list = `${companies.slice(0, -1).join(', ')} and ${companies[companies.length - 1]}`
  return [
    `Which of ${list} reported the highest Scope 1 emissions in its latest year?`,
    `How did the Scope 3 emissions of ${list} change?`,
    ...own,
  ]
}
