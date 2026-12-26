// Types and calls of the backend (src/esg/api/app.py). The app shows what these return and
// computes nothing of its own, apart from formatting.

export type Coverage = 'E' | 'S' | 'G'

export interface ReportListItem {
  doc_id: string
  company: string
  source: string // official, or upload for a report uploaded through the app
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
  kpi_note: string | null // why the report has no KPIs, such as numbers written 1.234,5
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
  change_pct: number | null // change in % of the value
  change_pp: number | null // or, for a share in %, in percentage points
  warnings: string[] // the value's check flags in words, such as a Scope 2 with no method named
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
  cautions: string[] // the check flags of the values it cites: "Amazon 2025: The table does not say …"
  understood_as?: string | null // the question as it was answered, when it was written out
  off_topic?: boolean // not about the reports: answered without looking anything up
  answer_id?: string | null // kept with the text it was given, so the jury can be asked about it
}

/** What the jury of three model families said about an answer of the app (esg.qa.jury). */
export interface JuryVerdict {
  answer_id: string
  faithfulness: Faithfulness | null // two of three jurors; null when fewer than two answered
  relevancy: Relevancy | null
  unanimous: boolean
  jurors: Record<string, { faithfulness: Faithfulness; relevancy: Relevancy; problem: string; claims: Claim[] }>
  failed: Record<string, string> // jurors whose call failed, and why
  complete: boolean
  cost_usd: number
  seconds: number
  cached: boolean // given before: asking again costs nothing
}

/** What building a report takes, measured on the reports built: a page's 10th to 90th
 * percentile, and the median page count for a report not on disk yet. */
export interface Rates {
  seconds_per_page: [number, number]
  usd_per_page: [number, number]
  typical_pages: number
}

/** A reader's mark on an answer, kept with the answer and its sources (T175). */
export interface Mark {
  verdict: 'right' | 'wrong'
  question: string
  understood_as: string | null
  answer: string
  found: boolean
  doc_ids: string[]
  sources: { doc_id: string; page: number }[]
  conversation_id: string
  note: string
}

/** An earlier question of the conversation and its answer, so a follow-up can be understood. */
export interface Turn {
  question: string
  answer: string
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
  warnings: string[] // the value's check flags in words
  written: string
  doc_id: string // the report the value comes from: the company's newest that gives the year
  report_year: number
  restated: Restated[] // older reports that gave this year another value
}

export interface Restated {
  doc_id: string
  report_year: number
  value_std: number
  written: string
  page: number
}

/** One company's series (D95): each year from its newest report in scope that gives it. */
export interface Series {
  doc_id: string // the company's newest report in scope
  company: string
  company_name: string
  fiscal_year: number
  period_start: string
  period_end: string
  calendar_year: boolean
  doc_ids: string[]
  values: SeriesValue[]
}

export interface Comparison {
  metric: string
  name: string
  unit: string
  series: Series[]
}

export interface UploadDetails {
  company_name: string
  fiscal_year: number
  period_start: string
  period_end: string
  report_title: string
  report_type: 'environmental' | 'sustainability' | 'corporate_responsibility'
  coverage: Coverage[]
}

export interface Inspection {
  upload_id: string
  pages: number
  duplicate: ReportListItem | null
  company: string | null
  notes: string[]
  guess: UploadDetails
}

export interface Removed {
  doc_id: string
  whole: boolean // an upload, gone with its PDF; else only its build
  files: number
  vectors: number
}

export interface Job {
  doc_id: string
  state: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'
  error: string
  seconds: number
  stages: { name: string; state: 'pending' | 'running' | 'done' | 'failed'; seconds: number | null }[]
}

/** A juror's word on one claim of an answer. */
export interface Claim {
  claim: string
  verdict: 'supported' | 'not_supported'
  reason: string
}

export type Faithfulness = 'supported' | 'partly' | 'not_supported'
export type Relevancy = 'relevant' | 'partial' | 'irrelevant'

/** An evaluation run whose answers the jury judged (E19). */
export interface AnswerRun {
  id: string
  name: string
  day: string
  set: string // pilot: questions on NVIDIA's FY2025 report; esg5: across five companies
  system: string // chain (one report) or graph (across reports)
  model: string
  prompts: string[]
  self_juror: string | null // a juror of the answering model's family
  metrics: Partial<Record<'correctness' | 'answer_faithful' | 'answer_relevancy' | 'unanimous_faith', number>>
}

export interface JudgedAnswer {
  run: string
  id: string
  type: string | null
  question: string
  reference: string | null // the set's reference answer; null when the set words the question differently now
  answer: string
  found: boolean | null
  correctness: number | null
  faithfulness: Faithfulness | null // two of three jurors
  relevancy: Relevancy | null
  jurors: Record<string, { faithfulness: Faithfulness; relevancy: Relevancy; problem: string; claims: Claim[] }>
}

/** A summary run whose bullets the jury judged (E11, E31). */
export interface SummaryRun {
  id: string
  name: string
  day: string
  doc_id: string
  method: string
  model: string
  prompts: string[]
  metrics: Partial<Record<'bullets' | 'support' | 'at_least_partly' | 'targets_f1', number>>
}

export interface JudgedBullet {
  run: string
  topic: string | null
  kind: string | null
  text: string
  pages: number[]
  verdict: Faithfulness | null
  jurors: Record<string, { verdict: Faithfulness; problem: string }>
}

/** An answer of the app the jury was asked about ("Ask the jury"), with its verdict. */
export interface AppJudged {
  answer_id: string
  at: string // when the jury gave its verdict
  question: string // as understood
  answer: string
  doc_ids: string[]
  system: 'chain' | 'graph'
  faithfulness: Faithfulness | null
  relevancy: Relevancy | null
  unanimous: boolean
  jurors: Record<string, { faithfulness: Faithfulness; relevancy: Relevancy; problem: string; claims: Claim[] }>
  cost_usd: number | null
}

export interface Judged {
  answers: { runs: AnswerRun[]; answers: JudgedAnswer[] }
  summary: { runs: SummaryRun[]; bullets: JudgedBullet[] }
  app: AppJudged[] // newest first
}

/** What went wrong, in words: the API's message, or for a request it refused what each field needs. */
function problem(detail: unknown, response: Response): string {
  if (typeof detail === 'string') return detail
  const messages = Array.isArray(detail) ? detail.map((d) => d?.msg).filter(Boolean) : []
  return messages.join('; ') || `${response.status} ${response.statusText}`
}

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await (init ? fetch(url, init) : fetch(url))
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}))
    throw new Error(problem(detail.detail, response))
  }
  return response.json() as Promise<T>
}

/** Reads server-sent events: {"type": "step"} for each step, then "answer" or "error". */
async function streamAnswer(url: string, body: unknown, onStep: (step: string) => void): Promise<Answer> {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok || !response.body) {
    const detail = await response.json().catch(() => ({}))
    throw new Error(problem(detail.detail, response))
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (value) buffer += decoder.decode(value, { stream: true })
    let cut = buffer.indexOf('\n\n')
    while (cut >= 0) {
      const data = buffer
        .slice(0, cut)
        .split('\n')
        .filter((line) => line.startsWith('data: '))
        .map((line) => line.slice(6))
        .join('\n')
      buffer = buffer.slice(cut + 2)
      cut = buffer.indexOf('\n\n')
      if (!data) continue
      const event = JSON.parse(data) as { type: string; step?: string; message?: string } & Answer
      if (event.type === 'step' && event.step) onStep(event.step)
      else if (event.type === 'error') throw new Error(event.message ?? 'The answer failed')
      else if (event.type === 'answer') {
        const { type: _type, ...answer } = event
        return answer as Answer
      }
    }
    if (done) throw new Error('The answer ended before it was complete')
  }
}

const get = <T,>(url: string) => send<T>(url)
const post = <T,>(url: string, body?: unknown) =>
  send<T>(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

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
  /** The answer to a question, with each step's name sent to `onStep` as it ends. */
  askStream: (
    question: string,
    docIds: string[],
    history: Turn[],
    conversationId: string,
    onStep: (step: string) => void,
  ) =>
    streamAnswer(
      '/api/ask/stream',
      { question, doc_ids: docIds, history, conversation_id: conversationId },
      onStep,
    ),
  upload: (file: Blob) =>
    send<Inspection>('/api/uploads', { method: 'POST', headers: { 'Content-Type': 'application/pdf' }, body: file }),
  addUpload: (uploadId: string, details: UploadDetails) => post<Job>(`/api/uploads/${uploadId}`, details),
  process: (docId: string) => post<Job>(`/api/reports/${docId}/process`),
  /** An upload goes as a whole; a catalogue report loses its build and can be processed again. */
  remove: (docId: string) => send<Removed>(`/api/reports/${docId}`, { method: 'DELETE' }),
  job: (docId: string) => get<Job>(`/api/jobs/${docId}`),
  /** Keep a reader's mark on an answer. */
  feedback: (mark: Mark) => post<{ id: number }>('/api/feedback', mark),
  /** The builds: the one running, those waiting in line, then those that ended. */
  jobs: () => get<Job[]>('/api/jobs'),
  /** Take a report waiting in line out of it. */
  cancel: (docId: string) => send<Job>(`/api/jobs/${docId}`, { method: 'DELETE' }),
  /** Whether the OpenRouter key is set; building a report needs it. */
  status: () => get<{ key: boolean }>('/api/status'),
  /** Measured on the reports built; null while too few are. */
  estimates: () => get<Rates | null>('/api/estimates'),
  /** The answers and summary bullets the jury judged in the evaluation runs. */
  judged: () => get<Judged>('/api/judged'),
  /** Ask the jury about an answer; the verdict it gave before, at no cost, when it was asked. */
  askJury: (answerId: string) => post<JuryVerdict>(`/api/answers/${answerId}/jury`),
  compare: (metric: string, docIds: string[]) => {
    const query = new URLSearchParams({ metric })
    docIds.forEach((d) => query.append('docs', d))
    return get<Comparison>(`/api/compare?${query}`)
  },
}

/** The URL of a page image, with the given boxes framed. */
/** A page as an image; `scale` 1 is 72 dpi, so 2 is 144 dpi (the server allows up to 4). */
export function pageUrl(docId: string, page: number, boxes: number[][] = [], scale?: number): string {
  const query = new URLSearchParams()
  boxes.forEach((b) => query.append('box', b.join(',')))
  if (scale) query.set('scale', String(scale))
  const tail = query.toString()
  return `/api/reports/${docId}/pages/${page}${tail ? `?${tail}` : ''}`
}
