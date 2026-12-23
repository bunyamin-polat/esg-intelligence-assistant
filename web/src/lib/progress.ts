/** What the system is doing now, from the steps that ended: one report is searched and answered;
 * several also get values from the KPI store, and every number of the answer is checked. */
export function doing(steps: string[], several: boolean): string {
  const ended = new Set(steps)
  if (!ended.has('understand')) return 'Understanding the question…'
  if (ended.has('cached')) return 'Asked before: the answer is ready…'
  if (!several) return ended.has('retrieve') ? 'Writing the answer…' : 'Searching the report…'
  if (!(ended.has('facts') && ended.has('retrieve'))) return 'Looking up values and passages in the reports…'
  const written = steps.filter((s) => s === 'answer').length
  const checked = steps.filter((s) => s === 'verify').length
  if (written === 0) return 'Writing the answer…'
  return written > checked ? 'Checking every number against its source…' : 'Writing the answer again…'
}
