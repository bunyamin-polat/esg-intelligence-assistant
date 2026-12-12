import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Comparison, Metric, ReportListItem } from '../api'
import { Layout } from '../components/Layout'
import { ComparePage } from './ComparePage'

function report(docId: string, company: string, name: string, calendar: boolean, kpis = 50): ReportListItem {
  return {
    doc_id: docId, company, source: 'official', company_name: name, report_title: 'Report', fiscal_year: 2025,
    period_start: calendar ? '2025-01-01' : '2024-01-29', period_end: calendar ? '2025-12-31' : '2025-01-26',
    publication_year: 2025, calendar_year: calendar, coverage: ['E'], pages: 40, kpis, entities: 10,
    has_summary: true, indexed: true,
  }
}

const REPORTS = [
  report('nvidia_fy2025_sr', 'nvidia', 'NVIDIA', false),
  report('amazon_fy2025_sr', 'amazon', 'Amazon', true),
  report('apple_fy2025_epr', 'apple', 'Apple', false, 0),
]
const METRICS: Metric[] = [
  { key: 'scope1', name: 'Scope 1 emissions', topic: 'climate', role: 'kpi', unit: 'tCO2e' },
  { key: 'scope2_market', name: 'Scope 2 emissions, market-based', topic: 'climate', role: 'kpi', unit: 'tCO2e' },
  { key: 'scope3', name: 'Scope 3 emissions', topic: 'climate', role: 'kpi', unit: 'tCO2e' },
  { key: 'water_withdrawal', name: 'Water withdrawal', topic: 'water', role: 'kpi', unit: 'm3' },
]

function value(year: number, std: number, written: string, unit: string, page: number) {
  return { year, value: std, unit, value_std: std, unit_std: 'tCO2e', page, element_id: '#/tables/1',
           bbox: [300, 120, 340, 130], flags: [], written }
}

const COMPARISON: Comparison = {
  metric: 'scope1', name: 'Scope 1 emissions', unit: 'tCO2e',
  series: [
    { doc_id: 'nvidia_fy2025_sr', company: 'nvidia', company_name: 'NVIDIA', fiscal_year: 2025,
      period_start: '2024-01-29', period_end: '2025-01-26', calendar_year: false,
      values: [value(2023, 9672, '9,672', 'MT CO2e', 29), value(2024, 11896, '11,896', 'MT CO2e', 29),
               value(2025, 12952, '12,952', 'MT CO2e', 29)] },
    { doc_id: 'amazon_fy2025_sr', company: 'amazon', company_name: 'Amazon', fiscal_year: 2025,
      period_start: '2025-01-01', period_end: '2025-12-31', calendar_year: true,
      values: [value(2023, 14220000, '14.22', 'MMT CO2e', 46), value(2024, 15130000, '15.13', 'MMT CO2e', 46),
               value(2025, 15370000, '15.37', 'MMT CO2e', 46)] },
  ],
}

function stubApi() {
  const fetch = vi.fn(async (url: string) => {
    const body = url.startsWith('/api/compare') ? COMPARISON : url.startsWith('/api/metrics') ? METRICS : REPORTS
    return { ok: true, json: async () => body }
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/compare" element={<ComparePage />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

describe('ComparePage', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('draws the processed companies on one chart and lists their values', async () => {
    const fetch = stubApi()
    renderAt('/compare')
    expect(await screen.findByRole('img', { name: 'Scope 1 emissions by company and year' })).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/compare?metric=scope1&docs=nvidia_fy2025_sr&docs=amazon_fy2025_sr')
    const table = screen.getByRole('table')
    expect(within(table).getByRole('button', { name: '15,370,000' })).toBeInTheDocument()
    expect(within(table).getByText('+8.9%')).toBeInTheDocument()
    expect(screen.getByText('Apple · not processed')).toBeInTheDocument()
    expect(screen.getByText(/FY25 runs 29 Jan 2024 – 26 Jan 2025/)).toBeInTheDocument()
  })

  it('switches to the change since the common first year', async () => {
    stubApi()
    renderAt('/compare')
    await userEvent.click(await screen.findByRole('button', { name: 'Change, 2023 = 100' }))
    expect(screen.getByText(/divided by its own 2023 value/)).toBeInTheDocument()
    expect(screen.getByText('134 (FY25)')).toBeInTheDocument() // 12,952 / 9,672
  })

  it('opens the cell of a value on its page', async () => {
    stubApi()
    renderAt('/compare')
    const table = await screen.findByRole('table')
    await userEvent.click(within(table).getByRole('button', { name: '15,370,000' }))
    expect(screen.getByRole('img', { name: /page 46/ })).toHaveAttribute(
      'src',
      '/api/reports/amazon_fy2025_sr/pages/46?box=300%2C120%2C340%2C130',
    )
  })

  it('asks again for the companies left ticked in the library', async () => {
    const fetch = stubApi()
    renderAt('/compare?metric=scope3')
    await screen.findByRole('table')
    await userEvent.click(screen.getByRole('checkbox', { name: /Include Amazon/ }))
    expect(fetch).toHaveBeenCalledWith('/api/compare?metric=scope3&docs=nvidia_fy2025_sr')
    expect(fetch).toHaveBeenCalledWith('/api/metrics?docs=nvidia_fy2025_sr')
  })

  it('tells two reports of one company apart', async () => {
    const older = { ...COMPARISON.series[0], doc_id: 'nvidia_fy2024_sr', fiscal_year: 2024,
      values: [value(2023, 12346, '12,346', 'MT CO2e', 29), value(2024, 14390, '14,390', 'MT CO2e', 29)] }
    const both = { ...COMPARISON, series: [COMPARISON.series[0], older] }
    const reports = [...REPORTS, { ...REPORTS[0], doc_id: 'nvidia_fy2024_sr', fiscal_year: 2024 }]
    vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
      ok: true,
      json: async () => (url.startsWith('/api/compare') ? both : url.startsWith('/api/metrics') ? METRICS : reports),
    })))
    renderAt('/compare')
    await userEvent.click(await screen.findByRole('checkbox', { name: /Include NVIDIA FY24/ }))
    const table = await screen.findByRole('table')
    expect(within(table).getByRole('link', { name: 'NVIDIA · FY24 report' })).toBeInTheDocument()
    expect(within(table).getByRole('link', { name: 'NVIDIA · FY25 report' })).toBeInTheDocument()
    expect(screen.getByText('Two reports of NVIDIA')).toBeInTheDocument()
    expect(screen.getByText('14,390 (FY24)')).toBeInTheDocument() // its last year is before the chart's
  })
})
