// One line per company over the years, on a log or a linear scale, labelled at its end.
// Plain SVG: the app draws what the API returns and computes only the positions.

export interface ChartSeries {
  key: string
  name: string
  color: string
  dash: string
  points: { year: number; value: number }[]
  endLabel: string
}

const W = 1000
const H = 400
const LEFT = 70
const RIGHT = 850
const TOP = 30
const BOTTOM = 340
const LABEL_GAP = 34

function compact(v: number): string {
  if (v < 0) return `−${compact(-v)}`
  if (v >= 1e9) return `${+(v / 1e9).toPrecision(3)}B`
  if (v >= 1e6) return `${+(v / 1e6).toPrecision(3)}M`
  if (v >= 1e3) return `${+(v / 1e3).toPrecision(3)}k`
  return `${+v.toPrecision(3)}`
}

function niceStep(max: number): number {
  const raw = max / 5
  const power = 10 ** Math.floor(Math.log10(raw))
  return [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw) ?? raw
}

export function LineChart({
  series,
  scale,
  years,
  label,
  onPoint,
}: {
  series: ChartSeries[]
  scale: 'log' | 'linear'
  years: number[]
  label: string
  onPoint?: (seriesKey: string, year: number) => void
}) {
  const values = series.flatMap((s) => s.points.map((p) => p.value)).filter((v) => scale === 'linear' || v > 0)
  if (values.length === 0) return <p className="muted">No values to draw.</p>
  const first = years[0]
  const span = Math.max(years[years.length - 1] - first, 1)
  const x = (year: number) => LEFT + ((year - first) * (RIGHT - LEFT)) / span
  let y: (v: number) => number
  let grid: { y: number; label: string; strong: boolean }[]
  if (scale === 'log') {
    const lo = Math.floor(Math.log10(Math.min(...values)))
    const hi = Math.max(Math.ceil(Math.log10(Math.max(...values))), lo + 1)
    y = (v) => BOTTOM - ((Math.log10(v) - lo) / (hi - lo)) * (BOTTOM - TOP)
    grid = []
    for (let e = lo; e <= hi; e++) grid.push({ y: y(10 ** e), label: compact(10 ** e), strong: e === lo })
  } else {
    // from zero, or from below it when a value fell under zero (a change in points)
    const low = Math.min(...values, 0)
    const high = Math.max(...values, 0) || (low < 0 ? 0 : 1) // a rate may stay under 0.1
    const step = niceStep(high - low)
    const [from, to] = [Math.floor(low / step), Math.ceil(high / step)]
    y = (v) => BOTTOM - ((v - from * step) / ((to - from) * step)) * (BOTTOM - TOP)
    grid = []
    for (let n = from; n <= to; n++) grid.push({ y: y(n * step), label: compact(n * step), strong: n === 0 })
  }
  const lines = series
    .map((s) => {
      const shown = s.points.filter((p) => scale === 'linear' || p.value > 0)
      const dots = shown.map((p) => ({ year: p.year, x: x(p.year), y: y(p.value) }))
      return { ...s, dots, labelY: dots.length ? dots[dots.length - 1].y : BOTTOM }
    })
    .filter((l) => l.dots.length > 0)
    .sort((a, b) => a.labelY - b.labelY)
  for (let i = 1; i < lines.length; i++) {
    if (lines[i].labelY - lines[i - 1].labelY < LABEL_GAP) lines[i].labelY = lines[i - 1].labelY + LABEL_GAP
  }
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} style={{ width: '100%', height: 'auto' }}>
      {grid.map((g) => (
        <g key={g.label}>
          <line x1={LEFT} y1={g.y} x2={RIGHT} y2={g.y} stroke={g.strong ? 'var(--rule-strong)' : '#eaf0ec'} />
          <text x={LEFT - 8} y={g.y + 4} textAnchor="end" fontSize="12" fill="var(--muted)" fontFamily="var(--mono)">
            {g.label}
          </text>
        </g>
      ))}
      {years.map((yr) => (
        <text key={yr} x={x(yr)} y={372} textAnchor="middle" fontSize="12" fill="var(--muted)" fontFamily="var(--mono)">
          {yr}
        </text>
      ))}
      {lines.map((l) => (
        <g key={l.key} aria-label={l.name}>
          <polyline
            points={l.dots.map((d) => `${d.x},${d.y}`).join(' ')}
            fill="none"
            stroke={l.color}
            strokeWidth={3}
            strokeDasharray={l.dash || undefined}
          />
          {l.dots.map((d) => (
            <circle
              key={d.year}
              cx={d.x}
              cy={d.y}
              r={5}
              fill="#fff"
              stroke={l.color}
              strokeWidth={2.5}
              style={{ cursor: onPoint ? 'pointer' : undefined }}
              onClick={() => onPoint?.(l.key, d.year)}
            >
              <title>{`${l.name} ${d.year}`}</title>
            </circle>
          ))}
          <text x={RIGHT + 16} y={l.labelY} fontSize="13" fontWeight="600" fill={l.color}>
            {l.name}
          </text>
          <text x={RIGHT + 16} y={l.labelY + 16} fontSize="12" fill="var(--muted)" fontFamily="var(--mono)">
            {l.endLabel}
          </text>
        </g>
      ))}
    </svg>
  )
}
