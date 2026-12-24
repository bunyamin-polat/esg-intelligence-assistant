import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Inspection, Job, ReportListItem } from '../api'
import { Layout } from '../components/Layout'
import { UploadPage } from './UploadPage'

function report(docId: string, name: string, kpis: number): ReportListItem {
  return {
    doc_id: docId, company: name.toLowerCase(), source: 'official', company_name: name, report_title: `${name} Report`,
    fiscal_year: 2025, period_start: '2025-01-01', period_end: '2025-12-31', publication_year: 2026,
    calendar_year: true, coverage: ['E'], pages: 80, kpis, kpi_note: null, entities: 0, has_summary: kpis > 0, indexed: kpis > 0,
  }
}

const REPORTS = [report('amazon_fy2025_sr', 'Amazon', 60), report('apple_fy2025_epr', 'Apple', 0)]

const NEW: Inspection = {
  upload_id: 'a'.repeat(64), pages: 42, duplicate: null, company: null, notes: [],
  guess: {
    company_name: '', fiscal_year: 2024, period_start: '2024-01-01', period_end: '2024-12-31',
    report_title: 'Acme Sustainability Report 2024', report_type: 'sustainability', coverage: ['E', 'S', 'G'],
  },
}

function job(docId: string, state: Job['state']): Job {
  const done = state === 'done'
  return {
    doc_id: docId, state, error: '', seconds: done ? 312 : 40,
    stages: [
      { name: 'parse', state: 'done', seconds: 38.2 },
      { name: 'kpi', state: done ? 'done' : 'running', seconds: done ? 120 : null },
      { name: 'build_db', state: done ? 'done' : 'pending', seconds: done ? 2 : null },
    ],
  }
}

function stubApi(inspection: Inspection = NEW) {
  let polls = 0
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = REPORTS
    if (url === '/api/uploads') body = inspection
    else if (url.startsWith('/api/uploads/')) body = job('acme_fy2024_upload', 'running')
    else if (url.endsWith('/process')) body = job('apple_fy2025_epr', 'running')
    else if (url.startsWith('/api/jobs/')) body = job(url.split('/').pop()!, polls++ < 1 ? 'running' : 'done')
    return { ok: true, json: async () => body, init }
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/upload" element={<UploadPage pollMs={5} />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

const PDF = new File(['%PDF-1.4'], 'acme.pdf', { type: 'application/pdf' })

describe('UploadPage', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('uploads a PDF, takes the confirmed details and follows the build', async () => {
    const fetch = stubApi()
    renderAt('/upload')
    await userEvent.upload(await screen.findByLabelText(/Drop a report’s PDF here/), PDF)
    expect(fetch).toHaveBeenCalledWith('/api/uploads', expect.objectContaining({ method: 'POST', body: PDF }))
    const form = await screen.findByRole('form', { name: 'What the report is' })
    expect(within(form).getByText(/42 pages/)).toBeInTheDocument()
    expect(within(form).getByLabelText('Report title')).toHaveValue('Acme Sustainability Report 2024')
    await userEvent.type(within(form).getByLabelText('Company'), 'Acme AG')
    await userEvent.click(within(form).getByRole('checkbox', { name: 'G' }))
    await userEvent.click(within(form).getByRole('button', { name: 'Add and process' }))
    const sent = fetch.mock.calls.find(([url]) => url === `/api/uploads/${'a'.repeat(64)}`)
    expect(JSON.parse(sent![1]!.body as string)).toMatchObject({ company_name: 'Acme AG', coverage: ['E', 'S'] })
    const progress = await screen.findByRole('region', { name: 'Building the report' })
    expect(within(progress).getByText('Read the layout and tables of every page')).toBeInTheDocument()
    expect(await within(progress).findByRole('link', { name: 'Open the report' })).toHaveAttribute(
      'href', '/reports/acme_fy2024_upload')
    expect(within(progress).getByText(/built in 5.2 min/)).toBeInTheDocument()
  })

  it('keeps following a report that waits in line', async () => {
    const states: Job['state'][] = ['queued', 'queued', 'running', 'done']
    let polls = 0
    vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
      ok: true,
      json: async () =>
        url.startsWith('/api/jobs/') ? job('acme_fy2024_upload', states[Math.min(polls++, 3)]) : REPORTS,
    })))
    renderAt('/upload?job=acme_fy2024_upload')
    expect(await screen.findByText(/waits in line/)).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Open the report' })).toBeInTheDocument()
  })

  it('processes a catalogued report the upload turns out to be', async () => {
    const fetch = stubApi({ ...NEW, duplicate: REPORTS[1] })
    renderAt('/upload')
    await userEvent.upload(await screen.findByLabelText(/Drop a report’s PDF here/), PDF)
    expect(await screen.findByText(/This report is already in the library/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Process it now' }))
    expect(fetch).toHaveBeenCalledWith('/api/reports/apple_fy2025_epr/process', expect.objectContaining({ method: 'POST' }))
    expect(await screen.findByRole('link', { name: 'Open the report' })).toHaveAttribute('href', '/reports/apple_fy2025_epr')
  })

  it('says why a file was refused', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) =>
      url === '/api/uploads'
        ? { ok: false, status: 422, statusText: 'Unprocessable', json: async () => ({ detail: 'not a PDF file' }) }
        : { ok: true, json: async () => REPORTS }))
    renderAt('/upload')
    await userEvent.upload(await screen.findByLabelText(/Drop a report’s PDF here/), PDF)
    expect(await screen.findByRole('alert')).toHaveTextContent('not a PDF file')
  })
})
