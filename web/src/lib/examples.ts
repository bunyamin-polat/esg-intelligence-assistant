/** Questions to start with, worded for the companies in scope. A question that compares values
 * names only the companies whose report gives that KPI (`giving`: metric -> companies), so no
 * example asks for a value the reports do not have. */
export function examples(companies: string[], giving: Record<string, string[]> = {}): string[] {
  const [first] = companies
  const own = [
    `What are ${first}’s climate targets, and has it met any?`,
    `How did ${giving.scope1?.[0] ?? first}’s Scope 1 emissions change over the years?`,
  ]
  if (companies.length === 1) {
    return [...own, `How does ${first} reduce the water it uses?`, `Which reporting standards does ${first} follow?`]
  }
  const several = (metric: string, ask: (list: string) => string) => {
    const names = giving[metric] ?? []
    return names.length > 1 ? [ask(listed(names))] : []
  }
  return [
    ...several('scope1', (list) => `Which of ${list} reported the highest Scope 1 emissions in its latest year?`),
    ...several('scope3', (list) => `How did the Scope 3 emissions of ${list} change?`),
    `Which climate targets have ${listed(companies)} met or missed?`,
    own[1],
  ]
}

const listed = (names: string[]) => `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
