// Types and calls of the backend (src/esg/api/app.py). The app shows what these return and
// computes nothing of its own, apart from formatting.

export type Coverage = 'E' | 'S' | 'G'

export interface ReportListItem {
  doc_id: string
  company: string
  company_name: string
  report_title: string
  fiscal_year: number
  period_start: string
  period_end: string
  publication_year: number
  calendar_year: boolean
  coverage: Coverage[]
  pages: number | null
  kpis: number
  entities: number
  has_summary: boolean
  indexed: boolean
}

export interface LatestKpi {
  metric: string
  name: string
  topic: string
  year: number
  value: number
  unit: string | null
  written: string
  value_std: number | null
  unit_std: string
  page: number
  bbox: number[] | null
  previous: number | null
  change_pct: number | null
}

export interface Bullet {
  text: string
  pages: number[]
  unverified: string[]
}

export interface Target {
  topic: string
  goal: string
  target_value: string
  base_year: string
  target_year: string
  status: 'achieved' | 'on_track' | 'not_met' | 'new' | 'not_stated'
  progress: string
  pages: number[]
  unverified: string[]
}

export interface Summary {
  method: string
  model: string
  topics: { topic: string; title: string; state: Bullet[]; targets: Bullet[] }[]
  targets: Target[]
}

export interface Standard {
  id: number
  name: string
  context: string
  pages: number[]
  mentions: number
}

export interface ReportDetail extends ReportListItem {
  kpis_latest: LatestKpi[]
  summary: Summary | null
  standards: Standard[]
}

export interface Observation {
  id: number
  metric: string
  metric_name: string
  topic: string
  role: string
  fiscal_year: number
  value: number
  unit: string | null
  page: number
  bbox: number[] | null
  label: string
  cell_text: string
  warnings: string[]
}

export interface Entity {
  id: number
  label: string
  name: string
  aliases: string[]
  context: string
  pages: number[]
  n_mentions: number
}

export interface Metric {
  key: string
  name: string
  topic: string
  role: string
  unit: string
  docs_with_values?: string[]
}

export interface Citation {
  n: number
  id: string
  kind: 'fact' | 'passage'
  doc_id: string
  pages: number[]
  text: string
  boxes: { page: number; bbox: number[] }[]
}

export interface Answer {
  answer: string
  found: boolean
  value: number | null
  unit: string | null
  system: 'graph' | 'chain'
  route: { intent: string; metrics: string[]; companies: string[]; years: number[] } | null
  verified: boolean
  unverified: string[]
  seconds: number
  valid: boolean
  citations: Citation[]
}

export interface SeriesValue {
  year: number
  value: number
  unit: string | null
  value_std: number | null
  unit_std: string
  page: number
  element_id: string
  bbox: number[] | null
  flags: string[]
  written: string
}

export interface Series {
  doc_id: string
  company: string
  company_name: string
  fiscal_year: number
  period_start: string
  period_end: string
  calendar_year: boolean
  values: SeriesValue[]
}

export interface Comparison {
  metric: string
  name: string
  unit: string
  series: Series[]
}

async function get<T>(url: string): Promise<T> {
  const response = await fetch(url)
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}))
    throw new Error(detail.detail ?? `${response.status} ${response.statusText}`)
  }
  return response.json() as Promise<T>
}

export const api = {
  reports: () => get<ReportListItem[]>('/api/reports'),
  report: (docId: string) => get<ReportDetail>(`/api/reports/${docId}`),
  kpis: (docId: string) => get<Observation[]>(`/api/reports/${docId}/kpis`),
  entities: (docId: string) => get<Entity[]>(`/api/reports/${docId}/entities`),
  metrics: (docIds: string[] = []) => {
    const query = new URLSearchParams()
    docIds.forEach((d) => query.append('docs', d))
    return get<Metric[]>(`/api/metrics${docIds.length ? `?${query}` : ''}`)
  },
  ask: async (question: string, docIds: string[]): Promise<Answer> => {
    const response = await fetch('/api/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, doc_ids: docIds }),
    })
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}))
      const message = typeof detail.detail === 'string' ? detail.detail : `${response.status} ${response.statusText}`
      throw new Error(message)
    }
    return response.json() as Promise<Answer>
  },
  compare: (metric: string, docIds: string[]) => {
    const query = new URLSearchParams({ metric })
    docIds.forEach((d) => query.append('docs', d))
    return get<Comparison>(`/api/compare?${query}`)
  },
}

/** The URL of a page image, with the given boxes framed. */
export function pageUrl(docId: string, page: number, boxes: number[][] = []): string {
  const query = new URLSearchParams()
  boxes.forEach((b) => query.append('box', b.join(',')))
  const tail = query.toString()
  return `/api/reports/${docId}/pages/${page}${tail ? `?${tail}` : ''}`
}
