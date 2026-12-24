// What a run is likely to cost, in the words the confirmation shows before anything is sent. The
// figures are the pipeline's own estimate (`ingest.estimate`); this only words them. No imports
// that need a browser: the unit test runs this file under Node.

import type { Estimate } from '@shared/api'

/** The parts of `ingest_setup.run_cost_estimate` and `finalize_cost_estimate` the line needs. */
interface Figures {
  documents?: number
  docs?: number
  pages?: number
  cost_low: number | null
  cost_high: number | null
  subscription?: boolean
  basis?: string | null
  runs_used?: number
  post_may_be_low?: boolean
  long_prompt_documents?: number
  post?: { cost_low: number | null; cost_high: number | null } | null
}

export interface CostLine {
  /** The answer: 'About US$1.20 to $1.80'. */
  headline: string
  /** What it rests on, and anything that could move it. */
  notes: string[]
}

const one = (x: number) => (x >= 10 ? Math.round(x).toLocaleString('en-CA') : x.toFixed(2))

/** 'about US$1.20 to $1.80', with the ends rounded as the pipeline rounds them. */
export function dollars(low: number, high: number): string {
  if (high < 0.01) return 'less than US$0.01'
  const [a, b] = [one(low), one(high)]
  if (a === b) return `about US$${a}`
  return low < 0.01 ? `up to US$${b}` : `about US$${a} to $${b}`
}

const capital = (s: string) => s[0].toUpperCase() + s.slice(1)

function basisNote(f: Figures): string {
  const n = f.runs_used ?? 0
  if (f.basis === 'list-price') return 'Worked out from the model’s list price, as no run has finished here yet. The real cost is usually lower.'
  if (f.basis === 'other-investigations') return `Judging by this model’s last ${n === 1 ? 'run' : `${n} runs`} in your other investigations.`
  return n ? `Judging by your last ${n === 1 ? 'run' : `${n} runs`} here.` : 'An estimate, not a quote.'
}

/** `local`: every step runs on this computer. */
export function costLine(est: Estimate, local = false): CostLine {
  const f = est.estimate as Figures | null
  if (local) return { headline: 'No charge', notes: ['Every step runs on this computer.'] }
  if (!f) return { headline: 'No estimate', notes: ['Watchdog could not work out a cost for this batch.'] }
  const notes: string[] = []
  let headline: string
  if (f.subscription) {
    headline = 'Included in your Claude plan'
    const paid = f.post && f.post.cost_low !== null && f.post.cost_high !== null ? dollars(f.post.cost_low, f.post.cost_high) : null
    if (paid) headline += `, plus ${paid} for the finishing steps`
    notes.push('It counts towards your plan’s usage limit. A large batch can reach the limit and stop; what is finished is kept.')
  } else if (f.cost_low !== null && f.cost_high !== null) {
    headline = capital(dollars(f.cost_low, f.cost_high))
    notes.push(basisNote(f))
    if (f.post_may_be_low) notes.push('It may come to more: the finishing steps also read what this investigation already holds, and no earlier run here shows how much.')
    if (f.post && f.post.cost_low === null) notes.push('The finishing steps are not in this figure: they run on a subscription or on this computer.')
    if (f.long_prompt_documents) notes.push(`${f.long_prompt_documents === 1 ? 'One document is' : `${f.long_prompt_documents} documents are`} long enough to be billed partly at the model’s higher rate. The figure includes that.`)
  } else {
    headline = 'No estimate'
    notes.push('Watchdog has no price for this model.')
  }
  return { headline, notes }
}

/** 'Usually about 5 to 9 minutes', or that nothing has been timed yet. */
export function timeLine(est: Estimate): string | null {
  if (est.time?.span) return `${capital(est.time.span)}, judging by earlier runs with this model on this computer.`
  return est.estimate ? 'No time estimate yet: Watchdog times each run on this computer and judges the next one by it.' : null
}
