// First-run setup, on a computer that has never run Watchdog: a key that can't be checked is saved
// and said to be unchecked, and setup asks nothing about skipping the public-records pause.

import { _electron as electron, expect, test } from '@playwright/test'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { removeTestFolder } from './cleanup'
import { OFFLINE } from './sample'

test('setup saves a key it could not check, and says so', async () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-setup-'))
  try {
    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, ...OFFLINE, HOME: root, USERPROFILE: root, WATCHDOG_USER_DATA: join(root, 'user-data'), WATCHDOG_PYTHON: process.env.WATCHDOG_PYTHON ?? 'python3', WATCHDOG_SRC: resolve(__dirname, '..', '..', 'src'), WATCHDOG_FORCE_ONBOARDING: 'provider' }
    })
    try {
      const page = await app.firstWindow()
      await page.setViewportSize({ width: 1240, height: 860 })
      await expect(page.getByRole('heading', { name: 'Connect a model' })).toBeVisible({ timeout: 60_000 })
      await page.getByRole('button', { name: /^Anthropic API key/ }).click()
      await page.locator('input[type="password"]').fill('sk-ant-api03-E2E-NEVER-SENT-0000')
      await page.getByRole('button', { name: 'Save key' }).click()
      await expect(page.getByText('Saved without checking')).toBeVisible({ timeout: 30_000 })
      if (process.env.WD_SHOTS) await page.screenshot({ path: `${process.env.WD_SHOTS}/setup-key.png` })
      await page.getByRole('button', { name: 'Finish setup' }).click()
      await expect(page.getByRole('heading', { name: 'Watchdog is ready' })).toBeVisible({ timeout: 20_000 })
      expect(JSON.parse(readFileSync(join(root, '.watchdog', 'config.json'), 'utf8'))).not.toHaveProperty('auto_approve')
    } finally {
      await app.close()
    }
  } finally {
    removeTestFolder(root)
  }
})
