import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ReportListItem } from '../api'
import { ReportsPage } from './ReportsPage'

function report(docId: string, title: string, kpis: number, indexed: boolean, kpi_note: string | null = null) {
  const r: ReportListItem = {
    doc_id: docId, company: 'acme', source: 'upload', company_name: 'Acme', report_title: title, fiscal_year: 2024,
    period_start: '2024-01-01', period_end: '2024-12-31', publication_year: 2025, calendar_year: true,
    coverage: ['E'], pages: 80, kpis, kpi_note, entities: 12, has_summary: indexed, indexed,
  }
  return r
}

describe('ReportsPage', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('opens every processed report, also one without KPIs, and says why it has none', async () => {
    const note = 'No KPIs read: 40 table cells write decimals with a comma ("0,8")'
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [
        report('acme_fy2024_sr', 'Read report', 9, true),
        report('acme_fy2023_upload', 'Comma report', 0, true, note),
        report('acme_fy2022_sr', 'Waiting report', 0, false),
      ],
    }))
    render(<MemoryRouter><ReportsPage /></MemoryRouter>)
    expect(await screen.findByText('2 of 3 processed')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Read report' })).toBeInTheDocument()
    const comma = screen.getByRole('link', { name: 'Comma report' }).closest('tr') as HTMLElement
    expect(within(comma).getByText('No KPIs · 12 entities · summary')).toHaveAttribute('title', note)
    expect(screen.queryByRole('link', { name: 'Waiting report' })).not.toBeInTheDocument()
    expect(screen.getByText('In the catalogue, not processed yet')).toBeInTheDocument()
  })
})
