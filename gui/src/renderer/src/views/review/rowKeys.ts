// Which key presses a Review list acts on. The keyboard's focus sits on the current row: J, K and
// the arrows reach the list from anywhere on the screen that isn't a control, but a key that
// changes something (handle, tick, open) works only from a row, so a stray letter, or one sent by
// speech input or a screen reader while the sidebar has the focus, does nothing.

import { useEffect } from 'react'

export type RowKey = 'move' | 'row' | 'undo' | null

const FIELD = 'input:not([type="checkbox"]), textarea, select, [contenteditable="true"], [role="dialog"], [role="menu"]'

/** What `e` may do: move along the list, act on the row it is in, undo, or nothing. */
export function rowKey(e: KeyboardEvent): RowKey {
  if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return null
  const t = e.target as HTMLElement | null
  if (!t || t.closest(FIELD) || document.querySelector('[role="dialog"]')) return null
  const inQueue = !!t.closest('.rv-queue')
  if (!inQueue && t !== document.body) return null
  const k = e.key.toLowerCase()
  if (k === 'j' || k === 'k' || e.key === 'ArrowDown' || e.key === 'ArrowUp') return 'move'
  if (k === 'u') return 'undo'
  const row = t.closest('[data-rid], .rv-tt-detail')
  // Enter on a button or link in the row is that control's own.
  if (!row || (e.key === 'Enter' && t !== row)) return null
  return 'row'
}

/** Whether the press came from a row (or the open row's details) rather than elsewhere. */
export function inList(e: KeyboardEvent): boolean {
  return !!(e.target as HTMLElement | null)?.closest('[data-rid], .rv-tt-detail')
}

const rowOf = (rid: string) => document.querySelector<HTMLElement>(`[data-rid="${CSS.escape(rid)}"]`)

/** Put the keyboard on a row; false when it is there already (or gone). */
export function focusRow(rid: string | null): boolean {
  const row = rid ? rowOf(rid) : null
  if (!row || row === document.activeElement) return false
  row.focus({ preventScroll: true })
  return true
}

/** Keep the current row in view, and the keyboard on it once it is in the list at all. */
export function useRowFocus(rid: string | null): void {
  useEffect(() => {
    if (!rid) return
    const row = rowOf(rid)
    row?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    const at = document.activeElement
    if (row && at !== row && at?.closest('.rv-queue [data-rid], .rv-queue .rv-tt-detail') && !row.contains(at)) row.focus({ preventScroll: true })
  }, [rid])
}
