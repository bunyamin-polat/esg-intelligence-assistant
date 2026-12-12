import { useState } from 'react'
import { Link, useParams } from 'react-router'
import { api, type Bullet, type Entity, type LatestKpi, type ReportDetail, type Target } from '../api'
import { AskBox } from '../components/AskBox'
import { PageDrawer, type PageRef } from '../components/PageDrawer'
import { change, day, direction, number, pages, shortName, yearLabel } from '../lib/format'
import { useApi } from '../lib/useApi'

// The KPIs shown first, when the report gives them.
const GLANCE = [
  'scope1',
  'scope2_market',
  'scope3',
  'renewable_electricity_share',
  'energy_consumption',
  'water_consumption',
  'waste_diversion_rate',
  'water_withdrawal',
]

const GROUPS: Record<string, string[]> = {
  'Standards and certifications': ['standard'],
  'Organizations and initiatives': ['organization'],
  'People and roles': ['person', 'role'],
  Places: ['location'],
  'Products, materials and technologies': ['product', 'material', 'technology'],
}

type Tab = 'summary' | 'kpis' | 'entities'
type Open = (ref: Omit<PageRef, 'docId' | 'title'>) => void

export function ReportPage() {
  const { docId = '' } = useParams()
  const report = useApi(() => api.report(docId), docId)
  const [tab, setTab] = useState<Tab>('summary')
  const [details, setDetails] = useState(false)
  const [page, setPage] = useState<PageRef | null>(null)
  if (report.state === 'loading') return <p className="loading">Loading the report…</p>
  if (report.state === 'error') return <p className="error">{report.message}</p>
  const r = report.data
  const open: Open = (ref) => setPage({ ...ref, docId, title: `${r.company_name} · ${r.report_title}` })
  return (
    <main className="page">
      <Header report={r} />
      {r.indexed && (
        <AskBox
          docIds={[docId]}
          names={{ [docId]: `${shortName(r)} · ${yearLabel(r.fiscal_year, r.calendar_year)}` }}
          placeholder={`Ask anything about ${shortName(r)}’s report…`}
        />
      )}
      <Glance kpis={r.kpis_latest} calendar={r.calendar_year} open={open} count={4} />
      {r.summary && <Highlights report={r} open={open} />}
      {r.summary && r.summary.targets.length > 0 && <Targets targets={r.summary.targets} open={open} />}
      <div>
        <button type="button" className="btn" aria-expanded={details} onClick={() => setDetails((d) => !d)}>
          {details ? 'Hide details' : 'Show details: every topic, KPI and entity'}
        </button>
      </div>
      {details && (
        <>
          <div className="tabs" role="tablist" aria-label="Report details">
            {(
              [
                ['summary', 'All topics', null],
                ['kpis', 'KPIs', r.kpis],
                ['entities', 'Entities', r.entities],
              ] as [Tab, string, number | null][]
            ).map(([key, label, count]) => (
              <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}>
                {label} {count !== null && <span className="num" style={{ fontSize: 12 }}>{count}</span>}
              </button>
            ))}
          </div>
          {tab === 'summary' && <SummaryTab report={r} open={open} />}
          {tab === 'kpis' && <KpisTab docId={docId} open={open} />}
          {tab === 'entities' && <EntitiesTab docId={docId} open={open} />}
        </>
      )}
      {page && <PageDrawer at={page} onClose={() => setPage(null)} />}
    </main>
  )
}

// The topics a reader looks at first, in this order; the overview shows the first bullet of each.
const HIGHLIGHT_TOPICS = ['climate', 'energy', 'water', 'circularity', 'supply_chain', 'people', 'governance', 'nature']

function Highlights({ report: r, open }: { report: ReportDetail; open: Open }) {
  const topics = r.summary?.topics ?? []
  const picked = HIGHLIGHT_TOPICS.map((key) => topics.find((t) => t.topic === key))
    .filter((t): t is NonNullable<typeof t> => !!t && t.state.length > 0)
    .slice(0, 4)
  if (picked.length === 0) return null
  return (
    <section aria-label="Highlights" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <h2 className="label">Highlights</h2>
      <ul className="highlights">
        {picked.map((t) => {
          const b = t.state[0]
          return (
            <li key={t.topic}>
              <span className="topic-name">{t.title}</span>
              <span>
                {b.text}{' '}
                <button type="button" className="pg" onClick={() => open({ page: b.pages[0] })}>
                  {pages(b.pages)}
                </button>
              </span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

const STATUS_ORDER: Target['status'][] = ['achieved', 'on_track', 'new', 'not_met', 'not_stated']
const STATUS_NAME: Record<Target['status'], string> = {
  achieved: 'achieved', on_track: 'on track', new: 'new', not_met: 'not met', not_stated: 'status not stated',
}

function Targets({ targets, open }: { targets: Target[]; open: Open }) {
  const [all, setAll] = useState(false)
  const counts = STATUS_ORDER.map((st) => [st, targets.filter((t) => t.status === st).length] as const).filter(
    ([, n]) => n > 0,
  )
  return (
    <section aria-label="Targets" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
        <h2 className="label">Targets</h2>
        <span style={{ fontSize: 14 }}>
          <b style={{ fontWeight: 600 }}>{targets.length}</b> targets
          {counts.map(([st, n]) => (
            <span key={st}>
              {' · '}
              <span className={`status ${st}`}>
                {n} {STATUS_NAME[st]}
              </span>
            </span>
          ))}
        </span>
        <button type="button" className="linkbtn" aria-expanded={all} onClick={() => setAll((x) => !x)}>
          {all ? 'Hide' : 'Show all'}
        </button>
      </div>
      {all && <TargetsTable targets={targets} open={open} />}
    </section>
  )
}

function Header({ report: r }: { report: ReportDetail }) {
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', gap: 16 }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <span style={{ fontSize: 12 }} className="muted">
          <Link to="/reports">Reports</Link> › {r.company_name}
        </span>
        <h1 style={{ fontSize: 26, fontWeight: 600 }}>
          {r.company_name} · {r.report_title}
        </h1>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 18px', fontSize: 13, color: 'var(--ink-2)' }}>
          <span>
            {r.calendar_year ? 'Calendar year' : 'Fiscal year'}{' '}
            <b style={{ fontWeight: 500 }}>{yearLabel(r.fiscal_year, r.calendar_year)}</b>, {day(r.period_start)} –{' '}
            {day(r.period_end)}
          </span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            Covers
            {r.coverage.map((c) => (
              <span key={c} className={`esg ${c}`} title={{ E: 'Environment', S: 'Social', G: 'Governance' }[c]}>
                {c}
              </span>
            ))}
          </span>
          {r.pages && <span>{r.pages} pages</span>}
        </div>
      </div>
    </div>
  )
}

function Glance({ kpis, calendar, open, count = 6 }: { kpis: LatestKpi[]; calendar: boolean; open: Open; count?: number }) {
  const shown = GLANCE.map((m) => kpis.find((k) => k.metric === m)).filter((k): k is LatestKpi => !!k).slice(0, count)
  if (shown.length === 0) return null
  const year = yearLabel(shown[0].year, calendar)
  return (
    <section aria-label="At a glance" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <h2 className="label">At a glance · {year}, from the report’s tables</h2>
      <div className="glance" style={{ gridTemplateColumns: `repeat(${shown.length}, minmax(0, 1fr))` }}>
        {shown.map((k) => (
          <div key={k.metric}>
            <span style={{ fontSize: 12 }} className="muted">
              {k.name}
            </span>
            <span className="value">{k.written}</span>
            <span className="sub">
              {k.unit} ·{' '}
              <span style={{ color: `var(--${direction(k.metric, k.change_pct) || 'muted'})` }}>
                {change(k.change_pct)}
              </span>{' '}
              vs year before ·{' '}
              <button
                type="button"
                className="pg"
                onClick={() => open({ page: k.page, boxes: k.bbox ? [k.bbox] : [] })}
              >
                p. {k.page}
              </button>
            </span>
          </div>
        ))}
      </div>
    </section>
  )
}

function BulletList({ items, open }: { items: Bullet[]; open: Open }) {
  return (
    <ul>
      {items.map((b) => (
        <li key={b.text}>
          {b.text}{' '}
          <button type="button" className="pg" onClick={() => open({ page: b.pages[0] })}>
            {pages(b.pages)}
          </button>
          {b.unverified.length > 0 && (
            <span className="warn"> ⚠ {b.unverified.join(', ')} not found on the cited page</span>
          )}
        </li>
      ))}
    </ul>
  )
}

function SummaryTab({ report: r, open }: { report: ReportDetail; open: Open }) {
  const s = r.summary
  return (
    <>
      <div className="split">
        <section className="main" aria-label="Summary">
          {!s && <p className="muted">No summary for this report yet: run the pipeline.</p>}
          {s?.topics.map((t) => (
            <div className="topic" key={t.topic}>
              <h2>{t.title}</h2>
              {t.state.length > 0 && (
                <>
                  <h3 className="label">Current state</h3>
                  <BulletList items={t.state} open={open} />
                </>
              )}
              {t.targets.length > 0 && (
                <>
                  <h3 className="label" style={{ marginTop: 6 }}>
                    Targets
                  </h3>
                  <BulletList items={t.targets} open={open} />
                </>
              )}
            </div>
          ))}
          {s && (
            <p style={{ fontSize: 12 }} className="muted">
              Bullets written by a language model from the cited pages; every number was checked against them. Not
              checked by hand.
            </p>
          )}
        </section>
        <aside className="rail">
          {r.standards.length > 0 && (
            <section aria-label="Standards named in the report" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <h2 style={{ fontSize: 17, fontWeight: 600 }}>Standards and frameworks</h2>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {r.standards.slice(0, 16).map((e) => (
                  <button
                    key={e.id}
                    type="button"
                    className="chip"
                    title={e.context}
                    style={{ cursor: 'pointer' }}
                    onClick={() => open({ page: e.pages[0] })}
                  >
                    {e.name} <span className="num muted">{e.mentions}</span>
                  </button>
                ))}
              </div>
            </section>
          )}
        </aside>
      </div>
    </>
  )
}

function KpisTab({ docId, open }: { docId: string; open: Open }) {
  const kpis = useApi(() => api.kpis(docId), `kpis-${docId}`)
  if (kpis.state === 'loading') return <p className="loading">Loading KPIs…</p>
  if (kpis.state === 'error') return <p className="error">{kpis.message}</p>
  const shown = kpis.data.filter((k) => k.role === 'kpi')
  return (
    <div className="scroll">
      <table className="table">
        <thead>
          <tr>
            <th scope="col" style={{ width: '34%' }}>Metric</th>
            <th scope="col" style={{ width: '10%' }}>Year</th>
            <th scope="col" style={{ width: '16%' }} className="right">Value</th>
            <th scope="col" style={{ width: '14%' }}>Unit</th>
            <th scope="col" style={{ width: '8%' }} className="right">Page</th>
            <th scope="col" style={{ width: '18%' }}>Check</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((k) => (
            <tr key={k.id} className="clickable" onClick={() => open({ page: k.page, boxes: k.bbox ? [k.bbox] : [] })}>
              <th scope="row" style={{ fontWeight: 400 }}>{k.metric_name}</th>
              <td className="num">{k.fiscal_year}</td>
              <td className="num right">{number(k.value)}</td>
              <td>{k.unit ?? '?'}</td>
              <td className="num right">{k.page}</td>
              <td className="warn">{k.warnings.length > 0 ? `⚠ ${k.warnings.join('; ')}` : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p style={{ fontSize: 12, marginTop: 8 }} className="muted">
        Select a row to see its cell on the page.
      </p>
    </div>
  )
}

function EntitiesTab({ docId, open }: { docId: string; open: Open }) {
  const entities = useApi(() => api.entities(docId), `entities-${docId}`)
  if (entities.state === 'loading') return <p className="loading">Loading entities…</p>
  if (entities.state === 'error') return <p className="error">{entities.message}</p>
  const groupOf = (e: Entity) => Object.keys(GROUPS).find((g) => GROUPS[g].includes(e.label)) ?? 'Other'
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
      {Object.keys(GROUPS).map((group) => {
        const list = entities.data.filter((e) => groupOf(e) === group).sort((a, b) => b.n_mentions - a.n_mentions)
        if (list.length === 0) return null
        return (
          <section key={group} aria-label={group}>
            <h2 style={{ fontSize: 17, fontWeight: 600, marginBottom: 8 }}>
              {group} <span className="num muted" style={{ fontSize: 13 }}>{list.length}</span>
            </h2>
            <div className="scroll">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col" style={{ width: '30%' }}>Name</th>
                    <th scope="col" style={{ width: '42%' }}>What the report says about it</th>
                    <th scope="col" style={{ width: '18%' }}>Pages</th>
                    <th scope="col" style={{ width: '10%' }} className="right">Mentions</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((e) => (
                    <tr key={e.id} className="clickable" onClick={() => open({ page: e.pages[0] })}>
                      <th scope="row" style={{ fontWeight: 500 }}>
                        {e.name}
                        {e.aliases.length > 0 && <span className="muted"> ({e.aliases.join(', ')})</span>}
                      </th>
                      <td>{e.context}</td>
                      <td className="num">{e.pages.join(', ')}</td>
                      <td className="num right">{e.n_mentions}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )
      })}
      <p style={{ fontSize: 12 }} className="muted">
        Found by a language model; the context is written by it from the page and not checked by hand.
      </p>
    </div>
  )
}

function TargetsTable({ targets, open }: { targets: Target[]; open: Open }) {
  return (
  <div className="scroll">
    <table className="table" style={{ fontSize: 12 }}>
      <thead>
        <tr>
          <th scope="col" style={{ width: '44%' }}>Goal</th>
          <th scope="col" style={{ width: '12%' }} className="right">Level</th>
          <th scope="col" style={{ width: '12%' }}>By</th>
          <th scope="col" style={{ width: '20%' }}>Status</th>
          <th scope="col" style={{ width: '12%' }} className="right">Page</th>
        </tr>
      </thead>
      <tbody>
        {targets.map((t) => (
          <tr key={t.goal}>
            <th scope="row" style={{ fontWeight: 400 }} title={t.progress}>
              {t.goal}
              {t.base_year && <span className="muted"> (base {t.base_year})</span>}
            </th>
            <td className="num right">{t.target_value || '—'}</td>
            <td className="num">{t.target_year || '—'}</td>
            <td>
              <span className={`status ${t.status}`}>{t.status.replace('_', ' ')}</span>
            </td>
            <td className="right">
              <button type="button" className="pg" onClick={() => open({ page: t.pages[0] })}>
                {t.pages.join(', ')}
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  </div>
  )
}
