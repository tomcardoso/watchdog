import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { findGuide, sections } from '../../../shared/guide.ts'

const DOCS = new URL('../../../../../docs/', import.meta.url)
const guide = readdirSync(DOCS).filter((f) => f.endsWith('.md')).flatMap((f) => sections(f, readFileSync(new URL(f, DOCS), 'utf8')))
const first = (q: string) => findGuide(guide, q).map((s) => s.url.split('/').pop())

test('a question in a reporter’s words finds the section that answers it', () => {
  for (const [q, want] of [
    ['how do I verify a fact', 'using-watchdog.html#marking-facts'],
    ['merge duplicate entities', 'using-watchdog.html#duplicate-entities'],
    ['spending limit', 'models-and-cost.html#a-spending-limit-for-a-key'],
    ['background documents', 'using-watchdog.html#background-documents'],
    ['supported file types', 'using-watchdog.html#supported-file-types'],
    ['uninstall', 'install.html#uninstalling']
  ]) assert.ok(first(q).includes(want), `${q}: ${first(q).join(', ')}`)
})

test('nothing is offered for a name, a filler word or an empty box', () => {
  for (const q of ['', 'how', 'the', 'Marguerite Oyelaran']) assert.deepEqual(first(q), [], q)
})

test('two headings with one name get the anchors the website gives them', () => {
  const s = sections('x.md', '# X\n\n## A `b`\n\ntext\n\n```\n## no\n```\n\n## A b\n')
  assert.deepEqual(s.map((x) => x.url.split('/').pop()), ['x.html', 'x.html#a-b', 'x.html#a-b-1'])
  assert.deepEqual(s[1].words, ['text', 'no'])
})
