import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Answer } from '../api'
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
  valid: true,
}

const inRouter = (ui: ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>)

const NAMES = { amazon_fy2025_sr: 'Amazon · 2025', nvidia_fy2025_sr: 'NVIDIA · FY25' }

describe('AskBox', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('sends the question with the reports in scope and shows the answer with its sources', async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ANSWER })
    vi.stubGlobal('fetch', fetch)
    inRouter(<AskBox chat docIds={['nvidia_fy2025_sr', 'amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    expect(fetch).toHaveBeenCalledWith('/api/ask', expect.objectContaining({ method: 'POST',
      body: JSON.stringify({ question: 'Who emits most?', doc_ids: ['nvidia_fy2025_sr', 'amazon_fy2025_sr'] }) }))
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

  it('asks an example question and shows an error from the API', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 409, statusText: 'Conflict', json: async () => ({ detail: 'x is not indexed yet' }) }))
    inRouter(<AskBox docIds={['nvidia_fy2025_sr']} names={NAMES} placeholder="Ask" examples={['What is Scope 1?']} />)
    await userEvent.click(screen.getByRole('button', { name: 'What is Scope 1?' }))
    expect(await screen.findByText('x is not indexed yet')).toBeInTheDocument()
  })
})

describe('AskBox sources', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('opens a source over the answer and goes back to it, zooming in between', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ANSWER }))
    inRouter(<AskBox chat docIds={['amazon_fy2025_sr']} names={NAMES} placeholder="Ask" />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Question' }), 'Who emits most?{Enter}')
    await userEvent.click(await screen.findByRole('button', { name: /View source: Amazon · 2025, p. 46/ }))
    const page = screen.getByRole('img', { name: /page 46/ })
    expect(page).toHaveStyle({ width: '100%' })
    await userEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
    expect(page).toHaveStyle({ width: '125%' })
    expect(page.getAttribute('src')).toContain('scale=2')
    await userEvent.click(screen.getByRole('button', { name: '← Back' }))
    expect(screen.queryByRole('img', { name: /page 46/ })).not.toBeInTheDocument()
    expect(screen.getByText(ANSWER.answer)).toBeInTheDocument()
  })
})
