import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Job, ReportListItem } from '../api'
import { Layout } from '../components/Layout'
import { forgetRates } from '../lib/rates'
import { AskPage } from './AskPage'
import { ReportsPage } from './ReportsPage'

function report(docId: string, company: string, title: string, built = false, extra: Partial<ReportListItem> = {}) {
  const r: ReportListItem = {
    doc_id: docId, company: company.toLowerCase(), source: 'official', company_name: company, report_title: title,
    fiscal_year: Number(docId.match(/fy(\d{4})/)![1]), period_start: '2024-01-01', period_end: '2024-12-31',
    publication_year: 2025, calendar_year: true, coverage: ['E'], pages: 80, kpis: built ? 9 : 0, kpi_note: null,
    entities: built ? 12 : 0, has_summary: built, indexed: built, ...extra,
  }
  return r
}

function job(docId: string, state: Job['state'], running = 'parse', error = ''): Job {
  return {
    doc_id: docId, state, error, seconds: 4,
    stages: ['download', 'parse', 'kpi', 'build_db'].map((name) => ({
      name, state: state === 'running' && name === running ? 'running' : state === 'done' ? 'done' : 'pending', seconds: null,
    })),
  }
}

/** A server: the catalogue, the key, and the jobs; `process` and cancel change the jobs. */
function stubApi(reports: ReportListItem[], key = true, jobs: Job[] = [], rates: unknown = null) {
  const server = { reports, jobs }
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = server.reports
    if (url === '/api/status') body = { key }
    else if (url === '/api/estimates') body = rates
    else if (url === '/api/jobs') body = server.jobs
    else if (url.endsWith('/process')) {
      const queued = job(url.split('/')[3], 'queued')
      server.jobs = [...server.jobs, queued]
      body = queued
    } else if (url.startsWith('/api/jobs/') && init?.method === 'DELETE') {
      server.jobs = server.jobs.map((j) => (j.doc_id === url.split('/')[3] ? { ...j, state: 'cancelled' } : j))
      body = server.jobs.find((j) => j.doc_id === url.split('/')[3])
    }
    return { ok: true, json: async () => body }
  })
  vi.stubGlobal('fetch', fetch)
  return { fetch, server }
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<AskPage />} />
          <Route path="/reports" element={<ReportsPage pollMs={5} />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

const table = () => within(screen.getByRole('table'))
const row = (title: string) => table().getByText(title).closest('tr') as HTMLElement

describe('ReportsPage', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    forgetRates()
  })

  it('lists the catalogue by company and puts a report or a company’s reports in line', async () => {
    const note = 'No KPIs read: 40 table cells write decimals with a comma ("0,8")'
    const { fetch } = stubApi([
      report('acme_fy2024_sr', 'Acme', 'Acme 2024', true),
      report('acme_fy2023_sr', 'Acme', 'Acme 2023', false, { kpi_note: note, indexed: true }),
      report('acme_fy2022_sr', 'Acme', 'Acme 2022'),
      report('beta_fy2024_sr', 'Beta', 'Beta 2024', false, { pages: null }),
    ])
    renderAt('/reports')
    expect(await screen.findByText('2 of 4 ready')).toBeInTheDocument()
    expect(within(row('Acme 2023')).getByText('No KPIs · 0 entities')).toHaveAttribute('title', note)
    const acme = row('Acme')
    expect(within(acme).getByText('2 of 3 ready')).toBeInTheDocument()
    expect(within(acme).getByText('about 4–11 min · $0.16–0.48')).toBeInTheDocument() // 80 pages
    expect(within(row('Beta')).getByText('about 4–11 min · $0.17–0.50')).toBeInTheDocument() // not on disk: 84

    await userEvent.click(within(row('Acme 2022')).getByRole('button', { name: 'Add' }))
    expect(fetch).toHaveBeenCalledWith('/api/reports/acme_fy2022_sr/process', expect.objectContaining({ method: 'POST' }))
    expect(await within(row('Acme 2022')).findByText('Queued')).toBeInTheDocument()

    await userEvent.click(within(row('Beta')).getByRole('button', { name: 'Add all (1)' }))
    expect(fetch).toHaveBeenCalledWith('/api/reports/beta_fy2024_sr/process', expect.objectContaining({ method: 'POST' }))
  })

  it('follows a build and shows the report once it is ready', async () => {
    const { server } = stubApi([report('acme_fy2024_sr', 'Acme', 'Acme 2024')], true, [
      job('acme_fy2024_sr', 'running', 'kpi'),
    ])
    renderAt('/reports')
    expect(await screen.findByText('Building · kpi')).toBeInTheDocument()
    server.jobs = [job('acme_fy2024_sr', 'done')]
    server.reports = [report('acme_fy2024_sr', 'Acme', 'Acme 2024', true)]
    expect(await table().findByRole('link', { name: 'Acme 2024' })).toBeInTheDocument()
    expect(within(row('Acme 2024')).getByText('9 KPIs · 12 entities · summary')).toBeInTheDocument()
  })

  it('says how to set the key and adds nothing without it', async () => {
    stubApi([report('acme_fy2024_sr', 'Acme', 'Acme 2024')], false)
    renderAt('/reports')
    expect(await screen.findByRole('alert')).toHaveTextContent('OPENROUTER_API_KEY')
    expect(within(row('Acme 2024')).getByRole('button', { name: 'Add' })).toBeDisabled()
    expect(within(row('Acme')).getByRole('button', { name: 'Add all (1)' })).toBeDisabled()
  })

  it('takes a report waiting in line out of it, and says why a build failed', async () => {
    const { fetch } = stubApi(
      [report('acme_fy2024_sr', 'Acme', 'Acme 2024'), report('acme_fy2023_sr', 'Acme', 'Acme 2023')],
      true,
      [job('acme_fy2024_sr', 'queued'), job('acme_fy2023_sr', 'failed', 'parse', 'stage download failed (exit 1)')],
    )
    renderAt('/reports')
    const failed = await screen.findByText('Failed: stage download failed (exit 1)')
    expect(failed.closest('tr')).toBe(row('Acme 2023'))
    await userEvent.click(within(row('Acme 2024')).getByRole('button', { name: 'Cancel' }))
    expect(fetch).toHaveBeenCalledWith('/api/jobs/acme_fy2024_sr', expect.objectContaining({ method: 'DELETE' }))
    expect(await within(row('Acme 2024')).findByRole('button', { name: 'Add' })).toBeInTheDocument()
  })

  it('estimates from the rates measured on the reports built', async () => {
    const rates = { seconds_per_page: [1.5, 3], usd_per_page: [0.001, 0.002], typical_pages: 50 }
    stubApi([report('acme_fy2024_sr', 'Acme', 'Acme 2024'), report('beta_fy2024_sr', 'Beta', 'Beta 2024', false,
      { pages: null })], true, [], rates)
    renderAt('/reports')
    expect(await within(await screen.findByRole('table')).findAllByText('about 2–4 min · $0.08–0.16')).toHaveLength(2)
    expect(table().getAllByText('about 1–3 min · $0.05–0.10')).toHaveLength(2) // not on disk: 50 pages
  })

  it('opens on the Reports page while no report is ready', async () => {
    stubApi([report('acme_fy2024_sr', 'Acme', 'Acme 2024')])
    renderAt('/')
    expect(await screen.findByRole('heading', { name: 'Reports' })).toBeInTheDocument()
  })
})
