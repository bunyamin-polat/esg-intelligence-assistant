import type { JudgedAnswer } from '../api'

/** The model's name without its provider: openrouter:qwen/qwen3.8-27b -> qwen3.8-27b. */
export const modelName = (model: string | null) => (model ?? '').split('/').pop() ?? ''

/** Not supported in full, or not fully on the question, by two of three jurors. */
export const doubted = (a: JudgedAnswer) => a.faithfulness !== 'supported' || a.relevancy !== 'relevant'

/** The jurors did not all give the answer the same faithfulness verdict. */
export const split = (a: JudgedAnswer) => new Set(Object.values(a.jurors).map((j) => j.faithfulness)).size > 1
