import type { Rates } from '../api'

// Formatting only: the numbers come from the API as the reports write them.

/** A month and day, as "29 Jan 2024". */
export function day(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`)
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
}

/** A report's year: one plain year for every company, "2025", whatever month its fiscal year
 * ends in. The exact period stays in the data and on the report's page. */
export function yearLabel(year: number): string {
  return String(year)
}

/** A change in %, signed with a real minus: "+8.9%", "−100.0%". */
export function change(pct: number | null): string {
  if (pct === null) return '—'
  const sign = pct > 0 ? '+' : pct < 0 ? '−' : ''
  return `${sign}${Math.abs(pct).toFixed(1)}%`
}

/** A change in percentage points, as for a share: "+32.0 pp". */
export function points(pp: number | null): string {
  if (pp === null) return '—'
  const sign = pp > 0 ? '+' : pp < 0 ? '−' : ''
  return `${sign}${Math.abs(pp).toFixed(1)} pp`
}

/** A change between two values of a metric: in points when its unit is %, else in % of the
 * first value. The text and the signed number, for its colour. */
export function changeBetween(before: number | null, after: number | null, unit: string): [string, number | null] {
  if (before === null || after === null) return ['—', null]
  if (unit === '%') return [points(after - before), after - before]
  if (before === 0) return ['—', null]
  const pct = ((after - before) / Math.abs(before)) * 100
  return [change(pct), pct]
}

/** A KPI's change from the year before, as the API gives it. */
export function kpiChange(k: { change_pct: number | null; change_pp: number | null }): [string, number | null] {
  return k.change_pp !== null ? [points(k.change_pp), k.change_pp] : [change(k.change_pct), k.change_pct]
}

// KPIs where a higher value is better; for the others (emissions, energy, water, waste,
// injuries) a rise is shown as worse.
const HIGHER_IS_BETTER = new Set([
  'renewable_electricity_share',
  'waste_diversion_rate',
])
// KPIs whose rise or fall is neither: how many women a company employs is shown, not judged.
const NOT_JUDGED = new Set(['women_workforce_share', 'women_board_share'])

/** "better", "worse" or "" for a change of a metric. */
export function direction(metric: string, pct: number | null): 'better' | 'worse' | '' {
  if (pct === null || pct === 0 || NOT_JUDGED.has(metric)) return ''
  const up = pct > 0
  return up === HIGHER_IS_BETTER.has(metric) ? 'better' : 'worse'
}

/** A number with thousands separators, as the tables do. */
export function number(value: number): string {
  return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
}

/** "p. 29" or "pp. 11, 30". */
export function pages(list: number[]): string {
  return `${list.length === 1 ? 'p.' : 'pp.'} ${list.join(', ')}`
}

/** "Alphabet" for "Alphabet (Google)". */
export function shortName(r: { company_name: string }): string {
  return r.company_name.split(' (')[0]
}

// What building a report takes. The API measures it on the reports built (GET /api/estimates);
// these figures, from the 28 built reports on 23.12, stand in until it answers or while too few
// reports are built: 3–8 s and $0.002–0.006 a page, a report not on disk yet counting as 84 pages.
export const RATES: Rates = { seconds_per_page: [3, 8], usd_per_page: [0.002, 0.006], typical_pages: 84 }

/** "about 2–5 minutes" for 40 pages. */
export function duration(pages: number, rates: Rates = RATES): string {
  const [lo, hi] = rates.seconds_per_page.map((s) => Math.max(1, Math.round((pages * s) / 60)))
  return `about ${lo}–${hi} minutes`
}

/** The time and cost of building some reports one after another: "about 4–11 min · $0.16–0.48"
 * for one of 80 pages. A report whose page count is not known yet counts as the typical one. */
export function estimate(pageCounts: (number | null)[], rates: Rates = RATES): string {
  const total = pageCounts.reduce<number>((sum, n) => sum + (n ?? rates.typical_pages), 0)
  const [lo, hi] = rates.seconds_per_page.map((s) => Math.max(1, Math.round((total * s) / 60)))
  const [low, high] = rates.usd_per_page.map((usd) => (total * usd).toFixed(2))
  return 'about ' + lo + '–' + hi + ' min · $' + low + '–' + high
}
