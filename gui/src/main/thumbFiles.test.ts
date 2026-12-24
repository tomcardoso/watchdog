// Unit tests for clearing page pictures (D507). Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, readdirSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { forgetIn, pruneIn } from './thumbFiles.ts'

function folder(names: string[]): string {
  const d = mkdtempSync(join(tmpdir(), 'wd-thumbs-'))
  for (const n of names) writeFileSync(join(d, n), 'png')
  return d
}

test('forgets every size of a deleted document and nothing else', () => {
  const d = folder(['aa11-w220-r2.png', 'aa11-w64-r2.png', 'bb22-w220-r2.png'])
  forgetIn(d, ['AA11', 'cc33'])
  assert.deepEqual(readdirSync(d), ['bb22-w220-r2.png'])
})

test('prunes only old pictures', () => {
  const d = folder(['aa11-w220-r2.png', 'bb22-w220-r2.png'])
  const old = Date.now() / 1000 - 61 * 86_400
  utimesSync(join(d, 'aa11-w220-r2.png'), old, old)
  pruneIn(d, 60)
  assert.deepEqual(readdirSync(d), ['bb22-w220-r2.png'])
})
