import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Comparison, ReportListItem } from '../api'
import { Layout } from '../components/Layout'
import { AskPage } from './AskPage'

function report(docId: string, company: string, name: string, calendar: boolean): ReportListItem {
  return {
    doc_id: docId, company, source: 'official', company_name: name, report_title: `${name} Sustainability Report`, fiscal_year: 2025,
    period_start: calendar ? '2025-01-01' : '2024-01-29', period_end: calendar ? '2025-12-31' : '2025-01-26',
    publication_year: 2025, coverage: ['E', 'S', 'G'], pages: 40, kpis: 50, kpi_note: null, entities: 10,
    has_summary: true, indexed: true,
  }
}

const REPORTS = [report('nvidia_fy2025_sr', 'nvidia', 'NVIDIA', false), report('amazon_fy2025_sr', 'amazon', 'Amazon', true)]

const NVIDIA = {
  ...REPORTS[0], summary: null, standards: [],
  kpis_latest: [
    { metric: 'scope1', name: 'Scope 1 emissions', topic: 'climate', year: 2025, value: 12952, unit: 'MT CO2e',
      written: '12,952', value_std: 12952, unit_std: 'tCO2e', page: 29, bbox: null, previous: 11896, change_pct: 8.9, change_pp: null, warnings: [] },
  ],
}

const SCOPE1: Comparison = {
  metric: 'scope1', name: 'Scope 1 emissions', unit: 'tCO2e',
  series: [{
    doc_id: 'nvidia_fy2025_sr', company: 'nvidia', company_name: 'NVIDIA', fiscal_year: 2025,
    period_start: '2024-01-29', period_end: '2025-01-26', doc_ids: ['nvidia_fy2025_sr'],
    values: [2023, 2024, 2025].map((year, i) => ({
      year, value: [9672, 11896, 12952][i], unit: 'MT CO2e', value_std: [9672, 11896, 12952][i], unit_std: 'tCO2e',
      page: 29, element_id: '#/tables/1', bbox: null, warnings: [], written: '', doc_id: 'nvidia_fy2025_sr',
      report_year: 2025, restated: [] })),
  }],
}

const METRICS = [{ key: 'scope1', docs_with_values: ['nvidia_fy2025_sr', 'amazon_fy2025_sr'] }]

function stubApi() {
  const fetch = vi.fn(async (url: string) => {
    const body = url.startsWith('/api/metrics') ? METRICS : url.startsWith('/api/compare') ? SCOPE1 : url === '/api/reports/nvidia_fy2025_sr' ? NVIDIA : REPORTS
    return { ok: true, json: async () => body }
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

function renderAsk() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<AskPage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

describe('AskPage', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('asks across the reports in scope, with questions worded for them', async () => {
    stubApi()
    renderAsk()
    expect(await screen.findByText(/Asking 2 reports: NVIDIA · 2025, Amazon · 2025/)).toBeInTheDocument()
    expect(
      await screen.findByRole('button', { name: 'Which of NVIDIA and Amazon reported the highest Scope 1 emissions in its latest year?' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'The report in scope' })).not.toBeInTheDocument()
  })

  it('shows the report and its key figures beside the conversation when one report is in scope', async () => {
    stubApi()
    renderAsk()
    await userEvent.click(await screen.findByRole('button', { name: /^Amazon/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: /Include Amazon/ }))
    const panel = await screen.findByRole('complementary', { name: 'The report in scope' })
    expect(within(panel).getByText('NVIDIA Sustainability Report')).toBeInTheDocument()
    const figures = await within(panel).findByRole('region', { name: 'Key figures' })
    expect(within(figures).getByText('12,952')).toBeInTheDocument()
    expect(await within(panel).findByRole('img', { name: 'Scope 1 emissions, 2023–2025' })).toBeInTheDocument()
    expect(within(panel).getByText('+33.9%')).toBeInTheDocument() // 12,952 / 9,672
    expect(screen.getByRole('button', { name: 'How does NVIDIA reduce the water it uses?' })).toBeInTheDocument()
  })
})
