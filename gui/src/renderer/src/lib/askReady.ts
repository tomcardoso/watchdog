// Whether Ask Claude has something to run on (D318, D348): a signed-in subscription that nothing
// in the environment bypasses, or an Anthropic key, stored or in the environment. The same test
// as the Ready badge in Settings → Models & keys. Pure, so it is unit-tested (askReady.test.ts).

import type { AuthStatus } from '@shared/api'

export function askReady(s: Pick<AuthStatus, 'claude' | 'keys' | 'key_sets'>): boolean {
  const mode = s.claude.session_mode ?? s.claude.mode
  if (mode === 'subscription') return !!s.claude.signed_in && !s.claude.session_reason
  if (mode === 'api-key') return s.keys.some((k) => k.provider === 'anthropic' && k.source === 'env') || (s.key_sets?.anthropic?.length ?? 0) > 0
  return false
}
