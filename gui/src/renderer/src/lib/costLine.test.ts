// Unit tests for the cost line on the confirmation. Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { costLine, dollars, timeLine } from './costLine.ts'

const est = (estimate: Record<string, unknown> | null, time: unknown = null) => ({ text: '', all_models: null, estimate, time }) as never

test('a range in dollars', () => {
  assert.equal(dollars(0.001, 0.004), 'less than US$0.01')
  assert.equal(dollars(0.004, 0.03), 'up to US$0.03')
  assert.equal(dollars(1.2, 1.8), 'about US$1.20 to $1.80')
  assert.equal(dollars(1.201, 1.203), 'about US$1.20')
  assert.equal(dollars(1200, 1500), 'about US$1,200 to $1,500')
})

test('a paid key gets a figure and what it rests on', () => {
  const c = costLine(est({ cost_low: 0.01, cost_high: 0.03, basis: 'list-price', runs_used: 0, post_may_be_low: true, post: { cost_low: 0, cost_high: 0.01 } }))
  assert.equal(c.headline, 'About US$0.01 to $0.03')
  assert.match(c.notes[0], /list price/)
  assert.match(c.notes[1], /may come to more/)
})

test('a subscription has no per-run charge, but says when the finishing steps are paid', () => {
  assert.equal(costLine(est({ subscription: true, cost_low: null, cost_high: null, post: { cost_low: null, cost_high: null } })).headline, 'Included in your Claude plan')
  assert.equal(costLine(est({ subscription: true, cost_low: null, cost_high: null, post: { cost_low: 0.1, cost_high: 0.2 } })).headline, 'Included in your Claude plan, plus about US$0.10 to $0.20 for the finishing steps')
})

test('nothing is invented when there is no price', () => {
  assert.equal(costLine(est(null)).headline, 'No estimate')
  assert.equal(costLine(est({ cost_low: null, cost_high: null })).headline, 'No estimate')
  assert.equal(costLine(est(null), true).headline, 'No charge')
})

test('time only from runs timed here', () => {
  assert.equal(timeLine(est({}, { low_s: 1, high_s: 2, span: 'about 5 to 9 minutes' })), 'About 5 to 9 minutes, judging by earlier runs with this model on this computer.')
  assert.match(timeLine(est({}))!, /^No time estimate yet/)
})
