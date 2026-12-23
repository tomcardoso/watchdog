// Whether Obsidian, already running, can see an investigation yet (#843, D418). Watchdog adds each
// investigation to Obsidian's own list of vaults (`obsidian.json`, src/watchdog/obsidian.py), but a
// running Obsidian reads that list only when it starts: an investigation added after it started
// opens with "Vault not found" until Obsidian is quit and opened again. Before opening, the main
// process compares when the investigation was added (the entry's `ts`) with when Obsidian started,
// and warns instead of letting the reporter hit the error. Every step is best-effort: anything it
// cannot read means no warning, never a refusal to open.

import { execFile } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'

/** Obsidian's vault list. `appData` is Electron's `app.getPath('appData')`, which is the folder
 * obsidian.py's `config_path` names on every system (Application Support, %APPDATA%, XDG config). */
export function obsidianConfigPath(appData: string): string {
  return join(appData, 'obsidian', 'obsidian.json')
}

function samePath(a: string, b: string, platform: NodeJS.Platform): boolean {
  const norm = (p: string): string => {
    const r = resolve(p).replace(/[\\/]+$/, '')
    return platform === 'win32' || platform === 'darwin' ? r.toLowerCase() : r
  }
  return norm(a) === norm(b)
}

/** When `vault` was added to Obsidian's list (ms since the epoch, the latest if it is listed more
 * than once), or null when it is not listed or the list cannot be read. */
export function vaultAddedAt(configText: string, vault: string, platform: NodeJS.Platform = process.platform): number | null {
  try {
    const vaults = JSON.parse(configText)?.vaults
    if (!vaults || typeof vaults !== 'object') return null
    let latest: number | null = null
    for (const v of Object.values(vaults) as { path?: unknown; ts?: unknown }[]) {
      if (typeof v?.path !== 'string' || typeof v.ts !== 'number') continue
      if (!samePath(v.path, vault, platform)) continue
      latest = latest === null ? v.ts : Math.max(latest, v.ts)
    }
    return latest
  } catch {
    return null
  }
}

/** `ps`'s elapsed time, `[[dd-]hh:]mm:ss`, in seconds; null when it is not one. */
export function parseElapsed(s: string): number | null {
  const m = /^(?:(?:(\d+)-)?(\d+):)?(\d+):(\d+)$/.exec(s.trim())
  if (!m) return null
  const [, d, h, min, sec] = m
  return ((Number(d ?? 0) * 24 + Number(h ?? 0)) * 60 + Number(min)) * 60 + Number(sec)
}

/** The longest-running Obsidian in `ps -A -o etime=,comm=` output, in seconds, or null if none.
 * The command is matched by its last path part, so the Mac's `…/MacOS/Obsidian` counts and its
 * `Obsidian Helper (Renderer)` processes do not; on Linux every Electron process is `obsidian`,
 * and the longest-running is the main one. */
export function obsidianElapsedFromPs(output: string): number | null {
  let longest: number | null = null
  for (const line of output.split('\n')) {
    const m = /^\s*(\S+)\s+(.+?)\s*$/.exec(line)
    if (!m) continue
    const name = m[2].split('/').pop()!.toLowerCase()
    if (name !== 'obsidian') continue
    const secs = parseElapsed(m[1])
    if (secs !== null && (longest === null || secs > longest)) longest = secs
  }
  return longest
}

/** The earliest start time in PowerShell's output (one ISO 8601 time a line), or null. */
export function earliestStart(output: string): number | null {
  const times = output.split(/\r?\n/).map((l) => Date.parse(l.trim())).filter((t) => !Number.isNaN(t))
  return times.length ? Math.min(...times) : null
}

function run(cmd: string, args: string[], env: NodeJS.ProcessEnv): Promise<string> {
  return new Promise((done) => {
    execFile(cmd, args, { encoding: 'utf8', timeout: 5000, env, windowsHide: true }, (_err, stdout) => done(stdout ?? ''))
  })
}

/** When the running Obsidian started (ms since the epoch), or null when it is not running or its
 * start cannot be read. */
export async function obsidianStartedAt(env: NodeJS.ProcessEnv, platform: NodeJS.Platform = process.platform): Promise<number | null> {
  if (platform === 'win32') {
    const script = "Get-Process -Name Obsidian -ErrorAction SilentlyContinue | ForEach-Object { $_.StartTime.ToUniversalTime().ToString('o') }"
    return earliestStart(await run('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], env))
  }
  const now = Date.now()
  const secs = obsidianElapsedFromPs(await run('ps', ['-A', '-o', 'etime=,comm='], env))
  return secs === null ? null : now - secs * 1000
}

/** True when Obsidian is running and started before `vault` was added to its list, so it cannot
 * see the vault yet. A minute's slack covers `ps`'s whole-second elapsed time and a clock nudge. */
export function needsRestart(addedAt: number | null, startedAt: number | null): boolean {
  return addedAt !== null && startedAt !== null && addedAt > startedAt + 60_000
}

/** Whether to warn before opening `vault` in Obsidian (#843). */
export async function obsidianNeedsRestart(vault: string, appData: string, env: NodeJS.ProcessEnv): Promise<boolean> {
  let text: string
  try {
    text = await readFile(obsidianConfigPath(appData), 'utf8')
  } catch {
    return false
  }
  const addedAt = vaultAddedAt(text, vault)
  if (addedAt === null) return false
  return needsRestart(addedAt, await obsidianStartedAt(env))
}

/** `configText` with `vault` added to Obsidian's list, or null when it is already listed or the
 * text is not a list Watchdog understands (it is then left alone). */
export function withVault(configText: string, vault: string, id: string, now: number, platform: NodeJS.Platform = process.platform): string | null {
  if (vaultAddedAt(configText, vault, platform) !== null) return null
  try {
    const data = JSON.parse(configText)
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null
    if (data.vaults === undefined) data.vaults = {}
    if (!data.vaults || typeof data.vaults !== 'object' || Array.isArray(data.vaults)) return null
    data.vaults[id] = { path: vault, ts: now }
    return JSON.stringify(data)
  } catch {
    return null
  }
}

/** Add `vault` to Obsidian's list if it is missing (D483). The engine adds each investigation when
 * it is made, but folder access (D268) refused that write without a word until D483, so
 * investigations made in the app were never listed; this lists them the first time they are opened.
 * Only an existing list is changed: with none, Obsidian has never run here. Best-effort. */
export async function ensureListed(vault: string, appData: string): Promise<void> {
  const file = obsidianConfigPath(appData)
  try {
    const next = withVault(await readFile(file, 'utf8'), vault, randomBytes(8).toString('hex'), Date.now())
    if (next !== null) await writeFile(file, next, 'utf8')
  } catch {
    // No list, or it cannot be read or written: open as before.
  }
}
