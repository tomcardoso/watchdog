import { test } from 'node:test'
import assert from 'node:assert/strict'
import { markFor, nextChats } from './chatState.ts'

const start = nextChats({}, null, { session: 'a', vault: '/v', mode: 'ask', title: 'Who?', state: 'thinking' })

test('an answer that arrives while another screen is open is marked until it is opened', () => {
  assert.equal(markFor(start, '/v', 'ask'), 'working')
  const done = nextChats(start, null, { session: 'a', state: 'idle' })
  assert.equal(markFor(done, '/v', 'ask'), 'done')
  assert.equal(nextChats(done, null, { session: 'a', state: 'closed' }).a.state, 'done')
  assert.equal(markFor(done, '/other', 'ask'), null)
  assert.equal(markFor(done, '/v', 'context'), null)
})

test('the conversation on screen is never marked as news', () => {
  assert.deepEqual(nextChats(start, 'a', { session: 'a', state: 'idle' }), {})
})

test('a card waiting for the reporter outranks everything', () => {
  let c = nextChats(start, null, { session: 'b', vault: '/v', mode: 'ask', title: 'B', state: 'permission' })
  assert.equal(markFor(c, '/v', 'ask'), 'waiting')
  c = nextChats(c, null, { session: 'b', state: 'thinking' })
  assert.equal(markFor(c, '/v', 'ask'), 'working')
  assert.equal(c.b.title, 'B')
})
