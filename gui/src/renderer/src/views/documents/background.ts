// Keeping documents as background (the `mark-background` operation, D488): Review sets aside what
// rests on background documents alone. Nothing else about a document changes.

import { plural } from '@renderer/lib/format'
import { runAction } from '@renderer/lib/jobs'
import { errorMessage, invalidate } from '@renderer/lib/rpc'
import { toast } from '@renderer/lib/store'

/** Mark `shas` as background, or stop. Resolves true when it worked. */
export async function markBackground(shas: string[], background: boolean): Promise<boolean> {
  try {
    await runAction('mark-background', { shas, background })
    invalidate('vault.', 'review.', 'verify.')
    toast(
      background
        ? { kind: 'success', title: `${plural(shas.length, 'document')} kept as background`, body: 'Review sets aside what rests on background documents alone.' }
        : { kind: 'success', title: `${plural(shas.length, 'document')} no longer background` }
    )
    return true
  } catch (e) {
    toast({ kind: 'error', title: 'Could not change that', body: errorMessage(e) })
    return false
  }
}
