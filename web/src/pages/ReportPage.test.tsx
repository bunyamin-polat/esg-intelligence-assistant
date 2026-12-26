import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Entity, ReportDetail } from '../api'
import { ReportPage } from './ReportPage'

const REPORT: ReportDetail = {
  doc_id: 'nvidia_fy2025_sr',
  company: 'nvidia',
  source: 'official',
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
  kpi_note: null,
  entities: 168,
  has_summary: true,
  indexed: true,
  kpis_latest: [
    {
      metric: 'scope1', name: 'Scope 1 emissions', topic: 'climate', year: 2025, value: 12952,
      unit: 'MT CO2e', written: '12,952', value_std: 12952, unit_std: 'tCO2e', page: 29,
      bbox: [376.6, 156.3, 406.5, 165.5], previous: 11896, change_pct: 8.877, change_pp: null, warnings: [],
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

const ENTITIES: Entity[] = [
  { id: 1, label: 'standard', name: 'GHG Protocol', aliases: [], context: 'used to calculate emissions', pages: [12], n_mentions: 2 },
  { id: 2, label: 'organization', name: 'RE100', aliases: [], context: 'initiative NVIDIA joined', pages: [30], n_mentions: 1 },
]

function stubApi() {
  const fetch = vi.fn(async (url: string) => ({
    ok: true, json: async () => (url.endsWith('/entities') ? ENTITIES : REPORT),
  }))
  vi.stubGlobal('fetch', fetch)
  return fetch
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

  it('leads with the essentials and a conversation with the report', async () => {
    const fetch = stubApi()
    renderAt('/reports/nvidia_fy2025_sr')
    expect(await screen.findByRole('heading', { name: 'NVIDIA · FY25 Sustainability Report' })).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/reports/nvidia_fy2025_sr')
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
    const ask = screen.getByRole('complementary', { name: 'Ask NVIDIA’s report' })
    expect(within(ask).getByRole('textbox', { name: 'Question' })).toBeInTheDocument()
    expect(within(ask).getByRole('button', { name: 'What are NVIDIA’s climate targets, and has it met any?' })).toBeInTheDocument()
    const glance = screen.getByRole('region', { name: 'At a glance' })
    expect(within(glance).getByText('12,952')).toBeInTheDocument()
    expect(within(glance).getByText('+8.9%')).toBeInTheDocument()
    const highlights = screen.getByRole('region', { name: 'Highlights' })
    expect(within(highlights).getByText('Scope 1 was 12,952 MT CO2e in FY25.')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Standards' })).getByRole('button', { name: 'GHG Protocol' }))
      .toBeInTheDocument()
    const targets = screen.getByRole('region', { name: 'Targets' })
    expect(within(targets).getByText('1 new')).toBeInTheDocument()
    expect(screen.queryByText('FY30')).not.toBeInTheDocument()
  })

  it('opens every topic and every target in their tabs', async () => {
    stubApi()
    renderAt('/reports/nvidia_fy2025_sr')
    await userEvent.click(await screen.findByRole('button', { name: 'See all targets →' }))
    expect(screen.getByRole('tab', { name: /Targets/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('FY30')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: /Topics/ }))
    expect(screen.getByText(/30 not found on the cited page/)).toBeInTheDocument()
  })

  it('opens the tab named in the URL and filters the entities', async () => {
    const fetch = stubApi()
    renderAt('/reports/nvidia_fy2025_sr?tab=entities')
    expect(await screen.findByRole('region', { name: 'Standards and certifications' })).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/reports/nvidia_fy2025_sr/entities')
    expect(screen.getByText('RE100')).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox', { name: 'Filter entities' }), 'emissions')
    expect(screen.getByText('GHG Protocol')).toBeInTheDocument()
    expect(screen.queryByText('RE100')).not.toBeInTheDocument()
  })

  it('opens the cited page with the cell framed', async () => {
    stubApi()
    renderAt('/reports/nvidia_fy2025_sr')
    const glance = await screen.findByRole('region', { name: 'At a glance' })
    await userEvent.click(within(glance).getByRole('button', { name: 'p. 29' }))
    const image = screen.getByRole('img', { name: /page 29/ })
    expect(image).toHaveAttribute(
      'src',
      '/api/reports/nvidia_fy2025_sr/pages/29?box=376.6%2C156.3%2C406.5%2C165.5&scale=2',
    )
  })

  it('says why a report has no KPIs', async () => {
    const note = 'No KPIs read: 40 table cells write decimals with a comma ("0,8")'
    vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
      ok: true,
      json: async () => (url.endsWith('/kpis') ? [] : { ...REPORT, kpis: 0, kpis_latest: [], kpi_note: note }),
    })))
    renderAt('/reports/nvidia_fy2025_sr')
    expect(await screen.findByText(note)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'At a glance' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: /KPIs/ }))
    expect(await screen.findByText(note)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('removes what was built for a catalogue report once asked again', async () => {
    const fetch = vi.fn(async (url: string, init?: RequestInit) => ({
      ok: true,
      json: async () =>
        init?.method === 'DELETE'
          ? { doc_id: 'nvidia_fy2025_sr', whole: false, files: 12, vectors: 224 }
          : url.endsWith('/entities') ? ENTITIES : REPORT,
    }))
    vi.stubGlobal('fetch', fetch)
    render(
      <MemoryRouter initialEntries={['/reports/nvidia_fy2025_sr']}>
        <Routes>
          <Route path="/reports/:docId" element={<ReportPage />} />
          <Route path="/reports" element={<p>The reports</p>} />
        </Routes>
      </MemoryRouter>,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Remove what was built…' }))
    const asked = screen.getByRole('region', { name: 'Remove this report' })
    expect(within(asked).getByText(/stays in the catalogue and can be processed again/)).toBeInTheDocument()
    await userEvent.click(within(asked).getByRole('button', { name: 'Keep it' }))
    expect(fetch).not.toHaveBeenCalledWith('/api/reports/nvidia_fy2025_sr', expect.anything())
    await userEvent.click(screen.getByRole('button', { name: 'Remove what was built…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove the build' }))
    expect(fetch).toHaveBeenCalledWith('/api/reports/nvidia_fy2025_sr', { method: 'DELETE' })
    expect(await screen.findByText('The reports')).toBeInTheDocument()
  })

  it('says what went wrong when the report cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 404, statusText: 'Not Found', json: async () => ({ detail: "unknown report 'x'" }),
    }))
    renderAt('/reports/x')
    expect(await screen.findByText("unknown report 'x'")).toBeInTheDocument()
  })
})
