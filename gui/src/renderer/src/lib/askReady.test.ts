// Unit tests for whether Ask Claude can run. Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { askReady } from './askReady.ts'

const claude = (c: Record<string, unknown>) => ({ claude: { mode: 'api-key', logged_in: false, reason: null, ...c }, keys: [], key_sets: {} })

test('a signed-in subscription is ready unless something stops it', () => {
  assert.equal(askReady(claude({ session_mode: 'subscription', signed_in: true })), true)
  assert.equal(askReady(claude({ session_mode: 'subscription', signed_in: false })), false)
  assert.equal(askReady(claude({ session_mode: 'subscription', signed_in: true, session_reason: 'a key in the environment' })), false)
})

test('an API key is ready with a stored or environment Anthropic key, and not without one', () => {
  assert.equal(askReady(claude({ session_mode: 'api-key' })), false)
  assert.equal(askReady({ ...claude({}), key_sets: { anthropic: [{ id: 'k', label: 'Work' }] } } as never), true)
  assert.equal(askReady({ ...claude({}), keys: [{ provider: 'anthropic', masked: 'x', in_use: '', source: 'env' }] }), true)
  assert.equal(askReady({ ...claude({}), keys: [{ provider: 'openai', masked: 'x', in_use: '', source: 'env' }] }), false)
})

test('nothing chosen is not ready', () => {
  assert.equal(askReady(claude({ mode: '' })), false)
})
