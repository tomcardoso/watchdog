// Installed-app check: launches an installed copy of Watchdog under Playwright, starts first-run
// setup's engine install (what the Install step's button does), and reports whether setup finished:
// the backend ready, past the start-up gate, and every library and local model in place without a
// warning. Used by .github/workflows/installer-check.yml, which then reads files with that engine.
//
//   node scripts/check-installed.mjs <path to the installed executable> <output folder> [minutes]
//
// Writes progress to stdout, and status.json, engine-dir.txt, engine-run.log, window.txt and
// window.png to the output folder. WATCHDOG_ARGS adds arguments for the app (--no-sandbox on a
// Linux runner). Exits 0 when setup finished, 1 otherwise.

import { _electron as electron } from '@playwright/test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const [exe, out, minutes = '40'] = process.argv.slice(2)
mkdirSync(out, { recursive: true })
const say = (...a) => console.log(new Date().toISOString(), ...a)
const deadline = Date.now() + Number(minutes) * 60_000

const app = await electron.launch({ executablePath: exe, args: (process.env.WATCHDOG_ARGS ?? '').split(' ').filter(Boolean), timeout: 120_000 })
const page = await app.firstWindow()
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
await app.close()
process.exit(problems.length ? 1 : 0)
