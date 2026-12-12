import { Link } from 'react-router'

/** A screen still to come in Phase 7. */
export function Planned({ title, step }: { title: string; step: string }) {
  return (
    <main className="page">
      <h1 style={{ fontSize: 26, fontWeight: 600 }}>{title}</h1>
      <p className="muted">
        Coming in {step}. Meanwhile, <Link to="/reports">open a report</Link>.
      </p>
    </main>
  )
}
