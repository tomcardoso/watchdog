// What a reporter with low vision, a keyboard or a screen reader needs of every screen: text dark
// enough to read, controls with names, and nothing cut off in the smallest window. axe-core finds
// the first two; the rest is checked by hand below.

import { expect, test, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { withSample } from './sample'

const AXE = readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8')

const SCREENS: Record<string, unknown>[] = [
  { view: 'home' },
  { view: 'documents' },
  { view: 'entities' },
  { view: 'entity', id: 'city-of-port-calder' },
  { view: 'graph' },
  { view: 'timeline' },
  { view: 'search', query: 'contract' },
  { view: 'review' },
  { view: 'review', kind: 'merges' },
  { view: 'review', kind: 'requests' },
  { view: 'review', kind: 'verification' },
  { view: 'briefings' },
  { view: 'context' },
  { view: 'watchlist' },
  { view: 'ask' },
  { view: 'activity' },
  { view: 'activity', tab: 'usage' },
  { view: 'activity', tab: 'maintenance' },
  { view: 'settings' },
  { view: 'settings', tab: 'auth' },
  { view: 'settings', tab: 'models' },
  { view: 'projects' }
]

/** Serious axe findings on screen now, one line each. */
async function findings(page: Page): Promise<string[]> {
  await page.evaluate((src) => { if (!(window as any).axe) (0, eval)(src) }, AXE)
  return page.evaluate(async () => {
    const r = await (window as any).axe.run(document, { runOnly: ['wcag2a', 'wcag2aa'], resultTypes: ['violations'], rules: { 'nested-interactive': { enabled: false } } })
    return r.violations.flatMap((v: any) => v.nodes.map((n: any) => `${v.id}: ${n.target.join(' ')} ${String(n.any[0]?.message ?? '').slice(0, 160)}`))
  })
}

for (const theme of ['light', 'dark'] as const) {
  test(`every screen has readable text and named controls (${theme})`, async () => {
    await withSample(async ({ page, go, rpc, vault }) => {
      // The app follows the computer's theme until told otherwise, so this holds however far its
      // start-up has got; setting the theme by hand could be undone by the saved one loading.
      await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: theme })
      const themed = () => page.evaluate(() => document.documentElement.dataset.theme)
      await expect.poll(themed).toBe(theme)
      const docs = await rpc<{ sha: string; filename: string }[]>('vault.documents', { vault })
      const pdf = docs.find((d) => d.filename.endsWith('.pdf'))!
      const all: string[] = []
      for (const route of [...SCREENS, { view: 'document', sha: pdf.sha, tab: 'facts' }, { view: 'document', sha: pdf.sha, tab: 'details' }]) {
        await go(route)
        await page.waitForTimeout(700)
        expect(await themed()).toBe(theme)
        for (const f of await findings(page)) all.push(`${route.view}${route.kind ?? route.tab ?? ''} ${f}`)
      }
      if (process.env.WD_AXE) console.log([...new Set(all)].join('\n'))
      expect([...new Set(all)]).toEqual([])
    })
  })
}

test('the briefing and its headline fit the smallest window', async () => {
  await withSample(async ({ page, go }) => {
    await go({ view: 'briefings' })
    const title = page.locator('.bf-reader-title')
    await expect(title).toBeVisible({ timeout: 20_000 })
    for (const width of [980, 1100, 1240, 1440]) {
      await page.setViewportSize({ width, height: 640 })
      expect((await title.boundingBox())!.width, `headline at ${width}`).toBeGreaterThan(280)
      const body = (await page.locator('.bf-reader-scroll').boundingBox())!
      expect(body.height, `briefing at ${width}`).toBeGreaterThan(300)
    }
    if (process.env.WD_SHOTS) { await page.setViewportSize({ width: 980, height: 640 }); await page.screenshot({ path: `${process.env.WD_SHOTS}/briefing-small.png` }) }
  }, { width: 980, height: 640 })
})

test('a stray key changes nothing in Review; from a card it does', async () => {
  await withSample(async ({ page, go, errors }) => {
    await go({ view: 'review' })
    const cards = page.locator('.rv-card[data-rid]')
    await expect(cards.first()).toBeVisible({ timeout: 20_000 })
    const n = await cards.count()
    await page.locator('.nav-item', { hasText: 'Settings' }).focus()
    await page.keyboard.press('h')
    await page.locator('body').evaluate(() => (document.activeElement as HTMLElement)?.blur())
    await page.keyboard.press('h')
    await page.waitForTimeout(400)
    await expect(cards).toHaveCount(n)
    // J puts the keyboard on the current card, H handles it and the next card takes over.
    await page.keyboard.press('j')
    await expect(cards.first()).toBeFocused()
    await page.keyboard.press('h')
    await expect(cards).toHaveCount(n - 1)
    await expect(cards.first()).toBeFocused()
    await page.keyboard.press('u')
    await expect(cards).toHaveCount(n)
    // The way past the sidebar.
    await page.locator('body').evaluate(() => (document.activeElement as HTMLElement)?.blur())
    const skip = page.getByRole('button', { name: 'Skip to the page' })
    await skip.focus()
    await page.keyboard.press('Enter')
    await expect(page.locator('.main-scroll')).toBeFocused()
    expect(errors).toEqual([])
  })
})
