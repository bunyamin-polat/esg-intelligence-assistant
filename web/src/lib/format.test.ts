import { describe, expect, it } from 'vitest'
import { change, day, direction, pages, yearLabel } from './format'

describe('format', () => {
  it('labels calendar and fiscal years as the reports do', () => {
    expect(yearLabel(2025, true)).toBe('2025')
    expect(yearLabel(2025, false)).toBe('FY25')
  })

  it('writes a change with a real minus sign', () => {
    expect(change(8.876)).toBe('+8.9%')
    expect(change(-100)).toBe('−100.0%')
    expect(change(null)).toBe('—')
  })

  it('reads a rise as worse for emissions and better for a renewable share', () => {
    expect(direction('scope1', 8.9)).toBe('worse')
    expect(direction('renewable_electricity_share', 31)).toBe('better')
    expect(direction('scope2_market', -100)).toBe('better')
    expect(direction('scope1', null)).toBe('')
  })

  it('writes dates and page lists', () => {
    expect(day('2024-01-29')).toBe('29 Jan 2024')
    expect(pages([29])).toBe('p. 29')
    expect(pages([11, 30])).toBe('pp. 11, 30')
  })
})
