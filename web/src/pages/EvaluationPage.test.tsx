import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AppJudged, Judged, JudgedAnswer, ReportListItem } from '../api'
import { ScopeContext } from '../lib/scope'
import { doubted, modelName, split } from '../lib/judged'
import { EvaluationPage } from './EvaluationPage'

const juror = (faithfulness: 'supported' | 'partly', problem = '', reason = 'Table on p. 29 gives it.') => ({
  faithfulness,
  relevancy: 'relevant' as const,
  problem,
  claims: [{ claim: 'Scope 1 was 12,952 MT CO2e.', verdict: 'supported' as const, reason }],
})

const supported: JudgedAnswer = {
  run: 'aaaaaaaa', id: 'q01', type: 'numeric_metric', question: 'What were NVIDIA’s Scope 1 emissions in FY2025?',
  reference: '12,952 MT CO2e', answer: 'NVIDIA reported 12,952 MT CO2e of Scope 1 emissions.', found: true,
  correctness: 1, faithfulness: 'supported', relevancy: 'relevant',
  jurors: { 'gpt-6.2-sol': juror('supported'), 'gemini-4-hydrogen': juror('supported'), 'claude-sonnet-5.5': juror('supported') },
}
const partly: JudgedAnswer = {
  ...supported, run: 'bbbbbbbb', id: 'c01', question: 'Which company reported the highest Scope 1 emissions?',
  reference: 'Amazon.', answer: 'Amazon, at 15,370,000 tCO2e in FY2025.', faithfulness: 'partly',
  jurors: {
    'gpt-6.2-sol': juror('partly', 'The context does not give Amazon’s year.'),
    'gemini-4-hydrogen': juror('partly'),
    'claude-sonnet-5.5': juror('supported'),
  },
}

const JUDGED: Judged = {
  answers: {
    runs: [
      { id: 'aaaaaaaa', name: 'pilot · chain · qwen3.8-27b', day: '2026-12-14', set: 'pilot', system: 'chain',
        model: 'openrouter:qwen/qwen3.8-27b', prompts: ['qa_answer_v1.md'], self_juror: null,
        metrics: { correctness: 1, answer_faithful: 1, answer_relevancy: 1 } },
      { id: 'bbbbbbbb', name: 'esg5 · graph · gpt-6.2-sol', day: '2026-12-14', set: 'esg5', system: 'graph',
        model: 'openrouter:openai/gpt-6.2-sol', prompts: [], self_juror: 'gpt-6.2-sol',
        metrics: { correctness: 1, answer_faithful: 0.882, answer_relevancy: 1 } },
    ],
    answers: [supported, partly],
  },
  summary: {
    runs: [{ id: 'cccccccc', name: 'map_reduce', day: '2026-12-07', doc_id: 'nvidia_fy2025_sr', method: 'map_reduce',
      model: 'openrouter:qwen/qwen3.8-27b', prompts: [], metrics: { support: 0.872, targets_f1: 0.778 } }],
    bullets: [
      { run: 'cccccccc', topic: 'climate', kind: 'state', text: 'Scope 1 emissions were 12,952 MT CO2e.', pages: [29],
        verdict: 'supported', jurors: { 'gpt-6.2-sol': { verdict: 'supported', problem: '' } } },
      { run: 'cccccccc', topic: 'water', kind: 'state', text: 'Water withdrawal fell 10%.', pages: [31, 39],
        verdict: 'partly', jurors: { 'gpt-6.2-sol': { verdict: 'partly', problem: 'The page gives no base year.' } } },
    ],
  },
  app: [],
}

const ASKED: AppJudged = {
  answer_id: 'abc123', at: '2026-12-24T01:23:45+00:00', question: 'Which company emitted the most Scope 1?',
  answer: 'Amazon, at 15,370,000 tCO2e in FY2025.', doc_ids: ['amazon_fy2025_sr', 'nvidia_fy2025_sr'],
  system: 'graph', faithfulness: 'supported', relevancy: 'relevant', unanimous: true, cost_usd: 0.044,
  jurors: { 'claude-sonnet-5.5': juror('supported', '', 'F1 ranks Amazon first.') },
}

function stubApi(body: unknown) {
  const fetch = vi.fn(async () => ({ ok: true, json: async () => body }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

const renderPage = () =>
  render(
    <MemoryRouter>
      <EvaluationPage />
    </MemoryRouter>,
  )

const answers = () => within(screen.getByRole('list', { name: 'Judged answers' }))

describe('EvaluationPage', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('shows each answer with its reference and every juror’s verdict on each claim', async () => {
    const fetch = stubApi(JUDGED)
    renderPage()
    expect(await screen.findByRole('tab', { name: /Answers\s*2/ })).toHaveAttribute('aria-selected', 'true')
    expect(fetch).toHaveBeenCalledWith('/api/judged')
    expect(screen.getByRole('row', { name: /NVIDIA FY2025 report chain qwen3.8-27b 1 100%/ })).toBeInTheDocument()
    expect(screen.getByText(/gpt-6\.2-sol \*/)).toBeInTheDocument() // a juror of its own family
    expect(screen.getByText(/one juror \(gpt-6.2-sol\) is of the answering model's family/)).toBeInTheDocument()
    expect(screen.getByText('88%')).toBeInTheDocument()

    await userEvent.click(answers().getByText(partly.question))
    const gpt = screen.getByRole('region', { name: 'gpt-6.2-sol' })
    expect(within(gpt).getByText('Partly supported')).toBeInTheDocument()
    expect(within(gpt).getByText('The context does not give Amazon’s year.')).toBeInTheDocument()
    expect(within(gpt).getByText('Scope 1 was 12,952 MT CO2e.')).toBeInTheDocument()
    expect(within(gpt).getByLabelText('Supported')).toHaveTextContent('✓')
    expect(screen.getByText('Amazon.')).toBeInTheDocument() // the reference answer
    expect(screen.getByText(partly.answer)).toBeInTheDocument()
  })

  it('narrows to the answers in doubt, to those the jurors split on, and to one run', async () => {
    stubApi(JUDGED)
    renderPage()
    await screen.findByRole('list', { name: 'Judged answers' })
    expect(answers().getAllByRole('listitem')).toHaveLength(2)

    await userEvent.click(screen.getByRole('button', { name: /Not fully supported\s*1/ }))
    expect(answers().getAllByRole('listitem')).toHaveLength(1)
    expect(answers().getByText(partly.question)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Jurors disagree\s*1/ }))
    expect(answers().getByText(partly.question)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /^All/ }))
    await userEvent.click(screen.getByRole('row', { name: /NVIDIA FY2025 report/ }))
    expect(answers().getAllByRole('listitem')).toHaveLength(1)
    expect(answers().getByText(supported.question)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show every run' }))
    expect(answers().getAllByRole('listitem')).toHaveLength(2)
  })

  it('shows the summary bullets with each juror’s problem', async () => {
    stubApi(JUDGED)
    renderPage()
    await userEvent.click(await screen.findByRole('tab', { name: /Summary bullets\s*2/ }))
    const bullets = within(screen.getByRole('list', { name: 'Judged summary bullets' }))
    expect(bullets.getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByText('87%')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Not fully supported\s*1/ }))
    expect(bullets.getAllByRole('listitem')).toHaveLength(1)
    await userEvent.click(bullets.getByText('Water withdrawal fell 10%.'))
    expect(screen.getByText('The page gives no base year.')).toBeInTheDocument()
    expect(bullets.getByText(/water · pp\. 31, 39/)).toBeInTheDocument()
  })

  it('lists the answers of the app put to the jury, with the reports by name', async () => {
    stubApi({ ...JUDGED, app: [ASKED] })
    const report = (docId: string, name: string, year: number) =>
      ({ doc_id: docId, company_name: name, fiscal_year: year }) as ReportListItem
    const scope = {
      state: 'ready' as const, message: '', docIds: [], toggle: () => {}, reload: () => {},
      reports: [report('amazon_fy2025_sr', 'Amazon', 2025), report('nvidia_fy2025_sr', 'NVIDIA', 2025)],
    }
    render(
      <MemoryRouter>
        <ScopeContext.Provider value={scope}>
          <EvaluationPage />
        </ScopeContext.Provider>
      </MemoryRouter>,
    )
    await userEvent.click(await screen.findByRole('tab', { name: /Asked in the app\s*1/ }))
    const list = within(screen.getByRole('list', { name: 'Answers asked about in the app' }))
    expect(list.getByText(/Amazon · 2025, NVIDIA · 2025 · 24 Dec 2026/)).toBeInTheDocument()
    await userEvent.click(list.getByText(ASKED.question))
    expect(screen.getByText(ASKED.answer)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'claude-sonnet-5.5' })).toHaveTextContent('F1 ranks Amazon first.')
    expect(screen.getByText('All jurors agree · $0.044')).toBeInTheDocument()
  })

  it('says how to fill the app tab while it is empty', async () => {
    stubApi(JUDGED)
    renderPage()
    await userEvent.click(await screen.findByRole('tab', { name: /Asked in the app\s*0/ }))
    expect(screen.getByText(/No answer of this app has been put to the jury yet/)).toBeInTheDocument()
  })

  it('says so when no judged runs are recorded', async () => {
    stubApi({ answers: { runs: [], answers: [] }, summary: { runs: [], bullets: [] }, app: [] })
    renderPage()
    expect(await screen.findByText(/No judged runs are recorded/)).toBeInTheDocument()
    expect(screen.queryByRole('tab')).not.toBeInTheDocument()
  })

  it('names the doubted and split answers and the model without its provider', () => {
    expect([doubted(supported), doubted(partly)]).toEqual([false, true])
    expect(doubted({ ...supported, relevancy: 'partial' })).toBe(true)
    expect([split(supported), split(partly)]).toEqual([false, true])
    expect(modelName('openrouter:openai/gpt-6.2-sol')).toBe('gpt-6.2-sol')
    expect(modelName(null)).toBe('')
  })
})
