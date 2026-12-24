import type { Claim } from '../api'

const VERDICT: Record<string, string> = {
  supported: 'Supported',
  partly: 'Partly supported',
  not_supported: 'Not supported',
  relevant: 'Relevant',
  partial: 'Partly relevant',
  irrelevant: 'Not relevant',
}

/** A verdict of the jury as a mark: supported in full, in part, or not; relevant or not. */
export function Verdict({ v }: { v: string | null }) {
  if (!v) return <span className="status not_stated">No verdict</span>
  return <span className={`status ${v}`}>{VERDICT[v] ?? v}</span>
}

/** One juror's verdict: what it found wrong, and its word on each claim with the reason. */
export function JurorCard({
  name,
  verdict,
  problem,
  claims = [],
}: {
  name: string
  verdict: string | null
  problem: string
  claims?: Claim[]
}) {
  return (
    <section className="juror" aria-label={name}>
      <div className="jurorhead">
        <strong>{name}</strong>
        <Verdict v={verdict} />
      </div>
      {problem && <p className="muted">{problem}</p>}
      {claims.length > 0 && (
        <ol className="claims">
          {claims.map((c, i) => (
            <li key={i}>
              <span className={c.verdict === 'supported' ? 'ok' : 'no'} aria-label={VERDICT[c.verdict]}>
                {c.verdict === 'supported' ? '✓' : '✗'}
              </span>
              <span>
                {c.claim}
                {c.reason && <span className="muted"> {c.reason}</span>}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
