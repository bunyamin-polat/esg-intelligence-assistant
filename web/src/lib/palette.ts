export type LineStyle = { color: string; dash: string }

// Line styles handed to the companies of the library in alphabetical order, so a company keeps
// its style on every chart and a company no one planned for (an upload) gets one too. Past the
// last colour, the colours come round again with another dash.
const PALETTE: LineStyle[] = [
  { color: '#1b6b4a', dash: '' },
  { color: '#2b4c6f', dash: '8 5' },
  { color: '#b42318', dash: '' },
  { color: '#6b4fa0', dash: '2 4' },
  { color: '#b7791f', dash: '12 4 2 4' },
  { color: '#0e7490', dash: '' },
  { color: '#9d174d', dash: '6 3' },
  { color: '#4a5568', dash: '' },
]
const MORE_DASHES = ['4 4', '10 3 2 3', '1 3']

/** The line style of `company` among the companies of the library. */
export function styleOf(company: string, companies: string[]): LineStyle {
  const order = [...new Set([...companies, company])].sort()
  const i = order.indexOf(company)
  const base = PALETTE[i % PALETTE.length]
  const round = Math.floor(i / PALETTE.length)
  return round === 0 ? base : { ...base, dash: MORE_DASHES[(round - 1) % MORE_DASHES.length] }
}
