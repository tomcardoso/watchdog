// End-to-end test of Ask Claude with Claude scripted (tests/scripted): the real screens, engine,
// sessions and permission cards, no network and no account. Run `npm run build` first.

import { _electron as electron, expect, test } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { chmodSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { removeTestFolder } from './cleanup'
import { join, resolve } from 'node:path'

const python = process.env.WATCHDOG_PYTHON ?? 'python3'
const repoSrc = resolve(__dirname, '..', '..', 'src')

test.skip(process.platform === 'win32', 'the scripted engine starts through a shell script')

test('an answer is finished and announced when the reporter leaves the screen', async () => {
  const root = realpathSync.native(mkdtempSync(join(tmpdir(), 'wd-ask-')))
  const home = join(root, 'home')
  try {
    execFileSync(python, ['-m', 'watchdog.gui.demo', join(root, 'vault'), '--home', home], { env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' }, stdio: 'inherit' })
    const slug = Object.keys(JSON.parse(readFileSync(join(home, '.watchdog', 'projects.json'), 'utf8')))[0]
    const scripted = join(root, 'python')
    writeFileSync(scripted, `#!/bin/sh\nPYTHONPATH="${resolve(__dirname, 'scripted')}:${repoSrc}:$PYTHONPATH" exec "${python}" "$@"\n`)
    chmodSync(scripted, 0o755)
    const go = join(home, '.watchdog', 'e2e-answer')

    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: scripted, WATCHDOG_SRC: repoSrc }
    })
    const page = await app.firstWindow()
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.waitForSelector('.app', { timeout: 90_000 })
    await page.evaluate(async (s) => (window as any).__watchdogApp.getState().setProject(await (window as any).watchdog.rpc('projects.get', { slug: s })), slug)
    const go_to = (route: object) => page.evaluate((r) => (window as any).__watchdogApp.getState().navigate(r), route)
    const shot = async (name: string) => { if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, `${name}.png`) }) }
    const nav = page.locator('.nav-item', { hasText: 'Ask Claude' })
    const composer = page.locator('.chat-composer textarea')

    // Left halfway through: the sidebar shows Claude working, then says the answer is in.
    await go_to({ view: 'ask' })
    await composer.fill('Who signed the lease?')
    await composer.press('Enter')
    await expect(page.locator('.chat-assistant').last()).toContainText('The first half', { timeout: 20_000 })
    await go_to({ view: 'documents' })
    await expect(nav.locator('.nav-spin')).toBeVisible()
    // An answer that ends while the conversation is still on screen is rightly not announced.
    await expect(composer).toHaveCount(0)
    await shot('working')
    writeFileSync(go, '')
    await expect(nav.locator('.count-pill')).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('.toast', { hasText: 'Claude has answered' })).toContainText('Who signed the lease?')
    await shot('answered')
    await nav.click()
    await expect(page.locator('.chat-assistant').last()).toContainText('then the rest')
    await expect(nav.locator('.count-pill')).toHaveCount(0)

    // The same conversation goes on, without being reopened.
    await composer.fill('And when?')
    await composer.press('Enter')
    await expect(page.locator('.chat-assistant')).toHaveCount(2, { timeout: 10_000 })
    await expect(page.locator('.callout.danger')).toHaveCount(0)

    // A card that needs the reporter waits for them, wherever they are.
    rmSync(go)
    await page.getByRole('button', { name: 'New conversation' }).click()
    await composer.fill('[web] What does the register say?')
    await composer.press('Enter')
    await expect(page.locator('.chat-perm')).toBeVisible({ timeout: 10_000 })
    await go_to({ view: 'home' })
    await expect(nav.locator('.count-pill')).toHaveText('?')
    await nav.click()
    const card = page.locator('.chat-perm')
    await expect(card).toHaveCount(1)
    await shot('card')
    writeFileSync(go, '')
    await card.getByRole('button', { name: 'Allow once' }).click()
    await expect(page.locator('.chat-assistant').last()).toContainText('then the rest', { timeout: 10_000 })

    // Asked from a document, a question names it, and starts a conversation of its own (D505).
    await go_to({ view: 'ask', about: { title: 'Pier 9 lease', ref: 'documents/pier-9-lease' } })
    await expect(page.locator('.chat-cmd-chip')).toContainText('About: Pier 9 lease')
    await expect(page.locator('.chat-user-bubble')).toHaveCount(0)
    await composer.fill('Who signed?\nWhen?')
    await composer.press('Enter')
    await expect(page.locator('.chat-assistant').last()).toContainText('About “Pier 9 lease” (documents/pier-9-lease): Who signed?', { timeout: 10_000 })
    await expect(page.locator('.chat-user-bubble')).toHaveText('About: Pier 9 leaseWho signed?\nWhen?')
    await expect(page.locator('.chat-cmd-chip')).toHaveCount(0)
    await shot('about')
    expect(errors).toEqual([])
    // Closing while Claude works asks first (D501), and nobody is here to answer.
    await expect.poll(() => page.evaluate(() => (window as any).watchdog.rpc('chat.working', {}))).toEqual([])
    await app.close()
  } finally {
    await removeTestFolder(root)
  }
})
