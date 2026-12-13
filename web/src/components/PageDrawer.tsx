import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { pageUrl } from '../api'
import { renderScale, stepZoom, ZOOMS } from '../lib/zoom'

export interface PageRef {
  docId: string
  page: number
  boxes?: number[][]
  title: string
}

/** A report page over the content, the cited cell or text framed: zoom in and out, and go back to
 * where it was opened with Back, Escape or a click beside it. It is drawn into the page's body, so
 * no panel it was opened from (a sticky chat beside a report) can cover or clip it. */
export function PageDrawer({ at, onClose }: { at: PageRef; onClose: () => void }) {
  const [zoom, setZoom] = useState(1)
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
  const scale = renderScale(zoom, window.devicePixelRatio || 1)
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
        <div className="body">
          <img
            src={pageUrl(at.docId, at.page, at.boxes, scale)}
            alt={`${at.title}, page ${at.page}`}
            style={{ width: `${zoom * 100}%` }}
          />
        </div>
      </aside>
    </div>,
    document.body,
  )
}
