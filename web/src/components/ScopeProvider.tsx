import { useCallback, useMemo, useState, type ReactNode } from 'react'
import { api } from '../api'
import { ScopeContext, type Scope } from '../lib/scope'
import { useApi } from '../lib/useApi'

/** Loads the catalogue and keeps which reports are ticked: at first each company's newest
 * processed report. At least one stays in scope. */
export function ScopeProvider({ children }: { children: ReactNode }) {
  const [version, setVersion] = useState(0)
  const loaded = useApi(api.reports, `reports-${version}`, true)
  const reports = useMemo(() => (loaded.state === 'ready' ? loaded.data : []), [loaded])
  const ready = useMemo(() => reports.filter((r) => r.indexed).map((r) => r.doc_id), [reports])
  // At first each company's newest report, so that no company is counted twice.
  const newest = useMemo(() => {
    const byCompany = new Map<string, (typeof reports)[number]>()
    for (const r of reports.filter((x) => x.indexed)) {
      const seen = byCompany.get(r.company)
      if (!seen || r.fiscal_year > seen.fiscal_year) byCompany.set(r.company, r)
    }
    return reports.filter((r) => byCompany.get(r.company) === r).map((r) => r.doc_id)
  }, [reports])
  const [picked, setPicked] = useState<string[] | null>(null)
  const reload = useCallback(() => setVersion((v) => v + 1), [])
  // A ticked report may have been removed since: only those still in the library count.
  const kept = picked?.filter((d) => ready.includes(d)) ?? []
  const docIds = kept.length > 0 ? kept : newest
  const toggle = (docId: string) => {
    if (!ready.includes(docId)) return
    const next = docIds.includes(docId) ? docIds.filter((d) => d !== docId) : [...docIds, docId]
    if (next.length > 0) setPicked(next)
  }
  const scope: Scope = {
    state: loaded.state,
    message: loaded.state === 'error' ? loaded.message : '',
    reports,
    docIds,
    toggle,
    reload,
  }
  return <ScopeContext.Provider value={scope}>{children}</ScopeContext.Provider>
}
