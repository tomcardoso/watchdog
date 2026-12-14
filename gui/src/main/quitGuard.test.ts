// Unit tests for the question asked before quitting with runs going (D422).

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { confirmQuit, quitQuestion, type RunningJob } from './quitGuard.ts'

const job = (id: string, state: string, vault: string | null = '/inv/Harbour contracts', label = 'Adding 4 documents'): RunningJob => ({ id, label, vault, state })

test('nothing running asks nothing', () => {
  assert.equal(quitQuestion([job('a', 'done'), job('b', 'failed')]), null)
})

test('each running job is named with its investigation', () => {
  const q = quitQuestion([job('a', 'running'), job('b', 'running', '/inv/Council', 'Reading documents'), job('c', 'done')])!
  assert.equal(q.message, 'Stop 2 runs and quit?')
  assert.match(q.detail, /^Adding 4 documents \(Harbour contracts\)\nReading documents \(Council\)\n/)
  assert.equal(quitQuestion([job('a', 'running', null, 'Downloading a model')])!.message, 'Stop this run and quit?')
})

test('declining keeps the app open and stops nothing', async () => {
  const calls: string[] = []
  const ok = await confirmQuit(async (m) => { calls.push(m); return [job('a', 'running')] }, async () => false)
  assert.equal(ok, false)
  assert.deepEqual(calls, ['jobs.list'])
})

test('going ahead stops each run and waits for it to end', async () => {
  let state = 'running'
  const cancelled: unknown[] = []
  const ok = await confirmQuit(async (m, p) => {
    if (m === 'jobs.cancel') { cancelled.push(p); state = 'cancelled'; return { ok: true } }
    return [job('a', state)]
  }, async () => true, 2000)
  assert.equal(ok, true)
  assert.deepEqual(cancelled, [{ id: 'a' }])
})

test('a backend that does not answer lets the app quit', async () => {
  assert.equal(await confirmQuit(async () => { throw new Error('backend_down') }, async () => false), true)
})
