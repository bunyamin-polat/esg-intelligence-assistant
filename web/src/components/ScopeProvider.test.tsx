import { act, render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useScope, type Scope } from '../lib/scope'
import { ScopeProvider } from './ScopeProvider'

const report = (company: string) => ({ doc_id: `${company}_fy2025_sr`, company, fiscal_year: 2025, indexed: true })

describe('ScopeProvider', () => {
  afterEach(() => vi.unstubAllGlobals())

  function renderScope(companies: string[]) {
    const server = { reports: companies.map(report) }
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => server.reports })))
    const seen: { scope?: Scope } = {}
    function Probe() {
      seen.scope = useScope()
      return null
    }
    render(
      <ScopeProvider>
        <Probe />
      </ScopeProvider>,
    )
    return { server, scope: () => seen.scope! }
  }

  it('drops a removed report from the ticked ones', async () => {
    const { server, scope } = renderScope(['acme', 'beta', 'core'])
    await waitFor(() => expect(scope().docIds).toHaveLength(3))
    act(() => scope().toggle('core_fy2025_sr'))
    server.reports = ['acme', 'core'].map(report)
    act(() => scope().reload())
    await waitFor(() => expect(scope().docIds).toEqual(['acme_fy2025_sr']))
  })

  it('goes back to the newest reports when every ticked one was removed', async () => {
    const { server, scope } = renderScope(['acme', 'beta'])
    await waitFor(() => expect(scope().docIds).toHaveLength(2))
    act(() => scope().toggle('beta_fy2025_sr'))
    server.reports = [report('beta')]
    act(() => scope().reload())
    await waitFor(() => expect(scope().docIds).toEqual(['beta_fy2025_sr']))
  })
})
