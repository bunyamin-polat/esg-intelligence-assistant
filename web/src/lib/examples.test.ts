import { describe, expect, it } from 'vitest'
import { examples } from './examples'

describe('examples', () => {
  it('compares only the companies whose report gives the KPI asked about', () => {
    const giving = { scope1: ['Amazon', 'AMD'], scope3: ['AMD'] }
    const asked = examples(['Amazon', 'AMD', 'Equinix'], giving)
    expect(asked[0]).toContain('Which of Amazon and AMD reported')
    expect(asked.some((q) => q.includes('Scope 3'))).toBe(false) // one company alone has it
    expect(asked[1]).toBe('Which climate targets have Amazon, AMD and Equinix met or missed?')
  })

  it('asks about one report without comparing', () => {
    const asked = examples(['Equinix'])
    expect(asked).toHaveLength(4)
    expect(asked[0]).toContain('Equinix')
  })
})
