/**
 * Find an evidence quote inside a PDF page's text pieces and say which part of
 * each piece to highlight. A quote may span several pieces (tables, line breaks),
 * and spacing may differ, so whitespace is ignored when matching, exactly like
 * the server's quote check (case-sensitive, whitespace-insensitive).
 */
export type Ranges = Map<number, [number, number][]> // piece index -> [start, end) ranges

export function findQuote(pieces: string[], quote: string): Ranges {
  const flat: number[][] = [] // for each non-space character: [piece, offset]
  let text = ''
  pieces.forEach((piece, i) => {
    for (let j = 0; j < piece.length; j++) {
      if (/\s/.test(piece[j]!)) continue
      text += piece[j]
      flat.push([i, j])
    }
  })
  const needle = quote.replace(/\s+/g, '')
  const ranges: Ranges = new Map()
  if (!needle) return ranges
  const at = text.indexOf(needle)
  if (at < 0) return ranges
  for (let k = at; k < at + needle.length; k++) {
    const [piece, offset] = flat[k]!
    const list = ranges.get(piece) ?? []
    const last = list[list.length - 1]
    if (last && last[1] >= offset - 1) last[1] = offset + 1 // extend (also over skipped spaces)
    else list.push([offset, offset + 1])
    ranges.set(piece, list)
  }
  return ranges
}

const escape = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

/** HTML for one text piece with its highlighted parts wrapped in <mark>. */
export function markPiece(piece: string, ranges: [number, number][] | undefined): string {
  if (!ranges?.length) return escape(piece)
  let html = ''
  let pos = 0
  for (const [start, end] of ranges) {
    html += escape(piece.slice(pos, start))
    html += `<mark class="evidence-hit">${escape(piece.slice(start, end))}</mark>`
    pos = end
  }
  return html + escape(piece.slice(pos))
}
