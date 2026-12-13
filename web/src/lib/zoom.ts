/** The zoom steps of the page viewer; 1 fits the page to the viewer's width. */
export const ZOOMS = [1, 1.25, 1.5, 2, 2.5, 3]

/** The zoom one step in or out, within the steps. */
export function stepZoom(zoom: number, by: number): number {
  const at = ZOOMS.indexOf(zoom)
  return ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, (at < 0 ? 0 : at) + by))]
}

/** The render scale for a zoom: sharp on the screen's pixels, in half steps so a page is rendered
 * at few sizes (the server caches them), at most the server's 4 (288 dpi). */
export function renderScale(zoom: number, pixelRatio: number): number {
  return Math.min(4, Math.max(2, Math.ceil(zoom * pixelRatio * 1.3 * 2) / 2))
}
