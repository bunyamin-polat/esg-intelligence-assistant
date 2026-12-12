import { createContext, useContext } from 'react'
import type { ReportListItem } from '../api'

/** The catalogue and the reports ticked in the sidebar's library: what Ask and Compare work on. */
export interface Scope {
  state: 'loading' | 'error' | 'ready'
  message: string
  reports: ReportListItem[] // every report in the catalogue
  docIds: string[] // the ticked ones; by default every indexed report
  toggle: (docId: string) => void
  reload: () => void // after a report was added or built
}

export const ScopeContext = createContext<Scope | null>(null)

export function useScope(): Scope {
  const scope = useContext(ScopeContext)
  if (!scope) throw new Error('useScope needs a ScopeProvider around it')
  return scope
}
