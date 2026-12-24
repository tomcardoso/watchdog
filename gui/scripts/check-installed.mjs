// Installed-app check: starts an installed copy of Watchdog, drives its window, starts first-run
// setup's engine install (what the Install step's button does), and reports whether setup finished:
// the backend ready, past the start-up gate, and every library and local model in place without a
// warning. Used by .github/workflows/installer-check.yml, which then reads files with that engine.
//
//   node scripts/check-installed.mjs <path to the installed executable> <output folder> [minutes]
//
// Writes progress to stdout, and status.json, engine-dir.txt, engine-run.log, window.txt and
// window.png to the output folder. WATCHDOG_ARGS adds arguments for the app (--no-sandbox on a
// Linux runner). It reaches the window through Chromium's debugging port: Playwright's own Electron
// launcher attaches Node's debugger, which the packaged app refuses (D515). Exits 0 when setup finished, 1 otherwise.

import { chromium } from '@playwright/test'
import { spawn, spawnSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const [exe, out, minutes = '40'] = process.argv.slice(2)
mkdirSync(out, { recursive: true })
const say = (...a) => console.log(new Date().toISOString(), ...a)
const deadline = Date.now() + Number(minutes) * 60_000

const PORT = 9339
const args = [`--remote-debugging-port=${PORT}`, ...(process.env.WATCHDOG_ARGS ?? '').split(' ').filter(Boolean)]
const app = spawn(exe, args, { stdio: ['ignore', 'inherit', 'inherit'], detached: process.platform !== 'win32' })
let exited = null
app.on('error', (e) => (exited = e.message))
app.on('exit', (code, signal) => (exited ??= `code ${code ?? signal}`))
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

/** The app's window, once it is drawn. */
async function openWindow() {
  const until = Date.now() + 120_000
  let why = 'it opened no debugging port'
  while (Date.now() < until) {
    if (exited) throw new Error(`Watchdog closed as it started (${exited})`)
    try {
      const browser = await chromium.connectOverCDP(`http://127.0.0.1:${PORT}`, { timeout: 10_000 })
      const page = browser.contexts().flatMap((c) => c.pages()).find((p) => !p.url().startsWith('devtools:'))
      if (page && (await page.evaluate(() => 'watchdog' in window && document.readyState === 'complete'))) return { browser, page }
      why = 'its window never finished loading'
      await browser.close()
    } catch (e) {
      why = e.message.split('\n')[0]
    }
    await sleep(1000)
  }
  throw new Error(`Watchdog did not start within two minutes: ${why}`)
}

/** Quits the app as a reporter would, then ends whatever is left of it. */
async function quit(browser) {
  // It may close before it answers, or never answer.
  const asked = browser.newBrowserCDPSession().then((c) => c.send('Browser.close')).catch(() => undefined)
  await Promise.race([asked, sleep(5000)])
  for (let i = 0; i < 20 && !exited; i++) await sleep(500)
  say(exited ? `closed (${exited})` : 'did not close when asked; ending it')
  try {
    if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(app.pid), '/T', '/F'])
    else process.kill(-app.pid, 'SIGKILL')
  } catch {
    // Nothing was left.
  }
}

const { browser, page } = await openWindow().catch(async (e) => {
  say(`RESULT: ${e.message}`)
  try {
    if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(app.pid), '/T', '/F'])
    else process.kill(-app.pid, 'SIGKILL')
  } catch {
    // Nothing was left.
  }
  process.exit(1)
})
page.on('console', (m) => say('[renderer]', m.type(), m.text()))
page.on('pageerror', (e) => say('[pageerror]', e.message))
const status = () => page.evaluate(async () => ({ backend: await window.watchdog.backend.status(), engine: await window.watchdog.engine.status() }))
const brief = (s) => `backend=${s.backend.state}${s.backend.message ? ` (${s.backend.message.split('\n')[0]})` : ''} engine=${s.engine.state} complete=${s.engine.complete} phase=${s.engine.run.phase ?? '-'} steps=${s.engine.run.steps.map((x) => `${x.id}:${x.state}`).join(',')}`

let s = await status()
say('launched:', brief(s))
await page.evaluate(() => void window.watchdog.engine.install())
let ready = false
while (Date.now() < deadline) {
  await page.waitForTimeout(15_000)
  s = await status()
  say(brief(s))
  if (s.engine.state === 'failed' || s.engine.state === 'cancelled') break
  ready = s.backend.state === 'ready'
  // Ready to use, and the background phase (models) finished or failed.
  if (ready && s.engine.state !== 'installing') break
}

writeFileSync(join(out, 'status.json'), JSON.stringify(s, null, 2))
writeFileSync(join(out, 'engine-dir.txt'), s.engine.dir)
writeFileSync(join(out, 'engine-run.log'), (s.engine.run.log ?? []).join('\n'))
writeFileSync(join(out, 'window.txt'), await page.evaluate(() => document.body.innerText))
await page.screenshot({ path: join(out, 'window.png') })
const models = Object.entries(s.engine.modelResults ?? {})
const problems = [
  ...(ready ? [] : ['the backend is not ready']),
  ...(s.engine.complete ? [] : ['setup did not finish']),
  ...(models.length ? [] : ['no local model was set up']),
  ...models.filter(([, r]) => r !== 'ok').map(([id, r]) => `${id}: ${r} (${s.engine.run.steps.find((x) => x.id === id)?.detail ?? 'no reason given'})`)
]
// The engine's own log is what says why, so it goes in the job's log too.
if (problems.length) say(`Setup log, last lines:\n${(s.engine.run.log ?? []).slice(-60).join('\n')}`)
say(problems.length ? `RESULT: setup has problems: ${problems.join('; ')}\n${brief(s)}` : 'RESULT: setup finished and everything is in place')
await quit(browser)
process.exit(problems.length ? 1 : 0)
