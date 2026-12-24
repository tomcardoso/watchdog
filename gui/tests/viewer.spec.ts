// The path from a fact to its page: the page stays drawn after a jump, and the passage behind the
// fact is marked where it stands, light enough to read through.

import { expect, test } from '@playwright/test'
import { withSample } from './sample'

test('a jump to a fact’s page keeps the page drawn and marks its whole passage', async () => {
  await withSample(async ({ page, go, rpc, vault, errors }) => {
    const docs = await rpc<{ sha: string; filename: string }[]>('vault.documents', { vault })
    const register = docs.find((d) => d.filename.endsWith('.pdf') && /regist|parcel|land/i.test(d.filename))!
    const doc = await rpc('vault.document', { vault, sha: register.sha })
    const fact = doc.facts.find((f: any) => f.page && f.passage && f.passage_page === f.page && /\d/.test(f.passage))
    expect(fact, 'a fact with a passage').toBeTruthy()

    await go({ view: 'document', sha: register.sha, tab: 'facts' })
    const slot = page.locator(`.pdf-slot[data-page="${fact.page}"]`)
    const drawn = async () => ({ canvases: await slot.locator('canvas').count(), words: await slot.locator('.textLayer span').count() })
    await expect.poll(async () => (await drawn()).canvases, { timeout: 20_000 }).toBe(1)
    await expect.poll(async () => (await drawn()).words, { timeout: 20_000 }).toBeGreaterThan(5)

    const row = page.locator(`[data-fact-id="${fact.id}"]`)
    for (let i = 0; i < 2; i++) {
      await row.locator('.fact-page').click()
      await expect(slot.locator('.pdf-slot-flash')).toBeVisible()
      await expect(slot.locator('.pdf-slot-flash')).toHaveCount(0, { timeout: 10_000 })
      const after = await drawn()
      expect(after.canvases, 'the page is still drawn').toBe(1)
      expect(after.words, 'its text is still selectable').toBeGreaterThan(5)
    }

    // The whole passage is marked, not its opening words.
    const squash = (t: string) => t.replace(/[^\p{L}\p{N}]/gu, '').toLowerCase()
    const marked = squash((await slot.locator('mark.find-hit.current').allTextContents()).join(''))
    expect(marked.length).toBeGreaterThan(squash(fact.passage).length * 0.8)
    if (process.env.WD_SHOTS) await page.screenshot({ path: `${process.env.WD_SHOTS}/viewer-passage.png` })
    const alpha = await slot.locator('mark.find-hit.current').first().evaluate((el) => Number(getComputedStyle(el).backgroundColor.match(/, ([\d.]+)\)$/)?.[1] ?? 1))
    expect(alpha, 'the mark is a tint over the print').toBeLessThan(0.5)

    expect(errors).toEqual([])
  })
})
