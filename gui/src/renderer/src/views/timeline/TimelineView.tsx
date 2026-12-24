import { useVirtualizer } from '@tanstack/react-virtual'
import { AddDocumentsButton } from '@renderer/components/EngineWait'
import { AlertTriangle, CalendarClock, ChevronDown, ChevronRight, FileText, Info, MoreHorizontal, RefreshCw, Search, Users, X } from 'lucide-react'
import { CSSProperties, useEffect, useMemo, useRef, useState } from 'react'
import { EntityAvatar, EntityChip } from '@renderer/components/EntityChip'
import { DisputedBadge } from '@renderer/components/FactCheck'
import { Badge, Button, Dropdown, Empty, ErrorNote, Modal, Segmented, Skeleton, useDebounced } from '@renderer/components/ui'
import { ENTITY_TYPES, TimelineEvent } from '@shared/api'
import { TYPE_META, typeMeta } from '@renderer/lib/entityTypes'
import { spanLabel } from '@renderer/lib/dateSpan'
import { docKind, fmtDate, fmtNum, plural } from '@renderer/lib/format'
import { startJob } from '@renderer/lib/jobs'
import { errorMessage, useRpc } from '@renderer/lib/rpc'
import { navigate, toast, useApp, useVault } from '@renderer/lib/store'
// The source links share `.ent-src` with the entity page; without this the Timeline opened
// first in a session showed them unstyled.
import '../entities/entities.css'
import './timeline.css'

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

type Item =
  | { k: 'year'; year: string; count: number }
  | { k: 'month'; label: string }
  | { k: 'event'; ev: TimelineEvent }
  | { k: 'fold'; id: string; count: number; open: boolean; none: boolean; years?: string[]; span?: string }

type Detail = 'all' | 'key'

const yearOf = (d: string) => (/^\d{4}/.test(d) ? d.slice(0, 4) : '')
const monthOf = (d: string) => {
  const m = /^\d{4}-(\d{2})/.exec(d)
  return m ? Number(m[1]) : 0
}
function groupBy<K>(evs: TimelineEvent[], key: (ev: TimelineEvent) => K): Map<K, TimelineEvent[]> {
  const out = new Map<K, TimelineEvent[]>()
  for (const ev of evs) {
    const list = out.get(key(ev))
    if (list) list.push(ev)
    else out.set(key(ev), [ev])
  }
  return out
}
const precisionOf = (ev: TimelineEvent) => ev.precision ?? (/^\d{4}-\d{2}-\d{2}/.test(ev.date) ? 'day' : /^\d{4}-\d{2}$/.test(ev.date) ? 'month' : /^\d{4}$/.test(ev.date) ? 'year' : 'day')

export default function TimelineView() {
  const vault = useVault()
  const route = useApp((s) => s.route)
  const q = useRpc('vault.timeline', { vault })
  const [entity, setEntity] = useState<string | null>(route.view === 'timeline' ? route.entity ?? null : null)
  const [type, setType] = useState('')
  const [text, setText] = useState('')
  const dt = useDebounced(text, 150).trim().toLowerCase()
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  // Opens on the key events (D497), or on what the reporter last chose; on everything for one
  // entity, whose own events are what was asked for.
  const [chosen, setChosen] = useState<Detail | null>(null)
  const [saved, setSaved] = useState<Detail>('key')
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set())
  const [pickOpen, setPickOpen] = useState(false)
  const [rebuildOpen, setRebuildOpen] = useState(false)
  const scroller = useRef<HTMLDivElement>(null)
  const [currentYear, setCurrentYear] = useState('')
  const [scrolled, setScrolled] = useState(false)

  useEffect(() => {
    if (route.view === 'timeline') setEntity(route.entity ?? null)
  }, [route])

  useEffect(() => {
    window.watchdog.prefs.get<Detail>('timelineDetail').then((v) => (v === 'all' || v === 'key') && setSaved(v)).catch(() => undefined)
  }, [])

  const events = useMemo(() => q.data?.events ?? [], [q.data])
  const hasKey = useMemo(() => events.some((e) => e.key), [events])
  const detail: Detail = chosen ?? (entity || !hasKey ? 'all' : saved)

  // Entities that appear on the timeline, for the picker.
  const people = useMemo(() => {
    const m = new Map<string, { id: string; name: string; type: string; n: number }>()
    for (const ev of events) for (const e of ev.entities) {
      const x = m.get(e.id)
      if (x) x.n++
      else m.set(e.id, { id: e.id, name: e.name, type: e.type, n: 1 })
    }
    return [...m.values()].sort((a, b) => b.n - a.n || a.name.localeCompare(b.name))
  }, [events])
  const picked = entity ? people.find((p) => p.id === entity) ?? { id: entity, name: entity, type: 'person', n: 0 } : null

  const base = useMemo(
    () =>
      events.filter((ev) => {
        if (entity && !ev.entities.some((e) => e.id === entity)) return false
        if (type && !ev.entities.some((e) => e.type === type)) return false
        if (dt && !(ev.text.toLowerCase().includes(dt) || ev.entities.some((e) => e.name.toLowerCase().includes(dt)) || (ev.filename ?? '').toLowerCase().includes(dt))) return false
        return true
      }),
    [events, entity, type, dt]
  )
  const filtered = useMemo(
    () =>
      base.filter((ev) => {
        const y = yearOf(ev.date)
        if (!y) return !from && !to
        return (!from || y >= from) && (!to || y <= to)
      }),
    [base, from, to]
  )

  const years = useMemo(() => {
    const ys = base.map((e) => yearOf(e.date)).filter(Boolean).map(Number)
    if (!ys.length) return []
    const lo = Math.min(...ys), hi = Math.max(...ys)
    const counts = new Map<number, number>()
    for (const y of ys) counts.set(y, (counts.get(y) ?? 0) + 1)
    const out: { year: string; n: number }[] = []
    for (let y = lo; y <= hi; y++) out.push({ year: String(y), n: counts.get(y) ?? 0 })
    return out
  }, [base])
  const allYears = useMemo(() => {
    const ys = events.map((e) => yearOf(e.date)).filter(Boolean)
    return [...new Set(ys)].sort()
  }, [events])

  const keyCount = useMemo(() => filtered.filter((e) => e.key).length, [filtered])

  // Years, then months, then events. With Key events chosen, a month's other events are folded
  // into one line that opens them in place, and so are the years without a key event.
  const items = useMemo(() => {
    const out: Item[] = []
    const byYear = groupBy(filtered, (ev) => yearOf(ev.date))
    const fold = (id: string, evs: TimelineEvent[], none: boolean) => {
      out.push({ k: 'fold', id, count: evs.length, open: opened.has(id), none })
      return opened.has(id)
    }
    // Neighbouring years with no key event share one line, so the page opens on what matters.
    const quiet = (evs: TimelineEvent[]) => detail === 'key' && !evs.some((e) => e.key)
    const all = [...byYear]
    const openRun = new Set<string>()
    for (let i = 0; i < all.length; i++) {
      const [y, evs] = all[i]
      if (quiet(evs) && !openRun.has(y)) {
        const run = [all[i]]
        while (y && i + run.length < all.length && all[i + run.length][0] && quiet(all[i + run.length][1])) run.push(all[i + run.length])
        const last = run[run.length - 1][0]
        out.push({ k: 'fold', id: y, count: run.reduce((n, [, e]) => n + e.length, 0), open: opened.has(y), none: true, years: run.map(([r]) => r), span: !y ? 'Undated' : last === y ? y : `${y} to ${last}` })
        if (!opened.has(y)) {
          i += run.length - 1
          continue
        }
        for (const [r] of run) openRun.add(r)
      }
      out.push({ k: 'year', year: y || 'Undated', count: evs.length })
      const folding = detail === 'key' && evs.some((e) => e.key)
      for (const [m, month] of groupBy(evs, (ev) => monthOf(ev.date))) {
        if (m > 0) out.push({ k: 'month', label: MONTHS[m - 1] })
        const rest = folding ? month.filter((e) => !e.key) : []
        const id = `${y}-${m}`
        // Opened, a month reads in date order again, with the line that closes it at the end.
        const shown = opened.has(id) || !folding ? month : month.filter((e) => e.key)
        for (const ev of shown) out.push({ k: 'event', ev })
        if (rest.length) fold(id, rest, shown.length === 0)
      }
    }
    return out
  }, [filtered, detail, opened])

  const yearIndex = useMemo(() => {
    const m = new Map<string, number>()
    items.forEach((it, i) => {
      if (it.k === 'year') m.set(it.year, i)
      else if (it.k === 'fold' && !it.open) it.years?.forEach((y) => m.set(y, i))
    })
    return m
  }, [items])

  const virt = useVirtualizer({
    count: items.length,
    getScrollElement: () => scroller.current,
    estimateSize: (i) => (items[i].k === 'year' ? 76 : items[i].k === 'month' || items[i].k === 'fold' ? 40 : 96),
    overscan: 8
  })

  // Track the year at the top of the viewport.
  const vis = virt.getVirtualItems()
  const firstIdx = vis[0]?.index ?? 0
  useEffect(() => {
    for (let i = firstIdx; i >= 0; i--) {
      const it = items[i]
      if (it?.k === 'year') return setCurrentYear(it.year)
      if (it?.k === 'fold' && it.years) return setCurrentYear(it.years[0] || 'Undated')
      if (it?.k === 'event') {
        const y = yearOf(it.ev.date)
        if (y) return setCurrentYear(y)
      }
    }
    setCurrentYear('')
  }, [firstIdx, items])

  useEffect(() => {
    scroller.current?.scrollTo({ top: 0 })
  }, [entity, type, dt, from, to, detail])

  const jump = (year: string) => {
    let y = Number(year)
    // The nearest year with events, if this one is empty after filtering.
    for (let d = 0; d < 80; d++) {
      for (const c of [y + d, y - d]) {
        const i = yearIndex.get(String(c))
        if (i !== undefined) return virt.scrollToIndex(i, { align: 'start' })
      }
    }
  }

  const maxN = Math.max(1, ...years.map((y) => y.n))
  const filtering = !!(entity || type || dt || from || to)
  const toggle = (id: string) => setOpened((s) => { const n = new Set(s); if (!n.delete(id)) n.add(id); return n })
  const pickDetail = (d: Detail) => {
    setChosen(d)
    setOpened(new Set())
    if (!entity) {
      setSaved(d)
      void window.watchdog.prefs.set('timelineDetail', d)
    }
  }
  const clear = () => { setEntity(null); setType(''); setText(''); setFrom(''); setTo(''); if (route.view === 'timeline' && route.entity) navigate({ view: 'timeline' }, { replace: true }) }

  return (
    <div className="tl-shell">
      <div className="tl-top">
        <div className="tl-title-row">
          <div style={{ flex: 1 }}>
            <h1 className="page-title">Timeline</h1>
            <div className="page-sub">
              {q.isLoading ? 'Loading…' : detail === 'key' ? `${plural(keyCount, 'key event')} of ${fmtNum(filtered.length)}` : filtered.length === events.length ? `${plural(events.length, 'dated event')} across the investigation` : `${fmtNum(filtered.length)} of ${plural(events.length, 'event')}`}
            </div>
          </div>
          <Dropdown align="right" trigger={(open) => <Button variant="ghost" icon={MoreHorizontal} tip="More" onClick={open} />} items={[{ label: 'Rebuild timeline…', icon: RefreshCw, onClick: () => setRebuildOpen(true) }]} />
        </div>

        <div className="tl-filters">
          <div className="tl-pick">
            <Button icon={Users} onClick={() => setPickOpen((o) => !o)} iconRight={undefined}>
              {picked ? picked.name : 'Any entity'}
            </Button>
            {picked && <Button variant="ghost" size="sm" icon={X} tip="Clear entity" onClick={() => { setEntity(null); if (route.view === 'timeline' && route.entity) navigate({ view: 'timeline' }, { replace: true }) }} style={{ marginLeft: 4 }} />}
            {pickOpen && <EntityPicker people={people} onClose={() => setPickOpen(false)} onPick={(id) => { setEntity(id); setPickOpen(false) }} />}
          </div>
          <select className="select" value={type} onChange={(e) => setType(e.target.value)} aria-label="Entity type">
            <option value="">Any type</option>
            {ENTITY_TYPES.map((t) => <option key={t} value={t}>{TYPE_META[t].plural}</option>)}
          </select>
          <div className="input-group">
            <Search />
            <input className="input" placeholder="Search events" value={text} onChange={(e) => setText(e.target.value)} aria-label="Search events" />
          </div>
          <select className="select" value={from} onChange={(e) => setFrom(e.target.value)} aria-label="From year" style={{ minWidth: 100 }}>
            <option value="">From</option>
            {allYears.map((y) => <option key={y}>{y}</option>)}
          </select>
          <select className="select" value={to} onChange={(e) => setTo(e.target.value)} aria-label="To year" style={{ minWidth: 100 }}>
            <option value="">To</option>
            {allYears.map((y) => <option key={y}>{y}</option>)}
          </select>
          <Segmented<Detail>
            value={detail}
            onChange={pickDetail}
            options={[
              { value: 'key', label: 'Key events', tip: 'Events a briefing or a summary cites, that match your watchlist, or that rest on a fact you verified' },
              { value: 'all', label: 'Everything' }
            ]}
          />
          {filtering && <Button variant="ghost" size="sm" onClick={clear}>Clear filters</Button>}
        </div>

        {years.length > 1 && (
          <div className="tl-density" role="group" aria-label="Events per year">
            {years.map((y, i) => (
              <button key={y.year} className="tl-bar" data-current={y.year === currentYear} data-empty={y.n === 0} onClick={() => jump(y.year)} data-tip={`${y.year}: ${plural(y.n, 'event')}`} aria-label={`${y.year}, ${plural(y.n, 'event')}`}>
                <i style={{ height: `${y.n ? 10 + (y.n / maxN) * 90 : 3}%` }} />
                {(years.length <= 14 || i % Math.ceil(years.length / 12) === 0) && <span className="lbl">{years.length > 24 ? `’${y.year.slice(2)}` : y.year}</span>}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="tl-scroll" ref={scroller} onScroll={(e) => setScrolled((e.target as HTMLElement).scrollTop > 90)} style={years.length > 1 ? undefined : { marginTop: 18 }}>
        {q.isLoading ? (
          <div className="tl-inner" style={{ padding: '30px 36px', display: 'flex', flexDirection: 'column', gap: 16 }}>
            {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} h={72} style={{ marginLeft: 126, width: 'calc(100% - 126px)' }} />)}
          </div>
        ) : q.isError ? (
          <div className="tl-inner" style={{ padding: 36 }}><ErrorNote error={q.error} retry={() => void q.refetch()} /></div>
        ) : events.length === 0 ? (
          <Empty icon={CalendarClock} title="No dated events yet" action={<AddDocumentsButton />}>
            Events are dated facts that the pipeline pulls from your documents, such as filings, meetings and payments. They appear here once documents have been read.
          </Empty>
        ) : filtered.length === 0 ? (
          <Empty icon={Search} title="No events match" action={<Button onClick={clear}>Clear filters</Button>}>
            Nothing on the timeline fits these filters.
          </Empty>
        ) : (
          <>
            {currentYear && scrolled && (
              <div className="tl-sticky"><div className="tl-sticky-year"><span>{currentYear}</span></div></div>
            )}
            <div className="tl-inner" style={{ height: virt.getTotalSize() }}>
              {vis.map((v) => {
                const it = items[v.index]
                return (
                  <div key={v.key} data-index={v.index} ref={virt.measureElement} className="tl-row" style={{ top: 0, transform: `translateY(${v.start}px)` }}>
                    {it.k === 'year' ? (
                      <div className="tl-year">{it.year}<small>{plural(it.count, 'event')}</small></div>
                    ) : it.k === 'month' ? (
                      <div className="tl-month">{it.label}</div>
                    ) : it.k === 'fold' ? (
                      <button className="tl-fold" aria-expanded={it.open} onClick={() => toggle(it.id)}>
                        {it.open ? <ChevronDown /> : <ChevronRight />}
                        {it.span && it.open ? `Hide ${it.span}` : it.span ? `${it.span}: ${plural(it.count, 'event')}, ${it.count === 1 ? 'not a key one' : 'none of them key'}` : it.open ? `Hide ${plural(it.count, 'other event')}` : it.none ? (it.count === 1 ? '1 event, not a key one' : `${fmtNum(it.count)} events, none of them key`) : `${plural(it.count, 'more event')}`}
                      </button>
                    ) : (
                      <EventRow ev={it.ev} />
                    )}
                  </div>
                )
              })}
            </div>
          </>
        )}
      </div>

      <Modal
        open={rebuildOpen}
        onClose={() => setRebuildOpen(false)}
        title="Rebuild timeline"
        sub="Writes the timeline page again from the saved events."
        footer={
          <>
            <Button onClick={() => setRebuildOpen(false)}>Cancel</Button>
            <Button variant="primary" icon={RefreshCw} onClick={() => { setRebuildOpen(false); void startJob('rebuild-timeline', {}, 'Rebuilding the timeline').catch((e) => toast({ kind: 'error', title: 'Could not start the rebuild', body: errorMessage(e) })) }}>Rebuild</Button>
          </>
        }
      >
        <p style={{ margin: 0, lineHeight: 1.55, color: 'var(--text-2)' }}>
          Watchdog writes the timeline page that Ask Claude reads again from the saved events. It makes no model call and costs nothing. Use it if that page was deleted or edited by mistake; nothing is lost, because the events themselves are stored separately. This screen reads the events directly and does not change.
        </p>
      </Modal>
    </div>
  )
}

function EventRow({ ev }: { ev: TimelineEvent }) {
  const p = precisionOf(ev)
  const first = ev.entities[0]
  const when = ev.end ? spanLabel(ev.date, ev.end) : p === 'day' ? fmtDate(ev.date).replace(/,?\s*\d{4}$/, '') : p === 'month' ? MONTHS[monthOf(ev.date) - 1]?.slice(0, 3) ?? fmtDate(ev.date) : yearOf(ev.date) || ev.date
  const note = ev.end ? 'range' : p === 'month' ? 'month only' : p === 'year' ? 'year only' : null
  return (
    <>
      <div className="tl-date">
        {when}
        {note && <small>{note}</small>}
        {ev.date_inferred && <small title={ev.date_text ? `Printed as “${ev.date_text}”` : undefined}>date inferred</small>}
      </div>
      <div className="tl-dot" style={{ '--dot': first ? typeMeta(first.type).color : 'var(--text-3)' } as CSSProperties} />
      <div className="tl-card">
        <div className="tl-text selectable">{ev.text}</div>
        {(ev.entities.length > 0 || ev.sha || ev.disputed || !!ev.warnings?.length) && (
          <div className="tl-meta">
            {ev.disputed && <DisputedBadge />}
            {ev.warnings?.map((w) => (
              <Badge key={w} tone={w === 'inferred' ? 'info' : 'warning'} icon={w === 'inferred' ? Info : AlertTriangle} tip={w === 'inferred' ? 'Reasoned from the document, not stated in it. Verify before relying on it.' : w}>
                {w === 'inferred' ? 'inferred' : 'check'}
              </Badge>
            ))}
            {ev.entities.slice(0, 5).map((e) => <EntityChip key={e.id} id={e.id} name={e.name} type={e.type} />)}
            {ev.entities.length > 5 && <span className="faint" style={{ fontSize: 'var(--fs-xs)' }}>+{ev.entities.length - 5}</span>}
            {ev.sha && ev.filename && (
              <button className="ent-src" onClick={() => navigate({ view: 'document', sha: ev.sha!, page: ev.page ?? undefined })} title="Open the source document">
                <FileText />
                <span className="truncate">{ev.document_type ? `${docKind(ev.document_type)}: ` : ''}{ev.filename}{ev.page ? ` · p. ${ev.page}` : ''}</span>
              </button>
            )}
          </div>
        )}
      </div>
    </>
  )
}

function EntityPicker({ people, onPick, onClose }: { people: { id: string; name: string; type: string; n: number }[]; onPick: (id: string) => void; onClose: () => void }) {
  const [s, setS] = useState('')
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const away = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) onClose() }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    setTimeout(() => window.addEventListener('mousedown', away))
    window.addEventListener('keydown', esc)
    return () => { window.removeEventListener('mousedown', away); window.removeEventListener('keydown', esc) }
  }, [onClose])
  const list = people.filter((p) => !s || p.name.toLowerCase().includes(s.toLowerCase())).slice(0, 60)
  return (
    <div className="tl-pick-menu" ref={ref}>
      <div className="input-group"><Search /><input className="input" autoFocus placeholder="Find an entity" value={s} onChange={(e) => setS(e.target.value)} /></div>
      <div className="tl-pick-list">
        {list.map((p) => (
          <button key={p.id} className="tl-pick-item" onClick={() => onPick(p.id)}>
            <EntityAvatar type={p.type} size={20} />
            <span className="truncate">{p.name}</span>
            <span className="n">{p.n}</span>
          </button>
        ))}
        {list.length === 0 && <div className="faint" style={{ padding: 10 }}>No entity matches.</div>}
      </div>
    </div>
  )
}
