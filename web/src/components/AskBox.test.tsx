import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Answer } from '../api'
import { doing } from '../lib/progress'
import { AskBox } from './AskBox'

const ANSWER: Answer = {
  answer: 'Amazon reported the highest Scope 1 emissions: 15.37 MMT CO2e in 2025.',
  found: true, value: null, unit: null, system: 'graph',
  route: { intent: 'compare', metrics: ['scope1'], companies: [], years: [] },
  verified: true, unverified: [], seconds: 3.04,
  citations: [
    { n: 1, id: 'fact:a', kind: 'fact', doc_id: 'amazon_fy2025_sr', pages: [46],
      text: 'Scope 1 emissions, Amazon 2025: 15.37 MMT CO2e · Amazon, 2025 Sustainability Report, p. 46', boxes: [{ page: 46, bbox: [391.3, 191.8, 409.5, 196.9] }] },
    { n: 2, id: 'ranking:scope1', kind: 'fact', doc_id: '', pages: [],
      text: 'Ranking by Scope 1 emissions: Amazon > Alphabet > NVIDIA', boxes: [] },
  ],
  cautions: [],
  valid: true,
}

/** The answer as the API streams it: each step, then the answer, as server-sent events. */
function streamed(answer: Answer, steps = ['understand', 'retrieve', 'answer']) {
  const events = [...steps.map((step) => ({ type: 'step', step })), { type: 'answer', ...answer }]
  const body = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('')
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

const inRouter = (ui: ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>)

const NAMES = { amazon_fy2025_sr: 'Amazon · 2025', nvidia_fy2025_sr: 'NVIDIA · FY25' }

describe('AskBox', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('shows a target as a source with its first page', async () => {
    const goal = 'Target, NVIDIA: Halve Scope 1 and 2 · level 50% · by FY30 · status new'
    const target = { n: 1, id: 'target:nvidia_fy2025_sr:4', kind: 'fact' as const, doc_id: 'nvidia_fy2025_sr',
      pages: [12, 39], text: `${goal} · NVIDIA, FY25 Sustainability Report, pp. 12, 39`, boxes: [] }
    vi.stubGlobal('fetch', vi.fn(async () => streamed({ ...ANSWER, citations: [target] })))
    inRouter(<AskBox chat docIds={['nvidia_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Targets?{Enter}')
    const card = await screen.findByRole('button', { name: 'View source: NVIDIA · FY25, p. 12' })
    expect(card).toHaveTextContent(goal)
    expect(card).not.toHaveTextContent('Sustainability Report')
  })

  it('says what a check flagged about the values an answer cites', async () => {
    const caution = 'Amazon 2025: The table does not say whether this is market- or location-based'
    vi.stubGlobal('fetch', vi.fn(async () => streamed({ ...ANSWER, cautions: [caution] })))
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Scope 2?{Enter}')
    expect(await screen.findByText(`⚠ ${caution}`)).toBeInTheDocument()
  })

  it('sends the question with the reports in scope and shows the answer with its sources', async () => {
    const fetch = vi.fn().mockImplementation(async () => streamed(ANSWER))
    vi.stubGlobal('fetch', fetch)
    inRouter(<AskBox chat docIds={['nvidia_fy2025_sr', 'amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    expect(fetch).toHaveBeenCalledWith('/api/ask/stream', expect.objectContaining({ method: 'POST' }))
    const sent = JSON.parse(fetch.mock.calls[0][1].body)
    expect(sent).toMatchObject({ question: 'Who emits most?', doc_ids: ['nvidia_fy2025_sr', 'amazon_fy2025_sr'],
      history: [] })
    expect(sent.conversation_id).toMatch(/^[0-9a-f-]{36}$/)
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    expect(screen.getByText('✓ Every number is in its sources')).toBeInTheDocument()
    expect(screen.getByText('How it was calculated')).toBeInTheDocument()
    expect(screen.getByText('Ranking by Scope 1 emissions: Amazon > Alphabet > NVIDIA')).not.toBeVisible()
    await userEvent.click(screen.getByText('How it was calculated'))
    expect(screen.getByText('Ranking by Scope 1 emissions: Amazon > Alphabet > NVIDIA')).toBeVisible()
    expect(screen.getByRole('link', { name: 'See this on a chart →' })).toHaveAttribute('href', '/compare?metric=scope1')
    const source = screen.getByRole('button', { name: 'View source: Amazon · 2025, p. 46' })
    expect(source).toHaveTextContent('Scope 1 emissions, Amazon 2025: 15.37 MMT CO2e')
    expect(source).not.toHaveTextContent('Sustainability Report')
    await userEvent.click(source)
    expect(screen.getByRole('img', { name: /page 46/ })).toHaveAttribute(
      'src', '/api/reports/amazon_fy2025_sr/pages/46?box=391.3%2C191.8%2C409.5%2C196.9&scale=2')
  })

  it('keeps a reader’s mark on an answer, with a note when it is wrong', async () => {
    const fetch = vi.fn().mockImplementation(async (url: string) =>
      url === '/api/feedback' ? new Response(JSON.stringify({ id: 1 }), { status: 201 }) : streamed(ANSWER))
    vi.stubGlobal('fetch', fetch)
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    await userEvent.click(await screen.findByRole('button', { name: 'Wrong' }))
    await userEvent.type(screen.getByRole('textbox', { name: 'What is wrong (optional)' }), 'Amazon is 2024{Enter}')
    expect(await screen.findByText('Thanks: kept to check the answers.')).toBeInTheDocument()
    const call = fetch.mock.calls.find(([url]) => url === '/api/feedback')!
    const mark = JSON.parse(call[1].body)
    expect(mark).toMatchObject({
      verdict: 'wrong', question: 'Who emits most?', answer: ANSWER.answer, found: true,
      doc_ids: ['amazon_fy2025_sr'], sources: [{ doc_id: 'amazon_fy2025_sr', page: 46 }], note: 'Amazon is 2024',
    })
    expect(mark.conversation_id).toMatch(/^[0-9a-f-]{36}$/)
  })

  it('asks the jury about an answer and shows each juror’s claims with the reasons', async () => {
    const juror = (faithfulness: 'supported' | 'partly', problem = '') => ({
      faithfulness, relevancy: 'relevant', problem,
      claims: [{ claim: 'Amazon emitted 15.37 MMT CO2e in 2025.', verdict: faithfulness === 'supported' ? 'supported' : 'not_supported', reason: 'F1 gives it.' }],
    })
    const verdict = {
      answer_id: 'abc123', faithfulness: 'supported', relevancy: 'relevant', unanimous: false,
      jurors: { 'gpt-6.2-sol': juror('supported'), 'gemini-4-hydrogen': juror('partly', 'The year is not in F1.') },
      failed: { 'claude-sonnet-5.5': 'APITimeoutError: timed out' }, complete: false, cost_usd: 0.0234, seconds: 21.5,
      cached: false,
    }
    const fetch = vi.fn().mockImplementation(async (url: string) =>
      url === '/api/answers/abc123/jury'
        ? new Response(JSON.stringify(verdict), { status: 200 })
        : streamed({ ...ANSWER, answer_id: 'abc123' }))
    vi.stubGlobal('fetch', fetch)
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    await userEvent.click(await screen.findByRole('button', { name: 'Ask the jury' }))
    const jury = await screen.findByRole('region', { name: 'The jury' })
    expect(fetch).toHaveBeenCalledWith('/api/answers/abc123/jury', expect.objectContaining({ method: 'POST' }))
    expect(jury).toHaveTextContent('2 of 3 jurors · $0.023 · 21.5 s')
    const gemini = screen.getByRole('region', { name: 'gemini-4-hydrogen' })
    expect(gemini).toHaveTextContent('Partly supported')
    expect(gemini).toHaveTextContent('The year is not in F1.')
    expect(gemini).toHaveTextContent('✗Amazon emitted 15.37 MMT CO2e in 2025. F1 gives it.')
    expect(screen.getByText('claude-sonnet-5.5 did not answer: APITimeoutError: timed out')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ask the jury again' })).toBeInTheDocument()
  })

  it('says a verdict given before cost nothing, and why the jury could not be asked', async () => {
    const kept = {
      answer_id: 'abc123', faithfulness: 'partly', relevancy: 'partial', unanimous: true, failed: {}, complete: true,
      jurors: { 'gpt-6.2-sol': { faithfulness: 'partly', relevancy: 'partial', problem: '', claims: [] } },
      cost_usd: 0.03, seconds: 20, cached: true,
    }
    let refuse = true
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) => {
      if (url !== '/api/answers/abc123/jury') return streamed({ ...ANSWER, answer_id: 'abc123' })
      return refuse
        ? new Response(JSON.stringify({ detail: 'Asking the jury needs OPENROUTER_API_KEY: add it to .env' }), { status: 409 })
        : new Response(JSON.stringify(kept), { status: 200 })
    }))
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    await userEvent.click(await screen.findByRole('button', { name: 'Ask the jury' }))
    expect(await screen.findByText('Asking the jury needs OPENROUTER_API_KEY: add it to .env')).toBeInTheDocument()
    refuse = false
    await userEvent.click(screen.getByRole('button', { name: 'Ask the jury' }))
    const jury = await screen.findByRole('region', { name: 'The jury' })
    expect(jury).toHaveTextContent('Partly supportedPartly relevant1 of 1 jurors · asked before, at no cost')
    expect(screen.queryByRole('button', { name: 'Ask the jury again' })).not.toBeInTheDocument()
  })

  it('offers no jury for an answer the server did not keep', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => streamed({ ...ANSWER, answer_id: null })))
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ask the jury' })).not.toBeInTheDocument()
  })

  it('asks an example question and shows an error from the API', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 409, statusText: 'Conflict', json: async () => ({ detail: 'x is not indexed yet' }) }))
    inRouter(<AskBox docIds={['nvidia_fy2025_sr']} names={NAMES} placeholder="Ask" examples={['What is Scope 1?']} />)
    await userEvent.click(screen.getByRole('button', { name: 'What is Scope 1?' }))
    expect(await screen.findByText('x is not indexed yet')).toBeInTheDocument()
  })
})

describe('AskBox conversation', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('keeps the conversation for the tab, back from another screen, until a new one is started', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => streamed(ANSWER)))
    const box = <AskBox chat storageKey="chat:test" docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />
    const first = inRouter(box)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    expect(await screen.findByText(ANSWER.answer)).toBeInTheDocument()
    first.unmount() // another screen
    inRouter(box)
    expect(screen.getByText(ANSWER.answer)).toBeInTheDocument()
    expect(screen.getByText(/1 question · kept while this tab is open/)).toBeInTheDocument()
    const kept = sessionStorage.getItem('chat:test:id')
    expect(kept).toMatch(/^[0-9a-f-]{36}$/) // the same conversation, back from another screen
    await userEvent.click(screen.getByRole('button', { name: 'New conversation' }))
    expect(screen.queryByText(ANSWER.answer)).not.toBeInTheDocument()
    expect(sessionStorage.getItem('chat:test')).toBe('[]')
    expect(sessionStorage.getItem('chat:test:id')).not.toBe(kept) // a new id for the server
  })
})

describe('AskBox sources', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('opens a source over the answer and goes back to it, zooming in between', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => streamed(ANSWER)))
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    await userEvent.click(await screen.findByRole('button', { name: /View source: Amazon · 2025, p. 46/ }))
    const page = screen.getByRole('img', { name: /page 46/ })
    // drawn into the body, over any panel the answer sits in (a sticky chat beside a report)
    expect(page.closest('.drawerlayer')?.parentElement).toBe(document.body)
    expect(page).toHaveStyle({ width: '100%' })
    await userEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
    expect(page).toHaveStyle({ width: '125%' })
    expect(page.getAttribute('src')).toContain('scale=2')
    await userEvent.click(screen.getByRole('button', { name: '← Back' }))
    expect(screen.queryByRole('img', { name: /page 46/ })).not.toBeInTheDocument()
    expect(screen.getByText(ANSWER.answer)).toBeInTheDocument()
  })
})

describe('AskBox follow-ups', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('sends the conversation along and shows how a follow-up was understood', async () => {
    const followUp = { ...ANSWER, answer: 'Amazon: 14.22 MMT CO2e in 2023.', understood_as: 'Which company emitted most Scope 1 in 2023?' }
    const fetch = vi.fn().mockImplementationOnce(async () => streamed(ANSWER))
      .mockImplementationOnce(async () => streamed(followUp))
    vi.stubGlobal('fetch', fetch)
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    const box = screen.getByRole('textbox', { name: 'Question' })
    await userEvent.type(box, 'Who emits most?{Enter}')
    await screen.findByText(ANSWER.answer)
    await userEvent.type(box, 'and in 2023?{Enter}')
    expect(await screen.findByText('Which company emitted most Scope 1 in 2023?')).toBeInTheDocument()
    expect(screen.getByText('Understood as')).toBeInTheDocument()
    const sent = JSON.parse(fetch.mock.calls[1][1].body)
    expect(sent.history).toEqual([{ question: 'Who emits most?', answer: ANSWER.answer }])
  })
})

describe('AskBox off-topic questions', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('says a question is outside the reports, without sources', async () => {
    const reply = { ...ANSWER, answer: 'This assistant answers questions about the sustainability reports…', found: false,
                    citations: [], off_topic: true, understood_as: null }
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => streamed(reply)))
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Tell me a joke{Enter}')
    expect(await screen.findByText('Outside the reports')).toBeInTheDocument()
    expect(screen.queryByText('The reports do not answer this')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Sources' })).not.toBeInTheDocument()
  })
})

describe('AskBox progress', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('says what is being done from the steps that ended', () => {
    expect(doing([], false)).toBe('Understanding the question…')
    expect(doing(['understand'], false)).toBe('Searching the report…')
    expect(doing(['understand', 'retrieve'], false)).toBe('Writing the answer…')
    expect(doing(['understand', 'route'], true)).toBe('Looking up values and passages in the reports…')
    expect(doing(['understand', 'route', 'retrieve', 'facts'], true)).toBe('Writing the answer…')
    const written = ['understand', 'route', 'retrieve', 'facts', 'answer']
    expect(doing(written, true)).toBe('Checking every number against its source…')
    expect(doing([...written, 'verify'], true)).toBe('Writing the answer again…')
    expect(doing(['understand', 'cached'], true)).toBe('Asked before: the answer is ready…')
  })

  it('shows an error the stream sends instead of an answer', async () => {
    const body = 'data: {"type": "step", "step": "understand"}\n\ndata: {"type": "error", "message": "the model is down"}\n\n'
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(body)))
    inRouter(<AskBox docIds={['nvidia_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Scope 1?{Enter}')
    expect(await screen.findByText('the model is down')).toBeInTheDocument()
  })
})
