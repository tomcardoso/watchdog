// Maintenance (D526): what a reporter may need in view, single stages behind Advanced, and one
// repair that puts back a note deleted by mistake.

import { expect, test } from '@playwright/test'
import { existsSync, readdirSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { withSample } from './sample'

const shot = (name: string) => (process.env.WD_SHOTS ? join(process.env.WD_SHOTS, name) : undefined)

test('a deleted note is found by the check and put back by the repair', async () => {
  await withSample(async ({ page, go, vault, errors }) => {
    const notes = join(vault, 'entities', 'person')
    const note = join(notes, readdirSync(notes).filter((f) => f.endsWith('.md')).sort()[0])
    rmSync(note)

    await go({ view: 'activity', tab: 'maintenance' })
    await expect(page.locator('.act-mcard')).toHaveCount(5, { timeout: 20_000 })
    await expect(page.getByText('Extract the facts…')).toHaveCount(0)
    const card = page.locator('.act-mcard', { hasText: 'Repair this investigation' })
    await card.getByRole('button', { name: 'Check for problems' }).click()
    await expect(card).toContainText('Notes that are missing (1)', { timeout: 20_000 })
    if (shot('x')) await page.screenshot({ path: shot('maintenance.png') })

    await page.getByRole('button', { name: 'Advanced' }).click()
    await expect(page.getByRole('button', { name: 'Extract the facts…' })).toBeVisible()
    if (shot('x')) await page.screenshot({ path: shot('maintenance-advanced.png'), fullPage: true })

    await card.getByRole('button', { name: 'Repair', exact: true }).click()
    // The job's end, not just the file: the app asks before it closes with work running.
    await expect(page.getByText('Repair this investigation finished')).toBeVisible({ timeout: 60_000 })
    expect(existsSync(note)).toBe(true)
    expect(errors).toEqual([])
  })
})
