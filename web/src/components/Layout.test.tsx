import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Layout } from './Layout'

function report(docId: string, name: string, kpis: number, year = 2025) {
  return { doc_id: docId, company: name.toLowerCase(), source: 'official', company_name: name, report_title: 'R', fiscal_year: year,
           period_start: '2025-01-01', period_end: '2025-12-31', publication_year: 2026, calendar_year: true,
           coverage: ['E'], pages: 10, kpis, kpi_note: null, entities: 0, has_summary: false, indexed: kpis > 0 }
}

function renderLayout() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<p>start</p>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

describe('Layout', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('lists the processed reports in the library and the others on request', async () => {
    const reports = [report('amazon_fy2025_sr', 'Amazon', 60), report('apple_fy2025_epr', 'Apple', 0)]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => reports }))
    renderLayout()
    const company = await screen.findByRole('button', { name: /Amazon/ })
    expect(company).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('link', { name: 'Open Amazon 2025' })).not.toBeInTheDocument()
    await userEvent.click(company)
    expect(company).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('link', { name: 'Open Amazon 2025' })).toHaveAttribute('href', '/reports/amazon_fy2025_sr')
    expect(screen.queryByText(/Apple/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '1 more to add' })).toHaveAttribute('href', '/reports')
    expect(screen.getByRole('link', { name: 'Ask' })).toHaveAttribute('href', '/')
    expect(screen.getByRole('link', { name: 'Compare' })).toHaveAttribute('href', '/compare')
    expect(screen.getByRole('link', { name: 'Reports' })).toHaveAttribute('href', '/reports')
  })

  it('takes reports out of scope with their checkbox, keeping at least one', async () => {
    const reports = [report('amazon_fy2025_sr', 'Amazon', 60), report('nvidia_fy2025_sr', 'NVIDIA', 40)]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => reports }))
    renderLayout()
    expect(await screen.findByText('2 in scope')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Amazon/ }))
    await userEvent.click(screen.getByRole('button', { name: /NVIDIA/ }))
    const amazon = screen.getByRole('checkbox', { name: /Include Amazon/ })
    const nvidia = screen.getByRole('checkbox', { name: /Include NVIDIA/ })
    await userEvent.click(amazon)
    expect(amazon).not.toBeChecked()
    expect(screen.getByText('1 in scope')).toBeInTheDocument()
    await userEvent.click(nvidia)
    expect(nvidia).toBeChecked()
  })

  it('starts with each company’s newest report in scope', async () => {
    const reports = [report('nvidia_fy2025_sr', 'NVIDIA', 40), report('nvidia_fy2024_sr', 'NVIDIA', 41, 2024),
                     report('amazon_fy2025_sr', 'Amazon', 60)]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => reports }))
    renderLayout()
    expect(await screen.findByText('2 in scope')).toBeInTheDocument()
    const nvidia = screen.getByRole('button', { name: /NVIDIA/ })
    expect(within(nvidia).getByText('2025')).toBeInTheDocument() // the year in scope, on the closed row
    await userEvent.click(nvidia)
    expect(screen.getByRole('checkbox', { name: /Include NVIDIA 2025/ })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: /Include NVIDIA 2024/ })).not.toBeChecked()
    await userEvent.click(screen.getByRole('checkbox', { name: /Include NVIDIA 2024/ }))
    expect(screen.getByText('3 in scope')).toBeInTheDocument()
  })
})

describe('Library filter', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('opens the companies that match a company name or a year', async () => {
    const reports = [report('nvidia_fy2025_sr', 'NVIDIA', 40), report('nvidia_fy2024_sr', 'NVIDIA', 41, 2024),
                     report('amazon_fy2025_sr', 'Amazon', 60)]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => reports }))
    renderLayout()
    await screen.findByText('2 in scope')
    await userEvent.type(screen.getByLabelText('Filter reports'), '2024')
    expect(screen.getByRole('link', { name: 'Open NVIDIA 2024' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open NVIDIA 2025' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Amazon/ })).not.toBeInTheDocument()
  })
})
