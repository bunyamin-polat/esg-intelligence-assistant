import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Layout } from './Layout'

function report(docId: string, name: string, kpis: number) {
  return { doc_id: docId, company: name.toLowerCase(), company_name: name, report_title: 'R', fiscal_year: 2025,
           period_start: '2025-01-01', period_end: '2025-12-31', publication_year: 2026, calendar_year: true,
           coverage: ['E'], pages: 10, kpis, entities: 0, has_summary: false, indexed: kpis > 0 }
}

describe('Layout', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('lists the processed reports in the sidebar and the others on request', async () => {
    const reports = [report('amazon_fy2025_sr', 'Amazon', 60), report('apple_fy2025_epr', 'Apple', 0)]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => reports }))
    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<p>start</p>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )
    const amazon = await screen.findByRole('link', { name: /Amazon/ })
    expect(amazon).toHaveAttribute('href', '/reports/amazon_fy2025_sr')
    expect(screen.queryByText('Apple')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '1 more, not processed yet' }))
    expect(screen.getByText('Apple')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ask' })).toHaveAttribute('href', '/')
  })
})
