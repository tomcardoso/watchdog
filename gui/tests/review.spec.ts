// Review as a short list and one list of the rest (D525), and a possible same pair on the page of
// the entities it is about.

import { expect, test } from '@playwright/test'
import { join } from 'node:path'
import { withSample } from './sample'

const shot = (name: string) => (process.env.WD_SHOTS ? join(process.env.WD_SHOTS, name) : undefined)

test('everything outside the short list is in one list with a filter', async () => {
  await withSample(async ({ page, go, errors }) => {
    await go({ view: 'home' })
    await expect(page.getByText('Worth your time').first()).toBeVisible({ timeout: 20_000 })
    if (shot('x')) await page.screenshot({ path: shot('overview.png') })

    await go({ view: 'review', kind: 'open' })
    const cards = page.locator('.rv-card')
    await expect(cards.first()).toBeVisible({ timeout: 10_000 })
    const all = await cards.count()
    if (shot('x')) await page.screenshot({ path: shot('review-open.png') })
    const filter = page.locator('.rv-kinds')
    await filter.getByRole('button', { name: /Contradictions/ }).click()
    // The whole list stays drawn for a moment after the click.
    await expect.poll(() => cards.count()).toBeLessThan(all)
    await expect(cards.first()).toBeVisible()

    // A pair is decided with both records in view, so the mixed list sends you there.
    await filter.getByRole('button', { name: /^All/ }).click()
    await cards.filter({ hasText: 'Possible same entity' }).first().click()
    await page.getByRole('button', { name: 'Compare and decide' }).first().click()
    await expect(page.locator('.rv-card')).toHaveCount(0)
    if (shot('x')) await page.screenshot({ path: shot('review-merges.png') })
    expect(errors).toEqual([])
  })
})

test('a possible same pair can be answered on an entity\'s own page', async () => {
  await withSample(async ({ page, go, rpc, vault, errors }) => {
    const { items } = await rpc<{ items: { pair: { a: { id: string; name: string }; b: { id: string; name: string } } }[] }>('review.items', { vault, kinds: ['merges'] })
    const { a, b } = items[0].pair
    await go({ view: 'entity', id: a.id })
    const section = page.locator('section', { has: page.getByRole('heading', { name: /May be the same as/ }) }).last()
    await expect(section).toContainText(b.name, { timeout: 20_000 })
    if (shot('x')) await page.screenshot({ path: shot('entity-same.png') })
    await section.getByRole('button', { name: 'Not the same' }).click()
    await expect(page.getByRole('heading', { name: /May be the same as/ })).toHaveCount(0, { timeout: 10_000 })
    expect((await rpc<{ items: unknown[] }>('review.items', { vault, kinds: ['merges'] })).items).toHaveLength(items.length - 1)
    expect(errors).toEqual([])
  })
})
