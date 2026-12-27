import { describe, expect, it } from 'vitest'
import { change, changeBetween, day, direction, kpiChange, pages, points, yearLabel } from './format'

describe('format', () => {
  it('names every report’s year as a plain year', () => {
    expect(yearLabel(2025)).toBe('2025')
  })

  it('writes a change with a real minus sign', () => {
    expect(change(8.876)).toBe('+8.9%')
    expect(change(-100)).toBe('−100.0%')
    expect(change(null)).toBe('—')
  })

  it('writes the change of a share in percentage points', () => {
    expect(points(32)).toBe('+32.0 pp')
    expect(changeBetween(44, 76, '%')).toEqual(['+32.0 pp', 32])
    expect(changeBetween(12346, 14390, 'tCO2e')[0]).toBe('+16.6%')
    expect(changeBetween(0, 5, 'tCO2e')).toEqual(['—', null])
    expect(kpiChange({ change_pct: null, change_pp: -1.2 })).toEqual(['−1.2 pp', -1.2])
  })

  it('reads a rise as worse for emissions and better for a renewable share', () => {
    expect(direction('scope1', 8.9)).toBe('worse')
    expect(direction('renewable_electricity_share', 31)).toBe('better')
    expect(direction('scope2_market', -100)).toBe('better')
    expect(direction('scope1', null)).toBe('')
    expect(direction('injury_rate', -10)).toBe('better')
    expect(direction('women_workforce_share', 5)).toBe('') // shown, not judged
  })

  it('writes dates and page lists', () => {
    expect(day('2024-01-29')).toBe('29 Jan 2024')
    expect(pages([29])).toBe('p. 29')
    expect(pages([11, 30])).toBe('pp. 11, 30')
  })
})
