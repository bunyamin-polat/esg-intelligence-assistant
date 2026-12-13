import { describe, expect, it } from 'vitest'
import { centreOn, keepCentre, renderScale, stepZoom, ZOOMS } from './zoom'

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

describe('scrolling a zoomed page', () => {
  it('keeps the point in the middle of the view in place when zooming', () => {
    // a 400 px view over 800 px of page, scrolled to 200: the middle is at 400 (half way)
    expect(keepCentre(200, 400, 800, 1600)).toBe(600) // still half way: 800 of 1600
    expect(keepCentre(0, 400, 800, 400)).toBe(0) // zoomed out to fit: nothing to scroll
  })

  it('centres on a point, within the page', () => {
    expect(centreOn(500, 400, 1600)).toBe(300)
    expect(centreOn(50, 400, 1600)).toBe(0)
    expect(centreOn(1550, 400, 1600)).toBe(1200)
  })
})
