import { useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router'
import type { ReportListItem } from '../api'
import { shortName, yearLabel } from '../lib/format'
import { useScope } from '../lib/scope'
import { ScopeProvider } from './ScopeProvider'

export function Logo() {
  return (
    <svg width="20" height="20" viewBox="0 0 18 18" aria-hidden="true">
      <rect x="1" y="9" width="4" height="8" fill="#7fd1a0" />
      <rect x="7" y="5" width="4" height="12" fill="#5ec4b6" />
      <rect x="13" y="1" width="4" height="16" fill="#b7a6e3" />
    </svg>
  )
}

/** The report library in a dark sidebar, the screen in use beside it. */
export function Layout() {
  return (
    <ScopeProvider>
      <div className="shell">
        <Library />
        <div className="content">
          <header className="contentbar">
            <nav aria-label="Main" className="tabsnav">
              <NavLink to="/" end>
                Ask
              </NavLink>
              <NavLink to="/compare">Compare</NavLink>
            </nav>
            <span className="muted" style={{ fontSize: 12 }}>
              Values as reported by the companies, each with its page
            </span>
          </header>
          <Outlet />
        </div>
      </div>
    </ScopeProvider>
  )
}

function Library() {
  const scope = useScope()
  const [filter, setFilter] = useState('')
  const [more, setMore] = useState(false)
  const { pathname } = useLocation()
  const all = scope.reports
  const match = (r: ReportListItem) => r.company_name.toLowerCase().includes(filter.trim().toLowerCase())
  const processed = all.filter((r) => (r.indexed || r.kpis > 0) && match(r))
  const waiting = all.filter((r) => !r.indexed && r.kpis === 0 && match(r))
  return (
    <aside className="library" aria-label="Report library">
      <Link to="/" className="brand">
        <Logo />
        <span>
          ESG Intelligence
          <small>Assistant</small>
        </span>
      </Link>
      <Link to="/upload" className="upload">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M12 16V4M6 10l6-6 6 6M4 20h16" />
        </svg>
        <span>
          Upload a report
          <small>PDF · checked, read and summarized</small>
        </span>
      </Link>
      <label className="sr-only" htmlFor="filter">
        Filter reports
      </label>
      <input
        id="filter"
        className="filter"
        placeholder="Filter reports"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      <div className="label libhead">
        <span>Library</span>
        <span>{scope.state === 'ready' ? `${scope.docIds.length} in scope` : ''}</span>
      </div>
      {scope.state === 'loading' && <p className="libstate">Loading the reports…</p>}
      {scope.state === 'error' && <p className="libstate">Could not load the reports: {scope.message}</p>}
      <ul className="cards">
        {processed.map((r) => {
          const active = pathname === `/reports/${r.doc_id}`
          return (
            <li key={r.doc_id} className={`card${active ? ' active' : ''}`}>
              <input
                type="checkbox"
                aria-label={`Include ${shortName(r)} ${yearLabel(r.fiscal_year, r.calendar_year)} in questions and comparisons`}
                checked={scope.docIds.includes(r.doc_id)}
                disabled={!r.indexed}
                onChange={() => scope.toggle(r.doc_id)}
              />
              <Link to={`/reports/${r.doc_id}`} className="cardlink">
                <span className="cardtitle">
                  {shortName(r)} <span className="num">{yearLabel(r.fiscal_year, r.calendar_year)}</span>
                </span>
                <span className="cardmeta">
                  {r.coverage.map((c) => (
                    <span key={c} className={`esg ${c}`}>
                      {c}
                    </span>
                  ))}
                  {r.pages && <span>{r.pages} p.</span>}
                </span>
              </Link>
            </li>
          )
        })}
      </ul>
      {waiting.length > 0 && (
        <button type="button" className="morebtn" aria-expanded={more} onClick={() => setMore((m) => !m)}>
          {more ? 'Hide' : `${waiting.length} more, not processed yet`}
        </button>
      )}
      {more && (
        <ul className="cards waiting">
          {waiting.map((r) => (
            <li key={r.doc_id} className="card off">
              <span className="cardtitle">
                {shortName(r)} <span className="num">{yearLabel(r.fiscal_year, r.calendar_year)}</span>
              </span>
              <Link
                to={`/upload?process=${r.doc_id}`}
                className="process"
                aria-label={`Process ${shortName(r)} ${yearLabel(r.fiscal_year, r.calendar_year)}`}
              >
                Process
              </Link>
            </li>
          ))}
        </ul>
      )}
      <p className="libnote">Tick reports to ask or compare across them. Open one for its summary.</p>
    </aside>
  )
}
