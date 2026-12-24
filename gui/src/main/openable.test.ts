import { mkdirSync, mkdtempSync, realpathSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'
import { it } from 'node:test'
import { openDecision } from './openable.ts'

const base = realpathSync(mkdtempSync(join(tmpdir(), 'wd-open-')))
const vault = join(base, 'vault')
for (const d of ['context', 'Smith v. Jones', 'Tool.app']) mkdirSync(join(vault, d), { recursive: true })
for (const f of ['a.PDF', 'run.command', 'run.exe', 'noext']) writeFileSync(join(vault, f), '')
mkdirSync(join(base, 'vault-two'))
writeFileSync(join(base, 'outside.pdf'), '')
const linked = process.platform !== 'win32'
if (linked) symlinkSync(join(base, 'outside.pdf'), join(vault, 'link.pdf'))

it('opens folders and documents inside an allowed folder', () => {
  for (const p of ['', 'context', 'Smith v. Jones', 'a.PDF']) assert.equal(openDecision(join(vault, p), [vault]), 'open')
})

it('only shows programs, unknown files and anything elsewhere', () => {
  for (const p of ['run.command', 'run.exe', 'noext', 'Tool.app']) assert.equal(openDecision(join(vault, p), [vault]), 'show')
  for (const p of ['outside.pdf', 'vault-two']) assert.equal(openDecision(join(base, p), [vault]), 'show')
  if (linked) assert.equal(openDecision(join(vault, 'link.pdf'), [vault]), 'show')
})

it('opens nothing for a missing or relative path', () => {
  for (const p of [join(vault, 'gone.pdf'), 'a.PDF', '', null, 3]) assert.equal(openDecision(p, [vault]), 'missing')
})
