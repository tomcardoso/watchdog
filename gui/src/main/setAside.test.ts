// Unit tests for moving set-aside files to the trash (D363, D450). Run with `npm run test:unit`. The
// trash is a stand-in that records what it was given and removes it.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { isSetAsideFolder, setAsideDir, setAsideFiles, trashSetAside } from './setAside.ts'

function vault(files: string[]): string {
  const v = mkdtempSync(join(tmpdir(), 'wd-set-aside-'))
  mkdirSync(setAsideDir(v, 'failed'), { recursive: true })
  for (const f of files) writeFileSync(join(setAsideDir(v, 'failed'), f), f)
  return v
}

function fakeTrash(): { trash: (p: string) => Promise<void>; got: string[] } {
  const got: string[] = []
  return { got, trash: async (p) => { got.push(p); rmSync(p) } }
}

test('trashes each unreadable file with its sidecar and nothing else', async () => {
  const v = vault(['a.pdf', 'a.pdf.yml', 'b.docx', '.DS_Store'])
  writeFileSync(join(v, 'incoming', 'waiting.pdf'), 'w')
  const { trash, got } = fakeTrash()
  assert.equal(await trashSetAside(v, 'failed', trash), 2)
  const d = setAsideDir(v, 'failed')
  assert.deepEqual(got, [join(d, 'a.pdf'), join(d, 'a.pdf.yml'), join(d, 'b.docx')])
  assert.ok(existsSync(join(d, '.DS_Store')))
  assert.ok(existsSync(join(v, 'incoming', 'waiting.pdf')))
  rmSync(v, { recursive: true })
})

test('a link is never followed out of the folder', async () => {
  const v = vault([])
  const outside = join(v, 'elsewhere.pdf')
  writeFileSync(outside, 'keep')
  symlinkSync(outside, join(setAsideDir(v, 'failed'), 'link.pdf'))
  assert.deepEqual(setAsideFiles(v, 'failed'), [])
  const { trash, got } = fakeTrash()
  assert.equal(await trashSetAside(v, 'failed', trash), 0)
  assert.deepEqual(got, [])
  assert.ok(existsSync(outside))
  rmSync(v, { recursive: true })
})

test('nothing set aside is nothing to do', async () => {
  const v = mkdtempSync(join(tmpdir(), 'wd-set-aside-'))
  assert.equal(await trashSetAside(v, 'failed', fakeTrash().trash), 0)
  rmSync(v, { recursive: true })
})

test('each folder is emptied on its own', async () => {
  const v = vault(['broken.pdf'])
  mkdirSync(setAsideDir(v, 'skipped'))
  writeFileSync(join(setAsideDir(v, 'skipped'), 'copy.pdf'), 'c')
  const { trash, got } = fakeTrash()
  assert.equal(await trashSetAside(v, 'skipped', trash), 1)
  assert.deepEqual(got, [join(setAsideDir(v, 'skipped'), 'copy.pdf')])
  assert.ok(existsSync(join(setAsideDir(v, 'failed'), 'broken.pdf')))
  rmSync(v, { recursive: true })
})

test('only the two set-aside folders can be named', () => {
  assert.ok(isSetAsideFolder('failed') && isSetAsideFolder('skipped'))
  for (const x of ['', '..', 'skipped/..', '../morgue', undefined]) assert.ok(!isSetAsideFolder(x))
})
