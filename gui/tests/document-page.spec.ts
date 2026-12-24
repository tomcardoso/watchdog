// The document page and the Documents list at the smallest window: one row of actions, every tab in
// reach, the filters out of the way, and a converted file's tables drawn as tables.

import { expect, test } from '@playwright/test'
import { join } from 'node:path'
import { withSample } from './sample'

const shot = (name: string) => (process.env.WD_SHOTS ? join(process.env.WD_SHOTS, name) : undefined)

test('the document page and the Documents filters stay simple at the smallest window', async () => {
  await withSample(async ({ page, go, rpc, vault, errors }) => {
    await page.setViewportSize({ width: 960, height: 640 })
    const docs = await rpc<{ sha: string; filename: string }[]>('vault.documents', { vault })
    await go({ view: 'document', sha: docs[0].sha })
    const strip = page.getByRole('tablist').last()
    for (const name of ['Summary', 'Facts', 'Entities', 'Text', 'Details', 'Notes']) {
      const tab = strip.getByRole('tab', { name: new RegExp(`^${name}`) })
      await expect(tab).toBeVisible()
      const box = (await tab.boundingBox())!
      expect(box.x + box.width, `${name} is inside the window`).toBeLessThanOrEqual(await page.evaluate(() => window.innerWidth))
    }
    if (shot('x')) await page.screenshot({ path: shot('doc-small.png') })
    await page.getByRole('button', { name: 'More actions' }).click()
    for (const name of ['Open original', 'Show in folder', 'Open in Obsidian', 'Keep as background']) await expect(page.getByRole('menuitem', { name })).toBeVisible()
    if (shot('x')) await page.screenshot({ path: shot('doc-more.png') })
    await page.getByRole('menuitem', { name: 'Version history' }).click()
    await expect(page.locator('.hist-item').first()).toBeVisible({ timeout: 10_000 })
    await page.keyboard.press('Escape')

    await go({ view: 'documents' })
    await expect(page.locator('.docs-facets')).toHaveCount(0)
    if (shot('x')) await page.screenshot({ path: shot('docs-filters.png') })
    await page.getByRole('button', { name: 'Filters', exact: true }).click()
    await expect(page.locator('.docs-facets')).toBeVisible()
    if (shot('x')) await page.screenshot({ path: shot('docs-filters-open.png') })
    expect(errors).toEqual([])
  })
})

test('the text of a converted file shows its tables and headings, and still finds words', async () => {
  await withSample(async ({ page, go, rpc, vault, errors }) => {
    const docs = await rpc<{ sha: string }[]>('vault.documents', { vault })
    const read = await Promise.all(docs.map((d) => rpc('vault.document', { vault, sha: d.sha })))
    const doc = read.find((d) => (d.pages ?? []).some((p: any) => /\|\s*:?-{2,}/.test(p.text ?? '')))
    expect(doc, 'a document with a table').toBeTruthy()
    await go({ view: 'document', sha: doc.sha, tab: 'text' })
    const cell = page.locator('.sheet-table td').filter({ hasText: /^[A-Za-z]{4,}/ }).first()
    await expect(cell).toBeVisible({ timeout: 10_000 })
    const word = (await cell.textContent())!.match(/[A-Za-z]{4,}/)![0]
    if (shot('x')) await page.screenshot({ path: shot('doc-table.png') })
    await page.getByPlaceholder(/text/i).last().fill(word)
    await expect(page.locator('.sheet-table mark.find-hit').first()).toHaveText(new RegExp(word, 'i'))
    expect(errors).toEqual([])
  })
})
