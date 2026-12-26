import { Link } from 'react-router'

/** An address the app has no screen for. */
export function NotFoundPage() {
  return (
    <main className="page">
      <h1 style={{ fontSize: 24, fontWeight: 600 }}>No such page</h1>
      <p className="muted">
        The address may be old or mistyped. <Link to="/">Ask the reports</Link> or{' '}
        <Link to="/reports">see the library</Link>.
      </p>
    </main>
  )
}
