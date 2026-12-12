import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ReportDetail } from '../api'
import { ReportPage } from './ReportPage'

const REPORT: ReportDetail = {
  doc_id: 'nvidia_fy2025_sr',
  company: 'nvidia',
  company_name: 'NVIDIA',
  report_title: 'FY25 Sustainability Report',
  fiscal_year: 2025,
  period_start: '2024-01-29',
  period_end: '2025-01-26',
  publication_year: 2025,
  calendar_year: false,
  coverage: ['E', 'S', 'G'],
  pages: 40,
  kpis: 63,
  entities: 168,
  has_summary: true,
  indexed: true,
  kpis_latest: [
    {
      metric: 'scope1', name: 'Scope 1 emissions', topic: 'climate', year: 2025, value: 12952,
      unit: 'MT CO2e', written: '12,952', value_std: 12952, unit_std: 'tCO2e', page: 29,
      bbox: [376.6, 156.3, 406.5, 165.5], previous: 11896, change_pct: 8.877,
    },
  ],
  summary: {
    method: 'map_reduce',
    model: 'openrouter:qwen/qwen3.8-27b',
    topics: [
      {
        topic: 'climate',
        title: 'Climate and emissions',
        state: [{ text: 'Scope 1 was 12,952 MT CO2e in FY25.', pages: [29], unverified: [] }],
        targets: [{ text: 'Halve Scope 1 and 2 by FY30.', pages: [12], unverified: ['30'] }],
      },
    ],
    targets: [
      {
        topic: 'climate', goal: 'Reduce absolute scope 1 and 2 emissions 50%', target_value: '50%',
        base_year: 'FY23', target_year: 'FY30', status: 'new', progress: '', pages: [12], unverified: [],
      },
    ],
  },
  standards: [{ id: 1, name: 'GHG Protocol', context: 'used to calculate emissions', pages: [12], mentions: 2 }],
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/reports/:docId" element={<ReportPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ReportPage', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('shows the essentials first and the rest on demand', async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => REPORT })
    vi.stubGlobal('fetch', fetch)
    renderAt('/reports/nvidia_fy2025_sr')
    expect(await screen.findByRole('heading', { name: 'NVIDIA · FY25 Sustainability Report' })).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/reports/nvidia_fy2025_sr')
    expect(screen.getByRole('textbox', { name: 'Question' })).toBeInTheDocument()
    const glance = screen.getByRole('region', { name: 'At a glance' })
    expect(within(glance).getByText('12,952')).toBeInTheDocument()
    expect(within(glance).getByText('+8.9%')).toBeInTheDocument()
    const highlights = screen.getByRole('region', { name: 'Highlights' })
    expect(within(highlights).getByText('Scope 1 was 12,952 MT CO2e in FY25.')).toBeInTheDocument()
    const targets = screen.getByRole('region', { name: 'Targets' })
    expect(within(targets).getByText('1 new')).toBeInTheDocument()
    expect(within(targets).queryByText('FY30')).not.toBeInTheDocument()
    await userEvent.click(within(targets).getByRole('button', { name: 'Show all' }))
    expect(within(targets).getByText('FY30')).toBeInTheDocument()
    expect(screen.queryByText(/30 not found on the cited page/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Show details/ }))
    expect(screen.getByText(/30 not found on the cited page/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /GHG Protocol/ })).toBeInTheDocument()
  })

  it('opens the cited page with the cell framed', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => REPORT }))
    renderAt('/reports/nvidia_fy2025_sr')
    const glance = await screen.findByRole('region', { name: 'At a glance' })
    await userEvent.click(within(glance).getByRole('button', { name: 'p. 29' }))
    const image = screen.getByRole('img', { name: /page 29/ })
    expect(image).toHaveAttribute(
      'src',
      '/api/reports/nvidia_fy2025_sr/pages/29?box=376.6%2C156.3%2C406.5%2C165.5',
    )
  })

  it('says what went wrong when the report cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 404, statusText: 'Not Found', json: async () => ({ detail: "unknown report 'x'" }),
    }))
    renderAt('/reports/x')
    expect(await screen.findByText("unknown report 'x'")).toBeInTheDocument()
  })
})
