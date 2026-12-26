import type { Answer, Turn } from '../api'

const ANSWER_CHARS = 4000 // the most the API takes of an earlier answer
const TURNS = 3 // earlier questions sent along, so a follow-up such as "and this year?" is understood

/** The conversation's last answered turns, oldest first; a follow-up counts as it was understood,
 * so the next one builds on a question that names what it is about. */
export function turns(asked: { question: string; answer?: Answer }[]): Turn[] {
  return asked
    .filter((a) => a.answer?.answer)
    .slice(-TURNS)
    .map((a) => ({ question: a.answer?.understood_as ?? a.question, answer: (a.answer?.answer ?? '').slice(0, ANSWER_CHARS) }))
}
