// The one sentence that says what a call the reporter asks for would cost.

import type { ModelCallEstimate } from '@shared/api'
import { fmtCost } from './format'

export function costText(e: ModelCallEstimate): string {
  if (e.sample) return 'Nothing: the sample investigation uses prepared answers, so nothing is sent to a model.'
  if (e.subscription) return 'Uses your Claude subscription. Nothing is charged unless your Claude account has extra usage turned on; Watchdog then stops when extra usage begins, unless you allowed it under Settings → Claude subscription.'
  if (e.cost_low === null || e.cost_high === null) return 'Watchdog has no price for this model, so it cannot estimate the cost.'
  const low = fmtCost(e.cost_low)
  const high = fmtCost(e.cost_high)
  const range = e.cost_high < 0.01 ? 'Less than one cent' : low === high || e.cost_low < 0.01 ? `At most about ${high}` : `About ${low} to ${high}`
  const rate = e.price_multiplier > 1 ? ' at this model’s peak rate' : e.price_multiplier < 1 ? ' at this model’s off-peak rate' : ''
  return `${range}${rate}, at list price.`
}
