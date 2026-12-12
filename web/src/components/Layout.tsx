import { NavLink, Outlet } from 'react-router'

export function Logo() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <rect x="1" y="9" width="4" height="8" fill="var(--e)" />
      <rect x="7" y="5" width="4" height="12" fill="var(--s)" />
      <rect x="13" y="1" width="4" height="16" fill="var(--g)" />
    </svg>
  )
}

export function Layout() {
  return (
    <>
      <header className="topbar">
        <NavLink to="/" className="brand">
          <Logo />
          ESG Intelligence Assistant
        </NavLink>
        <nav aria-label="Main" className="mainnav">
          <NavLink to="/ask">Ask</NavLink>
          <NavLink to="/compare">Compare</NavLink>
          <NavLink to="/reports">Reports</NavLink>
        </nav>
        <span className="note">Values as reported by the companies</span>
      </header>
      <Outlet />
    </>
  )
}
