// Unit tests for the Add documents track (D413). Run with `npm run test:unit`.

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildTrack, stepList, type RunProgress, type TrackInput } from './addTrack.ts'

const PLAN = ['fact-tags', 'fold', 'reconcile', 'role-targets', 'dates', 'commit', 'contradictions',
  'relationships', 'synthesis', 'timeline', 'briefing', 'request-sources', 'requests', 'review-worth', 'story']

const base: TrackInput = { phase: 'choose', read: null, confirm: null, run: null, runEnded: null, nothingToExtract: false }
const run = (p: Partial<RunProgress>): RunProgress => ({ stage: null, done: null, total: null, docs: {}, ...p })
const states = (t: ReturnType<typeof buildTrack>) => t.sections.map((s) => s.state).join(' ')

test('before anything starts every section waits and there is no headline', () => {
  const t = buildTrack(base)
  assert.equal(states(t), 'waiting waiting waiting waiting waiting')
  assert.equal(t.headline, null)
})

test('reading fills by files, with the current file part-way', () => {
  const t = buildTrack({ ...base, phase: 'reading', read: { done: 4, total: 10, inner: 0.5 } })
  assert.equal(t.sections[0].state, 'now')
  assert.equal(t.sections[0].fraction, 0.45)
  assert.equal(t.headline, 'Reading · 4 of 10 files')
})

test('the pause waits for the reporter, and is drawn as passed when it was not asked', () => {
  assert.equal(states(buildTrack({ ...base, phase: 'gate', read: { done: 3, total: 3, inner: 0 } })), 'done now waiting waiting waiting')
  const auto = buildTrack({ ...base, phase: 'running', confirm: 'auto', run: run({}) })
  assert.equal(auto.sections[1].state, 'skipped')
})

test('extraction fills by documents finished', () => {
  const docs = { a: { state: 'done' }, b: { state: 'failed' }, c: { state: 'extracting' }, d: { state: 'queued' } }
  const t = buildTrack({ ...base, phase: 'running', confirm: 'asked', run: run({ stage: 'dig', done: 2, total: 4, docs }) })
  assert.equal(states(t), 'done done now waiting waiting')
  assert.equal(t.sections[2].fraction, 0.5)
  assert.equal(t.headline, 'Extracting · 2 of 4 documents')
})

test('write-up counts steps from the plan, passing steps that had nothing to do', () => {
  const t = buildTrack({ ...base, phase: 'running', confirm: 'asked', run: run({ stage: 'synthesis', done: 70, total: 140, plan: PLAN, seen: ['fold', 'reconcile', 'commit', 'synthesis'] }) },
    { synthesis: 'Writing entity summaries' })
  assert.equal(states(t), 'done done done now waiting')
  // Step 9 of 10, half-way through it.
  assert.equal(t.sections[3].where, 'Step 9 of 10')
  assert.equal(t.sections[3].fraction, 0.85)
  assert.equal(t.headline, 'Writing up · step 9 of 10')
  assert.equal(t.side, 'Writing entity summaries · 70 of 140')
  const steps = stepList(run({ stage: 'synthesis', plan: PLAN, seen: ['fold', 'reconcile', 'commit', 'synthesis'] }), 'write', null)
  assert.deepEqual(steps.map((s) => s.state), ['passed', 'done', 'done', 'passed', 'passed', 'done', 'passed', 'passed', 'now', 'waiting'])
})

test('the brief section follows write-up, and a skipped briefing is not counted', () => {
  const plan = PLAN.filter((s) => s !== 'briefing')
  const t = buildTrack({ ...base, phase: 'running', confirm: 'asked', run: run({ stage: 'requests', plan, seen: ['requests'] }) })
  assert.equal(states(t), 'done done done done now')
  assert.equal(t.sections[4].where, 'Step 2 of 4')
})

test('a finished run is full, and a stopped one marks where it stopped', () => {
  const done = buildTrack({ ...base, phase: 'done', confirm: 'asked', runEnded: 'done', run: run({ stage: 'done', plan: PLAN, seen: ['fold', 'done'] }) })
  assert.equal(states(done), 'done done done done done')
  assert.equal(done.headline, 'Every stage finished')
  const atExtract = buildTrack({ ...base, phase: 'done', confirm: 'asked', runEnded: 'stopped', run: run({ stage: 'done', docs: { a: { state: 'failed' } } }) })
  assert.equal(states(atExtract), 'done done stopped waiting waiting')
  assert.equal(atExtract.headline, 'Stopped during Extract')
  // Past the plan's last event, the last step that started is where it stopped.
  const atTimeline = buildTrack({ ...base, phase: 'done', confirm: 'asked', runEnded: 'stopped', run: run({ stage: 'done', plan: PLAN, seen: ['fold', 'timeline', 'done'] }) })
  assert.equal(states(atTimeline), 'done done done stopped waiting')
  assert.equal(atTimeline.sections[3].where, 'Step 10 of 10')
})

test('a run that only finishes an earlier batch has nothing to extract', () => {
  const t = buildTrack({ ...base, phase: 'running', confirm: 'asked', nothingToExtract: true, run: run({ stage: 'reconcile', plan: PLAN, seen: ['reconcile'] }) })
  assert.equal(t.sections[2].state, 'skipped')
  assert.equal(t.sections[2].where, 'Nothing new')
})

test('a folder added with the run: its reading is Read, and its documents are extracted', () => {
  const reading = buildTrack({ ...base, phase: 'running', confirm: 'asked', nothingToExtract: true, run: run({ stage: 'chew', done: 3, total: 30 }) })
  assert.equal(states(reading), 'now done waiting waiting waiting')
  assert.equal(reading.headline, 'Reading · 3 of 30 files')
  // The pause counted no documents (folders are not in its count), but the run extracts some.
  const extracting = buildTrack({ ...base, phase: 'running', confirm: 'asked', nothingToExtract: true, run: run({ stage: 'dig', done: 1, total: 30, docs: { a: { state: 'done' } } }) })
  assert.equal(extracting.sections[2].state, 'now')
  assert.equal(extracting.headline, 'Extracting · 1 of 30 documents')
})

test('reading that waits for another investigation says so, until the run ends', () => {
  const waitingFor = 'Waiting for pre-processing in Harbour contracts to finish'
  assert.equal(buildTrack({ ...base, phase: 'reading', waitingFor }).headline, waitingFor)
  assert.equal(buildTrack({ ...base, phase: 'running', confirm: 'auto', run: run({}), waitingFor }).headline, waitingFor)
  assert.notEqual(buildTrack({ ...base, phase: 'done', confirm: 'auto', run: run({}), runEnded: 'done', waitingFor }).headline, waitingFor)
})

// ── Time left (issue 842) ──
import { fmtTimeLeft, timeLeft } from './addTrack.ts'

test('time left is the time taken scaled by what remains, once enough is done to judge', () => {
  assert.equal(timeLeft(120, 0.25, 3), 360)
  assert.equal(timeLeft(10, 0.5, 5), null, 'too soon')
  assert.equal(timeLeft(120, 0.05, 2), null, 'too little of it done')
  assert.equal(timeLeft(120, 0.5, 1), null, 'one item is not a pace')
  assert.equal(timeLeft(120, 1, 9), null, 'nothing left')
})

test('time left is rounded more coarsely the longer it is', () => {
  assert.equal(fmtTimeLeft(30), 'Under a minute left at this pace')
  assert.equal(fmtTimeLeft(61), 'About 2 minutes left at this pace')
  assert.equal(fmtTimeLeft(60), 'About 1 minute left at this pace')
  assert.equal(fmtTimeLeft(11 * 60), 'About 15 minutes left at this pace')
  assert.equal(fmtTimeLeft(70 * 60), 'About 1.5 hours left at this pace')
  assert.equal(fmtTimeLeft(120 * 60, ' in this step'), 'About 2 hours left in this step at this pace')
})

test('extraction says how long is left from the run stage clock; none without a clock', () => {
  const docs = { a: { state: 'done' }, b: { state: 'done' }, c: { state: 'extracting' }, d: { state: 'queued' } }
  const r = run({ stage: 'dig', done: 2, total: 4, docs, stage_since: 1000 })
  const t = buildTrack({ ...base, phase: 'running', confirm: 'asked', run: r, now: 1000_000 + 300_000 })
  assert.equal(t.eta, 'About 5 minutes left at this pace')
  assert.equal(buildTrack({ ...base, phase: 'running', confirm: 'asked', run: r }).eta, null)
})

test('reading in the dialog uses its own start; a wait for another investigation shows no time left', () => {
  const read = { done: 4, total: 10, inner: 0 }
  const t = buildTrack({ ...base, phase: 'reading', read, readSince: 0, now: 120_000 })
  assert.equal(t.eta, 'About 3 minutes left at this pace')
  assert.equal(buildTrack({ ...base, phase: 'reading', read, readSince: 0, now: 120_000, waitingFor: 'Waiting for another investigation' }).eta, null)
})

test('in write-up only the step under way is timed, by its own count', () => {
  const r = run({ stage: 'synthesis', done: 70, total: 140, plan: PLAN, seen: ['fold', 'commit', 'synthesis'], stage_since: 0 })
  const t = buildTrack({ ...base, phase: 'running', confirm: 'asked', run: r, now: 600_000 })
  assert.equal(t.eta, 'About 10 minutes left in this step at this pace')
})

test('a run that reads and extracts side by side shows both under way, with no time left (D431)', () => {
  const docs = { a: { state: 'done' }, b: { state: 'extracting' } }
  const reading = { done: 3, total: 8, active: true }
  const t = buildTrack({ ...base, phase: 'running', confirm: 'auto', now: 1_000_000, run: run({ stage: 'dig', total: 2, docs, reading, stage_since: 1 }) })
  assert.equal(states(t), 'now skipped now waiting waiting')
  assert.equal(t.sections[0].where, '3 of 8 files')
  assert.equal(t.headline, 'Reading and extracting')
  assert.equal(t.side, '3 of 8 files read · 1 of 2 documents extracted')
  assert.equal(t.eta, null)
  // Once reading ends, Read is done with its count and extraction goes on alone.
  const after = buildTrack({ ...base, phase: 'running', confirm: 'auto', run: run({ stage: 'dig', total: 2, docs, reading: { ...reading, done: 8, active: false } }) })
  assert.equal(states(after), 'done skipped now waiting waiting')
  assert.equal(after.sections[0].where, '8 of 8 files')
  assert.equal(after.headline, 'Extracting · 1 of 2 documents')
})
