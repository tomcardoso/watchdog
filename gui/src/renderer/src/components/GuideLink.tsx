// A link from a problem to the section of the guide that covers it, opened in the browser.

import type { ReactNode } from 'react'

export function GuideLink({ href, children }: { href: string; children: ReactNode }) {
  return <button type="button" className="guide-link" onClick={() => void window.watchdog.shell.openExternal(href)}>{children}</button>
}
