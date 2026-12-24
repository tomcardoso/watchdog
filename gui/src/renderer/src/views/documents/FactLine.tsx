// One fact as a short line that opens in place (D497), in the document reader and on an entity's
// page. Closed, it shows the date, the fact's opening lines, its page and every warning or mark on
// it; opened, whatever the screen puts under it (`children`) and the reporter's check. Keys on a
// focused line: Enter or Space opens it, J/K move, V/D/C mark, N edits the note.

import { AlertTriangle, ChevronRight, Info } from 'lucide-react'
import { ReactNode, useState } from 'react'
import { DisputedBadge, FactCheck, STATUS_META, handleMarkKey, useMarks, type Marks } from '@renderer/components/FactCheck'
import { Badge, cx } from '@renderer/components/ui'
import { fmtDate } from '@renderer/lib/format'
import type { Fact } from '@shared/api'

/** Which facts are open, whose note is being edited, and their marks: one per list. */
export function useFactLines() {
  const marks = useMarks()
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const [noteFor, setNoteFor] = useState<string | null>(null)
  return { marks, open, setOpen, noteFor, setNoteFor }
}
export type FactLines = ReturnType<typeof useFactLines>

/** Move the focus `d` lines along a list. */
function move(from: HTMLElement, d: number) {
  const rows = Array.from(from.closest('[data-fact-list]')?.querySelectorAll<HTMLElement>('[data-fact-id]') ?? [])
  rows[Math.min(rows.length - 1, Math.max(0, rows.indexOf(from) + d))]?.focus()
}

export function FactLine({ f, lines, label, cited, full, aside, source, badges, children }: {
  f: Fact
  lines: FactLines
  label: string
  cited?: boolean
  /** Never cut the fact's words short, for a list of only a few. */
  full?: boolean
  /** The page, when it is short enough to stand at the end of the line. */
  aside?: ReactNode
  /** Where the fact comes from, under its words. */
  source?: ReactNode
  badges?: ReactNode
  children?: ReactNode
}) {
  const marks: Marks = lines.marks
  const mark = marks.get(f.id, f.mark)
  const noteOpen = lines.noteFor === f.id
  const open = !!lines.open[f.id] || noteOpen
  const toggle = () => {
    lines.setOpen((o) => ({ ...o, [f.id]: !open }))
    if (noteOpen) lines.setNoteFor(null)
  }
  const Mark = mark && mark.status !== 'disputed' ? STATUS_META[mark.status] : null
  return (
    <article
      className={cx('fact', 'is-line', open && 'is-open', f.figure_note && 'warn', mark && `is-marked-${mark.status}`, cited && 'is-cited')}
      data-fact-id={f.id}
      tabIndex={0}
      aria-label={`${label}${mark ? `, marked ${mark.status}` : ''}`}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return
        const k = e.key.toLowerCase()
        if (k === 'j' || e.key === 'ArrowDown') move(e.currentTarget, 1)
        else if (k === 'k' || e.key === 'ArrowUp') move(e.currentTarget, -1)
        else if (e.key === 'Enter' || e.key === ' ') toggle()
        else if (!handleMarkKey(e, f.id, mark, marks, () => { lines.setOpen((o) => ({ ...o, [f.id]: true })); lines.setNoteFor(f.id) })) return
        e.preventDefault()
      }}
    >
      <div className="fact-line">
        <button type="button" className="fact-chev" onClick={toggle} aria-expanded={open} aria-label={open ? 'Close this fact' : 'Open this fact'} data-tip={open ? undefined : 'Show the source passage, and mark it'}>
          <ChevronRight />
        </button>
        <div className="fact-line-main">
          {/* A click opens the line; once open, the words can be selected without closing it. */}
          <div className={cx('fact-text', 'selectable', !open && !full && 'is-cut')} onClick={open ? undefined : () => { if (!window.getSelection()?.toString()) toggle() }}>
            {f.date && <span className="fact-date">{fmtDate(f.date)}</span>}
            {f.fact}
          </div>
          <div className="fact-top">
            {source}
            {f.basis === 'inferred' && <Badge tone="info" icon={Info} tip="Reasoned from the document, not stated in it. Verify before relying on it.">inferred</Badge>}
            {badges}
            {f.figure_note && <Badge tone="warning" icon={AlertTriangle} tip="A figure in this fact was not found where it was cited">check figure</Badge>}
            {f.quote_note && <Badge tone="warning" icon={AlertTriangle} tip="The quoted wording could not be confirmed in the source">check quote</Badge>}
            {f.passage_method === 'unlocated' && <Badge tone="warning" icon={AlertTriangle} tip="Nothing on the page shares enough of this fact’s names, figures and dates. Read the page.">no passage</Badge>}
            {mark?.status === 'disputed' && <DisputedBadge />}
            {Mark && <Badge icon={Mark.icon} tip={mark?.note ?? undefined}>{Mark.label}</Badge>}
          </div>
        </div>
        {aside}
      </div>
      {open && (
        <div className="fact-more">
          {children}
          <FactCheck id={f.id} mark={mark} marks={marks} noteOpen={noteOpen} setNoteOpen={(v) => lines.setNoteFor(v ? f.id : null)} />
        </div>
      )}
    </article>
  )
}
