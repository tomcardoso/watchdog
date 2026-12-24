// Unit tests for the run-stamp label (issue 892). Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'

// Pin a time zone away from UTC before the formatters are built, so a stamp read in the wrong
// zone shows a different hour.
process.env.TZ = 'America/Toronto'
const { docDateKey, docKind, fmtDate, fmtDateTime, fmtStamp } = await import('./format.ts')

test('a UTC stamp is shown in local time', () => {
  assert.equal(fmtStamp('20261214T161751Z'), fmtDateTime(new Date(Date.UTC(2026, 11, 14, 16, 17, 51)).toISOString()))
  assert.match(fmtStamp('20261214T161751Z'), /11:17/)
})

test('a stamp without a Z is read as local time', () => {
  assert.equal(fmtStamp('2026-08-09T15-23-01'), fmtDateTime(new Date(2026, 7, 9, 15, 23, 1).toISOString()))
})

test('anything else is shown as written', () => {
  assert.equal(fmtStamp('latest'), 'latest')
})

test('a date kept as printed is shown as printed, never read month first', () => {
  assert.equal(fmtDate('03/04/2019'), '03/04/2019')
  assert.equal(fmtDate('3 mars 2019'), '3 mars 2019')
  assert.match(fmtDate('2019-04-03'), /2019/)
  assert.notEqual(fmtDate('2026-12-14T16:17:51Z'), '2026-12-14T16:17:51Z')
})

test('a document date sorts by its ISO form, or the one year it names', () => {
  assert.equal(docDateKey('2019-04-03'), '2019-04-03')
  assert.equal(docDateKey('03/04/2019'), '2019')
  assert.equal(docDateKey('between 2019 and 2021'), null)
  assert.equal(docDateKey(null), null)
})

test('a document type is shown unless the title already says it', () => {
  assert.equal(docKind('statement-of-claim', 'Acme v. Roe'), 'Statement of claim')
  assert.equal(docKind('Annual Report', 'Acme annual report 2021'), null)
  assert.equal(docKind(null, 'x'), null)
})
