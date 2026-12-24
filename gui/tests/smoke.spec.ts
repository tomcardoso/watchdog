// End-to-end smoke test: builds the fictional demo investigation in a throwaway HOME, launches the
// built app (run `npm run build` first) against it, and visits every screen in both themes. Any
// uncaught renderer error, or an error callout on a screen, fails the test.
//
// Needs a Python with Watchdog's dependencies: set WATCHDOG_PYTHON. On headless Linux, run under
// xvfb-run.

import { _electron as electron, expect, test } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { cpSync, existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { removeTestFolder } from './cleanup'
import { OFFLINE } from './sample'
import { join, resolve } from 'node:path'

const python = process.env.WATCHDOG_PYTHON ?? 'python3'
const repoSrc = resolve(__dirname, '..', '..', 'src')

const ROUTES = [
  { view: 'home' },
  { view: 'documents' },
  { view: 'entities' },
  { view: 'graph' },
  { view: 'timeline' },
  { view: 'search', query: 'contract' },
  { view: 'review' },
  { view: 'review', kind: 'contradictions' },
  { view: 'review', kind: 'aside' },
  { view: 'review', kind: 'merges' },
  { view: 'review', kind: 'gaps' },
  { view: 'briefings' },
  { view: 'ask' },
  { view: 'research' },
  { view: 'activity' },
  { view: 'activity', tab: 'versions' },
  { view: 'settings' },
  { view: 'settings', tab: 'history' },
  { view: 'projects' }
]

test('every screen renders against the demo investigation', async () => {
  // The longest test: on a loaded Windows runner it has taken 2.5 of the 3 minutes.
  test.slow()
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  try {
    // In UTF-8 mode, as the app runs Python (python.ts), or Windows reads the templates as cp1252.
    execFileSync(python, ['-m', 'watchdog.gui.demo', join(root, 'vault'), '--home', home], {
      env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' },
      stdio: 'inherit'
    })
    const projects = JSON.parse(readFileSync(join(home, '.watchdog', 'projects.json'), 'utf8'))
    const slug = Object.keys(projects)[0]
    // A key stored in plain text by an older version: the app encrypts it at launch when this
    // computer has secure storage, and says so either way (D295).
    const credentials = join(home, '.watchdog', 'credentials.json')
    const plainKey = 'sk-proj-E2E-PLAINTEXT-KEY-7777'
    writeFileSync(credentials, JSON.stringify({ keys: { openai: { default: 'k-1', items: [{ id: 'k-1', label: 'E2E', key: plainKey }] } } }), { mode: 0o600 })

    // USERPROFILE as well as HOME: on Windows both Node and Python take the home folder from it.
    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, ...OFFLINE, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc }
    })
    const page = await app.firstWindow()
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.waitForSelector('.app', { timeout: 90_000 })
    await page.evaluate(async (s) => {
      const w = window as unknown as { watchdog: { rpc: (m: string, p: unknown) => Promise<unknown> }; __watchdogApp: { getState: () => { setProject: (p: unknown) => void } } }
      w.__watchdogApp.getState().setProject(await w.watchdog.rpc('projects.get', { slug: s }))
    }, slug)

    // pdf.js's image decoders (JPEG 2000, JBIG2) are shipped next to the renderer and load from it;
    // without them a scanned page draws blank.
    const wasm = await page.evaluate(() => new Promise<{ status: number; bytes: number }>((done) => {
      const x = new XMLHttpRequest()
      x.open('GET', new URL('pdfjs/wasm/openjpeg.wasm', document.baseURI).href)
      x.responseType = 'arraybuffer'
      x.onload = () => done({ status: x.status, bytes: (x.response as ArrayBuffer)?.byteLength ?? 0 })
      x.onerror = () => done({ status: -1, bytes: 0 })
      x.send()
    }))
    expect(wasm.bytes, 'openjpeg.wasm reachable from the renderer').toBeGreaterThan(100_000)

    // wdfile:// answers byte ranges, which a recording needs to seek (D273).
    const clip = join(root, 'vault', 'context', 'range-check.mp3')
    writeFileSync(clip, Buffer.from(Array.from({ length: 1000 }, (_, i) => i % 256)))
    const ranged = await page.evaluate(async (p) => {
      const w = window as unknown as { watchdog: { files: { url: (p: string) => string } } }
      const url = w.watchdog.files.url(p)
      const r = await fetch(url, { headers: { Range: 'bytes=10-19' } })
      const whole = await fetch(url)
      return { status: r.status, range: r.headers.get('content-range'), bytes: Array.from(new Uint8Array(await r.arrayBuffer())), wholeStatus: whole.status, wholeLength: (await whole.arrayBuffer()).byteLength, accept: whole.headers.get('accept-ranges') }
    }, clip)
    expect(ranged).toEqual({ status: 206, range: 'bytes 10-19/1000', bytes: [10, 11, 12, 13, 14, 15, 16, 17, 18, 19], wholeStatus: 200, wholeLength: 1000, accept: 'bytes' })

    // A saved page shown in the document screen's frame asks the internet for nothing (D506): its
    // policy blocks what it links to, and the window has no way out of its own.
    const asked: string[] = []
    const outside = createServer((req, res) => { asked.push(req.url ?? ''); res.end() })
    await new Promise<void>((ready) => outside.listen(0, '127.0.0.1', ready))
    const site = `http://127.0.0.1:${(outside.address() as AddressInfo).port}`
    const saved = join(root, 'vault', 'context', 'saved-page.html')
    writeFileSync(saved, `<link rel="stylesheet" href="${site}/style.css"><style>p { background: url(${site}/bg.png) }</style><p>Saved</p><img src="${site}/pixel.png">`)
    const policy = await page.evaluate(async (p) => {
      const url = (window as any).watchdog.files.url(p)
      const frame = document.createElement('iframe')
      frame.setAttribute('sandbox', '')
      const loaded = new Promise((done) => { frame.onload = done })
      frame.src = url
      document.body.append(frame)
      await loaded
      await new Promise((r) => setTimeout(r, 1000))
      frame.remove()
      return (await fetch(url)).headers.get('content-security-policy')
    }, saved)
    expect(policy).toContain("default-src 'none'")
    expect(asked).toEqual([])
    expect(await app.evaluate(({ session }) => session.defaultSession.resolveProxy('https://example.com'))).toBe('PROXY 127.0.0.1:9')
    outside.close()

    // Settings → Models & keys says where keys are kept; the file holds the key in plain text only
    // when there is no secure storage, and then the card warns about it (D295).
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'settings', tab: 'auth' }))
    const storage = page.locator('.set-keystore')
    await expect(storage).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('sk-proj-E2…7777')).toBeVisible()
    const store = await storage.getAttribute('data-store')
    console.log(`key storage: ${store}`)
    // A key added through the window reaches the file only in the form the storage allows, and the
    // window can't hand the backend keys of its own.
    const added = 'sk-ds-E2E-ADDED-KEY-8888'
    const rpc = (m: string, p: unknown) => page.evaluate(([m, p]) => (window as any).watchdog.rpc(m, p).then(() => 'ok', (e: Error) => e.message), [m, p] as const)
    expect(await rpc('auth.addKey', { provider: 'deepseek', label: 'Work', key: added })).toBe('ok')
    expect(await rpc('secrets.provide', { store: 'plaintext', keys: {} })).not.toBe('ok')
    if (store === 'encrypted') {
      const text = readFileSync(credentials, 'utf8')
      expect(text).not.toContain(added)
      await expect(storage).toContainText('Encrypted on this computer')
    } else {
      expect(store).toBe('plaintext')
      await expect(page.getByText('Your keys are not encrypted on this computer')).toBeVisible()
    }

    for (const theme of ['light', 'dark']) {
      await page.evaluate((t) => (window as any).__watchdogApp.getState().setTheme(t), theme)
      for (const route of ROUTES) {
        if (route.view === 'projects') continue
        await page.evaluate((r) => (window as any).__watchdogApp.getState().navigate(r), route)
        await page.waitForTimeout(1200)
        const failure = await page.locator('.callout.danger').first().textContent({ timeout: 500 }).catch(() => null)
        expect(failure, `${theme} ${route.view} shows an error`).toBeNull()
        if ('kind' in route && route.kind === 'merges') {
          // The demo leaves one possible-same pair for the reporter, and logs every merge (D279).
          await expect(page.locator('.mg-side')).toHaveCount(2)
          expect(await page.locator('.mg-row').count()).toBeGreaterThan(0)
        }
      }
    }
    // Version history (D286): an entity's History lists the demo's runs and marks, with a diff.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'entity', id: 'city-of-port-calder' }))
    await page.getByRole('button', { name: 'History', exact: true }).click()
    await expect(page.locator('.hist-item').first()).toBeVisible({ timeout: 10_000 })
    expect(await page.locator('.hist-item').count()).toBeGreaterThan(1)
    await expect(page.locator('.hist-line').first()).toBeVisible({ timeout: 10_000 })
    await expect(page.getByRole('button', { name: 'Restore my notes' })).toBeVisible()
    await page.keyboard.press('Escape')

    // Notes (D288): written in the app, saved even when the reporter leaves at once, rendered
    // when not editing.
    await page.getByRole('button', { name: 'Add notes' }).click()
    await page.getByRole('textbox', { name: 'Your notes' }).fill('Called the clerk about **Pier 9**.')
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'timeline' }))
    const notePath = join(root, 'vault', 'entities', 'public-body', 'city-of-port-calder.md')
    await expect.poll(() => readFileSync(notePath, 'utf8'), { timeout: 10_000 }).toContain('Called the clerk about **Pier 9**.')
    // A term for every investigation, and similar names across them (D490).
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'watchlist' }))
    await page.getByRole('textbox', { name: 'Add a term' }).fill('Helen Okafor')
    await page.getByRole('switch', { name: 'Watch in every investigation' }).click()
    await page.getByRole('button', { name: 'Add term' }).click()
    const sharedRow = page.locator('.rv-watch-row', { hasText: 'Helen Okafor' })
    await expect(sharedRow.locator('.badge')).toHaveText('Every investigation')
    expect(readFileSync(join(home, '.watchdog', 'watchlist.md'), 'utf8')).toContain('Helen Okafor')
    if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, 'watchlist-shared.png') })
    await sharedRow.getByRole('button', { name: 'Remove Helen Okafor from every investigation' }).click()
    await expect(sharedRow).toHaveCount(0)
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'search', query: 'Bob Delacroix' }))
    await page.getByRole('button', { name: 'Every investigation', exact: true }).click()
    await expect(page.locator('.srch-hit', { hasText: 'Robert Delacroix' }).first()).toContainText('Similar name')
    await page.getByRole('button', { name: 'Search by meaning', exact: true }).click()
    await expect(page.locator('.srch-lane', { hasText: 'By meaning' }).locator('.srch-hit, .faint:not(.srch-lane-sub)').first()).toBeVisible({ timeout: 60_000 })
    if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, 'everywhere.png') })
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'timeline' }))
    // It opens on the key events (D497); the others fold into a line per month that opens in place.
    await expect(page.locator('.page-sub')).toHaveText(/^\d+ key events of \d+$/)
    if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, 'timeline-key.png') })
    const fold = page.locator('.tl-fold').first()
    await fold.click()
    await expect(page.locator('.tl-fold[aria-expanded="true"]').first()).toContainText('Hide')
    await page.getByRole('button', { name: 'Everything', exact: true }).click()
    await expect(page.locator('.tl-fold')).toHaveCount(0)
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'entity', id: 'city-of-port-calder' }))
    await expect(page.locator('.notes-view strong')).toHaveText('Pier 9', { timeout: 10_000 })

    // Notes changed by another program while the reporter types (D454): nothing is written over it,
    // and Keep both saves the two together.
    await page.getByRole('button', { name: 'Edit notes' }).click()
    await expect(page.getByRole('textbox', { name: 'Your notes' })).toHaveValue('Called the clerk about **Pier 9**.')
    writeFileSync(notePath, readFileSync(notePath, 'utf8').replace('about **Pier 9**.', 'about **Pier 9** again.'))
    await page.getByRole('textbox', { name: 'Your notes' }).fill('Called the clerk about **Pier 9**. No answer.')
    await expect(page.locator('.notes-conflict')).toContainText('again.', { timeout: 10_000 })
    expect(readFileSync(notePath, 'utf8')).not.toContain('No answer.')
    await page.getByRole('button', { name: 'Keep both' }).click()
    await expect.poll(() => readFileSync(notePath, 'utf8'), { timeout: 10_000 }).toContain('No answer.')
    expect(readFileSync(notePath, 'utf8')).toContain('about **Pier 9** again.')
    await page.keyboard.press('Escape')

    // Removing a version (D288): an older version goes after a confirmation, and the list marks
    // where it was.
    await page.getByRole('button', { name: 'History', exact: true }).click()
    await expect(page.locator('.hist-item').nth(1)).toBeVisible({ timeout: 10_000 })
    await page.locator('.hist-item').nth(1).click()
    await page.getByRole('button', { name: 'Remove…' }).click()
    await expect(page.getByText('This cannot be undone')).toBeVisible()
    await page.getByRole('button', { name: 'Remove this version' }).click()
    await expect(page.locator('.hist-removed').first()).toBeVisible({ timeout: 10_000 })
    await page.keyboard.press('Escape')

    // Marking facts by keyboard carries on after a note: Enter saves it and returns to the row.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'entity', id: 'city-of-port-calder' }))
    const factRow = page.locator('[data-fact-id]').first()
    await factRow.focus()
    // A fact is a line that opens in place (D497).
    await expect(factRow.locator('.fcheck')).toHaveCount(0)
    await page.keyboard.press('Enter')
    await expect(factRow.locator('.fcheck')).toBeVisible()
    await page.keyboard.press('Enter')
    await expect(factRow.locator('.fcheck')).toHaveCount(0)
    await page.keyboard.press('v')
    await expect(factRow).toHaveClass(/is-marked-verified/, { timeout: 10_000 })
    await page.keyboard.press('n')
    await expect(page.locator('.fcheck-textarea')).toBeFocused()
    await page.keyboard.type('Checked against the minutes')
    await page.keyboard.press('Enter')
    await expect(factRow).toBeFocused()
    await page.keyboard.press('c')
    await expect(factRow).toHaveClass(/is-marked-unverifiable/, { timeout: 10_000 })
    await page.keyboard.press('c')
    await expect(factRow).not.toHaveClass(/is-marked-/, { timeout: 10_000 })
    // A quick second press is saved after the first, so the ledger ends on the clear, made over
    // Can't verify (saved the other way round, it ended on Can't verify). The row changes at once
    // but the four saves (V, the note, C, C) are written one after another, each recording a
    // version and refreshing notes: on a loaded Windows runner they outlasted 10 seconds, and the
    // ledger still stood at the first C.
    const markedId = (await factRow.getAttribute('data-fact-id'))!
    const ledger = join(root, 'vault', '.watchdog', 'registry', 'verification.json')
    await expect.poll(() => {
      const entry = JSON.parse(readFileSync(ledger, 'utf8')).marks[markedId]
      return [entry?.status, entry?.history?.at(-1)?.status]
    }, { timeout: 45_000 }).toEqual([null, 'unverifiable'])

    // A briefing is listed and headed by its headline, and folds each document on its summary (D485).
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'briefings' }))
    await expect(page.locator('.bf-reader-title')).toContainText('Meridian was on both sides', { timeout: 10_000 })
    const listed = page.locator('.bf-article details.md-callout')
    await expect(listed).toHaveCount(10)
    await expect(listed.first().locator('p').last()).toBeHidden()
    // Briefings → Current state is written for the reporter: no instructions for Claude, no
    // command lines. What Claude is given (the session primer) is one click away.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'briefings', path: 'session-primer' }))
    await expect(page.locator('.bf-article h2', { hasText: 'Waiting on you' })).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('.bf-article')).not.toContainText('watchdog search')
    await expect(page.locator('.bf-article')).not.toContainText('Citing')
    await page.getByRole('button', { name: 'What Claude is given' }).click()
    // A wikilink written inside code is shown as written, not turned into a link (the primer
    // quotes the citation form in code).
    await expect(page.locator('code', { hasText: '[[documents/<slug>#^f-<id>|p. N]]' }).first()).toBeVisible({ timeout: 10_000 })
    await page.getByRole('button', { name: 'Back to current state' }).click()
    await expect(page.locator('.bf-article h2', { hasText: 'Your questions' })).toBeVisible({ timeout: 10_000 })

    // A search typed on the Search screen keeps the route in step, so searching the earlier query
    // again (from the palette) runs it rather than doing nothing.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'search', query: 'contract' }))
    await page.locator('.srch-input').fill('harbour')
    await page.locator('.srch-input').press('Enter')
    await expect.poll(() => page.evaluate(() => (window as any).__watchdogApp.getState().route.query)).toBe('harbour')
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'search', query: 'contract' }))
    await expect(page.locator('.srch-input')).toHaveValue('contract')

    // A screen that throws while drawing shows an error in its place; the sidebar stays and another
    // route clears it (an unknown Review tab used to blank the whole window).
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'review', kind: 'no-such-kind' }))
    await expect(page.getByText('This screen could not be shown')).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('.sidebar, aside').first()).toBeVisible()
    // (Back to Search, not Overview: Overview would cache the pipeline state the lock check below reads.)
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'search', query: 'contract' }))
    await expect(page.getByText('This screen could not be shown')).toHaveCount(0)

    // Locks clear themselves (D293): the app offers no unlock control, and a run on another
    // computer (a synced folder) is reported as such, not as something to release.
    const lockFile = join(root, 'vault', '.watchdog', 'registry', '.processing-lock')
    const now = new Date().toISOString().replace(/\.\d+Z$/, 'Z')
    writeFileSync(lockFile, `pid: 1\nhost: newsroom-laptop\nmachine: 0123456789abcdef\nlabel: cli\nstarted_at: ${now}\n`)
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'activity', tab: 'maintenance' }))
    await expect(page.getByText('Requeue failed documents').first()).toBeVisible({ timeout: 10_000 })
    await expect(page.getByText('Release a stuck lock')).toHaveCount(0)
    await expect(page.getByRole('button', { name: /Release lock|Force release|Unlock/ })).toHaveCount(0)
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'documents' }))
    await expect(page.locator('.pipe-summary')).toContainText('being added on another computer', { timeout: 15_000 })
    await expect(page.getByRole('button', { name: /Unlock/ })).toHaveCount(0)
    rmSync(lockFile, { force: true })

    // Background documents (D488): chosen in bulk on Documents, after which Review sets aside what
    // rests on them alone and says so, and lists it again on request.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'documents' }))
    await page.getByRole('button', { name: 'Select', exact: true }).click()
    await page.getByRole('button', { name: /^Select all \d+ shown$/ }).click()
    await page.getByRole('button', { name: 'Keep as background' }).click()
    await page.getByRole('button', { name: 'Filters', exact: true }).click()
    await expect(page.getByRole('button', { name: /^Background only \(\d+\)$/ })).toBeVisible({ timeout: 10_000 })
    if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, 'bg-documents.png') })
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'review', kind: 'contradictions' }))
    await expect(page.locator('.rv .page-sub')).toContainText('only on background documents', { timeout: 10_000 })
    await expect(page.locator('.rv-card')).toHaveCount(0)
    await page.getByRole('button', { name: 'Show them' }).click()
    await expect(page.locator('.rv-card').first()).toBeVisible({ timeout: 10_000 })
    if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, 'bg-review.png') })
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'documents' }))
    await page.getByRole('button', { name: 'Select', exact: true }).click()
    await page.getByRole('button', { name: /^Select all \d+ shown$/ }).click()
    if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, 'bg-select.png') })
    await page.getByRole('button', { name: 'Filters', exact: true }).click()
    await expect(page.getByRole('button', { name: /^Background only/ })).toBeVisible()
    await page.getByRole('button', { name: 'Not background' }).click()
    await expect(page.getByRole('button', { name: /^Background only/ })).toHaveCount(0, { timeout: 10_000 })
    await expect(page.getByRole('button', { name: 'Not background' })).toHaveCount(0)

    // Tooltips (one layer for the app) stay inside the window, even for a control at the top edge of
    // a panel that hides its overflow, such as the document viewer's toolbar.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'documents' }))
    await page.locator('.docs-card').first().click()
    const tipped = page.locator('.pdf-toolbar [data-tip]:not([disabled])').first()
    await expect(tipped).toBeVisible({ timeout: 10_000 })
    {
      await tipped.hover()
      const tip = page.getByRole('tooltip')
      // The viewer scrolls its pages into place as they load, which must not take away a tooltip
      // outside them.
      await page.locator('.pdf-scroll').evaluate((el) => el.dispatchEvent(new Event('scroll')))
      await expect(tip).toBeVisible({ timeout: 3000 })
      const box = (await tip.boundingBox())!
      const view = page.viewportSize() ?? (await page.evaluate(() => ({ width: innerWidth, height: innerHeight })))
      expect(box.y).toBeGreaterThanOrEqual(0)
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(view.width)
      await page.mouse.move(1, 1)
      await expect(tip).toBeHidden()
    }

    // Add documents belongs to one investigation: a gate left open there is not shown, or run, in
    // another one.
    const second = await page.evaluate(async (dir) => {
      const w = window as any
      const r = await w.watchdog.rpc('action.run', { vault: null, op: 'projects-new', params: { name: 'Second Look', dir } })
      if (r.code !== 0) return r.error || r.log
      return (await w.watchdog.rpc('projects.list', {})).find((p: { name: string }) => p.name === 'Second Look')?.slug ?? 'not listed'
    }, root)
    expect(second).toMatch(/^second-look/)
    await page.evaluate(() => (window as any).__watchdogApp.getState().openAdd())
    // Files dragged over the open dialog light up its list of files to add, not the window-wide
    // overlay, which would sit behind the dialog.
    const drag = (type: 'dragenter' | 'dragleave') => page.evaluate((t) => {
      const dt = new DataTransfer()
      dt.items.add(new File(['x'], 'dragged.txt', { type: 'text/plain' }))
      document.querySelector('.modal')!.dispatchEvent(new DragEvent(t, { bubbles: true, cancelable: true, dataTransfer: dt }))
    }, type)
    await drag('dragenter')
    await expect(page.locator('.modal .add-hint.over')).toHaveText(/^Drop to add these files/)
    await expect(page.locator('.drop-overlay')).toHaveCount(0)
    await drag('dragleave')
    await expect(page.locator('.modal .add-hint.over')).toHaveCount(0)
    // Each model picker names the model a run uses when it is left on the setting (which model
    // depends on the keys this computer has).
    await page.locator('.modal .add-disclose').click()
    await expect(page.locator('.modal .add-opts .field-hint').first()).toHaveText(/^Runs on \S.*\. Reads each document/, { timeout: 15_000 })
    // Each "Already waiting" line names its files.
    await expect(page.locator('.modal .add-waiting li', { hasText: 'waiting to be added' }).locator('.add-waiting-names li').first()).toBeVisible({ timeout: 15_000 })
    // Hidden while reading, the dialog reopens itself on the pause, not back on the first step
    // with the files it has just read.
    const extra = join(root, 'late-arrival.txt')
    writeFileSync(extra, 'A document that arrived after the others were read.')
    await page.evaluate((p) => (window as any).__watchdogApp.getState().openAdd([p]), extra)
    await expect(page.locator('.modal .add-files')).toContainText('late-arrival.txt')
    await page.getByRole('button', { name: 'Read documents' }).click()
    await page.evaluate(() => (window as any).__watchdogApp.getState().closeAdd())
    await expect(page.locator('.modal-title', { hasText: /^Before sending documents from .+ to a model$/ })).toBeVisible({ timeout: 60_000 })
    await page.waitForTimeout(1000)
    await expect(page.locator('.modal-title', { hasText: /^Before sending documents from .+ to a model$/ })).toBeVisible()
    // The pause closes like any dialog: Escape, as Cancel does, sends nothing.
    await page.keyboard.press('Escape')
    await expect(page.locator('.modal')).toHaveCount(0)
    // Files dropped while the pause waits go back to the first step to be read; what was already
    // read stays queued, so the next pause covers both.
    await page.evaluate((p) => (window as any).__watchdogApp.getState().openAdd([p]), extra)
    // Back to choosing: the track (D413) shows no stage under way.
    await expect(page.locator('.modal .run-track')).toBeVisible()
    await expect(page.locator('.modal .run-track li[aria-current]')).toHaveCount(0)
    await expect(page.locator('.modal .add-files')).toContainText('late-arrival.txt')
    await page.locator('.modal').getByRole('button', { name: 'Cancel' }).click()
    await page.evaluate(async (s) => {
      const w = window as any
      w.__watchdogApp.getState().setProject(await w.watchdog.rpc('projects.get', { slug: s }))
      w.__watchdogApp.getState().openAdd()
    }, second)
    await expect(page.locator('.modal').getByText('Add documents', { exact: true })).toBeVisible()
    await expect(page.locator('.modal-title', { hasText: 'Before sending documents from' })).toHaveCount(0)
    await page.locator('.modal').getByRole('button', { name: 'Cancel' }).click()

    // With no investigation open, the sidebar's All investigations returns to the list from any
    // other screen.
    await page.evaluate(() => (window as any).__watchdogApp.getState().setProject(null))
    await page.locator('.nav-item', { hasText: 'Activity' }).click()
    await expect(page.locator('.nav-item', { hasText: 'All investigations' })).not.toHaveAttribute('aria-current', 'page')
    await page.locator('.nav-item', { hasText: 'All investigations' }).click()
    await expect.poll(() => page.evaluate(() => (window as any).__watchdogApp.getState().route.view)).toBe('projects')
    await expect(page.locator('.nav-item', { hasText: 'All investigations' })).toHaveAttribute('aria-current', 'page')
    // A screen that needs an investigation, with none open, shows the list and says so.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'timeline' }))
    await expect.poll(() => page.evaluate(() => (window as any).__watchdogApp.getState().route.view)).toBe('projects')
    await expect(page.locator('.topbar .crumbs')).toHaveText('Investigations')

    // Find in a document (D289): the box is always in the viewer's toolbar; a match on the
    // scanned cover page is highlighted on the layer built from its saved OCR positions, and a
    // query with no matches offers the extracted text instead.
    const foi = await page.evaluate(async (s) => {
      const w = window as any
      w.__watchdogApp.getState().setProject(await w.watchdog.rpc('projects.get', { slug: s }))
      const vault = w.__watchdogApp.getState().project.path
      const docs = await w.watchdog.rpc('vault.documents', { vault })
      return docs.find((d: { filename: string }) => d.filename.startsWith('foi-response')).sha as string
    }, slug)
    await page.evaluate((sha) => (window as any).__watchdogApp.getState().navigate({ view: 'document', sha }), foi)
    // Opened on its own, a document starts with its summary, shown once; at a page, with its facts (D484).
    const openTab = page.locator('.docv-pane-right [role="tab"][aria-selected="true"]')
    await expect(openTab).toHaveText(/^Summary/)
    await expect(page.locator('.docv-right-body')).not.toContainText('Key facts')
    await page.evaluate((sha) => (window as any).__watchdogApp.getState().navigate({ view: 'document', sha, page: 1 }), foi)
    await expect(openTab).toHaveText(/^Facts/)
    await page.evaluate((sha) => (window as any).__watchdogApp.getState().navigate({ view: 'document', sha }), foi)
    const findBox = page.getByRole('textbox', { name: 'Find in document' })
    await expect(findBox).toBeEnabled({ timeout: 20_000 })
    await findBox.fill('budgeting purposes')
    await expect(page.locator('.find-count')).toHaveText('1 of 2', { timeout: 20_000 })
    await findBox.press('Enter')
    await expect(page.locator('.ocr-layer mark.find-hit.current')).toBeVisible({ timeout: 20_000 })
    await expect(page.locator('.ocr-layer mark.find-hit.current')).toHaveText(/budgeting purposes/i)
    await findBox.fill('no such words anywhere')
    await page.getByRole('button', { name: 'Search the extracted text instead' }).click()
    await expect(page.getByPlaceholder('Search the extracted text')).toHaveValue('no such words anywhere')

    // The document's Entities tab lays its rows out in the panel, even after the Entities screen
    // (whose own list rows are absolutely placed) has loaded its stylesheet.
    await page.evaluate((sha) => (window as any).__watchdogApp.getState().navigate({ view: 'document', sha, tab: 'entities' }), foi)
    const entRow = page.locator('.doc-ent-group .doc-ent-row').first()
    await expect(entRow).toBeVisible({ timeout: 20_000 })
    const [rowBox, groupBox] = await Promise.all([entRow.boundingBox(), page.locator('.doc-ent-group').first().boundingBox()])
    expect(rowBox!.x).toBeGreaterThanOrEqual(groupBox!.x)
    expect(rowBox!.y).toBeGreaterThan(groupBox!.y)
    expect(rowBox!.y + rowBox!.height).toBeLessThanOrEqual(groupBox!.y + groupBox!.height + 1)

    // Edit details (D381): a new source is saved at once and shows in the Details tab.
    await page.evaluate((sha) => (window as any).__watchdogApp.getState().navigate({ view: 'document', sha, tab: 'details' }), foi)
    await page.getByRole('button', { name: 'Edit details' }).click()
    const sourceBox = page.getByRole('dialog').locator('label.field').first().locator('input')
    await expect(sourceBox).not.toHaveValue('', { timeout: 20_000 })
    await sourceBox.fill('Handed over at the clerk’s counter')
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.locator('.det-section dd', { hasText: 'Handed over at the clerk’s counter' }).first()).toBeVisible({ timeout: 20_000 })

    // The command palette: a full-height search row (it used to shrink to its text), and the panel
    // inside the window at a small size.
    await page.setViewportSize({ width: 1000, height: 700 })
    await page.evaluate(() => (window as any).__watchdogApp.getState().setPalette(true))
    // A question about Watchdog finds the guide, with the search and the question still first.
    await page.locator('[cmdk-input]').fill('how do I verify a fact')
    await expect(page.locator('[cmdk-item]', { hasText: 'Marking facts' })).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('[cmdk-item]').first()).toContainText('Search documents for')
    if (process.env.WD_SHOTS) await page.screenshot({ path: join(process.env.WD_SHOTS, 'palette-guide.png') })
    await page.locator('[cmdk-input]').fill('port')
    await expect(page.locator('[cmdk-item]').nth(5)).toBeVisible({ timeout: 10_000 })
    {
      const row = (await page.locator('.palette-search').boundingBox())!
      const panel = (await page.locator('.palette').boundingBox())!
      expect(row.height).toBeGreaterThanOrEqual(44)
      expect(panel.y + panel.height).toBeLessThanOrEqual(700)
    }
    await page.keyboard.press('Escape')
    await expect(page.locator('.palette')).toHaveCount(0)

    // Review at a small window: every queue tab and every tool is on screen, none scrolled out of
    // sight sideways.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'review' }))
    await expect(page.getByRole('tab').first()).toBeVisible({ timeout: 10_000 })
    const offscreen = await page.evaluate(() => {
      const out: string[] = []
      const main = document.querySelector('.page')!.getBoundingClientRect()
      document.querySelectorAll('.rv [role="tab"], .rv-tools button').forEach((el) => {
        const r = el.getBoundingClientRect()
        if (r.width === 0 || r.left < main.left || r.right > main.right) out.push(el.textContent ?? '')
      })
      return out
    })
    expect(offscreen, 'Review tabs out of view at 1000 px').toEqual([])
    // Three groups (D492): the short list first, the queues behind it.
    expect(await page.getByRole('tab').count()).toBe(3)
    await expect(page.getByRole('tab', { name: /Worth your time/ })).toHaveAttribute('aria-selected', 'true')
    const cards = page.locator('.rv-card[data-rid]')
    await expect(cards.first()).toBeVisible({ timeout: 10_000 })
    const before = await cards.count()
    const title = await page.locator('.rv-card.focused .rv-name').innerText()
    await page.locator('.rv-card.focused button', { hasText: 'Not worth my time' }).click()
    await expect(cards).toHaveCount(before - 1, { timeout: 10_000 })
    await expect(page.locator('.rv-card', { hasText: title })).toHaveCount(0)
    await page.getByRole('tab', { name: /Everything else/ }).click()
    await expect(page.locator('.rv-card').first()).toBeVisible({ timeout: 10_000 })
    // The watchlist has its own screen under Work (D343); Alerts links to it.
    await page.locator('.rv-kinds').getByRole('button', { name: /Alerts/ }).click()
    await page.getByRole('button', { name: 'Edit watchlist' }).click()
    await expect(page.getByRole('heading', { name: 'Watchlist' })).toBeVisible({ timeout: 10_000 })
    // The structured editor: add a term, see it listed, refuse a duplicate, remove it.
    const addBox = page.getByLabel('Add a term')
    await expect(addBox).toBeVisible({ timeout: 10_000 })
    await addBox.fill('Smoke Test Holdings')
    await page.getByRole('button', { name: 'Add term' }).click()
    const list = page.getByRole('list', { name: 'Watchlist terms' })
    await expect(list.getByText('Smoke Test Holdings')).toBeVisible({ timeout: 10_000 })
    await addBox.fill('smoke test holdings')
    await page.getByRole('button', { name: 'Add term' }).click()
    await expect(page.getByRole('alert')).toContainText('already on the list')
    await page.getByRole('button', { name: 'Remove Smoke Test Holdings' }).click()
    await expect(list.getByText('Smoke Test Holdings')).toHaveCount(0, { timeout: 10_000 })

    expect(errors, 'renderer errors').toEqual([])
    await app.close()
  } finally {
    removeTestFolder(root)
  }
})

// The engine's background phase (D272): the app opens on the light phase-1 environment, shows the
// setup bar in the sidebar, and adding documents waits, in the interface and in the backend.
// WATCHDOG_PHASE1_PYTHON may name an environment holding only phase 1's libraries
// (`node scripts/engine-cli.mjs --core-only` builds one); otherwise WATCHDOG_PYTHON is used. The
// engine itself is simulated with a slow phase 2, so the gate stays closed while the test looks.
test('adding documents waits for the background setup', async () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  const phase1 = process.env.WATCHDOG_PHASE1_PYTHON ?? python
  try {
    execFileSync(phase1, ['-m', 'watchdog.gui.demo', join(root, 'vault'), '--home', home], {
      env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' },
      stdio: 'inherit'
    })
    const projects = JSON.parse(readFileSync(join(home, '.watchdog', 'projects.json'), 'utf8'))
    const slug = Object.keys(projects)[0]
    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: phase1, WATCHDOG_SRC: repoSrc, WATCHDOG_ENGINE_SIMULATE: 'resume,slow-phase2' }
    })
    const page = await app.firstWindow()
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.waitForSelector('.app', { timeout: 90_000 })
    await page.evaluate(async (s) => {
      const w = window as any
      w.__watchdogApp.getState().setProject(await w.watchdog.rpc('projects.get', { slug: s }))
    }, slug)
    await expect(page.locator('.setup-foot')).toContainText('Finishing setup', { timeout: 20_000 })
    await expect(page.locator('.topbar button', { hasText: 'Add documents' })).toBeDisabled()

    const refused = await page.evaluate(async (s) => {
      const w = window as any
      const p = await w.watchdog.rpc('projects.get', { slug: s })
      try {
        await w.watchdog.rpc('jobs.start', { vault: p.path, op: 'add', params: { skip_warning: true }, label: 'x' })
        return 'started'
      } catch (e) {
        return String((e as Error).message ?? e)
      }
    }, slug)
    // The bridge carries the message (an error's own fields do not cross into the page).
    expect(refused).toContain('still setting up')

    const routes = [{ view: 'home' }, { view: 'documents' }, { view: 'search', query: 'contract' }, { view: 'activity', tab: 'maintenance' }, { view: 'settings', tab: 'setup' }]
    for (const route of routes) {
      await page.evaluate((r) => (window as any).__watchdogApp.getState().navigate(r), route)
      await page.waitForTimeout(1200)
      const failure = await page.locator('.callout.danger').first().textContent({ timeout: 500 }).catch(() => null)
      expect(failure, `${route.view} shows an error`).toBeNull()
    }
    await expect(page.locator('.card-title', { hasText: 'Finishing setup' })).toBeVisible()
    expect(errors, 'renderer errors').toEqual([])
    await app.close()
  } finally {
    removeTestFolder(root)
  }
})

// When the background phase finishes, the bar goes away and the running backend accepts what it
// refused, without a restart (engine.setReady).
test('the gate lifts when the background setup finishes', async () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  try {
    execFileSync(python, ['-m', 'watchdog.gui.demo', join(root, 'vault'), '--home', home], { env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' }, stdio: 'inherit' })
    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc, WATCHDOG_ENGINE_SIMULATE: 'resume' }
    })
    const page = await app.firstWindow()
    await page.waitForSelector('.app', { timeout: 90_000 })
    await expect(page.locator('.setup-foot')).toBeVisible({ timeout: 20_000 })
    await expect(page.locator('.setup-foot')).toHaveCount(0, { timeout: 60_000 })
    const ready = await page.evaluate(() => (window as any).watchdog.rpc('engine.ready', {}))
    expect(ready).toEqual({ ready: true })
    await app.close()
  } finally {
    removeTestFolder(root)
  }
})

// D296, D422: Add documents keeps reading in the investigation it started in when the reporter
// opens another, which has its own Add documents flow meanwhile. The public-records pause that
// follows does not open over the other investigation: a notice names its investigation and
// switches back to it, where the pause waits, named in its title.
test('the pause names its investigation after a switch', async () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  try {
    // One build, copied: a demo build has taken up to two minutes on a loaded Windows runner, and
    // building twice ran this test out of time. The vault holds no paths of its own, and the
    // home's folder access covers `root`, so the copy opens like a second build.
    execFileSync(python, ['-m', 'watchdog.gui.demo', join(root, 'first'), '--home', home], { env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' }, stdio: 'inherit' })
    cpSync(join(root, 'first'), join(root, 'second'), { recursive: true })
    // One home that knows both: the copy renamed, beside the first.
    const file = join(home, '.watchdog', 'projects.json')
    const projects = JSON.parse(readFileSync(file, 'utf8'))
    const [slug] = Object.keys(projects)
    const first = projects[slug]
    const second = { ...projects[slug], name: 'Harbour Second Look', path: join(root, 'second') }
    writeFileSync(file, JSON.stringify({ 'port-calder-waterfront': first, 'harbour-second-look': second }, null, 2))
    const doc = join(root, 'new-memo.txt')
    writeFileSync(doc, 'Memo. The harbour authority approved the lease on 3 March 2024.\n')

    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc }
    })
    const page = await app.firstWindow()
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.waitForSelector('.app', { timeout: 90_000 })
    const open = (s: string) => page.evaluate(async (slug) => {
      const w = window as any
      w.__watchdogApp.getState().setProject(await w.watchdog.rpc('projects.get', { slug }))
    }, s)
    await open('port-calder-waterfront')
    await page.evaluate((p) => (window as any).__watchdogApp.getState().openAdd([p]), doc)
    const read = page.locator('.modal button', { hasText: 'Read documents' })
    await expect(read).toBeEnabled({ timeout: 90_000 })
    await read.click()
    await open('harbour-second-look')

    // The second investigation's own flow, at its first step, while the first one reads.
    await expect(page.locator('.modal .modal-title')).toHaveText('Add documents')
    await expect(page.locator('.modal button', { hasText: 'Read documents' })).toBeVisible()
    await page.locator('.modal button', { hasText: 'Cancel' }).click()
    await expect(page.locator('.modal')).toHaveCount(0)

    const notice = page.locator('.toast', { hasText: 'Port Calder Waterfront: ready for you to confirm' })
    await expect(notice).toBeVisible({ timeout: 120_000 })
    await expect(page.locator('.modal')).toHaveCount(0)
    await notice.locator('button', { hasText: 'Switch to Port Calder Waterfront' }).click()
    await expect.poll(() => page.evaluate(() => (window as any).__watchdogApp.getState().project?.name)).toBe('Port Calder Waterfront')
    await expect(page.locator('.modal')).toContainText('Before sending documents from Port Calder Waterfront to a model')
    // A toast raised while the dialog is open sits clear of it: it never covers the acknowledgement,
    // even in a small window where the dialog reaches the bottom right corner.
    await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(1000, 680))
    await page.waitForTimeout(300)
    await page.evaluate(() => {
      const s = (window as any).__watchdogApp.getState()
      for (let i = 0; i < 3; i++) s.toast({ kind: 'error', title: `Toast ${i}`, body: 'A longer body that wraps onto a second line in the toast.' })
    })
    await expect(page.locator('.toast')).toHaveCount(3)
    await page.waitForTimeout(300)
    // Measured in one pass in the page, well inside the toasts' nine seconds on screen.
    const covered = await page.evaluate(() => {
      const ack = [...document.querySelectorAll('.modal-footer button')].find((b) => b.textContent?.includes('Acknowledge and add'))
      const dialog = document.querySelector('.modal')
      const toasts = [...document.querySelectorAll('.toast')].map((t) => t.getBoundingClientRect())
      if (!ack || !dialog || toasts.length !== 3) return 'not measured'
      const meets = (a: DOMRect, b: DOMRect) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom
      if (toasts.some((t) => meets(t, ack.getBoundingClientRect()))) return 'a toast covers Acknowledge and add'
      if (toasts.some((t) => meets(t, dialog.getBoundingClientRect()))) return 'a toast covers the dialog'
      return null
    })
    expect(covered).toBeNull()
    // The document was read into the first investigation, not the one opened meanwhile.
    const queued = (dir: string) => (existsSync(join(root, dir, '.watchdog', 'queue')) ? readdirSync(join(root, dir, '.watchdog', 'queue')) : []).length
    // Both demos start with the same queue; only the first gained the new document.
    expect(queued('first')).toBe(queued('second') + 1)
    expect(errors, 'renderer errors').toEqual([])
    await app.close()
  } finally {
    removeTestFolder(root)
  }
})

// D450: a duplicate is named at the pause that follows its own reading, never at a later one, and
// the Documents screen moves the set-aside copies to the trash.
test('a duplicate is mentioned once and can be removed', async () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  try {
    execFileSync(python, ['-m', 'watchdog.gui.demo', join(root, 'vault'), '--home', home], { env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' }, stdio: 'inherit' })
    const slug = Object.keys(JSON.parse(readFileSync(join(home, '.watchdog', 'projects.json'), 'utf8')))[0]
    const file = (name: string, text: string) => { writeFileSync(join(root, name), text); return join(root, name) }
    const memo = file('memo.txt', 'Memo. The harbour authority approved the lease on 3 March 2024.\n')
    const copy = file('memo-copy.txt', 'Memo. The harbour authority approved the lease on 3 March 2024.\n')
    const other = file('other.txt', 'Letter. The tenant asked for a longer term on 9 April 2024.\n')

    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc }
    })
    const page = await app.firstWindow()
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.waitForSelector('.app', { timeout: 90_000 })
    await page.evaluate(async (s) => {
      const w = window as any
      w.__watchdogApp.getState().setProject(await w.watchdog.rpc('projects.get', { slug: s }))
    }, slug)
    const modal = page.locator('.modal')
    // Reads the files and stops at the pause; files added there go back to the first step.
    const readToPause = async (paths: string[]) => {
      await page.evaluate((p) => (window as any).__watchdogApp.getState().openAdd(p), paths)
      const read = modal.locator('button', { hasText: 'Read documents' })
      await expect(read).toBeEnabled({ timeout: 90_000 })
      await read.click()
      await expect(modal.locator('.modal-title')).toContainText('Before sending documents', { timeout: 120_000 })
    }
    const notice = modal.locator('.callout', { hasText: 'Already in this investigation' })
    await readToPause([memo])
    await expect(notice).toHaveCount(0)
    await readToPause([copy])
    await expect(notice).toContainText('memo-copy.txt')
    await readToPause([other])
    await expect(notice).toHaveCount(0)
    await modal.locator('button', { hasText: 'Cancel' }).click()

    // The trash is stood in for: a headless computer may have none.
    await app.evaluate(({ shell }) => {
      const g = globalThis as any
      g.trashed = []
      shell.trashItem = async (p: string) => { g.trashed.push(p); process.getBuiltinModule('node:fs').rmSync(p) }
    })
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'documents' }))
    const head = page.locator('.pipe-head')
    await expect(head).toBeVisible()
    if ((await head.getAttribute('aria-expanded')) !== 'true') await head.click()
    const group = page.locator('.pipe-group', { has: page.locator('.pipe-group-head', { hasText: 'Set aside' }) })
    await expect(group).toContainText('memo-copy.txt')
    await group.locator('button', { hasText: 'Remove' }).click()
    await modal.locator('button', { hasText: 'Move to trash' }).click()
    await expect(group).toHaveCount(0)
    expect(await app.evaluate(() => (globalThis as any).trashed.map((p: string) => p.split(/[\\/]/).slice(-3).join('/')))).toContain('incoming/skipped/memo-copy.txt')
    expect(existsSync(copy)).toBe(true)
    expect(errors, 'renderer errors').toEqual([])
    await app.close()
  } finally {
    removeTestFolder(root)
  }
})

// D306: with every stage on a model server on this computer, Add documents has no public-records
// pause. The dialog says where the run goes instead, and the worker, started without
// skip_warning, lets the run through on its own reading of the settings.
test('a run on this computer skips the acknowledgement', async () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  try {
    execFileSync(python, ['-m', 'watchdog.gui.demo', join(root, 'vault'), '--home', home], { env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' }, stdio: 'inherit' })
    const cfgFile = join(home, '.watchdog', 'config.json')
    const cfg = existsSync(cfgFile) ? JSON.parse(readFileSync(cfgFile, 'utf8')) : {}
    // Nothing listens on port 9: the run fails at its first call, after the gate.
    Object.assign(cfg, { extractor_model: 'local:qwen', classifier_model: 'local:qwen', finalizer_model: 'local:qwen', local_base_url: 'http://localhost:9/v1' })
    writeFileSync(cfgFile, JSON.stringify(cfg, null, 2))
    const slug = Object.keys(JSON.parse(readFileSync(join(home, '.watchdog', 'projects.json'), 'utf8')))[0]
    const doc = join(root, 'local-memo.txt')
    writeFileSync(doc, 'Memo. The harbour authority approved the lease on 3 March 2024.\n')

    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc, LOCAL_BASE_URL: '' }
    })
    const page = await app.firstWindow()
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(e.message))
    await page.waitForSelector('.app', { timeout: 90_000 })
    await page.evaluate(async (s) => {
      const w = window as any
      w.__watchdogApp.getState().setProject(await w.watchdog.rpc('projects.get', { slug: s }))
    }, slug)
    await page.evaluate((p) => (window as any).__watchdogApp.getState().openAdd([p]), doc)
    await expect(page.locator('.modal')).toContainText('Reading and processing both stay on this computer.', { timeout: 90_000 })
    const read = page.locator('.modal button', { hasText: 'Read documents' })
    await expect(read).toBeEnabled({ timeout: 90_000 })
    await read.click()
    const line = 'Processing runs on the model server on this computer (localhost:9); nothing is sent to a cloud service.'
    await expect(page.locator('.modal .callout', { hasText: line })).toBeVisible({ timeout: 120_000 })
    await expect(page.locator('.modal button', { hasText: 'Acknowledge and add' })).toHaveCount(0)
    // The worker said the same line: it let the run through without the acknowledgement.
    await expect
      .poll(() => page.evaluate((l) => Object.values((window as any).__watchdogApp.getState().jobs as Record<string, any>).some((j) => j.op === 'add' && (j.log ?? []).some((e: any) => String(e.text).includes(l))), line), { timeout: 60_000 })
      .toBe(true)
    expect(errors, 'renderer errors').toEqual([])
    // The run may still be retrying its unreachable server: quitting with a run going asks first
    // (D422), so stop it, as the reporter would, before closing.
    await page.evaluate(async () => {
      const w = window as any
      for (const j of Object.values(w.__watchdogApp.getState().jobs as Record<string, any>)) if (j.state === 'running') await w.watchdog.rpc('jobs.cancel', { id: j.id })
    })
    await expect.poll(() => page.evaluate(() => Object.values((window as any).__watchdogApp.getState().jobs as Record<string, any>).some((j) => j.state === 'running')), { timeout: 60_000 }).toBe(false)
    await app.close()
  } finally {
    removeTestFolder(root)
  }
})

// A job's start and end refetch the reads that carry run state (the lock, the queue) even where no
// screen shows them, so a screen opened after a job never opens on the state from before it.
test('run state is refetched when a job ends, on screen or not', async () => {
  const root = mkdtempSync(join(tmpdir(), 'wd-e2e-'))
  const home = join(root, 'home')
  try {
    execFileSync(python, ['-m', 'watchdog.gui.demo', join(root, 'vault'), '--home', home], { env: { ...process.env, PYTHONPATH: repoSrc, PYTHONUTF8: '1' }, stdio: 'inherit' })
    const slug = Object.keys(JSON.parse(readFileSync(join(home, '.watchdog', 'projects.json'), 'utf8')))[0]
    const app = await electron.launch({
      args: [resolve(__dirname, '..'), '--no-sandbox'],
      env: { ...process.env, HOME: home, USERPROFILE: home, WATCHDOG_USER_DATA: join(home, 'user-data'), WATCHDOG_PYTHON: python, WATCHDOG_SRC: repoSrc }
    })
    const page = await app.firstWindow()
    await page.waitForSelector('.app', { timeout: 90_000 })
    const vault = await page.evaluate(async (s) => {
      const w = window as any
      const p = await w.watchdog.rpc('projects.get', { slug: s })
      w.__watchdogApp.getState().setProject(p)
      return p.path as string
    }, slug)
    // Overview reads the pipeline; then a screen that does not, so that read sits in the cache.
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'home' }))
    await expect.poll(() => page.evaluate((v) => (window as any).__watchdogQueries.getQueryState(['vault.pipeline', { vault: v }])?.status ?? null, vault), { timeout: 30_000 }).toBe('success')
    await page.evaluate(() => (window as any).__watchdogApp.getState().navigate({ view: 'timeline' }))
    await page.waitForTimeout(500)
    const before = await page.evaluate((v) => (window as any).__watchdogQueries.getQueryState(['vault.pipeline', { vault: v }]).dataUpdatedAt as number, vault)
    const id = await page.evaluate((v) => (window as any).watchdog.rpc('jobs.start', { vault: v, op: 'rebuild-timeline', params: {}, label: 'Rebuild the timeline' }).then((j: any) => j.id as string), vault)
    await expect.poll(() => page.evaluate((i) => (window as any).__watchdogApp.getState().jobs[i]?.state ?? null, id), { timeout: 60_000 }).toBe('done')
    await expect.poll(() => page.evaluate((v) => {
      const st = (window as any).__watchdogQueries.getQueryState(['vault.pipeline', { vault: v }])
      return st && !st.isInvalidated && st.fetchStatus === 'idle' ? st.dataUpdatedAt : 0
    }, vault), { timeout: 15_000 }).toBeGreaterThan(before)
    await app.close()
  } finally {
    removeTestFolder(root)
  }
})
