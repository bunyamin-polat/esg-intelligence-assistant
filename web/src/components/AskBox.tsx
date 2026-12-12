import { useState, type FormEvent } from 'react'
import { api, type Answer, type Citation } from '../api'
import { PageDrawer, type PageRef } from './PageDrawer'

export interface Asked {
  question: string
  docIds: string[]
  answer?: Answer
  error?: string
}

/** A question box with its answers, newest first; each source opens its page. */
export function AskBox({
  docIds,
  names,
  placeholder,
  examples = [],
  autoFocus = false,
}: {
  docIds: string[]
  names: Record<string, string>
  placeholder: string
  examples?: string[]
  autoFocus?: boolean
}) {
  const [question, setQuestion] = useState('')
  const [asked, setAsked] = useState<Asked[]>([])
  const [busy, setBusy] = useState(false)
  const [page, setPage] = useState<PageRef | null>(null)

  const ask = async (text: string) => {
    const q = text.trim()
    if (q.length < 3 || busy || docIds.length === 0) return
    setBusy(true)
    setQuestion(q)
    try {
      const answer = await api.ask(q, docIds)
      setAsked((list) => [{ question: q, docIds, answer }, ...list])
      setQuestion('')
    } catch (e) {
      setAsked((list) => [{ question: q, docIds, error: (e as Error).message }, ...list])
    } finally {
      setBusy(false)
    }
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    void ask(question)
  }
  const open = (c: Citation) => {
    const p = c.pages[0]
    if (!c.doc_id || p === undefined) return
    const boxes = c.boxes.filter((b) => b.page === p).map((b) => b.bbox)
    setPage({ docId: c.doc_id, page: p, boxes, title: names[c.doc_id] ?? c.doc_id })
  }

  return (
    <section aria-label="Ask" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <form onSubmit={submit} style={{ display: 'flex', gap: 8 }}>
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
        />
        <button type="submit" className="btn primary" disabled={busy || docIds.length === 0} style={{ height: 48 }}>
          {busy ? 'Reading…' : 'Ask'}
        </button>
      </form>
      {asked.length === 0 && examples.length > 0 && !busy && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span className="label">Try</span>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            {examples.map((x) => (
              <button key={x} type="button" className="example" onClick={() => void ask(x)}>
                {x}
              </button>
            ))}
          </div>
        </div>
      )}
      {busy && <p className="muted">Reading the reports… usually a few seconds.</p>}
      {asked.map((a, i) => (
        <AnswerCard key={`${a.question}-${asked.length - i}`} asked={a} names={names} open={open} />
      ))}
      {page && <PageDrawer at={page} onClose={() => setPage(null)} />}
    </section>
  )
}

function AnswerCard({ asked, names, open }: { asked: Asked; names: Record<string, string>; open: (c: Citation) => void }) {
  const a = asked.answer
  return (
    <article className="answer">
      <h2 className="asked">{asked.question}</h2>
      {asked.error && <p className="error" style={{ padding: 0 }}>{asked.error}</p>}
      {a && (
        <>
          <p className="reply">{a.answer || 'No answer: the model’s reply could not be read.'}</p>
          <p className="meta">
            {a.found && a.verified && <span className="ok">✓ Every number found in its sources</span>}
            {a.found && !a.verified && (
              <span className="warn">⚠ Not found in the sources: {a.unverified.join(', ') || 'a citation'}</span>
            )}
            {!a.found && <span>The reports do not answer this</span>}
            <span>{a.system === 'graph' ? 'Values from the KPI tables, computed by code' : 'From the report’s text and tables'}</span>
            <span>{a.seconds.toFixed(1)} s</span>
          </p>
          {a.citations.length > 0 && (
            <ol className="sources">
              {a.citations.map((c) => (
                <li key={c.id}>
                  {c.doc_id ? (
                    <button type="button" className="source" onClick={() => open(c)}>
                      <span className="where">
                        {names[c.doc_id] ?? c.doc_id} · {c.pages.length === 1 ? 'p.' : 'pp.'} {c.pages.join(', ')}
                      </span>
                      <span className="what">{c.text}</span>
                    </button>
                  ) : (
                    <span className="source static">
                      <span className="where">Computed by code</span>
                      <span className="what">{c.text}</span>
                    </span>
                  )}
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </article>
  )
}
