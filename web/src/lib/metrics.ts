import type { LatestKpi } from '../api'

// The KPIs a reader looks at first, in this order, when the report gives them.
const FIRST = [
  'scope1',
  'scope2_market',
  'scope3',
  'renewable_electricity_share',
  'energy_consumption',
  'water_consumption',
  'waste_diversion_rate',
  'water_withdrawal',
  'injury_rate',
  'women_workforce_share',
  'women_board_share',
]

/** The first `count` of a report's latest KPIs, in the order above. */
export function keyKpis(kpis: LatestKpi[], count: number): LatestKpi[] {
  return FIRST.map((m) => kpis.find((k) => k.metric === m))
    .filter((k): k is LatestKpi => !!k)
    .slice(0, count)
}
