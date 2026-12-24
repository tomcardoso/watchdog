import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { documentFailure, runFailure, type Failure } from './failure.ts'

const reasons = [
  'post-flight rejected: document.key_facts is empty despite 517 words of source text — this looks like a failed or skipped extraction',
  'post-flight rejected: entities[0].id is missing or empty',
  'the model declined to answer this request',
  "task 'extract' failed JSON validation after 2 attempt(s) on claude-api: x",
  'batch result missing for this document',
  'unexpected error: KeyError'
]
const runs: [Parameters<typeof runFailure>, RegExp][] = [
  [[{ auth_error: 'Anthropic rejected the API key: 401 Invalid bearer token' }], /did not accept your key/],
  [[{ post_ingest: { auth_error: 'https://api.openai.com/v1 account can\'t pay for this call (HTTP 402)' } }], /can’t pay/],
  [[{ auth_error: 'Extra usage started paying for this subscription.' }], /wrong account/],
  [[null, 'Claude is not signed in. Use Sign in under Settings.'], /No model is connected/],
  [[{ rate_limited: true, provider_unavailable: true }], /can’t be reached/],
  [[{ rate_limited: true, stop_message: 'You’ve hit your limit · resets 3pm.' }], /provider’s limit/],
  [[{ batch_pending: true }], /batch/],
  [[{ post_ingest_error: 'x' }], /write-up/],
  [[{ not_saved: [{ sha256: 'a', filename: 'b.pdf', reason: 'Permission denied' }] }], /could not be saved/],
]

test('internal wording never reaches the reporter', () => {
  for (const r of reasons) {
    const f = documentFailure(r)
    assert.ok(f, r)
    assert.doesNotMatch(f.title + f.body, /post-flight|key_facts|JSON|entities\[/)
  }
  assert.equal(documentFailure('the PDF is encrypted'), null)
  assert.equal(documentFailure(null), null)
})

test('a run says why it stopped', () => {
  for (const [args, title] of runs) assert.match(runFailure(...args)?.title ?? '', title)
  assert.equal(runFailure({}, 'Error: something new'), null)
  assert.match(runFailure({ rate_limited: true, stop_message: 'Resets at 3pm.' })!.body, /^Resets at 3pm\. Nothing is lost/)
})

test('every link leads to a section the guide has', () => {
  const page = readFileSync(new URL('../../../../../docs/troubleshooting.md', import.meta.url), 'utf8')
  const slugs = [...page.matchAll(/^## (.+)$/gm)].map((m) => m[1].toLowerCase().replace(/[^\p{L}\p{N}\s-]/gu, '').trim().replace(/\s/g, '-'))
  const all = [...reasons.map((r) => documentFailure(r)), ...runs.map(([a]) => runFailure(...a))] as Failure[]
  for (const f of all) if (f.guide) assert.ok(slugs.includes(f.guide.split('#')[1]), f.guide)
})
