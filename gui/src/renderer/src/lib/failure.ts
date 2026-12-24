// What went wrong, in words for the reporter: one sentence, what to do, and the section of the
// guide that covers it. The backend's own wording stays in the run's output and the processing
// log. No imports that need a browser: the unit test runs this file under Node.

const GUIDE = 'https://tomcardoso.github.io/watchdog/troubleshooting.html'

export interface Failure {
  title: string
  body: string
  /** The section of the troubleshooting page, as an address. */
  guide?: string
  /** Where the fix is made, when it is in the app. */
  fix?: 'keys'
}

export const NOT_SAVED_GUIDE = `${GUIDE}#a-document-could-not-be-saved`

const guide = (section: string) => `${GUIDE}#${section}`

/** Why one document was set aside, or null when the recorded reason is better shown as it is. */
export function documentFailure(reason: string | null | undefined): Failure | null {
  const r = (reason ?? '').toLowerCase()
  if (!r) return null
  if (r.includes('key_facts is empty'))
    return { title: 'Nothing usable found', body: 'The model found no facts in this file. Its text may be too faint or garbled to read: open the original to check.', guide: guide('a-document-failed-during-a-run') }
  if (r.includes('declined to answer'))
    return { title: 'The model declined', body: 'The model refused to read this document, and will refuse again. Check the original, or retry with another model.', guide: guide('the-model-declined-to-answer-a-document') }
  if (r.includes('post-flight rejected') || r.includes('failed json validation') || r.includes('result invalid'))
    return { title: 'Incomplete answer', body: 'The model’s answer was incomplete, so nothing from it was kept. Retrying often works.', guide: guide('a-document-failed-during-a-run') }
  if (r.includes('batch result missing'))
    return { title: 'No answer came back', body: 'The provider returned no answer for this document. Retry it.', guide: guide('a-document-failed-during-a-run') }
  if (r.startsWith('unexpected error'))
    return { title: 'Watchdog hit a problem', body: 'Something went wrong inside Watchdog. Retry it; if it fails again, choose Report an Issue in the Help menu.', guide: guide('getting-help') }
  return null
}

/** The parts of a run's result (`orchestrate.run`) that say why it stopped. */
export interface RunResult {
  auth_error?: string | null
  rate_limited?: boolean
  provider_unavailable?: boolean
  batch_pending?: boolean
  stop_message?: string | null
  post_ingest?: { auth_error?: string | null; error?: string | null } | null
  post_ingest_error?: string | null
  /** Documents extracted and not written into the investigation. */
  not_saved?: { sha256: string; filename: string; reason: string }[]
}

/** Why a run stopped before finishing. `error` is the last error line of its output. */
export function runFailure(result: RunResult | null | undefined, error = ''): Failure | null {
  const auth = result?.auth_error || result?.post_ingest?.auth_error || ''
  const text = (auth || error).toLowerCase()
  if (/can['’]t pay/.test(text))
    return { title: 'The provider account can’t pay', body: 'The account behind your key is out of credit or over its quota. Add credit on the provider’s site, then add the documents again. Every unfinished document is still waiting.', guide: guide('the-provider-rejected-the-key-or-the-account-is-out-of-credit') }
  if (/rejected the api key|could not authenticate|invalid (x-)?api[- ]key|http 40[13]/.test(text))
    return { title: 'The provider did not accept your key or sign-in', body: 'Check it in Settings, then add the documents again. Every unfinished document is still waiting.', guide: guide('the-provider-rejected-the-key-or-the-account-is-out-of-credit'), fix: 'keys' }
  if (/not signed in|needs an api key|no key is stored|isn['’]t set up yet|no model provider/.test(text))
    return { title: 'No model is connected', body: 'Sign in or add a key in Settings, then add the documents again. Nothing was sent.', guide: guide('claude-is-not-signed-in'), fix: 'keys' }
  // Any other refusal is about billing, and its own message says what to change (D406, D408).
  if (auth) return { title: 'Stopped before it could bill the wrong account', body: auth, guide: guide('a-run-or-conversation-set-to-use-the-subscription-stopped-because-it-would-be-billed'), fix: 'keys' }
  if (result?.provider_unavailable)
    return { title: 'The AI provider can’t be reached', body: 'It is overloaded or down, or your connection dropped. Nothing is lost: add the documents again in a while to carry on.', guide: guide('the-ai-provider-is-unavailable') }
  if (result?.rate_limited)
    return { title: 'Paused at the provider’s limit', body: `${result.stop_message ? `${result.stop_message.trim().replace(/[.\s]*$/, '')}. ` : ''}Nothing is lost: add the documents again once the limit resets to carry on.`, guide: guide('hitting-rate-limits') }
  if (result?.batch_pending) return { title: 'Waiting for the provider’s batch', body: 'The provider is still working through these documents. Add documents again later to collect the results.' }
  if (result?.post_ingest_error || result?.post_ingest?.error)
    return { title: 'The write-up did not finish', body: 'The documents were read and their facts are kept. Add documents again to finish the summaries, timeline and briefing.', guide: guide('a-run-was-interrupted-after-extraction') }
  if (result?.not_saved?.length)
    return { title: 'Some documents could not be saved', body: `${result.not_saved.map((d) => `${d.filename}: ${d.reason}`).join('; ')}. What was extracted is kept. Add documents again to try once more.`, guide: NOT_SAVED_GUIDE }
  return null
}
