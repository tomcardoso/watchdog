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
  { view: 'review', kind: 'open' },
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
  { view: 'settings', tab: 'advanced' },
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
      // On a busy computer the window can miss a change made while it is first drawn, so a try that
      // didn't take switches away and back, as a second change of the computer's theme would.
      await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: theme })
      const themed = () => page.evaluate(() => document.documentElement.dataset.theme)
      await expect(async () => {
        if ((await themed()) !== theme) {
          await page.emulateMedia({ colorScheme: theme === 'dark' ? 'light' : 'dark' })
          await page.emulateMedia({ colorScheme: theme })
        }
        await expect.poll(themed, { timeout: 2000 }).toBe(theme)
      }).toPass({ timeout: 20_000 })
      // On a slow computer the earlier switches can still be arriving, so a screen read while the
      // colours change would show some text in one theme on the other's background. Wait until
      // the theme has held for a second of drawn frames, and read again if it moved meanwhile.
      const settled = () => page.evaluate((theme) => new Promise<void>((done) => {
        const w = window as any
        if (!w.themeWatch) {
          w.themeChanges = 0
          w.themeWatch = new MutationObserver(() => (w.themeChanges += 1))
          w.themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
        }
        let since = performance.now()
        const frame = (now: number) => {
          if (document.documentElement.dataset.theme !== theme) since = now
          if (now - since > 1000) done()
          else requestAnimationFrame(frame)
        }
        requestAnimationFrame(frame)
      }), theme)
      const changes = () => page.evaluate(() => (window as any).themeChanges as number)
      await settled()
      const docs = await rpc<{ sha: string; filename: string }[]>('vault.documents', { vault })
      const pdf = docs.find((d) => d.filename.endsWith('.pdf'))!
      const all: string[] = []
      for (const route of [...SCREENS, { view: 'document', sha: pdf.sha, tab: 'facts' }, { view: 'document', sha: pdf.sha, tab: 'details' }]) {
        await go(route)
        await page.waitForTimeout(700)
        expect(await themed()).toBe(theme)
        let found: string[] = []
        for (let i = 0; i < 3; i++) {
          const before = await changes()
          found = await findings(page)
          if ((await changes()) === before) break
          await settled()
        }
        for (const f of found) all.push(`${route.view}${route.kind ?? route.tab ?? ''} ${f}`)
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
    // Undone at once, before the mark is written, the item still comes back and stays.
    await cards.first().focus()
    await page.keyboard.press('h')
    await page.keyboard.press('u')
    await page.waitForTimeout(1500)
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

test('dialogs, menus and tabs work from the keyboard', async () => {
  await withSample(async ({ page, go, errors }) => {
    const at = (sel: string) => page.evaluate((s) => !!document.activeElement?.closest(s), sel)
    await go({ view: 'home' })
    const add = page.getByRole('button', { name: 'Add documents' }).first()
    await expect(add).toBeEnabled({ timeout: 20_000 })

    // The dialog takes the keyboard, has a name, and keeps the page behind out of reach.
    await add.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('dialog', { name: 'Add documents' })).toBeVisible()
    expect(await at('.modal')).toBe(true)
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press('Tab')
      expect(await at('.sidebar, .main'), `Tab ${i + 1} stays off the page behind`).toBe(false)
    }
    // Closed, it gives the keyboard back to the button that opened it.
    await page.keyboard.press('Escape')
    await expect(page.locator('.modal')).toHaveCount(0)
    await expect(add).toBeFocused()

    // A menu: arrows move along it, Escape returns to its button.
    const switcher = page.locator('.project-switch')
    await switcher.focus()
    await page.keyboard.press('Enter')
    const items = page.getByRole('menuitem')
    await expect(items.first()).toBeFocused()
    await expect(switcher).toHaveAttribute('aria-expanded', 'true')
    await page.keyboard.press('End')
    await expect(items.last()).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await expect(items.first()).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(switcher).toBeFocused()
    // An item that opens a dialog: closing it comes back to the menu's button.
    await page.keyboard.press('Enter')
    await page.getByRole('menuitem', { name: /New investigation/ }).press('Enter')
    await expect(page.getByRole('dialog', { name: 'New investigation' })).toBeVisible()
    expect(await at('.modal input')).toBe(true)
    await page.keyboard.press('Escape')
    await expect(switcher).toBeFocused()

    // Tabs: one stop, then the arrows.
    await go({ view: 'activity' })
    const tabs = page.getByRole('tab')
    await tabs.first().focus()
    await page.keyboard.press('ArrowRight')
    await expect(tabs.nth(1)).toHaveAttribute('aria-selected', 'true')
    await expect(tabs.nth(1)).toBeFocused()
    await expect(page.getByRole('tabpanel')).toBeVisible()

    expect(errors).toEqual([])
  })
})
