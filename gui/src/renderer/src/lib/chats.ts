// The conversations Claude is working in, whichever screen is open (D501): the sidebar marks them,
// and a toast says when one that is not on screen has answered or needs the reporter.

import { create } from 'zustand'
import type { ChatMode, Events } from '@shared/api'
import { markFor, nextChats, type LiveChat, type LiveState, viewOf } from './chatState'
import { investigationName, isElsewhere, switchTo } from './investigation'
import { invalidate } from './rpc'
import { navigate, toast } from './store'

type Chat = LiveChat<ChatMode>
interface ChatsState {
  chats: Record<string, Chat>
  /** The conversation on screen, if any. */
  shown: string | null
  show: (session: string | null) => void
  forget: (session: string) => void
  /** Before the engine closes every conversation in an investigation (a rename or a move). */
  forgetVault: (vault: string) => void
}

export const useChats = create<ChatsState>((set, get) => ({
  chats: {},
  shown: null,
  show: (session) => {
    set({ shown: session })
    if (session && get().chats[session]?.state === 'done') get().forget(session)
  },
  forget: (session) => {
    const { [session]: _, ...rest } = get().chats
    set({ chats: rest })
  },
  forgetVault: (vault) => set({ chats: Object.fromEntries(Object.entries(get().chats).filter(([, c]) => c.vault !== vault)) })
}))

export const chatMark = (chats: Record<string, Chat>, vault: string, view: string): LiveState | null => markFor(chats, vault, view)

async function open(c: Chat): Promise<void> {
  if (isElsewhere(c.vault) && !(await switchTo(c.vault))) return
  navigate({ view: viewOf(c.mode), session: c.session })
}
const where = (c: Chat) => `“${c.title}”${isElsewhere(c.vault) ? ` in ${investigationName(c.vault)}` : ''}`

export function onChatStatus(s: Events['chat.status']): void {
  const { chats, shown } = useChats.getState()
  const was = chats[s.session]
  const next = nextChats(chats, shown, s)
  if (next === chats) return
  useChats.setState({ chats: next })
  const now = next[s.session]
  if (now?.state !== 'done' || was?.state === 'done') return
  // It may have saved a page or queued sources while nobody was looking.
  invalidate('chat.list', 'vault.notes', 'vault.briefings', 'research.')
  const action = { label: 'Open it', run: () => void open(now) }
  if (s.state === 'idle') toast({ kind: 'success', title: 'Claude has answered', body: where(now), action })
  else toast({ kind: 'error', title: 'Claude stopped before it finished', body: s.state === 'error' && s.detail ? s.detail : where(now), action })
}

export function onChatPermission(p: Events['chat.permission']): void {
  const { chats, shown } = useChats.getState()
  const next = nextChats(chats, shown, { session: p.session, vault: p.vault, mode: p.mode, title: p.chat_title, state: 'permission' })
  useChats.setState({ chats: next })
  const c = next[p.session]
  if (c && p.session !== shown) toast({ kind: 'info', title: 'Claude needs your answer to go on', body: where(c), action: { label: 'Open it', run: () => void open(c) } })
}

/** The reporter answered a card, so Claude is working again. */
export function answered(session: string): void {
  const { chats, shown } = useChats.getState()
  useChats.setState({ chats: nextChats(chats, shown, { session, state: 'thinking' }) })
}
