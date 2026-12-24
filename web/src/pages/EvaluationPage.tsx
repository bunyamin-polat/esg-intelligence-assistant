import { useContext, useState } from 'react'
import {
  api,
  type AnswerRun,
  type AppJudged,
  type Judged,
  type JudgedAnswer,
  type JudgedBullet,
  type SummaryRun,
} from '../api'
import { JurorCard, Verdict } from '../components/Jury'
import { day, pages, shortName, yearLabel } from '../lib/format'
import { doubted, modelName, split } from '../lib/judged'
import { ScopeContext } from '../lib/scope'
import { useApi } from '../lib/useApi'

const SETS: Record<string, string> = {
  pilot: 'NVIDIA FY2025 report',
  esg5: 'Five companies, latest reports',
}

type Tab = 'answers' | 'summary' | 'app'
type Show = 'all' | 'doubted' | 'split'

const share = (x: number | undefined) => (x === undefined ? '–' : `${Math.round(x * 100)}%`)

/** What the jury of three model families said about the answers and summary bullets of the
 * evaluation runs: the question, the reference answer, the answer, and each juror's verdict on
 * each claim with its reason. */
export function EvaluationPage() {
  const judged = useApi(api.judged, 'judged')
  const [tab, setTab] = useState<Tab>('answers')
  if (judged.state === 'loading') return <p className="loading">Loading the judged answers…</p>
  if (judged.state === 'error') return <p className="error">{judged.message}</p>
  const { answers, summary, app } = judged.data
  const empty = answers.answers.length === 0 && summary.bullets.length === 0 && app.length === 0
  return (
    <main className="page">
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <h1 style={{ fontSize: 26, fontWeight: 600 }}>Evaluation</h1>
        <p className="muted" style={{ margin: 0, maxWidth: 820 }}>
          Answers and summary bullets the system gave in its evaluation runs, each judged by three models of other
          families (GPT, Gemini, Claude), claim by claim, against the report text it was given. A verdict holds when
          two of the three agree. The runs used the prompts of their day; the app answers with later versions.
        </p>
      </div>
      {empty ? (
        <p className="muted">No judged runs are recorded (eval/judged/ is empty).</p>
      ) : (
        <>
          <div className="tabs" role="tablist" aria-label="Judged">
            <button type="button" role="tab" aria-selected={tab === 'answers'} onClick={() => setTab('answers')}>
              Answers <span className="num count">{answers.answers.length}</span>
            </button>
            <button type="button" role="tab" aria-selected={tab === 'summary'} onClick={() => setTab('summary')}>
              Summary bullets <span className="num count">{summary.bullets.length}</span>
            </button>
            <button type="button" role="tab" aria-selected={tab === 'app'} onClick={() => setTab('app')}>
              Asked in the app <span className="num count">{app.length}</span>
            </button>
          </div>
          {tab === 'answers' && <Answers judged={answers} />}
          {tab === 'summary' && <Bullets judged={summary} />}
          {tab === 'app' && <AskedInTheApp answers={app} />}
        </>
      )}
    </main>
  )
}

function Answers({ judged }: { judged: Judged['answers'] }) {
  const [run, setRun] = useState<string | null>(null)
  const [show, setShow] = useState<Show>('all')
  const runs = new Map(judged.runs.map((r) => [r.id, r]))
  const inRun = judged.answers.filter((a) => run === null || a.run === run)
  const counts: Record<Show, number> = {
    all: inRun.length,
    doubted: inRun.filter(doubted).length,
    split: inRun.filter(split).length,
  }
  const shown = inRun.filter((a) => (show === 'all' ? true : show === 'doubted' ? doubted(a) : split(a)))
  const selfJudged = judged.runs.find((r) => r.self_juror)
  return (
    <>
      <div className="scroll">
        <table className="table">
          <thead>
            <tr>
              <th>Questions</th>
              <th>System</th>
              <th>Model</th>
              <th className="right">Answers</th>
              <th className="right">Correct</th>
              <th className="right">Faithful</th>
              <th className="right">Relevant</th>
              <th>Day</th>
            </tr>
          </thead>
          <tbody>
            {judged.runs.map((r) => (
              <RunRow key={r.id} r={r} count={judged.answers.filter((a) => a.run === r.id).length}
                selected={run === r.id} onPick={() => setRun(run === r.id ? null : r.id)} />
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted" style={{ margin: 0, fontSize: 12 }}>
        Correct: the reference answer’s key facts are in the answer. Faithful and relevant: two of three jurors find
        every claim in the given text and the answer on the question.
        {selfJudged && ` In the runs marked *, one juror (${selfJudged.self_juror}) is of the answering model's family.`}{' '}
        Pick a run to see only its answers.
      </p>
      <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
        <div role="group" aria-label="Show" className="segmented">
          {(
            [
              ['all', 'All'],
              ['doubted', 'Not fully supported'],
              ['split', 'Jurors disagree'],
            ] as [Show, string][]
          ).map(([key, label]) => (
            <button key={key} type="button" aria-pressed={show === key} onClick={() => setShow(key)}>
              {label} <span className="num">{counts[key]}</span>
            </button>
          ))}
        </div>
        {run !== null && (
          <button type="button" className="linkbtn" onClick={() => setRun(null)}>
            Show every run
          </button>
        )}
      </div>
      <ul className="judged" aria-label="Judged answers">
        {shown.map((a) => (
          <AnswerItem key={`${a.run}-${a.id}`} a={a} run={runs.get(a.run)} />
        ))}
      </ul>
    </>
  )
}

function RunRow({ r, count, selected, onPick }: { r: AnswerRun; count: number; selected: boolean; onPick: () => void }) {
  return (
    <tr className={`clickable${selected ? ' picked' : ''}`} onClick={onPick}>
      <th scope="row">{SETS[r.set] ?? r.set}</th>
      <td>{r.system}</td>
      <td>
        {modelName(r.model)}
        {r.self_juror && ' *'}
      </td>
      <td className="right num">{count}</td>
      <td className="right num">{share(r.metrics.correctness)}</td>
      <td className="right num">{share(r.metrics.answer_faithful)}</td>
      <td className="right num">{share(r.metrics.answer_relevancy)}</td>
      <td className="num">{r.day}</td>
    </tr>
  )
}

function AnswerItem({ a, run }: { a: JudgedAnswer; run: AnswerRun | undefined }) {
  const [open, setOpen] = useState(false)
  return (
    <li>
      <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>
          <Verdict v={a.faithfulness} />
          <span className="judgedq">{a.question}</span>
          <span className="muted judgedrun">
            {run ? `${SETS[run.set] ?? run.set} · ${run.system} · ${modelName(run.model)}` : a.run}
          </span>
        </summary>
        {open && (
          <div className="judgedbody">
            <div className="pair">
              <div>
                <div className="label">Reference answer</div>
                <p>{a.reference ?? 'The set words this question differently now.'}</p>
              </div>
              <div>
                <div className="label">
                  Answer {a.relevancy && a.relevancy !== 'relevant' && <Verdict v={a.relevancy} />}
                </div>
                <p>{a.answer || 'No answer.'}</p>
              </div>
            </div>
            <div className="jurors">
              {Object.entries(a.jurors).map(([name, j]) => (
                <JurorCard key={name} name={name} verdict={j.faithfulness} problem={j.problem} claims={j.claims} />
              ))}
            </div>
          </div>
        )}
      </details>
    </li>
  )
}

function Bullets({ judged }: { judged: Judged['summary'] }) {
  const [run, setRun] = useState<string | null>(null)
  const [doubtedOnly, setDoubtedOnly] = useState(false)
  const runs = new Map(judged.runs.map((r) => [r.id, r]))
  const inRun = judged.bullets.filter((b) => run === null || b.run === run)
  const shown = inRun.filter((b) => !doubtedOnly || b.verdict !== 'supported')
  return (
    <>
      <div className="scroll">
        <table className="table">
          <thead>
            <tr>
              <th>Report</th>
              <th>Method</th>
              <th>Model</th>
              <th className="right">Bullets</th>
              <th className="right">Supported</th>
              <th className="right">Targets F1</th>
              <th>Day</th>
            </tr>
          </thead>
          <tbody>
            {judged.runs.map((r) => (
              <SummaryRow key={r.id} r={r} count={judged.bullets.filter((b) => b.run === r.id).length}
                selected={run === r.id} onPick={() => setRun(run === r.id ? null : r.id)} />
            ))}
          </tbody>
        </table>
      </div>
      <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
        <div role="group" aria-label="Show" className="segmented">
          <button type="button" aria-pressed={!doubtedOnly} onClick={() => setDoubtedOnly(false)}>
            All <span className="num">{inRun.length}</span>
          </button>
          <button type="button" aria-pressed={doubtedOnly} onClick={() => setDoubtedOnly(true)}>
            Not fully supported <span className="num">{inRun.filter((b) => b.verdict !== 'supported').length}</span>
          </button>
        </div>
        {run !== null && (
          <button type="button" className="linkbtn" onClick={() => setRun(null)}>
            Show every run
          </button>
        )}
      </div>
      <ul className="judged" aria-label="Judged summary bullets">
        {shown.map((b, i) => (
          <BulletItem key={`${b.run}-${i}`} b={b} run={runs.get(b.run)} />
        ))}
      </ul>
    </>
  )
}

function SummaryRow({ r, count, selected, onPick }: { r: SummaryRun; count: number; selected: boolean; onPick: () => void }) {
  return (
    <tr className={`clickable${selected ? ' picked' : ''}`} onClick={onPick}>
      <th scope="row">{r.doc_id}</th>
      <td>{r.method}</td>
      <td>{modelName(r.model)}</td>
      <td className="right num">{count}</td>
      <td className="right num">{share(r.metrics.support)}</td>
      <td className="right num">{share(r.metrics.targets_f1)}</td>
      <td className="num">{r.day}</td>
    </tr>
  )
}

function BulletItem({ b, run }: { b: JudgedBullet; run: SummaryRun | undefined }) {
  const [open, setOpen] = useState(false)
  return (
    <li>
      <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>
          <Verdict v={b.verdict} />
          <span className="judgedq">{b.text}</span>
          <span className="muted judgedrun">
            {b.topic} · {b.pages.length ? pages(b.pages) : 'no page'}
            {run && ` · ${run.method} ${run.day}`}
          </span>
        </summary>
        {open && (
          <div className="judgedbody">
            <div className="jurors">
              {Object.entries(b.jurors).map(([name, j]) => (
                <JurorCard key={name} name={name} verdict={j.verdict} problem={j.problem} />
              ))}
            </div>
            {Object.keys(b.jurors).length < 3 && <p className="muted">One juror’s call failed; the verdict is the others’.</p>}
          </div>
        )}
      </details>
    </li>
  )
}

/** The answers of this app someone put to the jury with "Ask the jury", newest first. */
function AskedInTheApp({ answers }: { answers: AppJudged[] }) {
  const scope = useContext(ScopeContext)
  const names = new Map((scope?.reports ?? []).map((r) => [r.doc_id, `${shortName(r)} · ${yearLabel(r.fiscal_year)}`]))
  if (answers.length === 0)
    return (
      <p className="muted">
        No answer of this app has been put to the jury yet: press “Ask the jury” under an answer on Ask. Its verdict
        then shows here, kept with the answer for 30 days.
      </p>
    )
  return (
    <ul className="judged" aria-label="Answers asked about in the app">
      {answers.map((a) => (
        <AppItem key={a.answer_id} a={a} names={names} />
      ))}
    </ul>
  )
}

function AppItem({ a, names }: { a: AppJudged; names: Map<string, string> }) {
  const [open, setOpen] = useState(false)
  const reports = a.doc_ids.map((d) => names.get(d) ?? d).join(', ')
  return (
    <li>
      <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>
          <Verdict v={a.faithfulness} />
          <span className="judgedq">{a.question}</span>
          <span className="muted judgedrun">
            {reports} · {day(a.at.slice(0, 10))}
          </span>
        </summary>
        {open && (
          <div className="judgedbody">
            <div>
              <div className="label">
                Answer {a.relevancy && a.relevancy !== 'relevant' && <Verdict v={a.relevancy} />}
              </div>
              <p>{a.answer}</p>
            </div>
            <div className="jurors">
              {Object.entries(a.jurors).map(([name, j]) => (
                <JurorCard key={name} name={name} verdict={j.faithfulness} problem={j.problem} claims={j.claims} />
              ))}
            </div>
            {a.cost_usd !== null && (
              <p className="muted">
                {a.unanimous ? 'All jurors agree' : 'The jurors split'} · ${a.cost_usd.toFixed(3)}
              </p>
            )}
          </div>
        )}
      </details>
    </li>
  )
}
