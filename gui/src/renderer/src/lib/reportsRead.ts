// Which reports the reporter hasn't opened yet: a thread page or saved answer Ask Claude wrote, a
// briefing or a research memo. Kept per investigation in the app's preferences as path → the
// version opened (a page's modified time, a briefing's date), so a page Claude updates counts as
// unread again. An investigation seen for the first time starts with everything read: the count is
// for what arrives from then on, not a backlog.

import { useEffect, useMemo } from 'react'
import { create } from 'zustand'
import { useRpc } from './rpc'

export interface ReportItem {
  path: string
  stamp: string
}
type Seen = Record<string, Record<string, string>>

const PREF = 'reportsSeen'
// The kinds Reports lists by month; lead sweeps and alerts are worked through in Review.
const LISTED = new Set(['briefing', 'research'])

const useSeen = create<{ seen: Seen | null }>(() => ({ seen: null }))
let loading = false
function load(): void {
  if (loading) return
  loading = true
  window.watchdog.prefs
    .get<Seen>(PREF)
    .then((v) => useSeen.setState({ seen: v && typeof v === 'object' ? v : {} }))
    .catch(() => useSeen.setState({ seen: {} }))
}
function save(vault: string, entry: Record<string, string>): void {
  const seen = { ...(useSeen.getState().seen ?? {}), [vault]: entry }
  useSeen.setState({ seen })
  void window.watchdog.prefs.set(PREF, seen).catch(() => {})
}

/** Paths whose current version has not been opened. */
export function unreadPaths(items: ReportItem[], seen: Record<string, string> | undefined): string[] {
  if (!seen) return []
  return items.filter((i) => seen[i.path] !== i.stamp).map((i) => i.path)
}

/** The reports listed now, unread ones among them, and a way to mark one read. */
export function useReports(vault: string) {
  const notes = useRpc('vault.notes', vault ? { vault } : null)
  const briefings = useRpc('vault.briefings', vault ? { vault } : null)
  const seen = useSeen((s) => s.seen)
  useEffect(load, [])

  const items = useMemo<ReportItem[] | null>(() => {
    if (!notes.data || !briefings.data) return null
    return [
      ...notes.data.map((n) => ({ path: n.path, stamp: n.modified })),
      ...briefings.data.filter((b) => LISTED.has(b.kind)).map((b) => ({ path: b.path, stamp: b.date ?? b.name }))
    ]
  }, [notes.data, briefings.data])

  const mine = seen?.[vault]
  // First sight of this investigation: everything already there counts as read.
  useEffect(() => {
    if (vault && items && seen && !mine) save(vault, Object.fromEntries(items.map((i) => [i.path, i.stamp])))
  }, [vault, items, seen, mine])

  const unread = useMemo(() => new Set(items ? unreadPaths(items, mine) : []), [items, mine])
  const markRead = (path: string) => {
    const item = items?.find((i) => i.path === path)
    if (!vault || !item || !mine || mine[path] === item.stamp) return
    // Drop paths no longer listed, so the preference doesn't grow with deleted pages.
    const keep = new Set(items!.map((i) => i.path))
    save(vault, { ...Object.fromEntries(Object.entries(mine).filter(([p]) => keep.has(p))), [path]: item.stamp })
  }
  return { unread, markRead }
}
