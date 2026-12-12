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
  const pages = a?.citations.filter((c) => c.doc_id && c.pages.length > 0) ?? []
  const sums = a?.citations.filter((c) => !c.doc_id) ?? []
  return (
    <article className="answer">
      <h2 className="asked">{asked.question}</h2>
      {asked.error && <p className="error" style={{ padding: 0 }}>{asked.error}</p>}
      {a && (
        <>
          <p className="reply">{a.answer || 'No answer: the model’s reply could not be read.'}</p>
          {pages.length > 0 && (
            <div className="cites">
              <span className="label">Sources</span>
              {pages.map((c, i) => (
                <button key={c.id} type="button" className="cite" title={c.text} onClick={() => open(c)}>
                  <span className="n">{i + 1}</span>
                  {names[c.doc_id] ?? c.doc_id} · p. {c.pages.join(', ')}
                </button>
              ))}
            </div>
          )}
          <p className="meta">
            {a.found && a.verified && <span className="ok">✓ Every number is in its sources</span>}
            {a.found && !a.verified && (
              <span className="warn">⚠ Not found in the sources: {a.unverified.join(', ') || 'a citation'}</span>
            )}
            {!a.found && <span>The reports do not answer this</span>}
          </p>
          {sums.length > 0 && (
            <details className="calc">
              <summary>How it was calculated</summary>
              <p className="muted">Converted, ranked or added by the app from the values in the sources, not by the language model.</p>
              <ul>
                {sums.map((c) => (
                  <li key={c.id}>{c.text.replace(' · computed by code', '')}</li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </article>
  )
}
