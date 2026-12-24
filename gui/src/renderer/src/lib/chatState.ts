// What each conversation Claude is working in looks like from the rest of the app (D501): a small
// pure state machine, kept apart from lib/chats.ts so it can be tested without the app.

export type LiveState = 'working' | 'waiting' | 'done'
export interface LiveChat<M extends string = string> { session: string; vault: string; mode: M; title: string; state: LiveState }

/** The conversations after one engine event. `shown` is the one on screen: it is tracked while
 * Claude works, and its finished answer is never news. */
export function nextChats<M extends string>(
  chats: Record<string, LiveChat<M>>,
  shown: string | null,
  ev: { session: string; vault?: string; mode?: M; title?: string; state: 'thinking' | 'permission' | 'idle' | 'closed' | 'error' }
): Record<string, LiveChat<M>> {
  const was = chats[ev.session]
  const { [ev.session]: _, ...rest } = chats
  if (ev.state === 'thinking' || ev.state === 'permission') {
    const vault = ev.vault ?? was?.vault
    const mode = ev.mode ?? was?.mode
    if (!vault || !mode) return chats
    return { ...rest, [ev.session]: { session: ev.session, vault, mode, title: ev.title ?? was?.title ?? '', state: ev.state === 'permission' ? 'waiting' : 'working' } }
  }
  if (!was) return chats
  if (ev.session === shown) return rest
  // An answer nobody has opened stays marked after its idle conversation closes.
  if (was.state === 'done') return chats
  return { ...rest, [ev.session]: { ...was, state: 'done' } }
}

/** The screen a conversation opens on: one from the old Web research screen opens in Ask Claude (D508). */
export const viewOf = (mode: string): 'ask' | 'context' => (mode === 'context' ? 'context' : 'ask')

/** What a sidebar button says about the conversations behind it: the most pressing one wins. */
export function markFor<M extends string>(chats: Record<string, LiveChat<M>>, vault: string, view: string): LiveState | null {
  const here = Object.values(chats).filter((c) => c.vault === vault && viewOf(c.mode) === view).map((c) => c.state)
  return (['waiting', 'done', 'working'] as const).find((s) => here.includes(s)) ?? null
}
