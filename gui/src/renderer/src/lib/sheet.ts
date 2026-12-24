// The text Watchdog takes from a Word file, a spreadsheet or a slide deck is Markdown: headings,
// lists and tables written with #, - and |. This splits a page of it into those parts so a reader
// can draw them, as positions in the page's own text, so the matches found in that text can still
// be marked. No imports that need a browser: the unit test runs this file under Node.

import type { Range } from './findText'

export type Block =
  | { kind: 'heading' | 'item' | 'text'; at: Range; marker?: string }
  /** Rows of cells, each a stretch of the page's text; `head` when the first row is a heading. */
  | { kind: 'table'; rows: Range[][]; head: boolean }

const DIVIDER = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/

function trimmed(text: string, start: number, end: number): Range {
  while (start < end && /\s/.test(text[start])) start++
  while (end > start && /\s/.test(text[end - 1])) end--
  return { start, end }
}

function cells(text: string, line: Range): Range[] {
  const out: Range[] = []
  let from = line.start + 1
  for (let i = from; i < line.end; i++)
    if (text[i] === '|' && text[i - 1] !== '\\') {
      out.push(trimmed(text, from, i))
      from = i + 1
    }
  return out
}

export function blocks(text: string): Block[] {
  const lines: Range[] = []
  for (let from = 0; from <= text.length; ) {
    const nl = text.indexOf('\n', from)
    const end = nl < 0 ? text.length : nl
    lines.push(trimmed(text, from, end))
    from = end + 1
  }
  const read = (r: Range) => text.slice(r.start, r.end)
  const isRow = (r: Range | undefined) => !!r && r.end - r.start > 1 && text[r.start] === '|' && text[r.end - 1] === '|'
  const out: Block[] = []
  let para: Range | null = null
  const close = () => {
    if (para) out.push({ kind: 'text', at: para })
    para = null
  }
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const s = read(line)
    // A table needs its divider under the first row: a lone line with bars in it is text.
    if (isRow(line) && lines[i + 1] && DIVIDER.test(read(lines[i + 1])) && read(lines[i + 1]).includes('-')) {
      close()
      const rows = [cells(text, line)]
      for (i += 2; isRow(lines[i]); i++) rows.push(cells(text, lines[i]))
      i--
      out.push({ kind: 'table', rows, head: rows[0].some((c) => c.end > c.start) })
      continue
    }
    const mark = /^(#{1,6}|[-*+]|\d+[.)])\s+(?=\S)/.exec(s)
    if (mark) {
      close()
      const at = { start: line.start + mark[0].length, end: line.end }
      out.push(mark[1][0] === '#' ? { kind: 'heading', at } : { kind: 'item', at, marker: /\d/.test(mark[1]) ? mark[1] : '•' })
    } else if (!s) close()
    else para = { start: (para as Range | null)?.start ?? line.start, end: line.end }
  }
  close()
  return out
}

/** The stretch `at` of a page cut at the matches in it, each piece with its match's number. */
export function pieces(text: string, at: Range, matches: Range[]): { text: string; hit: number | null }[] {
  const out: { text: string; hit: number | null }[] = []
  let pos = at.start
  matches.forEach((m, hit) => {
    const [start, end] = [Math.max(m.start, pos), Math.min(m.end, at.end)]
    if (start >= end) return
    if (start > pos) out.push({ text: plain(text.slice(pos, start)), hit: null })
    out.push({ text: plain(text.slice(start, end)), hit })
    pos = end
  })
  if (pos < at.end) out.push({ text: plain(text.slice(pos, at.end)), hit: null })
  return out
}

/** Without the marks for bold, the backslashes that protect a character, and HTML's stand-ins. */
export function plain(s: string): string {
  return s
    .replace(/\*\*|\\(?=[\\`*_{}[\]()#+\-.!|<>])/g, '')
    .replace(/&(amp|lt|gt|quot|#39);/g, (_, n: string) => ({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" })[n]!)
}
