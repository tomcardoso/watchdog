import { test } from 'node:test'
import assert from 'node:assert/strict'
import { blocks, pieces, plain } from './sheet.ts'

const PAGE = '# Pier 9 notes\n\nPresent: A. Roy\nand B. Lee\n\n| Item | Cost |\n|---|---:|\n| Piles \\| caps | $1,200 |\n|  | $5 |\n\n- first\n2. second\n\nA | B is text'
const at = (r: { start: number; end: number }) => PAGE.slice(r.start, r.end)

test('a page splits into headings, paragraphs, tables and list items', () => {
  const b = blocks(PAGE)
  assert.deepEqual(b.map((x) => x.kind), ['heading', 'text', 'table', 'item', 'item', 'text'])
  assert.equal(b[0].kind !== 'table' && at(b[0].at), 'Pier 9 notes')
  assert.equal(b[1].kind !== 'table' && at(b[1].at), 'Present: A. Roy\nand B. Lee')
  assert.ok(b[2].kind === 'table' && b[2].head)
  assert.deepEqual(b[2].kind === 'table' && b[2].rows.map((r) => r.map(at)), [['Item', 'Cost'], ['Piles \\| caps', '$1,200'], ['', '$5']])
  assert.equal(b[4].kind === 'item' && b[4].marker, '2.')
})

test('every word of the page is in some block', () => {
  const kept = blocks(PAGE).flatMap((b) => (b.kind === 'table' ? b.rows.flat() : [b.at])).map(at).join(' ')
  for (const word of PAGE.match(/[\p{L}\d$,.]+/gu)!.filter((w) => /[\p{L}\d]/u.test(w) && w !== '2.')) assert.ok(kept.includes(word), word)
})

test('text with no Markdown in it stays as written', () => {
  assert.deepEqual(blocks('one\ntwo'), [{ kind: 'text', at: { start: 0, end: 7 } }])
  assert.deepEqual(blocks(''), [])
  assert.equal(blocks('| lone row |\nnext').length, 1)
})

test('matches keep their number, across cells too', () => {
  const m = [{ start: 0, end: 1 }, { start: PAGE.indexOf('caps'), end: PAGE.indexOf('1,200') + 5 }]
  const table = blocks(PAGE)[2]
  assert.ok(table.kind === 'table')
  assert.deepEqual(pieces(PAGE, table.rows[1][0], m), [{ text: 'Piles | ', hit: null }, { text: 'caps', hit: 1 }])
  assert.deepEqual(pieces(PAGE, table.rows[1][1], m), [{ text: '$1,200', hit: 1 }])
  assert.equal(plain('**Total** R\\&D &amp; more'), 'Total R\\&D & more')
})
