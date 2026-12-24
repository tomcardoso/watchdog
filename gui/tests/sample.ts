// Launches the built app on its own copy of the fictional demo investigation, for the shorter
// end-to-end tests. Needs WATCHDOG_PYTHON, as smoke.spec.ts does.

import { _electron as electron, type ElectronApplication, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { removeTestFolder } from './cleanup'

/** A proxy that isn't there: saving a key asks its provider whether it works, and a test must not. */
export const OFFLINE = Object.fromEntries(['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'].flatMap((n) => [[n, 'http://127.0.0.1:9'], [n.toLowerCase(), 'http://127.0.0.1:9']]).concat([['NO_PROXY', ''], ['no_proxy', '']]))

const python = process.env.WATCHDOG_PYTHON ?? 'python3'
const repoSrc = resolve(__dirname, '..', '..', 'src')

export interface Sample {
  app: ElectronApplication
  page: Page
  vault: string
  home: string
  /** Uncaught errors in the window so far. */
  errors: string[]
  go: (route: Record<string, unknown>) => Promise<void>
  rpc: <T = any>(method: string, params?: Record<string, unknown>) => Promise<T>
}

export async function withSample(run: (s: Sample) => Promise<void>, opts: { width?: number; height?: number } = {}): Promise<void> {
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  const vault = join(root, 'vault')
  try {
    execFileSync(python, ['-m', 'watchdog.gui.demo', vault, '--home', home], { env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' }, stdio: 'inherit' })
    const slug = Object.keys(JSON.parse(readFileSync(join(home, '.watchdog', 'projects.json'), 'utf8')))[0]
    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, ...OFFLINE, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc }
    })
    try {
      const page = await app.firstWindow()
      const errors: string[] = []
      page.on('pageerror', (e) => errors.push(e.message))
      await page.setViewportSize({ width: opts.width ?? 1440, height: opts.height ?? 900 })
      await page.waitForSelector('.app', { timeout: 90_000 })
      const rpc: Sample['rpc'] = (m, p = {}) => page.evaluate(([m, p]) => (window as any).watchdog.rpc(m, p), [m, p] as const)
      const project = await rpc('projects.get', { slug })
      await page.evaluate((p) => (window as any).__watchdogApp.getState().setProject(p), project)
      const go: Sample['go'] = (r) => page.evaluate((r) => (window as any).__watchdogApp.getState().navigate(r), r)
      await run({ app, page, vault, home, errors, go, rpc })
    } finally {
      await app.close()
    }
  } finally {
    removeTestFolder(root)
  }
}
