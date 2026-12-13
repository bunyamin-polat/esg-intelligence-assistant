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

/** The scroll offset that keeps the point at the middle of the view in place when the content
 * grows or shrinks from `before` to `after` along one axis. */
export function keepCentre(scroll: number, view: number, before: number, after: number): number {
  if (before <= 0) return 0
  const centre = (scroll + view / 2) / before
  return Math.max(0, Math.min(centre * after - view / 2, after - view))
}

/** The scroll offset that puts position `at` of the content in the middle of the view, within
 * the content. */
export function centreOn(at: number, view: number, size: number): number {
  return Math.min(Math.max(0, at - view / 2), Math.max(0, size - view))
}
