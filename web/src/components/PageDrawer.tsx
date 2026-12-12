import { useEffect } from 'react'
import { pageUrl } from '../api'

export interface PageRef {
  docId: string
  page: number
  boxes?: number[][]
  title: string
}

/** A report page beside the content, the cited cell or text framed. */
export function PageDrawer({ at, onClose }: { at: PageRef; onClose: () => void }) {
  useEffect(() => {
    const close = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [onClose])
  return (
    <aside className="drawer" aria-label={`Page ${at.page}`}>
      <header>
        <div style={{ display: 'flex', flexDirection: 'column' }}>
          <span className="label">Page {at.page}</span>
          <span style={{ fontWeight: 600 }}>{at.title}</span>
        </div>
        <button type="button" className="btn" style={{ marginLeft: 'auto' }} onClick={onClose}>
          Close
        </button>
      </header>
      <div className="body">
        <img src={pageUrl(at.docId, at.page, at.boxes)} alt={`${at.title}, page ${at.page}`} />
      </div>
    </aside>
  )
}
