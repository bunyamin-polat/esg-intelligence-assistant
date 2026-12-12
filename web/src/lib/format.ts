// Formatting only: the numbers come from the API as the reports write them.

/** A month and day, as "29 Jan 2024". */
export function day(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`)
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
}

/** A report's year label: "2025" for a calendar year, "FY25" for a fiscal year. */
export function yearLabel(year: number, calendarYear: boolean): string {
  return calendarYear ? String(year) : `FY${String(year).slice(2)}`
}

/** A change in %, signed with a real minus: "+8.9%", "−100.0%". */
export function change(pct: number | null): string {
  if (pct === null) return '—'
  const sign = pct > 0 ? '+' : pct < 0 ? '−' : ''
  return `${sign}${Math.abs(pct).toFixed(1)}%`
}

// KPIs where a higher value is better; for the others (emissions, energy, water, waste) a
// rise is shown as worse.
const HIGHER_IS_BETTER = new Set([
  'renewable_electricity_share',
  'cfe_share',
  'waste_diversion_rate',
  'recycled_content_share',
])

/** "better", "worse" or "" for a change of a metric. */
export function direction(metric: string, pct: number | null): 'better' | 'worse' | '' {
  if (pct === null || pct === 0) return ''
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
