import { findQuote, markPiece } from './highlight'

describe('findQuote', () => {
  it('finds a quote inside one piece', () => {
    const r = findQuote(['Account holder: Maya', 'Mailing address: 2250 Blake St'], 'Mailing address: 2250 Blake St')
    expect([...r.entries()]).toEqual([[1, [[0, 30]]]])
  })
  it('finds a quote split across pieces with different spacing', () => {
    const pieces = ['2250 BLAKE', ' ', 'ST', 'DENVER CO 80205']
    const r = findQuote(pieces, '2250 BLAKE ST DENVER')
    expect(r.get(0)).toEqual([[0, 10]])
    expect(r.get(2)).toEqual([[0, 2]])
    expect(r.get(3)).toEqual([[0, 6]])
    expect(r.has(1)).toBe(false)
  })
  it('is case-sensitive and returns nothing when the quote is absent', () => {
    expect(findQuote(['Mailing address'], 'mailing address').size).toBe(0)
    expect(findQuote(['abc'], '   ').size).toBe(0)
  })
})

describe('markPiece', () => {
  it('wraps the ranges and escapes HTML', () => {
    expect(markPiece('a <b> c', [[2, 5]])).toBe('a <mark class="evidence-hit">&lt;b&gt;</mark> c')
    expect(markPiece('x&y', undefined)).toBe('x&amp;y')
  })
})
