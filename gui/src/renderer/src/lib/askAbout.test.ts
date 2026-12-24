import { test } from 'node:test'
import assert from 'node:assert/strict'
import { splitAbout, withAbout } from './askAbout.ts'

test('a question keeps the page it was asked from, and its own line breaks', () => {
  const sent = withAbout({ title: 'Lease of “Pier 9”', ref: 'documents/lease.md' }, 'Who signed?\nWhen?')
  assert.equal(sent, 'About “Lease of "Pier 9"” (documents/lease): Who signed?\nWhen?')
  assert.deepEqual(splitAbout(sent), { about: { title: 'Lease of "Pier 9"', ref: 'documents/lease' }, rest: 'Who signed?\nWhen?' })
})

test('an ordinary question is left alone', () => {
  assert.deepEqual(splitAbout('About “Pier 9” (the wharf): who owns it?').about, null)
})
