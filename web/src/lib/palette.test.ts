import { describe, expect, it } from 'vitest'
import { styleOf } from './palette'

describe('styleOf', () => {
  const library = ['nvidia', 'amd', 'micron', 'equinix', 'amazon']

  it('gives each company of the library its own colour', () => {
    const colours = library.map((c) => styleOf(c, library).color)
    expect(new Set(colours).size).toBe(library.length)
  })

  it('keeps a company’s style whatever order the reports come in', () => {
    expect(styleOf('micron', library)).toEqual(styleOf('micron', [...library].reverse()))
  })

  it('styles a company outside the library and keeps styles apart past the palette', () => {
    expect(styleOf('acme', library).color).toMatch(/^#/)
    const many = Array.from({ length: 12 }, (_, i) => `company${String(i).padStart(2, '0')}`)
    const styles = many.map((c) => JSON.stringify(styleOf(c, many)))
    expect(new Set(styles).size).toBe(many.length)
  })
})
