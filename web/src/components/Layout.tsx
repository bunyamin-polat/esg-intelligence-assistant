import { useState } from 'react'
import { NavLink, Outlet } from 'react-router'
import { api } from '../api'
import { shortName, yearLabel } from '../lib/format'
import { useApi } from '../lib/useApi'

export function Logo() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <rect x="1" y="9" width="4" height="8" fill="var(--e)" />
      <rect x="7" y="5" width="4" height="12" fill="var(--s)" />
      <rect x="13" y="1" width="4" height="16" fill="var(--g)" />
    </svg>
  )
}

/** A fixed sidebar (what there is to see, and the reports) beside the screen in use. */
export function Layout() {
  const reports = useApi(api.reports, 'reports')
  const [more, setMore] = useState(false)
  const all = reports.state === 'ready' ? reports.data : []
  const processed = all.filter((r) => r.kpis > 0)
  const waiting = all.filter((r) => r.kpis === 0)
  return (
    <div className="shell">
      <aside className="sidebar" aria-label="Navigation">
        <NavLink to="/" className="brand" end>
          <Logo />
          ESG Intelligence Assistant
        </NavLink>
        <nav aria-label="Main" className="sidenav">
          <NavLink to="/" end>
            Ask
          </NavLink>
          <NavLink to="/compare">Compare</NavLink>
        </nav>
        <nav aria-label="Reports" className="sidenav reports">
          <span className="label">Reports</span>
          {processed.map((r) => (
            <NavLink key={r.doc_id} to={`/reports/${r.doc_id}`}>
              <span>{shortName(r)}</span>
              <span className="num year">{yearLabel(r.fiscal_year, r.calendar_year)}</span>
            </NavLink>
          ))}
          {waiting.length > 0 && (
            <button type="button" className="linkbtn more" aria-expanded={more} onClick={() => setMore((m) => !m)}>
              {more ? 'Hide' : `${waiting.length} more, not processed yet`}
            </button>
          )}
          {more &&
            waiting.map((r) => (
              <span key={r.doc_id} className="waiting">
                <span>{shortName(r)}</span>
                <span className="num year">{yearLabel(r.fiscal_year, r.calendar_year)}</span>
              </span>
            ))}
        </nav>
        <p className="sidenote">Values as reported by the companies, each with its page.</p>
      </aside>
      <div className="content">
        <Outlet />
      </div>
    </div>
  )
}
