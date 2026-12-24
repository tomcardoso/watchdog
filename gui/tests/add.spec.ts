// Adding documents, up to the confirmation: what it is likely to cost is on screen before anything
// can be sent.

import { expect, test } from '@playwright/test'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { withSample } from './sample'

test('the confirmation says what the run is likely to cost, and Back returns to the files', async () => {
  await withSample(async ({ page, home, rpc, errors }) => {
    // A key in the right shape: nothing is sent, since the test never confirms.
    await rpc('auth.setAnthropicMode', { mode: 'api-key', key: 'sk-ant-api03-E2E-NEVER-SENT-0000' })
    const doc = join(home, 'new-memo.txt')
    writeFileSync(doc, 'Memo. The harbour authority approved the lease on 3 March 2024.\n')
    await page.evaluate((p) => (window as any).__watchdogApp.getState().openAdd([p]), doc)
    const modal = page.locator('.modal')
    await modal.getByRole('button', { name: 'Read documents' }).click()
    await expect(modal.locator('.modal-title')).toHaveText(/^Before sending documents from/, { timeout: 90_000 })
    await expect(modal.locator('.add-cost-figure')).toHaveText(/US\$\d/, { timeout: 20_000 })
    await expect(modal.getByRole('button', { name: 'Acknowledge and add' })).toBeVisible()
    if (process.env.WD_SHOTS) await page.screenshot({ path: `${process.env.WD_SHOTS}/cost.png` })
    await modal.getByRole('button', { name: 'Back' }).click()
    await expect(modal.locator('.modal-title')).toHaveText('Add documents')
    await expect(modal.getByRole('button', { name: 'Compare all models' })).toBeVisible({ timeout: 20_000 })
    expect(errors).toEqual([])
  })
})
