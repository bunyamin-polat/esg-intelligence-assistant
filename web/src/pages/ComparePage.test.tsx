import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Comparison, Metric, ReportListItem, Restated } from '../api'
import { Layout } from '../components/Layout'
import { ComparePage } from './ComparePage'

function report(docId: string, company: string, name: string, calendar: boolean, kpis = 50): ReportListItem {
  return {
    doc_id: docId, company, source: 'official', company_name: name, report_title: 'Report', fiscal_year: 2025,
    period_start: calendar ? '2025-01-01' : '2024-01-29', period_end: calendar ? '2025-12-31' : '2025-01-26',
    publication_year: 2025, coverage: ['E'], pages: 40, kpis, kpi_note: null, entities: 10,
    has_summary: true, indexed: true,
  }
}

const REPORTS = [
  report('nvidia_fy2025_sr', 'nvidia', 'NVIDIA', false),
  report('amazon_fy2025_sr', 'amazon', 'Amazon', true),
  report('apple_fy2025_epr', 'apple', 'Apple', false, 0),
  { ...report('intel_fy2025_crr', 'intel', 'Intel', false, 0), indexed: false },
]
const METRICS: Metric[] = [
  { key: 'scope1', name: 'Scope 1 emissions', topic: 'climate', role: 'kpi', unit: 'tCO2e' },
  { key: 'scope2_market', name: 'Scope 2 emissions, market-based', topic: 'climate', role: 'kpi', unit: 'tCO2e' },
  { key: 'scope3', name: 'Scope 3 emissions', topic: 'climate', role: 'kpi', unit: 'tCO2e' },
  { key: 'energy_consumption', name: 'Energy consumption', topic: 'energy', role: 'kpi', unit: 'MWh' },
  { key: 'scope2_location', name: 'Scope 2 emissions, location-based', topic: 'climate', role: 'check', unit: 'tCO2e' },
]

function value(
  year: number, std: number, written: string, unit: string, page: number, docId = '', restated: Restated[] = [],
) {
  const doc_id = docId || (unit === 'MMT CO2e' ? 'amazon_fy2025_sr' : 'nvidia_fy2025_sr')
  return { year, value: std, unit, value_std: std, unit_std: 'tCO2e', page, element_id: '#/tables/1',
           bbox: [300, 120, 340, 130], warnings: [], written, doc_id, report_year: 2025, restated }
}

const COMPARISON: Comparison = {
  metric: 'scope1', name: 'Scope 1 emissions', unit: 'tCO2e',
  series: [
    { doc_id: 'nvidia_fy2025_sr', company: 'nvidia', company_name: 'NVIDIA', fiscal_year: 2025,
      period_start: '2024-01-29', period_end: '2025-01-26', doc_ids: ['nvidia_fy2025_sr'],
      values: [value(2023, 9672, '9,672', 'MT CO2e', 29), value(2024, 11896, '11,896', 'MT CO2e', 29),
               value(2025, 12952, '12,952', 'MT CO2e', 29)] },
    { doc_id: 'amazon_fy2025_sr', company: 'amazon', company_name: 'Amazon', fiscal_year: 2025,
      period_start: '2025-01-01', period_end: '2025-12-31', doc_ids: ['amazon_fy2025_sr'],
      values: [value(2023, 14220000, '14.22', 'MMT CO2e', 46), value(2024, 15130000, '15.13', 'MMT CO2e', 46),
               value(2025, 15370000, '15.37', 'MMT CO2e', 46)] },
  ],
}

function stubApi(comparison = COMPARISON, reports = REPORTS) {
  const fetch = vi.fn(async (url: string) => {
    const body = url.startsWith('/api/compare') ? comparison : url.startsWith('/api/metrics') ? METRICS : reports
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
    expect(screen.getByText('Apple · 2025 has no KPI table')).toBeInTheDocument()
    expect(screen.getByText('Intel · not processed')).toBeInTheDocument()
    expect(screen.getByText(/the month its year ends in differs/)).toBeInTheDocument()
  })

  it('offers the KPIs and not a metric that is only a check', async () => {
    stubApi()
    renderAt('/compare')
    await screen.findByRole('option', { name: /Energy consumption/ })
    const menu = screen.getByRole('combobox', { name: 'Other metrics' })
    const names = within(menu).getAllByRole('option').map((o) => o.textContent)
    expect(names).toEqual(['Other metrics…', 'Energy consumption · 0 of 2'])
  })

  it('marks a value a check flagged and says what to check', async () => {
    const said = 'The table does not say whether this is market- or location-based'
    const amazon = COMPARISON.series[1]
    const values = amazon.values.map((v) => ({ ...v, warnings: [said] }))
    stubApi({ ...COMPARISON, series: [COMPARISON.series[0], { ...amazon, values }] })
    renderAt('/compare?metric=scope2_market')
    const table = await screen.findByRole('table')
    expect(within(table).getAllByRole('img', { name: `Warning: ${said}` })).toHaveLength(3) // Amazon's years only
    expect(screen.getByText(/Check before comparing \(⚠\): Amazon: the table does not say/)).toBeInTheDocument()
  })

  it('names a company in scope whose report gives no KPIs, and the report that does', async () => {
    const equinix = [report('equinix_fy2025_sr', 'equinix', 'Equinix', true, 0),
                     { ...report('equinix_fy2024_sr', 'equinix', 'Equinix', true, 20), fiscal_year: 2024 }]
    stubApi(COMPARISON, [...REPORTS, ...equinix])
    renderAt('/compare')
    await screen.findByRole('table')
    expect(screen.getByText('Equinix · 2025 has no KPI table; its 2024 report does')).toBeInTheDocument()
  })

  it('draws a share from 0 to 100 and its change in points', async () => {
    const share = (company: string, name: string, values: [number, number][]) => ({
      ...COMPARISON.series[0], company, company_name: name, doc_id: `${company}_fy2025_sr`,
      values: values.map(([year, v]) => ({ ...value(year, v, `${v}%`, '%', 30), unit_std: '%' })),
    })
    const series = [share('nvidia', 'NVIDIA', [[2023, 44], [2024, 76], [2025, 100]]),
                    share('micron', 'Micron', [[2023, 4], [2024, 9], [2025, 3]])]
    stubApi({ metric: 'renewable_electricity_share', name: 'Renewable electricity share', unit: '%', series })
    renderAt('/compare?metric=renewable_electricity_share')
    expect(await screen.findByRole('button', { name: 'Values' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText(/log scale/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Change since 2023, in points' }))
    expect(screen.getByText('+56.0 pp (2025)')).toBeInTheDocument()
    expect(screen.getByText('−1.0 pp (2025)')).toBeInTheDocument() // a fall is drawn below zero
  })

  it('draws a rate from zero, not on a log scale', async () => {
    const values = [value(2024, 0.03, '0.03', 'per 200,000 hours', 99), value(2025, 0.06, '0.06', 'per 200,000 hours', 99)]
    const series = [{ ...COMPARISON.series[0], values }]
    stubApi({ metric: 'injury_rate', name: 'Recordable injury rate', unit: 'per 200,000 hours', series })
    renderAt('/compare?metric=injury_rate')
    expect(await screen.findByRole('button', { name: 'Values' })).toBeInTheDocument()
    expect(screen.getByText(/Cases per 200,000 hours worked/)).toBeInTheDocument()
  })

  it('starts the change at a year the companies share and names one without it', async () => {
    const intel = { ...COMPARISON.series[0], company: 'intel', company_name: 'Intel', doc_id: 'intel_fy2021_upload',
      values: [value(2020, 100, '100', 'MT CO2e', 9), value(2021, 90, '90', 'MT CO2e', 9)] }
    stubApi({ ...COMPARISON, series: [...COMPARISON.series, intel] })
    renderAt('/compare?view=index')
    expect(await screen.findByRole('button', { name: 'Change, 2023 = 100' })).toBeInTheDocument()
    expect(screen.getByText(/Not drawn, no 2023 value: Intel/)).toBeInTheDocument()
  })

  it('leaves out a value without a known unit instead of drawing it as zero', async () => {
    const amd = { ...COMPARISON.series[0], company: 'amd', company_name: 'AMD', doc_id: 'amd_fy2025_crr',
      values: [{ ...value(2023, 0, '6,074,646', '', 64), unit: null, value_std: null }, value(2024, 50, '50', 'MT CO2e', 9)] }
    stubApi({ ...COMPARISON, series: [amd] })
    const { container } = renderAt('/compare?view=index')
    await screen.findByRole('table')
    expect(screen.getByRole('button', { name: 'Change, 2024 = 100' })).toBeInTheDocument()
    expect(container.querySelectorAll('figure circle')).toHaveLength(1)
  })

  it('says so when no report in scope gives the metric', async () => {
    stubApi({ ...COMPARISON, series: COMPARISON.series.map((s) => ({ ...s, values: [] })) })
    renderAt('/compare')
    expect(await screen.findByText(/No report in scope gives this metric/)).toBeInTheDocument()
    expect(screen.queryByText(/Infinity/)).not.toBeInTheDocument()
  })

  it('switches to the change since the common first year', async () => {
    stubApi()
    renderAt('/compare')
    await userEvent.click(await screen.findByRole('button', { name: 'Change, 2023 = 100' }))
    expect(screen.getByText(/divided by its own 2023 value/)).toBeInTheDocument()
    expect(screen.getByText('134 (2025)')).toBeInTheDocument() // 12,952 / 9,672
  })

  it('opens the cell of a value on its page', async () => {
    stubApi()
    renderAt('/compare')
    const table = await screen.findByRole('table')
    await userEvent.click(within(table).getByRole('button', { name: '15,370,000' }))
    expect(screen.getByRole('img', { name: /page 46/ })).toHaveAttribute(
      'src',
      '/api/reports/amazon_fy2025_sr/pages/46?box=300%2C120%2C340%2C130&scale=2',
    )
  })

  it('asks again for the companies left ticked in the library', async () => {
    const fetch = stubApi()
    renderAt('/compare?metric=scope3')
    await screen.findByRole('table')
    await userEvent.click(screen.getByRole('button', { name: /^Amazon/ }))
    await userEvent.click(screen.getByRole('checkbox', { name: /Include Amazon/ }))
    expect(fetch).toHaveBeenCalledWith('/api/compare?metric=scope3&docs=nvidia_fy2025_sr')
    expect(fetch).toHaveBeenCalledWith('/api/metrics?docs=nvidia_fy2025_sr')
  })

  it('draws two reports of one company as one line and marks what the later one restated', async () => {
    const fy24 = { doc_id: 'nvidia_fy2024_sr', report_year: 2024, value_std: 14390, written: '14,390', page: 29 }
    const nvidia = { ...COMPARISON.series[0], doc_ids: ['nvidia_fy2025_sr', 'nvidia_fy2024_sr'],
      values: [value(2023, 9672, '9,672', 'MT CO2e', 29, 'nvidia_fy2025_sr', [{ ...fy24, value_std: 12346, written: '12,346' }]),
               value(2024, 11896, '11,896', 'MT CO2e', 29, 'nvidia_fy2025_sr', [fy24]),
               value(2025, 12952, '12,952', 'MT CO2e', 29)] }
    const one = { ...COMPARISON, series: [nvidia, COMPARISON.series[1]] }
    const reports = [...REPORTS, { ...REPORTS[0], doc_id: 'nvidia_fy2024_sr', fiscal_year: 2024 }]
    vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
      ok: true,
      json: async () => (url.startsWith('/api/compare') ? one : url.startsWith('/api/metrics') ? METRICS : reports),
    })))
    renderAt('/compare')
    const table = await screen.findByRole('table')
    expect(within(table).getAllByRole('link', { name: 'NVIDIA' })).toHaveLength(1) // one row, not one per report
    const cell = within(table).getByRole('button', { name: /11,896/ })
    expect(cell).toHaveAttribute('title', expect.stringContaining('restated: the 2024 report gave 14,390 (p. 29)'))
    expect(within(cell).getByLabelText('restated')).toBeInTheDocument()
    expect(screen.getByText(/A later report restated earlier years for NVIDIA/)).toBeInTheDocument()
  })
})
