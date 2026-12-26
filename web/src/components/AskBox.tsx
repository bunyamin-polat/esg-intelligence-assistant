import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { api, type Answer, type Citation, type JuryVerdict } from '../api'
import { turns } from '../lib/conversation'
import { doing } from '../lib/progress'
import { JurorCard, Verdict } from './Jury'
import { PageDrawer, type PageRef } from './PageDrawer'

export interface Asked {
  question: string
  docIds: string[]
  answer?: Answer
  error?: string
}

const KEPT = 30 // questions a conversation keeps

/** The conversation's id: kept with it for the tab, new for a new conversation. The server
 * keeps the conversation's turns under it; the turns sent with each question stand in when it
 * holds none. */
function conversationId(key: string | undefined): string {
  const kept = key ? sessionStorage.getItem(`${key}:id`) : null
  return kept ?? newId()
}

const newId = () => crypto.randomUUID()

/** The conversation kept under `key` for this browser tab, so it is still there after another
 * screen or a reload; a stored one that does not read is dropped. */
function stored(key: string | undefined): Asked[] {
  if (!key) return []
  try {
    const list = JSON.parse(sessionStorage.getItem(key) ?? '[]')
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}

/** A question box with its answers; each source opens its page. As a chat, the conversation runs
 * top to bottom with the box under it; otherwise the box comes first and the newest answer under it.
 * With `storageKey`, the conversation stays for the browser tab and can be started anew. */
export function AskBox({
  docIds,
  names,
  placeholder,
  examples = [],
  autoFocus = false,
  chat = false,
  storageKey,
  onAnswer,
}: {
  docIds: string[]
  names: Record<string, string>
  placeholder: string
  examples?: string[]
  autoFocus?: boolean
  chat?: boolean
  storageKey?: string
  onAnswer?: (answer: Answer) => void
}) {
  const [question, setQuestion] = useState('')
  const [asked, setAsked] = useState<Asked[]>(() => stored(storageKey)) // oldest first
  const [conversation, setConversation] = useState(() => conversationId(storageKey))
  const [pending, setPending] = useState<string | null>(null)
  const [steps, setSteps] = useState<string[]>([]) // the steps of the pending question that ended
  const [page, setPage] = useState<PageRef | null>(null)
  const end = useRef<HTMLDivElement>(null)
  const busy = pending !== null

  useEffect(() => {
    if (chat) end.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }, [chat, asked.length, pending])

  useEffect(() => {
    if (!storageKey) return
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(asked.slice(-KEPT)))
      sessionStorage.setItem(`${storageKey}:id`, conversation)
    } catch {
      // storage full or blocked: the conversation still runs, it is only not kept
    }
  }, [storageKey, asked, conversation])

  const ask = async (text: string) => {
    const q = text.trim()
    if (q.length < 3 || busy || docIds.length === 0) return
    setPending(q)
    setSteps([])
    setQuestion('')
    try {
      const answer = await api.askStream(q, docIds, turns(asked), conversation, (step) =>
        setSteps((list) => [...list, step]),
      )
      setAsked((list) => [...list, { question: q, docIds, answer }])
      onAnswer?.(answer)
    } catch (e) {
      setAsked((list) => [...list, { question: q, docIds, error: (e as Error).message }])
    } finally {
      setPending(null)
    }
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    void ask(question)
  }
  const open = (group: Citation[]) => {
    const c = group[0]
    const p = c.pages[0]
    const boxes = group.flatMap((g) => g.boxes.filter((b) => b.page === p).map((b) => b.bbox))
    setPage({ docId: c.doc_id, page: p, boxes, title: names[c.doc_id] ?? c.doc_id })
  }

  const form = (
    <form onSubmit={submit} className={chat ? 'composer' : 'askform'}>
      <label htmlFor="question" className="sr-only">
        Question
      </label>
      <input
        id="question"
        className="question"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
        placeholder={placeholder}
        autoFocus={autoFocus}
        disabled={busy}
        autoComplete="off"
      />
      <button type="submit" className="btn primary" disabled={busy || docIds.length === 0}>
        {busy ? 'Reading…' : 'Ask'}
      </button>
    </form>
  )
  const tries = asked.length === 0 && !busy && examples.length > 0 && (
    <div className="tries">
      <span className="label">Try one of these</span>
      <div className="examples">
        {examples.map((x) => (
          <button key={x} type="button" className="example" onClick={() => void ask(x)}>
            {x}
          </button>
        ))}
      </div>
    </div>
  )
  const waiting = pending && (
    <article className="answer">
      <h2 className="asked">{pending}</h2>
      <p className="muted" aria-live="polite">
        {doing(steps, docIds.length > 1)}
      </p>
    </article>
  )
  const cards = asked.map((a, i) => (
    <AnswerCard key={`${i}-${a.question}`} asked={a} names={names} open={open} conversation={conversation} />
  ))
  return (
    <section aria-label="Ask" className={chat ? 'chat' : 'askbox'}>
      {chat ? (
        <>
          {storageKey && asked.length > 0 && !busy && (
            <div className="threadbar">
              <span className="muted">
                {asked.length} {asked.length === 1 ? 'question' : 'questions'} · kept while this tab is open
              </span>
              <button
                type="button"
                className="linkbtn"
                onClick={() => {
                  setAsked([])
                  setConversation(newId())
                }}
              >
                New conversation
              </button>
            </div>
          )}
          <div className="thread">
            {tries}
            {cards}
            {waiting}
            <div ref={end} className="threadend" />
          </div>
          {form}
        </>
      ) : (
        <>
          {form}
          {tries}
          {waiting}
          {cards.reverse()}
        </>
      )}
      {page && <PageDrawer at={page} onClose={() => setPage(null)} />}
    </section>
  )
}

// A route the chart on the Compare screen can show.
const CHARTED = new Set(['metric', 'trend', 'compare'])

function AnswerCard({
  asked,
  names,
  open,
  conversation,
}: {
  asked: Asked
  names: Record<string, string>
  open: (group: Citation[]) => void
  conversation: string
}) {
  const a = asked.answer
  const sums = a?.citations.filter((c) => !c.doc_id) ?? []
  const metric = a?.found && a.route && CHARTED.has(a.route.intent) ? a.route.metrics[0] : undefined
  return (
    <article className="answer">
      <h2 className="asked">{asked.question}</h2>
      {a?.understood_as && (
        <p className="understood">
          <span className="label">Understood as</span> {a.understood_as}
        </p>
      )}
      {asked.error && (
        <p className="error" style={{ padding: 0 }}>
          {asked.error}
        </p>
      )}
      {a && (
        <>
          <p className="reply">{a.answer || 'No answer: the model’s reply could not be read.'}</p>
          <p className="meta">
            {a.found && a.verified && <span className="ok">✓ Every number is in its sources</span>}
            {a.found && !a.verified && (
              <span className="warn">⚠ Not found in the sources: {a.unverified.join(', ') || 'a citation'}</span>
            )}
            {!a.found && !a.off_topic && <span>The reports do not answer this</span>}
            {a.off_topic && <span>Outside the reports</span>}
            {metric && <Link to={`/compare?metric=${metric}`}>See this on a chart →</Link>}
          </p>
          {(a.cautions ?? []).map((c) => (
            <p key={c} className="warn caution">
              ⚠ {c}
            </p>
          ))}
          <Sources citations={a.citations} names={names} open={open} />
          {sums.length > 0 && (
            <details className="calc">
              <summary>How it was calculated</summary>
              <p className="muted">
                Converted, ranked or added by the app from the values in the sources, not by the language model.
              </p>
              <ul>
                {sums.map((c) => (
                  <li key={c.id}>{c.text.replace(' · computed by code', '')}</li>
                ))}
              </ul>
            </details>
          )}
          <MarkAnswer asked={asked} conversation={conversation} />
          <AskJury answer={a} />
        </>
      )}
    </article>
  )
}

/** Was the answer right? The reader's mark goes to the server with the answer, its sources and
 * the conversation, so an answer marked wrong can become a question of an evaluation (T175). */
function MarkAnswer({ asked, conversation }: { asked: Asked; conversation: string }) {
  const [state, setState] = useState<'ask' | 'note' | 'sent' | 'failed'>('ask')
  const [note, setNote] = useState('')
  const a = asked.answer
  if (!a) return null
  const send = async (verdict: 'right' | 'wrong') => {
    const pages = a.citations.filter((c) => c.doc_id).flatMap((c) => c.pages.map((page) => `${c.doc_id}|${page}`))
    const sources = [...new Set(pages)].slice(0, 40).map((s) => {
      const [doc_id, page] = s.split('|')
      return { doc_id, page: Number(page) }
    })
    try {
      await api.feedback({
        verdict, question: asked.question, understood_as: a.understood_as ?? null, answer: a.answer,
        found: a.found, doc_ids: asked.docIds, sources, conversation_id: conversation, note: note.trim(),
      })
      setState('sent')
    } catch {
      setState('failed')
    }
  }
  if (state === 'sent') return <p className="mark muted">Thanks: kept to check the answers.</p>
  if (state === 'note')
    return (
      <form
        className="mark"
        aria-label="What is wrong"
        onSubmit={(e) => {
          e.preventDefault()
          void send('wrong')
        }}
      >
        <input
          className="select"
          aria-label="What is wrong (optional)"
          placeholder="What is wrong? (optional)"
          maxLength={1000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <button type="submit" className="linkbtn">
          Send
        </button>
        <button type="button" className="linkbtn" onClick={() => setState('ask')}>
          Cancel
        </button>
      </form>
    )
  return (
    <p className="mark">
      <span className="muted">Was this right?</span>
      <button type="button" className="linkbtn" onClick={() => void send('right')}>
        Right
      </button>
      <button type="button" className="linkbtn" onClick={() => setState('note')}>
        Wrong
      </button>
      {state === 'failed' && <span className="error">Not kept; try again.</span>}
    </p>
  )
}

/** Ask the jury: three models of other families (GPT, Gemini, Claude) check each claim of the
 * answer against the text it was given; a verdict holds when two agree (esg.qa.jury). The server
 * keeps the verdict, so asking about the same answer again costs nothing. */
function AskJury({ answer }: { answer: Answer }) {
  const [state, setState] = useState<'idle' | 'asking' | 'done' | 'failed'>('idle')
  const [verdict, setVerdict] = useState<JuryVerdict | null>(null)
  const [error, setError] = useState('')
  const answerId = answer.answer_id
  if (!answerId) return null
  const ask = async () => {
    setState('asking')
    try {
      setVerdict(await api.askJury(answerId))
      setState('done')
    } catch (e) {
      setError((e as Error).message)
      setState('failed')
    }
  }
  if (state === 'asking')
    return (
      <p className="mark muted" role="status">
        The jury is reading the answer and its sources…
      </p>
    )
  if (state === 'done' && verdict) {
    const jurors = Object.entries(verdict.jurors)
    const failed = Object.entries(verdict.failed)
    const asked = jurors.length + failed.length
    return (
      <section className="jury" aria-label="The jury">
        <div className="juryhead">
          <strong>The jury</strong>
          <Verdict v={verdict.faithfulness} />
          {verdict.relevancy && verdict.relevancy !== 'relevant' && <Verdict v={verdict.relevancy} />}
          <span className="muted">
            {jurors.length} of {asked} jurors{verdict.unanimous && jurors.length > 1 ? ', all agree' : ''} ·{' '}
            {verdict.cached ? 'asked before, at no cost' : `$${verdict.cost_usd.toFixed(3)} · ${verdict.seconds} s`}
          </span>
        </div>
        <div className="jurors">
          {jurors.map(([name, j]) => (
            <JurorCard key={name} name={name} verdict={j.faithfulness} problem={j.problem} claims={j.claims} />
          ))}
        </div>
        {failed.map(([name, why]) => (
          <p key={name} className="warn">
            {name} did not answer: {why}
          </p>
        ))}
        {!verdict.complete && (
          <button type="button" className="linkbtn" onClick={() => void ask()}>
            Ask the jury again
          </button>
        )}
      </section>
    )
  }
  return (
    <p className="mark">
      <button type="button" className="linkbtn" onClick={() => void ask()}>
        Ask the jury
      </button>
      <span className="muted">
        GPT, Gemini and Claude check each claim against the sources the answer was given; about $0.03–0.04 on your
        key
      </span>
      {state === 'failed' && <span className="error">{error}</span>}
    </p>
  )
}

const FIRST = 4

/** The cited pages as cards, one per page of a report: where it is, what it says, a link to it. */
function Sources({
  citations,
  names,
  open,
}: {
  citations: Citation[]
  names: Record<string, string>
  open: (group: Citation[]) => void
}) {
  const [all, setAll] = useState(false)
  const groups = new Map<string, Citation[]>()
  for (const c of citations) {
    if (!c.doc_id || c.pages.length === 0) continue
    const key = `${c.doc_id}|${c.pages[0]}`
    groups.set(key, [...(groups.get(key) ?? []), c])
  }
  const list = [...groups.values()]
  if (list.length === 0) return null
  const shown = all ? list : list.slice(0, FIRST)
  return (
    <section aria-label="Sources" className="sources">
      <h3 className="label">Sources · {list.length}</h3>
      <ul className="srccards">
        {shown.map((group) => {
          const c = group[0]
          const name = names[c.doc_id] ?? c.doc_id
          const [heading, text] = excerpt(c)
          return (
            <li key={`${c.doc_id}|${c.pages[0]}`}>
              <button
                type="button"
                className="srccard"
                aria-label={`View source: ${name}, p. ${c.pages[0]}`}
                onClick={() => open(group)}
              >
                <span className="srchead">
                  <PdfIcon />
                  <span className="srcname">{name}</span>
                  <span className="num srcpage">p. {c.pages[0]}</span>
                </span>
                {heading && <span className="srctitle">{heading}</span>}
                <span className="srctext">{text}</span>
                <span className="srcfoot">
                  {group.length > 1 ? <span>{group.length} values on this page</span> : <span />}
                  <span className="srcopen">View source</span>
                </span>
              </button>
            </li>
          )
        })}
      </ul>
      {list.length > FIRST && (
        <button type="button" className="linkbtn" onClick={() => setAll((x) => !x)}>
          {all ? 'Show fewer' : `Show all ${list.length} sources`}
        </button>
      )}
    </section>
  )
}

/** A passage's section heading and the start of its text; a fact is its text, without the
 * report and page the card already names. */
function excerpt(c: Citation): [string, string] {
  if (c.kind === 'fact') return ['', c.text.replace(/ · [^·]+, pp?\. [\d, ]+$/, '')]
  const [first, ...rest] = c.text.split('\n')
  const body = rest.join(' ').replace(/\s+/g, ' ').trim()
  const [heading, words] = body ? [first.trim(), body] : ['', first.trim()]
  return [heading, words.length > 170 ? `${words.slice(0, 170).replace(/\s\S*$/, '')}…` : words]
}

function PdfIcon() {
  return (
    <svg width="14" height="16" viewBox="0 0 14 16" aria-hidden="true" className="pdficon">
      <path d="M1 1h8l4 4v10H1z" fill="none" stroke="currentColor" strokeWidth="1.3" />
      <path d="M9 1v4h4" fill="none" stroke="currentColor" strokeWidth="1.3" />
      <text x="7" y="12.5" textAnchor="middle" fontSize="4.6" fontWeight="700" fill="currentColor">
        PDF
      </text>
    </svg>
  )
}
