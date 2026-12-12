import { useMemo, useState, type ReactNode } from 'react'
import { api } from '../api'
import { ScopeContext, type Scope } from '../lib/scope'
import { useApi } from '../lib/useApi'

/** Loads the catalogue and keeps which reports are ticked; at least one stays in scope. */
export function ScopeProvider({ children }: { children: ReactNode }) {
  const loaded = useApi(api.reports, 'reports')
  const reports = useMemo(() => (loaded.state === 'ready' ? loaded.data : []), [loaded])
  const ready = useMemo(() => reports.filter((r) => r.indexed).map((r) => r.doc_id), [reports])
  const [picked, setPicked] = useState<string[] | null>(null)
  const docIds = picked ?? ready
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
  }
  return <ScopeContext.Provider value={scope}>{children}</ScopeContext.Provider>
}
