// A document that can't be written into the investigation (D506): the run says which and why, the
// Documents screen keeps it waiting, and adding again saves it. Uses the sample investigation, whose
// two waiting files have prepared answers, so the real run is used with no model.

import { _electron as electron, expect, test } from '@playwright/test'
import { existsSync, mkdirSync, mkdtempSync, realpathSync, rmdirSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { removeTestFolder } from './cleanup'
import { OFFLINE } from './sample'

const python = process.env.WATCHDOG_PYTHON ?? 'python3'
const repoSrc = resolve(__dirname, '..', '..', 'src')

test('a document that could not be saved is named, kept, and saved on the next try', async () => {
  test.setTimeout(240_000)
  const root = realpathSync.native(mkdtempSync(join(tmpdir(), 'wd-unsaved-')))
  const home = join(root, 'home')
  const investigations = join(root, 'Investigations')
  try {
    mkdirSync(join(home, '.watchdog'), { recursive: true })
    mkdirSync(investigations)
    writeFileSync(join(home, '.watchdog', 'config.json'), JSON.stringify({ projects_dir: investigations }))
    writeFileSync(join(home, '.watchdog', 'access.json'), JSON.stringify({ version: 1, folders: [{ path: investigations, label: 'new investigations', granted: new Date().toISOString() }] }))
    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, ...OFFLINE, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc }
    })
    try {
      const page = await app.firstWindow()
      const errors: string[] = []
      page.on('pageerror', (e) => errors.push(e.message))
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.waitForSelector('.app', { timeout: 90_000 })
      const rpc = <T = any>(m: string, p: Record<string, unknown> = {}): Promise<T> => page.evaluate(([m, p]) => (window as any).watchdog.rpc(m, p), [m, p] as const)
      const built = await rpc('action.run', { vault: null, op: 'sample-create', params: { dir: investigations }, timeout: 120 })
      expect(built.error).toBeNull()
      const vault = built.result.path as string
      const project = await rpc('projects.get', { slug: built.result.slug })
      await page.evaluate((p) => (window as any).__watchdogApp.getState().setProject(p), project)

      // A folder where the note belongs: it can't be written, on any system.
      const note = join(vault, 'documents', 'pier-9-change-order-3.md')
      mkdirSync(note)
      const modal = page.locator('.modal')
      const add = async () => {
        await page.evaluate(() => (window as any).__watchdogApp.getState().openAdd([]))
        await modal.getByRole('button', { name: 'Read documents' }).click()
      }
      await add()
      await expect(modal).toContainText('1 document could not be saved', { timeout: 90_000 })
      await expect(modal.locator('.add-unsaved')).toContainText('pier-9-change-order-3.pdf')
      await expect(modal.locator('.add-unsaved')).toContainText('(documents/pier-9-change-order-3.md)')
      await expect(modal).not.toContainText('Errno')
      if (process.env.WD_SHOTS) await page.screenshot({ path: `${process.env.WD_SHOTS}/unsaved.png` })
      await page.keyboard.press('Escape')

      await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'documents' }))
      await expect(page.locator('.pipe')).toContainText('Could not be saved')

      rmdirSync(note)
      await add()
      await expect(modal).toContainText('Documents added', { timeout: 90_000 })
      expect(existsSync(note) && statSync(note).isFile()).toBe(true)
      await page.keyboard.press('Escape')
      expect(errors).toEqual([])
    } finally {
      await app.close()
    }
  } finally {
    removeTestFolder(root)
  }
})
