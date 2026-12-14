// Unit tests for the run-stamp label (issue 892). Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'

// Pin a time zone away from UTC before the formatters are built, so a stamp read in the wrong
// zone shows a different hour.
process.env.TZ = 'America/Toronto'
const { fmtDateTime, fmtStamp } = await import('./format.ts')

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
