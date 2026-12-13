import { describe, expect, it } from 'vitest'
import { renderScale, stepZoom, ZOOMS } from './zoom'

describe('zoom', () => {
  it('steps within the zoom levels', () => {
    expect(stepZoom(1, 1)).toBe(1.25)
    expect(stepZoom(1, -1)).toBe(1)
    expect(stepZoom(ZOOMS[ZOOMS.length - 1], 1)).toBe(3)
  })

  it('renders sharper on dense screens and when zoomed, within the server’s limit', () => {
    expect(renderScale(1, 1)).toBe(2)
    expect(renderScale(1, 2)).toBe(3)
    expect(renderScale(1.5, 2)).toBe(4)
    expect(renderScale(3, 2)).toBe(4)
  })
})
