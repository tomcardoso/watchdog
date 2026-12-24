// The question typed in New investigation is the investigation's brief, and a blank form is not.

import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { withSample } from './sample'

test('the question typed in New investigation becomes its brief', async () => {
  await withSample(async ({ app, page, home, go, rpc, errors }) => {
    const parent = join(home, 'Investigations')
    mkdirSync(parent, { recursive: true })
    // Allow the folder without the native prompt.
    await app.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 0, checkboxChecked: false }) })
    await rpc('settings.set', { key: 'projects_dir', value: parent })
    const create = async (name: string, question: string) => {
      await page.locator('.project-switch').click()
      await page.getByText('New investigation…').click()
      const modal = page.locator('.modal')
      await modal.locator('input').first().fill(name)
      await modal.locator('textarea').fill(question)
      await modal.getByRole('button', { name: 'Create investigation' }).click()
      await expect(modal).toHaveCount(0, { timeout: 20_000 })
      await expect(page.locator('.project-switch')).toContainText(name)
    }
    await create('Harbour lot', 'How was the harbour contract awarded?')
    await expect(page.getByText('Start by setting the context')).toHaveCount(0)
    await go({ view: 'context' })
    await expect(page.locator('.ctx-brief')).toContainText('How was the harbour contract awarded?')
    if (process.env.WD_SHOTS) await page.screenshot({ path: `${process.env.WD_SHOTS}/brief.png` })

    await create('Second lot', '')
    await go({ view: 'context' })
    await page.getByRole('button', { name: 'Write it yourself' }).click()
    await expect(page.locator('.bf-editor')).toHaveValue(/## Key questions/)
    // Saved with nothing filled in, it is still not a brief.
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.getByText('No brief yet.')).toBeVisible()
    // The question alone is one.
    await page.getByLabel('What are you trying to find out?').fill('Who owns the second lot?')
    await page.getByRole('button', { name: 'Save as the brief' }).click()
    await expect(page.locator('.ctx-brief')).toContainText('Who owns the second lot?')
    expect(errors).toEqual([])
  })
})
