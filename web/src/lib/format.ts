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
