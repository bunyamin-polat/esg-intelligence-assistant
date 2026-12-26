/** What the system is doing now, from the steps that ended: values and passages are looked up at the
 * same time, the answer is written from them, and every number of it is checked. */
export function doing(steps: string[], several: boolean): string {
  const ended = new Set(steps)
  if (!ended.has('understand')) return 'Understanding the question…'
  if (ended.has('cached')) return 'Asked before: the answer is ready…'
  if (!(ended.has('facts') && ended.has('retrieve')))
    return `Looking up values and passages in the ${several ? 'reports' : 'report'}…`
  const written = steps.filter((s) => s === 'answer').length
  const checked = steps.filter((s) => s === 'verify').length
  if (written === 0) return 'Writing the answer…'
  return written > checked ? 'Checking every number against its source…' : 'Writing the answer again…'
}
