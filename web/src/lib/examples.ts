/** Questions to start with, worded for the companies in scope. A question that compares values
 * names only the companies whose report gives KPIs (`withKpis`), so no example asks for a value
 * the reports do not have. */
export function examples(companies: string[], withKpis: string[] = companies): string[] {
  const first = withKpis[0] ?? companies[0]
  const own = [
    `What are ${first}’s climate targets, and has it met any?`,
    `How did ${first}’s Scope 1 emissions change over the years?`,
  ]
  if (companies.length === 1) {
    return [...own, `How does ${first} reduce the water it uses?`, `Which reporting standards does ${first} follow?`]
  }
  if (withKpis.length < 2) return own
  const list = `${withKpis.slice(0, -1).join(', ')} and ${withKpis[withKpis.length - 1]}`
  return [
    `Which of ${list} reported the highest Scope 1 emissions in its latest year?`,
    `How did the Scope 3 emissions of ${list} change?`,
    `Which climate targets have ${list} met or missed?`,
    own[1],
  ]
}
