import { describe, expect, it } from 'vitest'
import type { Answer } from '../api'
import { turns } from './conversation'

const reply = (answer: string, understood_as: string | null = null) => ({ answer, understood_as }) as Answer

describe('turns', () => {
  it('sends the last three answered questions, a follow-up as it was understood', () => {
    const asked = [
      { question: 'q1', answer: reply('a1') },
      { question: 'q2', answer: reply('a2') },
      { question: 'failed' }, // no answer: left out
      { question: 'and 2023?', answer: reply('a3', 'NVIDIA Scope 1 in 2023?') },
      { question: 'q4', answer: reply('a4') },
    ]
    expect(turns(asked)).toEqual([
      { question: 'q2', answer: 'a2' },
      { question: 'NVIDIA Scope 1 in 2023?', answer: 'a3' },
      { question: 'q4', answer: 'a4' },
    ])
    expect(turns([])).toEqual([])
  })
})
