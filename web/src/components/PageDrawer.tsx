import { useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent } from 'react'
import { createPortal } from 'react-dom'
import { pageUrl } from '../api'
import { centreOn, keepCentre, renderScale, stepZoom, ZOOMS } from '../lib/zoom'

export interface PageRef {
  docId: string
  page: number
  boxes?: number[][]
  title: string
}

interface Drag {
  x: number
  y: number
  left: number
  top: number
}

/** A report page over the content, the cited cell or text framed: zoom in and out, and go back to
 * where it was opened with Back, Escape or a click beside it. It is drawn into the page's body, so
 * no panel it was opened from (a sticky chat beside a report) can cover or clip it.
 *
 * It opens on the cited cell. Zoomed in, the page moves by dragging it or scrolling both ways, and
 * the point in the middle of the view stays in place as the zoom changes. A pinch on a trackpad,
 * or ⌘/Ctrl with the wheel, zooms too. */
export function PageDrawer({ at, onClose }: { at: PageRef; onClose: () => void }) {
  const [zoom, setZoom] = useState(1)
  const [ratio, setRatio] = useState<number | null>(null) // the page's width over its height
  const body = useRef<HTMLDivElement>(null)
  const image = useRef<HTMLImageElement>(null)
  const size = useRef<{ width: number; height: number } | null>(null)
  const drag = useRef<Drag | null>(null)
  const centred = useRef(false)
  const step = useCallback((by: number) => setZoom((z) => stepZoom(z, by)), [])

  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
      else if (e.key === '+' || e.key === '=') step(1)
      else if (e.key === '-') step(-1)
    }
    window.addEventListener('keydown', keys)
    return () => window.removeEventListener('keydown', keys)
  }, [onClose, step])

  // A pinch (the browser sends it as a wheel with Ctrl) or ⌘/Ctrl with the wheel zooms; a
  // listener of its own, as React's wheel listener cannot stop the browser zooming the whole tab.
  useEffect(() => {
    const el = body.current
    if (!el) return
    let last = 0
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return
      e.preventDefault()
      if (e.timeStamp - last < 180) return // one step per gesture, not one per event
      last = e.timeStamp
      step(e.deltaY < 0 ? 1 : -1)
    }
    el.addEventListener('wheel', wheel, { passive: false })
    return () => el.removeEventListener('wheel', wheel)
  }, [step])

  // Keep the middle of the view in place when the zoom changes.
  useLayoutEffect(() => {
    const el = body.current
    if (!el) return
    const before = size.current
    if (before) {
      el.scrollLeft = keepCentre(el.scrollLeft, el.clientWidth, before.width, el.scrollWidth)
      el.scrollTop = keepCentre(el.scrollTop, el.clientHeight, before.height, el.scrollHeight)
    }
    size.current = { width: el.scrollWidth, height: el.scrollHeight }
  }, [zoom, ratio])

  const scale = renderScale(zoom, window.devicePixelRatio || 1)

  // On the first image, its shape (so later sizes load without the page jumping) and the cited
  // cell in the middle of the view.
  const loaded = () => {
    const el = body.current
    const img = image.current
    if (!el || !img || !img.naturalWidth) return
    if (ratio === null) setRatio(img.naturalWidth / img.naturalHeight)
    const box = at.boxes?.[0]
    if (centred.current || !box) return
    centred.current = true
    const perPoint = img.clientWidth / (img.naturalWidth / scale) // shown pixels per PDF point
    const x = img.offsetLeft + ((box[0] + box[2]) / 2) * perPoint
    const y = img.offsetTop + ((box[1] + box[3]) / 2) * perPoint
    el.scrollLeft = centreOn(x, el.clientWidth, el.scrollWidth)
    el.scrollTop = centreOn(y, el.clientHeight, el.scrollHeight)
    size.current = { width: el.scrollWidth, height: el.scrollHeight }
  }

  const grab = (e: PointerEvent<HTMLDivElement>) => {
    const el = body.current
    if (!el || e.button !== 0) return
    drag.current = { x: e.clientX, y: e.clientY, left: el.scrollLeft, top: el.scrollTop }
    el.setPointerCapture?.(e.pointerId)
    el.classList.add('dragging')
  }
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const el = body.current
    const from = drag.current
    if (!el || !from) return
    el.scrollLeft = from.left - (e.clientX - from.x)
    el.scrollTop = from.top - (e.clientY - from.y)
  }
  const release = () => {
    drag.current = null
    body.current?.classList.remove('dragging')
  }

  return createPortal(
    <div className="drawerlayer">
      <div className="backdrop" aria-hidden="true" onClick={onClose} />
      <aside className="drawer" aria-label={`Page ${at.page}`}>
        <header>
          <button type="button" className="btn back" onClick={onClose}>
            ← Back
          </button>
          <div className="drawertitle">
            <span className="label">Page {at.page}</span>
            <span>{at.title}</span>
          </div>
          <div className="zoom" role="group" aria-label="Zoom">
            <button type="button" aria-label="Zoom out" onClick={() => step(-1)} disabled={zoom === ZOOMS[0]}>
              −
            </button>
            <button type="button" className="num" aria-label="Fit to width" onClick={() => setZoom(1)}>
              {Math.round(zoom * 100)}%
            </button>
            <button type="button" aria-label="Zoom in" onClick={() => step(1)} disabled={zoom === ZOOMS[ZOOMS.length - 1]}>
              +
            </button>
          </div>
        </header>
        <div
          ref={body}
          className="body"
          title="Drag to move the page · pinch or ⌘/Ctrl + scroll to zoom"
          onPointerDown={grab}
          onPointerMove={move}
          onPointerUp={release}
          onPointerCancel={release}
        >
          <img
            ref={image}
            src={pageUrl(at.docId, at.page, at.boxes, scale)}
            alt={`${at.title}, page ${at.page}`}
            draggable={false}
            onLoad={loaded}
            style={{ width: `${zoom * 100}%`, aspectRatio: ratio ?? undefined }}
          />
        </div>
      </aside>
    </div>,
    document.body,
  )
}
