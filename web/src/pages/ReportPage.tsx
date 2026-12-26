import { useContext, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { api, type Bullet, type Entity, type LatestKpi, type ReportDetail, type Standard, type Target } from '../api'
import { AskBox } from '../components/AskBox'
import { Flagged } from '../components/Flagged'
import { PageDrawer, type PageRef } from '../components/PageDrawer'
import { examples } from '../lib/examples'
import { day, direction, kpiChange, number, pages, shortName, yearLabel } from '../lib/format'
import { keyKpis } from '../lib/metrics'
import { ScopeContext } from '../lib/scope'
import { useApi } from '../lib/useApi'

const GROUPS: Record<string, string[]> = {
  'Standards and certifications': ['standard'],
  'Organizations and initiatives': ['organization'],
  'People and roles': ['person', 'role'],
  Places: ['location'],
  'Products, materials and technologies': ['product', 'material', 'technology'],
}

const TABS = ['overview', 'topics', 'kpis', 'entities', 'targets'] as const
type Tab = (typeof TABS)[number]
type Open = (ref: Omit<PageRef, 'docId' | 'title'>) => void
type Go = (tab: Tab) => void

/** One report: its essentials first, every topic, KPI, entity and target one tab away, and a
 * conversation with the report beside them. The tab is in the URL, so a link can open one. */
export function ReportPage() {
  const { docId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const report = useApi(() => api.report(docId), docId)
  const [page, setPage] = useState<PageRef | null>(null)
  if (report.state === 'loading') return <p className="loading">Loading the report…</p>
  if (report.state === 'error') return <p className="error">{report.message}</p>
  const r = report.data
  const asked = params.get('tab')
  const tab: Tab = TABS.find((t) => t === asked) ?? 'overview'
  const go: Go = (t) => setParams(t === 'overview' ? {} : { tab: t }, { replace: true })
  const open: Open = (ref) => setPage({ ...ref, docId, title: `${r.company_name} · ${r.report_title}` })
  const name = `${shortName(r)} · ${yearLabel(r.fiscal_year)}`
  const counts: Record<Tab, number | null> = {
    overview: null,
    topics: r.summary?.topics.length ?? 0,
    kpis: r.kpis,
    entities: r.entities,
    targets: r.summary?.targets.length ?? 0,
  }
  const titles: Record<Tab, string> = {
    overview: 'Overview', topics: 'Topics', kpis: 'KPIs', entities: 'Entities', targets: 'Targets',
  }
  return (
    <div className={`reportpage${r.indexed ? ' withpanel' : ''}`}>
      <main className="page">
        <Header report={r} />
        <div className="tabs" role="tablist" aria-label="Report">
          {TABS.map((t) => (
            <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => go(t)}>
              {titles[t]} {counts[t] !== null && <span className="num count">{counts[t]}</span>}
            </button>
          ))}
        </div>
        {tab === 'overview' && <Overview report={r} open={open} go={go} />}
        {tab === 'topics' && <TopicsTab report={r} open={open} />}
        {tab === 'kpis' && <KpisTab docId={docId} note={r.kpi_note} open={open} />}
        {tab === 'entities' && <EntitiesTab docId={docId} open={open} />}
        {tab === 'targets' && <TargetsTab targets={r.summary?.targets ?? []} open={open} />}
      </main>
      {r.indexed && (
        <aside className="reportask" aria-label={`Ask ${shortName(r)}’s report`}>
          <span className="label">Ask this report</span>
          <AskBox
            key={docId}
            chat
            storageKey={`chat:report:${docId}`}
            docIds={[docId]}
            names={{ [docId]: name }}
            placeholder={`Ask about ${shortName(r)}’s report…`}
            examples={examples([shortName(r)]).slice(0, 3)}
          />
        </aside>
      )}
      {page && <PageDrawer at={page} onClose={() => setPage(null)} />}
    </div>
  )
}

function Header({ report: r }: { report: ReportDetail }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <span style={{ fontSize: 12 }} className="muted">
        <Link to="/reports">Reports</Link> › {r.company_name}
      </span>
      <h1 style={{ fontSize: 26, fontWeight: 600 }}>
        {r.company_name} · {r.report_title}
      </h1>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 18px', fontSize: 13, color: 'var(--ink-2)' }}>
        <span>
          Year <b style={{ fontWeight: 500 }}>{yearLabel(r.fiscal_year)}</b>{' '}
          <span className="muted">
            · {day(r.period_start)} – {day(r.period_end)}
          </span>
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
  )
}

function Overview({ report: r, open, go }: { report: ReportDetail; open: Open; go: Go }) {
  return (
    <>
      {r.kpi_note && (
        <section className="notice" aria-label="No KPIs">
          <p>{r.kpi_note}</p>
        </section>
      )}
      <Glance kpis={r.kpis_latest} open={open} />
      {r.summary ? (
        <Highlights report={r} open={open} go={go} />
      ) : (
        <p className="muted">No summary for this report yet: run the pipeline.</p>
      )}
      <Standards standards={r.standards} open={open} go={go} />
      {r.summary && r.summary.targets.length > 0 && <TargetsLine targets={r.summary.targets} go={go} />}
      <Remove report={r} />
    </>
  )
}

function Glance({ kpis, open }: { kpis: LatestKpi[]; open: Open }) {
  const shown = keyKpis(kpis, 4)
  if (shown.length === 0) return null
  const year = yearLabel(shown[0].year)
  return (
    <section aria-label="At a glance" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <h2 className="label">At a glance · {year}, from the report’s tables</h2>
      <div className="glance" style={{ gridTemplateColumns: `repeat(${shown.length}, minmax(0, 1fr))` }}>
        {shown.map((k) => {
          const [text, delta] = kpiChange(k)
          return (
            <div key={k.metric}>
              <span style={{ fontSize: 12 }} className="muted">
                {k.name}
              </span>
              <span className="value">
                {k.written}
                <Flagged warnings={k.warnings} />
              </span>
              <span className="sub">
                {k.unit} ·{' '}
                <span style={{ color: `var(--${direction(k.metric, delta) || 'muted'})` }}>{text}</span>{' '}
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
          )
        })}
      </div>
    </section>
  )
}

// The topics a reader looks at first, in this order; the overview shows the first bullet of each.
const HIGHLIGHT_TOPICS = ['climate', 'energy', 'water', 'circularity', 'supply_chain', 'people', 'governance', 'nature']

function Highlights({ report: r, open, go }: { report: ReportDetail; open: Open; go: Go }) {
  const topics = r.summary?.topics ?? []
  const picked = HIGHLIGHT_TOPICS.map((key) => topics.find((t) => t.topic === key))
    .filter((t): t is NonNullable<typeof t> => !!t && t.state.length > 0)
    .slice(0, 4)
  if (picked.length === 0) return null
  return (
    <section aria-label="Highlights" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div className="sectionhead">
        <h2 className="label">Highlights</h2>
        <button type="button" className="linkbtn" onClick={() => go('topics')}>
          All {topics.length} topics →
        </button>
      </div>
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

const FIRST_STANDARDS = 8

/** The standards, frameworks and certifications the report names, most mentioned first. */
function Standards({ standards, open, go }: { standards: Standard[]; open: Open; go: Go }) {
  if (standards.length === 0) return null
  const shown = [...standards].sort((a, b) => b.mentions - a.mentions).slice(0, FIRST_STANDARDS)
  return (
    <section aria-label="Standards" className="sectionhead" style={{ alignItems: 'baseline' }}>
      <h2 className="label">Standards named</h2>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, flex: 1 }}>
        {shown.map((e) => (
          <button key={e.id} type="button" className="chip" title={e.context} onClick={() => open({ page: e.pages[0] })}>
            {e.name}
          </button>
        ))}
        {standards.length > FIRST_STANDARDS && (
          <button type="button" className="linkbtn" onClick={() => go('entities')}>
            {standards.length - FIRST_STANDARDS} more in Entities →
          </button>
        )}
      </div>
    </section>
  )
}

const STATUS_ORDER: Target['status'][] = ['achieved', 'on_track', 'new', 'not_met', 'not_stated']
const STATUS_NAME: Record<Target['status'], string> = {
  achieved: 'achieved', on_track: 'on track', new: 'new', not_met: 'not met', not_stated: 'status not stated',
}

function StatusCounts({ targets }: { targets: Target[] }) {
  const counts = STATUS_ORDER.map((st) => [st, targets.filter((t) => t.status === st).length] as const).filter(
    ([, n]) => n > 0,
  )
  return (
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
  )
}

function TargetsLine({ targets, go }: { targets: Target[]; go: Go }) {
  return (
    <section aria-label="Targets" className="sectionhead">
      <h2 className="label">Targets</h2>
      <StatusCounts targets={targets} />
      <button type="button" className="linkbtn" onClick={() => go('targets')}>
        See all targets →
      </button>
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

function TopicsTab({ report: r, open }: { report: ReportDetail; open: Open }) {
  const s = r.summary
  if (!s) return <p className="muted">No summary for this report yet: run the pipeline.</p>
  return (
    <section aria-label="Topics" className="readable">
      {s.topics.map((t) => (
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
      <p style={{ fontSize: 12 }} className="muted">
        Bullets written by a language model from the cited pages; every number was checked against them. Not checked
        by hand.
      </p>
    </section>
  )
}

function KpisTab({ docId, note, open }: { docId: string; note: string | null; open: Open }) {
  const kpis = useApi(() => api.kpis(docId), `kpis-${docId}`)
  if (kpis.state === 'loading') return <p className="loading">Loading KPIs…</p>
  if (kpis.state === 'error') return <p className="error">{kpis.message}</p>
  const shown = kpis.data.filter((k) => k.role === 'kpi')
  if (shown.length === 0) return <p className="muted">{note ?? 'The report’s tables gave no KPIs.'}</p>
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
  const [filter, setFilter] = useState('')
  if (entities.state === 'loading') return <p className="loading">Loading entities…</p>
  if (entities.state === 'error') return <p className="error">{entities.message}</p>
  const groupOf = (e: Entity) => Object.keys(GROUPS).find((g) => GROUPS[g].includes(e.label)) ?? 'Other'
  const words = filter.trim().toLowerCase()
  const matches = (e: Entity) =>
    !words || [e.name, ...e.aliases, e.context].some((text) => text.toLowerCase().includes(words))
  const groups = Object.keys(GROUPS)
    .map((group) => ({
      group,
      list: entities.data
        .filter((e) => groupOf(e) === group && matches(e))
        .sort((a, b) => b.n_mentions - a.n_mentions),
    }))
    .filter(({ list }) => list.length > 0)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div className="sectionhead">
        <label className="sr-only" htmlFor="entity-filter">
          Filter entities
        </label>
        <input
          id="entity-filter"
          className="select"
          style={{ width: 280 }}
          placeholder="Filter by name or what is said"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <nav aria-label="Entity groups" className="groupnav">
          {groups.map(({ group, list }) => (
            <a key={group} href={`#${anchor(group)}`}>
              {group} <span className="num">{list.length}</span>
            </a>
          ))}
        </nav>
      </div>
      {groups.length === 0 && <p className="muted">No entity matches “{filter}”.</p>}
      {groups.map(({ group, list }) => (
        <section key={group} id={anchor(group)} aria-label={group}>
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
      ))}
      <p style={{ fontSize: 12 }} className="muted">
        Found by a language model; the context is written by it from the page and not checked by hand. Select a row to
        see its page.
      </p>
    </div>
  )
}

function anchor(group: string): string {
  return `group-${group.toLowerCase().replace(/[^a-z]+/g, '-')}`
}

function TargetsTab({ targets, open }: { targets: Target[]; open: Open }) {
  if (targets.length === 0) return <p className="muted">The summary lists no targets for this report.</p>
  return (
    <section aria-label="Targets" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <StatusCounts targets={targets} />
      <div className="scroll">
        <table className="table">
          <thead>
            <tr>
              <th scope="col" style={{ width: '36%' }}>Goal</th>
              <th scope="col" style={{ width: '9%' }} className="right">Level</th>
              <th scope="col" style={{ width: '8%' }}>By</th>
              <th scope="col" style={{ width: '13%' }}>Status</th>
              <th scope="col" style={{ width: '26%' }}>Progress, as reported</th>
              <th scope="col" style={{ width: '8%' }} className="right">Page</th>
            </tr>
          </thead>
          <tbody>
            {targets.map((t) => (
              <tr key={t.goal}>
                <th scope="row" style={{ fontWeight: 400 }}>
                  {t.goal}
                  {t.base_year && <span className="muted"> (base {t.base_year})</span>}
                </th>
                <td className="num right">{t.target_value || '—'}</td>
                <td className="num">{t.target_year || '—'}</td>
                <td>
                  <span className={`status ${t.status}`}>{STATUS_NAME[t.status]}</span>
                </td>
                <td>{t.progress || <span className="muted">—</span>}</td>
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
      <p style={{ fontSize: 12 }} className="muted">
        Targets and their status as the report states them, collected by a language model from the cited pages; not
        checked by hand.
      </p>
    </section>
  )
}

/** Take the report out: an upload as a whole, a catalogue report's build (it stays in the catalogue
 * and can be processed again). Asked once more before anything is deleted. */
function Remove({ report: r }: { report: ReportDetail }) {
  const [asking, setAsking] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [error, setError] = useState('')
  const scope = useContext(ScopeContext) // the library beside the page, when there is one
  const navigate = useNavigate()
  const upload = r.source === 'upload'
  const remove = async () => {
    setRemoving(true)
    setError('')
    try {
      await api.remove(r.doc_id)
      scope?.reload()
      navigate('/reports')
    } catch (e) {
      setError((e as Error).message)
      setRemoving(false)
    }
  }
  // One row in both states, so the page does not move when the question is asked
  return (
    <section aria-label={asking ? 'Remove this report' : 'Manage this report'} className="sectionhead manage">
      <h2 className="label">Report</h2>
      {asking ? (
        <>
          <span style={{ fontSize: 14 }}>
            {upload
              ? 'Delete its PDF and everything built from it? Its values leave the comparisons.'
              : 'Delete its KPIs, entities, summary and search index? It stays in the catalogue and can be processed again.'}
          </span>
          <button type="button" className="btn primary" disabled={removing} onClick={() => void remove()}>
            {removing ? 'Removing…' : upload ? 'Remove the report' : 'Remove the build'}
          </button>
          <button type="button" className="btn" disabled={removing} onClick={() => setAsking(false)}>
            Keep it
          </button>
          {error && (
            <span role="alert" style={{ fontSize: 13, color: 'var(--worse)' }}>
              {error}
            </span>
          )}
        </>
      ) : (
        <>
          <button type="button" className="btn" onClick={() => setAsking(true)}>
            {upload ? 'Remove this report…' : 'Remove what was built…'}
          </button>
          <span className="muted" style={{ fontSize: 13 }}>
            {upload
              ? 'Deletes its PDF and everything built from it.'
              : 'It stays in the catalogue and can be processed again.'}
          </span>
        </>
      )}
    </section>
  )
}
