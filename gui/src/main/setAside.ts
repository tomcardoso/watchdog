// Files pre-processing set aside, moved to the system trash: those it could not read (D363), and
// the exact duplicates and files with no text (D450). The worker cannot do this: the trash is
// outside the investigation, where Python's folder-access guard refuses writes
// (src/watchdog/access.py), so the main process does it with the operating system's own trash.
// The folder names match vault_paths.py (`incoming/failed/`, `incoming/skipped/`).

import { existsSync, lstatSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import type { SetAsideFolder } from '../shared/api'

export function isSetAsideFolder(x: unknown): x is SetAsideFolder {
  return x === 'failed' || x === 'skipped'
}

export function setAsideDir(vault: string, folder: SetAsideFolder): string {
  return join(vault, 'incoming', folder)
}

/** The set-aside files, as the Documents screen lists them: visible, not sidecars, not links. */
export function setAsideFiles(vault: string, folder: SetAsideFolder): string[] {
  const dir = setAsideDir(vault, folder)
  if (!existsSync(dir)) return []
  return readdirSync(dir)
    .filter((n) => !n.startsWith('.') && !n.endsWith('.yml'))
    .map((n) => join(dir, n))
    .filter((p) => lstatSync(p).isFile())
    .sort()
}

/** Move every file in the folder and its `<name>.yml` sidecar to the trash. Returns how many files
 * went; stops at the first the trash refuses, leaving the rest where they are. */
export async function trashSetAside(vault: string, folder: SetAsideFolder, trash: (path: string) => Promise<void>): Promise<number> {
  let n = 0
  for (const f of setAsideFiles(vault, folder)) {
    await trash(f)
    const sidecar = f + '.yml'
    if (existsSync(sidecar) && lstatSync(sidecar).isFile()) await trash(sidecar)
    n++
  }
  return n
}
