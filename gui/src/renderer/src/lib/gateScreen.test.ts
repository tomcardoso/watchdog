// Unit tests for the start-up gate's choice of screen. Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { gateScreen, type GateInput } from './gateScreen.ts'

type Status = NonNullable<GateInput['status']>
type Engine = NonNullable<GateInput['engine']>

const status = (s: Partial<Status>): Status => ({ state: 'starting', python: null, source: null, message: null, stderrTail: [], ...s })
const engine = (e: Partial<Engine> = {}): Engine => ({
  engine: 'ready',
  canInstall: true,
  setupConfigExists: true,
  installedVersion: '1.2.3',
  forceOnboarding: null,
  run: { state: 'idle' },
  ...e
})
const input = (i: Partial<GateInput>): GateInput => ({
  status: null,
  engine: engine(),
  pending: false,
  setupDone: null,
  dismissed: false,
  runState: null,
  ...i
})

test('an engine left by another version of the app updates behind the start-up card', () => {
  // start() found no usable engine: the installed one was built for another version.
  const noEngine = status({ state: 'error', needsEngine: true, message: 'None of the Python installations found can run Watchdog.' })
  const before = gateScreen(input({ status: noEngine, engine: engine({ engine: 'outdated' }) }))
  assert.equal(before.quietUpdate, true)
  assert.deepEqual(before.screen, { kind: 'starting', text: 'Setting up the engine for this version…' })

  // The update has stopped the backend to replace its files.
  const suspended = status({ state: 'error', needsEngine: true, message: 'Installing the engine…' })
  const during = gateScreen(input({ status: suspended, engine: engine({ engine: 'outdated' }), runState: 'running' }))
  assert.deepEqual(during.screen, { kind: 'starting', text: 'Setting up the engine for this version…' })
})

test('a failed or cancelled update shows the update screen, not the failure card', () => {
  const suspended = status({ state: 'error', needsEngine: true, message: 'Installing the engine…' })
  for (const runState of ['failed', 'cancelled']) {
    const d = gateScreen(input({ status: suspended, engine: engine({ engine: 'outdated' }), runState }))
    assert.equal(d.quietUpdate, false)
    assert.deepEqual(d.screen, { kind: 'onboarding', mode: 'update' })
  }
})

test('an update the app cannot install is not hidden behind a spinner', () => {
  const noEngine = status({ state: 'error', needsEngine: true, message: 'No Python installation was found.' })
  const d = gateScreen(input({ status: noEngine, engine: engine({ engine: 'outdated', canInstall: false }) }))
  assert.equal(d.quietUpdate, false)
  assert.deepEqual(d.screen, { kind: 'onboarding', mode: 'update' })
})

test('a backend that exits on its own still shows the failure card', () => {
  const exited = status({ state: 'error', needsEngine: false, message: 'The Watchdog backend exited (code 1).' })
  assert.deepEqual(gateScreen(input({ status: exited })).screen, { kind: 'failed' })
  assert.deepEqual(gateScreen(input({ status: status({ state: 'stopped' }) })).screen, { kind: 'failed' })
})

test('starting shows the backend’s own message, then the app once setup is known', () => {
  assert.deepEqual(gateScreen(input({ status: null })).screen, { kind: 'starting', text: 'Starting…' })
  assert.deepEqual(gateScreen(input({ status: status({ message: 'Looking for Watchdog…' }) })).screen, { kind: 'starting', text: 'Looking for Watchdog…' })
  assert.deepEqual(gateScreen(input({ status: status({ state: 'ready' }) })).screen, { kind: 'starting', text: 'Starting…' })
  assert.deepEqual(gateScreen(input({ status: status({ state: 'ready' }), setupDone: true })).screen, { kind: 'app' })
})

test('a missing engine on a set-up computer is a repair; on a new one, first-run setup', () => {
  const noEngine = status({ state: 'error', needsEngine: true, message: 'No Python installation was found.' })
  assert.deepEqual(gateScreen(input({ status: noEngine, engine: engine({ engine: 'missing' }) })).screen, { kind: 'onboarding', mode: 'repair' })
  assert.deepEqual(
    gateScreen(input({ status: noEngine, engine: engine({ engine: 'missing', installedVersion: null }) })).screen,
    { kind: 'onboarding', mode: 'first-run' }
  )
})

test('no usable engine waits on the start-up card until the engine’s status is read', () => {
  const noEngine = status({ state: 'error', needsEngine: true, message: 'None of the Python installations found can run Watchdog.' })
  assert.deepEqual(gateScreen(input({ status: noEngine, engine: null })).screen, { kind: 'starting', text: 'None of the Python installations found can run Watchdog.' })
})
