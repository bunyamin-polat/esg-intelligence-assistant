import { describe, expect, it } from 'vitest'
import { examples } from './examples'

describe('examples', () => {
  it('compares only the companies whose report gives KPIs', () => {
    const [highest, scope3] = examples(['Amazon', 'AMD', 'Equinix'], ['Amazon', 'AMD'])
    expect(highest).toContain('Which of Amazon and AMD reported')
    expect(scope3).not.toContain('Equinix')
  })

  it('asks about one company when only one gives KPIs', () => {
    const asked = examples(['Equinix', 'AMD'], ['AMD'])
    expect(asked).toHaveLength(2)
    expect(asked[0]).toContain('AMD')
  })
})
