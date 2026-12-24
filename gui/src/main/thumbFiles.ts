// Clearing the folder of page pictures (thumbs.ts), apart from Electron so it can be tested. Each
// file is named `<document id>-<size>.png`.

import { readdirSync, rmSync, statSync } from 'node:fs'
import { join } from 'node:path'

export const KEEP_DAYS = 60

export function forgetIn(dir: string, shas: string[]): void {
  const gone = new Set(shas.map((s) => String(s).toLowerCase()))
  for (const name of readdirSync(dir)) {
    if (gone.has(name.split('-')[0].toLowerCase())) rmSync(join(dir, name), { force: true })
  }
}

export function pruneIn(dir: string, days: number, now = Date.now()): void {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (now - statSync(p).mtimeMs > days * 86_400_000) rmSync(p, { force: true })
  }
}
