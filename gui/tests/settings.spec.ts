// Settings (D527): the plain sections, one Advanced page, and an unlisted setting that is shown only
// while this computer has a value of its own for it.

import { expect, test } from '@playwright/test'
import { join } from 'node:path'
import { withSample } from './sample'

const shot = (name: string) => (process.env.WD_SHOTS ? join(process.env.WD_SHOTS, name) : undefined)

test('settings open on the plain ones, with the rest on one Advanced page', async () => {
  await withSample(async ({ page, go, rpc, errors }) => {
    await rpc('settings.set', { key: 'shingle_size', value: '5' })
    await go({ view: 'settings' })
    const nav = page.getByRole('navigation', { name: 'Settings sections' })
    await expect(page.getByRole('heading', { name: 'General' })).toBeVisible({ timeout: 20_000 })
    await expect(page.locator('.set-main')).toContainText('Investigations folder')
    if (shot('x')) await page.screenshot({ path: shot('settings.png') })
    for (const name of ['Languages and recordings', 'Cost and approval', 'Web sources', 'Privacy']) {
      await nav.getByRole('button', { name }).click()
      await expect(page.getByRole('heading', { name, exact: true })).toBeVisible()
      if (shot('x')) await page.screenshot({ path: shot(`settings-${name.split(' ')[0].toLowerCase()}.png`) })
    }

    await nav.getByRole('button', { name: 'Advanced' }).click()
    await expect(page.getByRole('heading', { name: 'Reading files' })).toBeVisible()
    if (shot('x')) await page.screenshot({ path: shot('settings-advanced.png') })
    const changed = page.getByRole('heading', { name: 'Changed on this computer' })
    await expect(changed).toBeVisible()
    const field = page.locator('.set-field', { hasText: 'Shingle size' })
    await field.getByRole('button', { name: /Reset to default/ }).click()
    await expect(changed).toHaveCount(0, { timeout: 10_000 })
    expect(errors).toEqual([])
  })
})
