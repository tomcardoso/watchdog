// Reports: everything Watchdog and Claude write for the journalist, as a reading list (the route
// and folder keep the older name, `briefings`). Two living pages are pinned at the top: the
// story so far (D519; the session primer Claude starts each conversation with, D285, is one click
// away as "What Claude is given") and the processing history. Below them, the pages Ask Claude saves (`queries/`, `wiki/`), then
// briefings and research memos by month.

import { ArrowLeft, BookOpen, Bot, FileText, History, MessageSquare, MessageSquareQuote, Network, Search, Send } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import type { BriefingRow } from '@shared/api'
import { Button, Callout, Empty, ErrorNote, Skeleton, cx } from '@renderer/components/ui'
import { Markdown } from '@renderer/components/Markdown'
import { useRpc } from '@renderer/lib/rpc'
import { fmtDate, fmtDateTime, plural } from '@renderer/lib/format'
import { navigate, useApp, useVault } from '@renderer/lib/store'
import { useReports } from '@renderer/lib/reportsRead'
import { NoteActions, stripFrontmatter } from './NoteView'
import { STORY, WriteStory } from '@renderer/views/home/StoryCard'
import { NotesEditor, splitNotes } from '@renderer/components/NotesEditor'
import './briefings.css'


const PINNED: { path: string; label: string; sub: string; icon: LucideIcon }[] = [
  { path: STORY, label: 'The story so far', sub: 'Where the whole investigation stands', icon: BookOpen },
  { path: 'log.md', label: 'Processing history', sub: 'What each run added', icon: History }
]

// Lead sweeps and watchlist alerts are also written to briefings/, but they are worked through in
// Review (Leads, Alerts), which their files say themselves, so they are not listed here.
const KINDS: { kind: BriefingRow['kind']; label: string; icon: LucideIcon }[] = [
  { kind: 'briefing', label: 'Briefings', icon: FileText },
  { kind: 'research', label: 'Research memos', icon: Search }
]

// Still opened from a link (Activity → Maintenance), so the reader names them.
const UNLISTED: Partial<Record<BriefingRow['kind'], string>> = { leads: 'Lead sweep', alerts: 'Watchlist alerts' }

const noteKind = (kind: string) => (kind === 'wiki' ? 'Thread page' : kind === 'request' ? 'Records request draft' : 'Saved answer')

// Pages Ask Claude saves, each kind in its own group.
const NOTE_GROUPS: { kind: 'wiki' | 'query' | 'request'; label: string; icon: LucideIcon }[] = [
  { kind: 'wiki', label: 'Threads', icon: Network },
  { kind: 'query', label: 'Saved answers', icon: MessageSquareQuote },
  { kind: 'request', label: 'Records requests', icon: Send }
]

/** Each kind of report has its own colour, so the list can be read at a glance. */
function KindTile({ kind, icon: Icon }: { kind: string; icon: LucideIcon }) {
  return (
    <span className={`bf-tile bf-tile-${kind}`} aria-hidden="true">
      <Icon />
    </span>
  )
}

const monthKey = (d: string | null) => (d && /^\d{4}-\d{2}/.test(d) ? d.slice(0, 7) : 'undated')
const monthLabel = (k: string) => (k === 'undated' ? 'Undated' : new Date(Number(k.slice(0, 4)), Number(k.slice(5, 7)) - 1, 1).toLocaleDateString('en-CA', { month: 'long', year: 'numeric' }))

export default function BriefingsView() {
  const vault = useVault()
  const route = useApp((s) => s.route)
  const routePath = route.view === 'briefings' ? route.path : undefined
  const list = useRpc('vault.briefings', vault ? { vault } : null)
  const all = list.data ?? []
  const rows = all.filter((r) => KINDS.some((k) => k.kind === r.kind))
  const pages = useRpc('vault.notes', vault ? { vault } : null)
  const [filter, setFilter] = useState('')
  const f = filter.trim().toLowerCase()
  const notes = (pages.data ?? []).filter((n) => !f || n.title.toLowerCase().includes(f))

  const newest = rows.find((r) => r.kind === 'briefing') ?? rows[0]
  const selected = routePath ?? newest?.path ?? PINNED[0].path

  const groups = useMemo(() => {
    const f = filter.trim().toLowerCase()
    return KINDS.map((k) => {
      const items = rows.filter((r) => r.kind === k.kind && (!f || `${r.title ?? ''} ${r.name}`.toLowerCase().includes(f)))
      const months = new Map<string, BriefingRow[]>()
      items.forEach((r) => months.set(monthKey(r.date), [...(months.get(monthKey(r.date)) ?? []), r]))
      return { ...k, count: items.length, months: [...months.entries()] }
    }).filter((g) => g.count)
  }, [rows, filter])

  const pick = (path: string) => navigate({ view: 'briefings', path })
  const { unread, markRead } = useReports(vault)
  // Opening a report marks this version of it read; one Claude updates later is unread again.
  useEffect(() => {
    if (!PINNED.some((p) => p.path === selected)) markRead(selected)
  })
  const dot = (path: string) => (unread.has(path) && path !== selected ? <span className="bf-unread" aria-label="Not opened yet" /> : null)

  return (
    <div className="bf">
      <aside className="bf-side">
        <div className="bf-side-head">
          <h1 className="bf-side-title">Reports</h1>
          <input className="input" placeholder="Filter" value={filter} onChange={(e) => setFilter(e.target.value)} />
        </div>
        <div className="bf-scroll">
          <div className="bf-group-label">Pinned</div>
          {PINNED.map((p) => (
            <button key={p.path} className={cx('bf-item', selected === p.path && 'active')} onClick={() => pick(p.path)}>
              <p.icon />
              <span className="bf-item-text">
                <span className="bf-item-title">{p.label}</span>
                <span className="bf-item-sub">{p.sub}</span>
              </span>
            </button>
          ))}
          {NOTE_GROUPS.map((g) => {
            const items = notes.filter((n) => n.kind === g.kind)
            return items.length > 0 ? (
              <div key={g.kind}>
                <div className="bf-group-label">{g.label}<span className="count-pill quiet">{items.length}</span></div>
                {items.map((n) => (
                  <button key={n.path} className={cx('bf-item', selected === n.path && 'active')} title={n.title} onClick={() => pick(n.path)}>
                    <KindTile kind={g.kind} icon={g.icon} />
                    <span className="bf-item-text">
                      <span className="bf-item-title">{dot(n.path)}{n.title}</span>
                      <span className="bf-item-sub">{fmtDate(n.modified)}{n.newer > 0 ? ` · ${plural(n.newer, 'newer document')}` : ''}</span>
                    </span>
                  </button>
                ))}
              </div>
            ) : null
          })}
          {list.isLoading && <div style={{ padding: 12 }}><Skeleton h={14} /><Skeleton h={14} style={{ marginTop: 8 }} /><Skeleton w="70%" h={14} style={{ marginTop: 8 }} /></div>}
          {list.error && <div style={{ padding: 12 }}><ErrorNote error={list.error} retry={() => void list.refetch()} /></div>}
          {groups.map((g) => (
            <div key={g.kind}>
              <div className="bf-group-label">{g.label}<span className="count-pill quiet">{g.count}</span></div>
              {g.months.map(([m, items]) => (
                <div key={m}>
                  <div className="bf-month">{monthLabel(m)}</div>
                  {items.map((r) => (
                    <button key={r.path} className={cx('bf-item', selected === r.path && 'active')} title={r.title ?? r.name} onClick={() => pick(r.path)}>
                      <KindTile kind={g.kind} icon={g.icon} />
                      <span className="bf-item-text">
                        <span className="bf-item-title">{dot(r.path)}{r.title ?? r.name}</span>
                        <span className="bf-item-sub">{(g.kind === 'briefing' && r.date?.includes('T') ? fmtDateTime(r.date) : fmtDate(r.date)) || r.name}</span>
                      </span>
                    </button>
                  ))}
                </div>
              ))}
            </div>
          ))}
          {list.data && !rows.length && <div className="faint" style={{ padding: '10px 14px', fontSize: 'var(--fs-sm)' }}>No briefings yet. The first is written when a run finishes.</div>}
        </div>
      </aside>
      <main className="bf-main">
        <Reader key={selected} path={selected} row={all.find((r) => r.path === selected)} note={(pages.data ?? []).find((n) => n.path === selected)} />
      </main>
    </div>
  )
}

function Reader({ path, row, note }: { path: string; row?: BriefingRow; note?: { kind: string; title: string; newer: number } }) {
  const vault = useVault()
  const isStory = path === STORY
  // What Claude is given (the session primer, with its instructions for the model) is not a file:
  // it is built on request, as each session builds its own.
  const [asClaude, setAsClaude] = useState(false)
  const file = useRpc('vault.readFile', vault && !asClaude ? { vault, path } : null, { staleTime: 5_000 })
  const primer = useRpc('vault.sessionPrimer', vault && asClaude ? { vault } : null, { staleTime: 5_000 })
  const { data: summary } = useRpc('vault.summary', vault && isStory ? { vault } : null)
  const q = asClaude
    ? { ...primer, data: primer.data ? { text: primer.data.text, exists: true } : undefined }
    : file
  const pinned = PINNED.find((p) => p.path === path)
  useEffect(() => {
    setAsClaude(false)
  }, [path])

  const text = q.data?.text ?? ''
  // A briefing's heading is its title (D485), which the bar above it already shows.
  const whole = stripFrontmatter(text)
  const heading = /^\s*# (.*)\n?/.exec(whole)
  const body = heading && row?.title && heading[1].trim() === row.title.trim() ? whole.slice(heading[0].length) : whole
  // A saved page's Notes section is the reporter's, edited here as in the note view (D288).
  const split = note && !asClaude ? splitNotes(body) : null
  const hasChecks = /^\s*- \[[ xX]\]/m.test(body)

  return (
    <div className="bf-reader">
      <div className="bf-reader-bar">
        <div className="grow">
          <div className="eyebrow">{pinned ? 'Pinned' : note ? noteKind(note.kind) : KINDS.find((k) => k.kind === row?.kind)?.label ?? (row && UNLISTED[row.kind]) ?? 'Briefing'}</div>
          <div className="bf-reader-title">{asClaude ? 'What Claude is given' : pinned?.label ?? row?.title ?? note?.title ?? row?.name ?? path}</div>
        </div>
        {isStory && !asClaude && !!summary?.totals.documents && <WriteStory update={!!summary.story} />}
        {isStory && (
          <Button size="sm" variant="ghost" icon={asClaude ? ArrowLeft : Bot} aria-pressed={asClaude} onClick={() => setAsClaude(!asClaude)}>
            {asClaude ? 'Back to the story' : 'What Claude is given'}
          </Button>
        )}
        {row && path.startsWith('briefings/') && !!q.data?.exists && (
          <Button size="sm" icon={MessageSquare} onClick={() => navigate({ view: 'ask', about: { title: row.title ?? row.name, ref: path.replace(/\.md$/, '') } })}>Ask about this</Button>
        )}
        {!asClaude && !!q.data?.exists && <NoteActions path={path} />}
      </div>
      <div className="bf-reader-scroll">
        <div className="bf-measure bf-article">
          {q.error ? (
            <ErrorNote error={q.error} retry={() => void q.refetch()} />
          ) : q.isLoading ? (
            <><Skeleton w="55%" h={28} /><Skeleton h={14} style={{ marginTop: 22 }} /><Skeleton h={14} style={{ marginTop: 8 }} /><Skeleton w="75%" h={14} style={{ marginTop: 8 }} /></>
          ) : !q.data?.exists || !body.trim() ? (
            <Empty icon={FileText} title={isStory ? 'Not written yet' : pinned ? `${pinned.label} is empty` : 'Nothing here'}>
              {isStory ? 'It is written once there is a second batch of documents to put together with the first. Until then, read the briefing.' : path === 'log.md' ? 'This file is written at the end of a run that produces a briefing.' : 'This file does not exist yet.'}
            </Empty>
          ) : (
            <>
              {asClaude && (
                <Callout tone="info" style={{ marginBottom: 18 }}>
                  Every Ask Claude conversation starts with this text, word for word, built from the investigation’s records. It includes instructions written for Claude, such as how to cite a fact; you don't need to follow them. Lists are shortened so the text stays a fixed size.
                </Callout>
              )}
              {hasChecks && (
                <div className="bf-check-note">
                  Checkboxes here are display only. Mark items handled in <button className="srch-link" onClick={() => navigate({ view: 'review' })}>Review</button>, or tick them in the file and sync them from Review → Handled.
                </div>
              )}
              {note && note.newer > 0 && (
                <Callout tone="info" style={{ marginBottom: 18 }}>
                  {plural(note.newer, 'document')} about the people and organizations on this page {note.newer === 1 ? 'was' : 'were'} added after it was written.{' '}
                  <button className="srch-link" onClick={() => navigate({ view: 'ask', about: { title: note.title, ref: path.replace(/\.md$/, '') }, prompt: 'Check this page against the documents added since, and update it.' })}>Ask Claude to bring it up to date</button>
                </Callout>
              )}
              <Markdown text={split ? split.rest : body} />
              {split && note && (
                <div className="bf-notes">
                  <NotesEditor key={path} vault={vault} path={path} saved={split.notes} label={note.title} promise="Watchdog never writes to this section, and a Claude session that updates this page keeps it as it is." placeholder="Your own thoughts on this page: what to check next, who to call." />
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
