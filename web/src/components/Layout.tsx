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
            <nav aria-label="Main" className="mainnav">
              <NavLink to="/" end>
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                  <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12z" />
                </svg>
                Ask
              </NavLink>
              <NavLink to="/compare">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                  <path d="M3 3v18h18M7 15l4-5 4 3 5-7" />
                </svg>
                Compare
              </NavLink>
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
  const [opened, setOpened] = useState<Record<string, boolean>>({})
  const { pathname } = useLocation()
  const all = scope.reports
  const words = filter.trim().toLowerCase()
  const match = (r: ReportListItem) =>
    !words || r.company_name.toLowerCase().includes(words) || String(r.fiscal_year).includes(words)
  const processed = all.filter((r) => (r.indexed || r.kpis > 0) && match(r))
  const waiting = all.filter((r) => !r.indexed && r.kpis === 0 && match(r))
  const companies = byCompany(processed)
  // A company opens on a click, while a filter is typed, or when one of its reports is on screen.
  const isOpen = (company: string, reports: ReportListItem[]) =>
    opened[company] ?? (words !== '' || reports.some((r) => pathname === `/reports/${r.doc_id}`))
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
        placeholder="Filter by company or year"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      <div className="label libhead">
        <span>Library</span>
        <span>{scope.state === 'ready' ? `${scope.docIds.length} in scope` : ''}</span>
      </div>
      {scope.state === 'loading' && <p className="libstate">Loading the reports…</p>}
      {scope.state === 'error' && <p className="libstate">Could not load the reports: {scope.message}</p>}
      <ul className="companies">
        {companies.map(([company, reports]) => {
          const open = isOpen(company, reports)
          const name = shortName(reports[0])
          const ticked = reports.filter((r) => scope.docIds.includes(r.doc_id))
          return (
            <li key={company} className={`company${open ? ' open' : ''}`}>
              <button
                type="button"
                className="companyrow"
                aria-expanded={open}
                onClick={() => setOpened((o) => ({ ...o, [company]: !open }))}
              >
                <svg className="chevron" width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
                  <path d="M3 1.5 6.5 5 3 8.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
                </svg>
                <span className="companyname">{name}</span>
                <span className="inscope">
                  {ticked.map((r) => (
                    <span key={r.doc_id} className="yearchip num">
                      {yearLabel(r.fiscal_year)}
                    </span>
                  ))}
                </span>
                <span className="companycount num" title={`${reports.length} reports`}>
                  {reports.length}
                </span>
              </button>
              {open && (
                <ul className="years">
                  {reports.map((r) => {
                    const active = pathname === `/reports/${r.doc_id}`
                    const label = `${name} ${yearLabel(r.fiscal_year)}`
                    return (
                      <li key={r.doc_id} className={`year${active ? ' active' : ''}`}>
                        <input
                          type="checkbox"
                          aria-label={`Include ${label} in questions and comparisons`}
                          checked={scope.docIds.includes(r.doc_id)}
                          disabled={!r.indexed}
                          onChange={() => scope.toggle(r.doc_id)}
                        />
                        <Link to={`/reports/${r.doc_id}`} className="yearlink" aria-label={`Open ${label}`}>
                          <span className="num yearnum">{yearLabel(r.fiscal_year)}</span>
                          <span className="cardmeta">
                            {r.coverage.map((c) => (
                              <span key={c} className={`esg ${c}`}>
                                {c}
                              </span>
                            ))}
                            {r.pages && <span>{r.pages} p.</span>}
                          </span>
                          <span className="open" aria-hidden="true">
                            ›
                          </span>
                        </Link>
                      </li>
                    )
                  })}
                </ul>
              )}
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
                {shortName(r)} <span className="num">{yearLabel(r.fiscal_year)}</span>
              </span>
              <Link
                to={`/upload?process=${r.doc_id}`}
                className="process"
                aria-label={`Process ${shortName(r)} ${yearLabel(r.fiscal_year)}`}
              >
                Process
              </Link>
            </li>
          ))}
        </ul>
      )}
      <p className="libnote">Open a company for its years. Tick reports to ask or compare across them; open one for its summary.</p>
    </aside>
  )
}

/** The reports grouped by company, companies by name and each one's years newest first. */
function byCompany(reports: ReportListItem[]): [string, ReportListItem[]][] {
  const groups = new Map<string, ReportListItem[]>()
  for (const r of reports) groups.set(r.company, [...(groups.get(r.company) ?? []), r])
  return [...groups.entries()]
    .map(([company, list]): [string, ReportListItem[]] => [company, list.sort((a, b) => b.fiscal_year - a.fiscal_year)])
    .sort(([, a], [, b]) => shortName(a[0]).localeCompare(shortName(b[0])))
}
