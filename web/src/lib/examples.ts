/** Questions to start with, worded for the companies in scope. */
export function examples(companies: string[]): string[] {
  const [first] = companies
  const own = [
    `What are ${first}’s climate targets, and has it met any?`,
    `How did ${first}’s Scope 1 emissions change over the years?`,
  ]
  if (companies.length === 1) {
    return [...own, `How does ${first} reduce the water it uses?`, `Which reporting standards does ${first} follow?`]
  }
  const list = `${companies.slice(0, -1).join(', ')} and ${companies[companies.length - 1]}`
  return [
    `Which of ${list} reported the highest Scope 1 emissions in its latest year?`,
    `How did the Scope 3 emissions of ${list} change?`,
    ...own,
  ]
}
