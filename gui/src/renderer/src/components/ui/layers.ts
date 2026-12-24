// Where the keyboard is when something opens over the page: a dialog takes it and gives it back,
// and everything behind it is out of reach (`inert`) until it closes. Dialogs can stack; only the
// top one is live. Toasts, the tour's panel and the menus drawn over a dialog stay usable.

import { RefObject, useLayoutEffect, useRef } from 'react'

const BEHIND = '.app > .skip-link, .app > .sidebar, .app > .main, .onb'
const stack: HTMLElement[] = []

function sync(): void {
  document.querySelectorAll<HTMLElement>(BEHIND).forEach((el) => { el.inert = stack.length > 0 })
  stack.forEach((el, i) => { el.inert = i < stack.length - 1 })
}

/** Whether `el` is the dialog on top, so Escape closes one dialog at a time. */
export const isTopDialog = (el: HTMLElement | null): boolean => !!el && stack[stack.length - 1] === el

/** Runs a dialog's keyboard: `scrim` is its outer element and `panel` takes the focus unless a
 * field inside asked for it (autoFocus). On closing, focus returns to where it was. */
export function useDialogFocus(open: boolean, scrim: RefObject<HTMLElement | null>, panel: RefObject<HTMLElement | null>): void {
  // Read while rendering: by the time effects run, a field's autoFocus has already moved it.
  const opener = useRef<Element | null>(null)
  const was = useRef(false)
  if (open && !was.current) opener.current = document.activeElement
  was.current = open
  useLayoutEffect(() => {
    const el = scrim.current
    if (!open || !el) return
    stack.push(el)
    sync()
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus({ preventScroll: true })
    const from = opener.current
    return () => {
      stack.splice(stack.indexOf(el), 1)
      sync()
      const at = document.activeElement
      if ((!at || at === document.body || el.contains(at)) && from instanceof HTMLElement && from.isConnected) from.focus({ preventScroll: true })
    }
  }, [open, scrim, panel])
}

/** Moves the focus along `items` for an arrow, Home or End key; true when it did. */
export function arrowTo(key: string, items: HTMLElement[], [back, on]: [string, string]): HTMLElement | null {
  if (!items.length) return null
  const at = items.indexOf(document.activeElement as HTMLElement)
  const next =
    key === on ? items[(at + 1) % items.length]
    : key === back ? items[(at <= 0 ? items.length : at) - 1]
    : key === 'Home' ? items[0]
    : key === 'End' ? items[items.length - 1]
    : null
  next?.focus()
  return next
}
