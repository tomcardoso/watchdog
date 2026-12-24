// Review: Worth your time, the short list (D492); Requests, the records to ask for; and All open
// items, everything else in one list with a filter for each kind (D525). What has been handled and
// the verification ledger sit in the header. Built for triage by keyboard: J/K to move, H to mark
// handled, O to open, U to undo. Requests, possible duplicates and possible same entities are
// tables worked in bulk, in TidyTab.tsx (D328).

import {
  Archive,
  ArrowUpRight,
  Bell,
  Check,
  CheckCheck,
  CheckCircle2,
  Copy,
  FileQuestion,
  GitCompare,
  GitMerge,
  Lightbulb,
  FilePen,
  ListChecks,
  ListTree,
  MessageCircle,
  ScanSearch,
  ShieldCheck,
  Swords,
  Undo2,
  X
} from 'lucide-react'
import { Fragment, ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { DocumentRequest, ReviewItem, ReviewKind, StartHereItem } from '@shared/api'
import { Button, Empty, ErrorNote, Kbd, Segmented, Skeleton, Tabs, cx } from '@renderer/components/ui'
import { Markdown, useOpenWikilink } from '@renderer/components/Markdown'
import { call, errorMessage, invalidate, useRpc } from '@renderer/lib/rpc'
import { navigate, toast, useApp, useVault } from '@renderer/lib/store'
import { fmtRelative, plural } from '@renderer/lib/format'
import { StartHereList, WORTH_LABEL } from '@renderer/components/StartHere'
import { SetAsideTab } from './SetAsideTab'
import { VerificationTab } from './VerificationTab'
import { Key, TidyTab, copyLeads, leadPrompt, requestPrompt, type TidyKind } from './TidyTab'
import { focusRow, inList, rowKey, useRowFocus } from './rowKeys'
import '../documents/documents.css'
import './review.css'

type Tab = ReviewKind | 'handled' | 'requests' | 'verification' | 'worth' | 'open' | 'aside'
type QueueKind = ReviewKind | 'requests' | 'worth' | 'open' | 'aside'

// The queues are tabs; these views about the queues sit apart, in the page header, so the
// tab row stays short enough to read at a glance (it still wraps on a narrow window).
const TOOLS: { value: Tab; label: string; icon: typeof Swords; tip: string }[] = [
  { value: 'verification', label: 'Verification', icon: ShieldCheck, tip: 'Every fact, and whether you have checked it against its source' },
  { value: 'handled', label: 'Handled', icon: CheckCheck, tip: 'Items you have already dealt with' }
]

// The short list, the records to ask for, and everything else: `open` shows every kind together, and
// the others are its filters.
type Group = 'worth' | 'requests' | 'open'
const OPEN_KINDS: ReviewKind[] = ['contradictions', 'leads', 'merges', 'duplicates', 'alerts']
const GROUPS: Record<Group, QueueKind[]> = {
  worth: ['worth'],
  requests: ['requests'],
  open: ['open', ...OPEN_KINDS, 'aside']
}
/** The kinds answered on their own list, side by side: “handled” would say too little about them. */
const DECIDED: (ReviewKind | 'notes')[] = ['merges', 'duplicates']
const groupOf = (t: Tab): Group | null => (Object.keys(GROUPS) as Group[]).find((g) => (GROUPS[g] as Tab[]).includes(t)) ?? null

const KIND_META: Record<QueueKind, { label: string; icon: typeof Swords; blurb: ReactNode; empty: string }> = {
  worth: {
    label: 'Worth your time',
    icon: ListChecks,
    blurb: 'The few open items that could change what you believe or what you do next. The AI model picks them after each batch, and an item stays here until you mark it handled or take it off.',
    empty: 'Nothing open looks likely to change what you believe or do next. Everything else is under All open items, and you can put a contradiction, an inferred link or a request on this list yourself.'
  },
  open: {
    label: 'All open items',
    icon: ListTree,
    blurb: 'Everything else Watchdog flagged, in one list. None of it has to be cleared. Filter it by kind when you are looking for something.',
    empty: 'Nothing else is open. New documents may add items.'
  },
  aside: {
    label: 'Set aside',
    icon: Archive,
    blurb: '',
    empty: ''
  },
  contradictions: {
    label: 'Contradictions',
    icon: Swords,
    blurb: 'Two documents, or two places in one, that say different things about the same entity. Open the note to read both claims side by side. Handle it once you have decided which source to trust or have noted the conflict.',
    empty: 'No open contradictions. That does not mean the records agree: the AI model finds some conflicts and misses others.'
  },
  leads: {
    label: 'Inferred links',
    icon: Lightbulb,
    blurb: 'Relationships the model inferred rather than read in a document. Each is a suggestion, not a finding: open the entity, read the documents it cites and decide whether the link holds.',
    empty: 'No inferred links are waiting.'
  },
  alerts: {
    label: 'Alerts',
    icon: Bell,
    blurb: 'Alerts: documents where a term from your watchlist appeared. Each hit names the document, the page and the surrounding words.',
    empty: 'No open alerts. Add terms under Watchlist, at the top right; every batch of new documents is scanned for them.'
  },
  duplicates: {
    label: 'Possible duplicates',
    icon: GitCompare,
    blurb: 'Documents the pipeline judged to be near-copies of an earlier one, one row each. Tick the ones you have checked and say whether they are copies of the same record or different documents.',
    empty: 'No possible duplicate documents are waiting.'
  },
  merges: {
    label: 'Possible same entities',
    icon: GitMerge,
    blurb: 'Pairs of records that may be the same person, organization or place, which Watchdog was not sure enough to merge: one name is an initialled or shortened form of the other, or the AI model compared their facts and was not confident. Tick the pairs that are one and merge them; tick the rest and mark them not the same, and they will never be merged automatically. Each merge can be undone under Recent merges.',
    empty: 'No possible same entities are waiting. Pairs appear here when two records share a name but nothing else ties them together.'
  },
  requests: {
    label: 'Document requests',
    icon: FileQuestion,
    blurb: 'Records the documents refer to but the investigation does not hold: what is missing, why it matters, and where it likely sits. Grouped by where they are likely held, so one request letter can cover several. Copy them into an email or a spreadsheet, and mark them handled once filed or dropped.',
    empty: 'No open document requests.'
  }
}

const SHORT: Partial<Record<QueueKind, string>> = { open: 'All', duplicates: 'Duplicates', merges: 'Merges' }

export interface QItem extends Omit<ReviewItem, 'kind'> {
  /** `notes`: a document's reading notes, which are only ever on Worth your time (D517). */
  kind: ReviewKind | 'notes'
  request?: DocumentRequest
  /** On Worth your time: the item's own title, and why it is on the list (D492). */
  why?: string
}

// Every list an item can be on, in the order the tabs show them; `open` repeats its filters' items.
const QUEUE_ORDER: QueueKind[] = ['worth', 'requests', ...OPEN_KINDS, 'aside']

const nameFromTitle = (t: string) => t.split(' — ')[0].replace(/`/g, '')
const stripMd = (p: string) => p.replace(/\.md$/, '')
const TIDY: Tab[] = ['merges', 'duplicates', 'requests']

// ── triage state shared by the four queues and requests ─────────────────────────────────────
function useTriage(vault: string) {
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const [undoStack, setUndoStack] = useState<{ rids: string[]; label: string }[]>([])

  // Marks still being written. Undo waits for them: sent side by side, it could arrive first and
  // leave the item handled.
  const writing = useRef<Promise<unknown>>(Promise.resolve())

  // `verdict` is a possible duplicate's answer, recorded with its resolution (D328). `after` is a
  // card's closing animation; the mark can be undone from the start of it.
  const resolve = useCallback(
    (rids: string[], label: string, verdict?: 'copies' | 'different', after?: Promise<void>) => {
      setUndoStack((s) => [...s, { rids, label }])
      const write = async () => {
        await after
        setHidden((h) => new Set([...h, ...rids]))
        try {
          await call('review.resolve', verdict ? { vault, rids, label: verdict } : { vault, rids })
          invalidate('review.', 'vault.summary', 'vault.requests', 'vault.entity')
        } catch (e) {
          setHidden((h) => {
            const n = new Set(h)
            rids.forEach((r) => n.delete(r))
            return n
          })
          setUndoStack((s) => s.filter((x) => x.rids !== rids))
          toast({ kind: 'error', title: 'Could not mark handled', body: errorMessage(e) })
        }
      }
      const done = write()
      writing.current = Promise.all([writing.current, done])
      return done
    },
    [vault]
  )

  const undo = useCallback(async () => {
    const last = undoStack[undoStack.length - 1]
    if (!last) return null
    setUndoStack((s) => s.slice(0, -1))
    await writing.current
    try {
      await call('review.unresolve', { vault, rids: last.rids })
      setHidden((h) => {
        const n = new Set(h)
        last.rids.forEach((r) => n.delete(r))
        return n
      })
      invalidate('review.', 'vault.summary', 'vault.requests', 'vault.entity')
      return last
    } catch (e) {
      toast({ kind: 'error', title: 'Could not undo', body: errorMessage(e) })
      return null
    }
  }, [vault, undoStack])

  /** Put an item on Worth your time, or take it off or back from what was set aside (D492). */
  const place = useCallback(
    async (rids: string[], where: 'worth' | 'other') => {
      try {
        await call('review.place', { vault, rids, where })
        invalidate('review.', 'vault.summary', 'vault.requests')
        return true
      } catch (e) {
        toast({ kind: 'error', title: 'Could not move it', body: errorMessage(e) })
        return false
      }
    },
    [vault]
  )

  return { hidden, resolve, place, undo, lastUndo: undoStack[undoStack.length - 1] ?? null, canUndo: undoStack.length > 0 }
}
export type Triage = ReturnType<typeof useTriage>

// When Review was last opened, before this visit (D327). Recorded once per visit; a second call
// within a few seconds (React's development double mount) reuses the first answer.
const openedCache = new Map<string, { previous: string | null; at: number }>()
function useLastOpened(vault: string): string | null | undefined {
  const [since, setSince] = useState<string | null | undefined>(() => {
    const c = openedCache.get(vault)
    return c && Date.now() - c.at < 5_000 ? c.previous : undefined
  })
  useEffect(() => {
    if (!vault) return
    const c = openedCache.get(vault)
    if (c && Date.now() - c.at < 5_000) {
      setSince(c.previous)
      return
    }
    let live = true
    call('review.opened', { vault })
      .then((r) => {
        openedCache.set(vault, { previous: r.previous, at: Date.now() })
        if (live) setSince(r.previous)
        invalidate('vault.summary')
      })
      .catch(() => live && setSince(null))
    return () => {
      live = false
    }
  }, [vault])
  return since
}

export default function ReviewView() {
  const vault = useVault()
  const route = useApp((s) => s.route)
  const routeKind = route.view === 'review' ? route.kind : undefined
  const termFilter = route.view === 'review' && route.kind === 'alerts' ? route.filter : undefined
  const focusRid = route.view === 'review' ? route.focus : undefined
  const triage = useTriage(vault)
  const since = useLastOpened(vault)

  // Items that rest only on documents kept as background are set aside until asked for (D488).
  const [withBackground, setWithBackground] = useState(false)
  const items = useRpc('review.items', vault && since !== undefined ? { vault, since, include_background: withBackground } : null, { staleTime: 5_000 })
  const requests = useRpc('vault.requests', vault ? { vault, include_background: withBackground } : null, { staleTime: 5_000 })
  const setAside = items.data?.set_aside ?? 0

  const judged = !!items.data?.worth?.judged
  // Every open item once, in the one queue it belongs to: the list, what was set aside, or its kind.
  const queues = useMemo(() => {
    const q: Record<QueueKind, QItem[]> = { worth: [], open: [], contradictions: [], leads: [], alerts: [], requests: [], duplicates: [], merges: [], aside: [] }
    const all: { queue: QueueKind; item: QItem }[] = [
      ...(items.data?.items ?? []).map((i) => ({ queue: i.kind as QueueKind, item: i as QItem })),
      ...(requests.data?.open ?? []).map((r) => ({
        queue: 'requests' as QueueKind,
        item: {
          kind: 'leads' as ReviewKind,
          rid: r.rid,
          title: r.what,
          detail: [r.why, r.likely_source ? `Likely source: ${r.likely_source}` : ''].filter(Boolean) as string[],
          note: null,
          request: r,
          set_aside: r.set_aside
        }
      }))
    ]
    const byRid = new Map(all.map((x) => [x.item.rid, x.item]))
    const onList = new Set((items.data?.worth?.items ?? []).map((w) => w.rid))
    items.data?.worth?.items.forEach((w) => {
      const own: QItem | undefined = byRid.get(w.rid) ?? (w.kind === 'notes' ? { kind: 'notes', rid: w.rid, title: w.title, detail: [], note: w.note } : undefined)
      if (own) q.worth.push({ ...own, title: w.title, why: w.reason, new: w.new, detail: w.kind === 'notes' ? w.detail : [...(w.title !== own.title ? [own.title] : []), ...own.detail] })
    })
    all.forEach(({ queue, item }) => {
      if (onList.has(item.rid)) return
      q[item.set_aside ? 'aside' : queue].push(item)
    })
    q.open = OPEN_KINDS.flatMap((k) => q[k])
    return q
  }, [items.data, requests.data])
  const counts = useMemo(
    () => Object.fromEntries((Object.keys(queues) as QueueKind[]).map((k) => [k, queues[k].filter((i) => !triage.hidden.has(i.rid)).length])) as Record<QueueKind, number>,
    [queues, triage.hidden]
  )

  // Review opens on the list, which says so when it is empty; before the first sort it holds Start here.
  const defaultTab: Tab = 'worth'
  const [tab, setTab] = useState<Tab>(routeKind ?? defaultTab)
  useEffect(() => {
    if (routeKind) {
      setTab(routeKind)
    }
  }, [routeKind])

  const go = (t: Tab) => {
    setTab(t)
    navigate({ view: 'review', kind: t }, { replace: true })
  }

  const rest = counts.open + counts.requests
  const startHere = (items.data?.start_here ?? []).filter((i) => !(i.rids?.length ? i.rids : [i.rid]).every((r) => triage.hidden.has(r)))
  const [focusReq, setFocusReq] = useState<{ rid: string; n: number } | null>(focusRid ? { rid: focusRid, n: 0 } : null)
  useEffect(() => {
    if (focusRid) setFocusReq((f) => ({ rid: focusRid, n: (f?.n ?? 0) + 1 }))
  }, [focusRid])
  // A link to an item opens the queue that holds it now: it may be on the list, or set aside.
  const holder = focusRid ? QUEUE_ORDER.find((k) => queues[k].some((i) => i.rid === focusRid)) : undefined
  useEffect(() => {
    if (holder) setTab(holder)
  }, [holder, focusRid])
  const pick = (it: StartHereItem) => {
    setTab(it.kind)
    setFocusReq((f) => ({ rid: it.rid, n: (f?.n ?? 0) + 1 }))
    // A watchlist term's item opens Alerts showing that term's hits (D328).
    navigate(it.kind === 'alerts' && it.term ? { view: 'review', kind: 'alerts', filter: it.term } : { view: 'review', kind: it.kind }, { replace: true })
  }
  const group = groupOf(tab)
  /** One item on the list of its own kind, where it is compared and answered. */
  const decide = (it: QItem) => {
    if (it.kind === 'notes') return
    go(it.kind)
    setFocusReq((f) => ({ rid: it.rid, n: (f?.n ?? 0) + 1 }))
  }

  return (
    <div className="page">
      <div className="page-inner rv">
        <div className="page-header" style={{ marginBottom: 14 }}>
          <div className="grow">
            <h1 className="page-title">Review</h1>
            <div className="page-sub">
              {!items.data
                ? 'Loading what is waiting on you…'
                : judged
                  ? counts.worth
                    ? `${counts.worth === 1 ? '1 item is' : `${plural(counts.worth, 'item')} are`} worth your time. The rest can wait.`
                    : rest
                      ? 'Nothing is on your list. The rest can wait.'
                      : 'Nothing is waiting on you.'
                  : rest
                    ? `${plural(rest, 'item')} open.`
                    : 'Nothing is waiting on you.'}
              {setAside > 0 && (
                <>
                  {' '}
                  {withBackground ? `${plural(setAside, 'item')} from background documents ${setAside === 1 ? 'is' : 'are'} shown too.` : `${plural(setAside, 'item')} ${setAside === 1 ? 'rests' : 'rest'} only on background documents.`}{' '}
                  <button className="linklike" onClick={() => setWithBackground(!withBackground)}>
                    {withBackground ? 'Hide them' : 'Show them'}
                  </button>
                </>
              )}
            </div>
          </div>
          <div className="rv-tools" role="group" aria-label="Review tools">
            {TOOLS.map((t) => (
              <button key={t.value} type="button" aria-pressed={tab === t.value} onClick={() => go(t.value)} data-tip={t.tip} data-tip-pos="bottom">
                <t.icon />
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <Tabs<Group | 'none'>
          value={group ?? 'none'}
          onChange={(g) => g !== 'none' && go(g)}
          wrap
          tabs={[
            { value: 'worth', label: judged || !items.data ? 'Worth your time' : 'Start here', icon: ListChecks, count: judged ? counts.worth : startHere.length },
            { value: 'requests', label: 'Requests', icon: FileQuestion, count: counts.requests },
            { value: 'open', label: 'All open items', icon: ListTree, count: counts.open }
          ]}
        />
        {group === 'open' && (
          <div className="rv-kinds">
            <Segmented<QueueKind>
              value={tab as QueueKind}
              onChange={go}
              options={GROUPS[group].map((k) => ({
                value: k,
                icon: KIND_META[k].icon,
                label: (
                  <>
                    {SHORT[k] ?? KIND_META[k].label}
                    {k !== 'open' && counts[k] > 0 && <span className="rv-kind-n tnum">{counts[k]}</span>}
                  </>
                )
              }))}
            />
          </div>
        )}

        {tab === 'verification' ? (
          <VerificationTab />
        ) : tab === 'handled' ? (
          <HandledTab vault={vault} />
        ) : tab === 'worth' && items.data && !judged ? (
          <NotSorted items={startHere} onPick={pick} />
        ) : tab === 'aside' ? (
          <SetAsideTab
            items={queues.aside.filter((i) => !triage.hidden.has(i.rid))}
            loading={items.isLoading || requests.isLoading}
            error={items.error ?? requests.error}
            retry={() => { void items.refetch(); void requests.refetch() }}
            onBack={(rid) => triage.place([rid], 'other')}
            onHandle={(rid) => void triage.resolve([rid], 'handled')}
          />
        ) : (
          <>
            {tab === 'alerts' && (
              <div className="rv-watch-filter">
                <span>
                  {termFilter ? <>Showing hits for <code>{termFilter}</code></> : 'Matches for the terms on your watchlist.'}
                </span>
                <span className="spacer" />
                {termFilter && (
                  <Button size="sm" onClick={() => navigate({ view: 'review', kind: 'alerts' }, { replace: true })}>
                    Show all hits
                  </Button>
                )}
                <Button size="sm" variant="ghost" icon={ScanSearch} onClick={() => navigate({ view: 'watchlist' })}>
                  Edit watchlist
                </Button>
              </div>
            )}
          {TIDY.includes(tab) ? (
            <TidyTab
              key={tab}
              kind={tab as TidyKind}
              blurb={KIND_META[tab as TidyKind].blurb}
              empty={KIND_META[tab as TidyKind].empty}
              focusRequest={focusReq}
              triage={triage}
              groups={requests.data?.groups}
              loading={tab === 'requests' ? requests.isLoading : items.isLoading}
              error={tab === 'requests' ? requests.error : items.error}
              retry={() => void (tab === 'requests' ? requests.refetch() : items.refetch())}
              onEmpty={<GoNext kind={tab as QueueKind} counts={counts} go={go} />}
              items={queues[tab as TidyKind]}
            />
          ) : (
            <QueueTab
              key={tab}
              kind={tab as QueueKind}
              focusRequest={focusReq}
              triage={triage}
              counts={counts}
              go={go}
              onDecide={decide}
              loading={items.isLoading || (tab === 'worth' && requests.isLoading)}
              error={items.error ?? (tab === 'worth' ? requests.error : null)}
              retry={() => void items.refetch()}
              items={queues[tab as QueueKind].filter((i) => tab !== 'alerts' || !termFilter || i.term === termFilter)}
            />
          )}
          </>
        )}
      </div>
    </div>
  )
}

// ── queue ────────────────────────────────────────────────────────────────────────────────────
/** What the first tab holds until a run has sorted Review (D492): the ranked Start here slice. */
function NotSorted({ items, onPick }: { items: StartHereItem[]; onPick: (it: StartHereItem) => void }) {
  return (
    <div className="rv-queue">
      <div className="rv-blurb">
        <ListChecks />
        <p>
          The next batch you add will pick the items worth your time and list them here. To have it done now, use Bring up to date under{' '}
          <button className="srch-link" onClick={() => navigate({ view: 'activity', tab: 'maintenance' })}>Maintenance</button>. Until then, these are ranked by your watchlist and the most connected entities.
        </p>
      </div>
      {items.length > 0 && (
        <section className="rv-start card">
          <StartHereList items={items} onPick={onPick} compact />
        </section>
      )}
    </div>
  )
}

function QueueTab({ kind, items, triage, counts, go, onDecide, loading, error, retry, focusRequest }: { kind: QueueKind; items: QItem[]; triage: Triage; counts: Record<QueueKind, number>; go: (t: Tab) => void; onDecide: (it: QItem) => void; loading: boolean; error: unknown; retry: () => void; focusRequest?: { rid: string; n: number } | null }) {
  const openLink = useOpenWikilink()
  const meta = KIND_META[kind]
  const visible = items.filter((i) => !triage.hidden.has(i.rid))
  const [focus, setFocus] = useState<string | null>(focusRequest?.rid ?? null)
  useEffect(() => {
    if (focusRequest) setFocus(focusRequest.rid)
  }, [focusRequest])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [leaving, setLeaving] = useState<Set<string>>(new Set())
  const [flash, setFlash] = useState<{ text: string; undo: boolean } | null>(null)
  const [handledHere, setHandledHere] = useState(0)
  const flashTimer = useRef<ReturnType<typeof setTimeout>>(undefined)

  const liveItems = visible.filter((i) => !leaving.has(i.rid))
  const selectable = liveItems.filter((i) => !DECIDED.includes(i.kind))
  const focusId = focus && visible.some((i) => i.rid === focus) ? focus : liveItems[0]?.rid ?? null
  const focusIdx = visible.findIndex((i) => i.rid === focusId)

  const say = (text: string, undo = false) => {
    setFlash({ text, undo })
    clearTimeout(flashTimer.current)
    flashTimer.current = setTimeout(() => setFlash(null), 6000)
  }
  useEffect(() => () => clearTimeout(flashTimer.current), [])

  const nextAfter = (rids: string[]) => {
    const gone = new Set(rids)
    const from = Math.max(0, visible.findIndex((i) => gone.has(i.rid)))
    return visible.slice(from).find((i) => !gone.has(i.rid) && !leaving.has(i.rid))?.rid ?? [...visible].slice(0, from).reverse().find((i) => !gone.has(i.rid) && !leaving.has(i.rid))?.rid ?? null
  }

  const handle = (rids: string[]) => {
    if (!rids.length) return
    const next = nextAfter(rids)
    setFocus(next)
    setSelected(new Set())
    setLeaving((l) => new Set([...l, ...rids]))
    setHandledHere((n) => n + rids.length)
    say(rids.length === 1 ? 'Marked handled' : `${plural(rids.length, 'item')} marked handled`, true)
    // Let the card finish collapsing, then drop it from the list and write the resolution.
    const closed = new Promise<void>((r) => setTimeout(r, 170))
    void triage.resolve(rids, kind, undefined, closed)
    void closed.then(() =>
      setLeaving((l) => {
        const n = new Set(l)
        rids.forEach((r) => n.delete(r))
        return n
      })
    )
  }

  const place = async (it: QItem) => {
    const off = kind === 'worth'
    setFocus(nextAfter([it.rid]))
    if (await triage.place([it.rid], off ? 'other' : 'worth'))
      say(it.kind === 'notes' ? 'Taken off the list. The notes stay on the document’s page.' : off ? `Taken off the list. It is still under ${it.request ? 'Requests' : 'All open items'}.` : 'Put on Worth your time')
  }

  const undo = async () => {
    const last = await triage.undo()
    if (last) {
      setFocus(last.rids[0])
      setHandledHere((n) => Math.max(0, n - last.rids.length))
      say('Brought back')
    }
  }

  const move = (d: number) => {
    const list = liveItems
    if (!list.length) return
    const i = Math.max(0, list.findIndex((x) => x.rid === focusId))
    setFocus(list[Math.min(list.length - 1, Math.max(0, i + d))].rid)
  }

  const openItem = (it: QItem | undefined) => {
    if (!it) return
    if (it.note) void openLink(stripMd(it.note))
    else if (it.kind === 'leads' && !it.request) toast({ kind: 'info', title: 'No note to open', body: 'This entity has no page yet. Ask Claude about it, or add more documents to profile it.' })
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const may = rowKey(e)
      if (!may) return
      const cur = liveItems.find((i) => i.rid === focusId)
      const k = e.key.toLowerCase()
      if (k === 'j' || e.key === 'ArrowDown') {
        e.preventDefault()
        if (!inList(e) && focusRow(focusId)) return
        move(1)
      } else if (k === 'k' || e.key === 'ArrowUp') {
        e.preventDefault()
        if (!inList(e) && focusRow(focusId)) return
        move(-1)
      } else if ((k === 'h' || k === 'e') && cur) {
        e.preventDefault()
        if (!selected.size && DECIDED.includes(cur.kind)) onDecide(cur)
        else handle(selected.size ? [...selected].filter((r) => liveItems.some((i) => i.rid === r)) : [cur.rid])
      } else if ((k === 'o' || e.key === 'Enter') && cur) {
        e.preventDefault()
        openItem(cur)
      } else if (k === 'x' && cur && !DECIDED.includes(cur.kind)) {
        e.preventDefault()
        setSelected((s) => {
          const n = new Set(s)
          n.has(cur.rid) ? n.delete(cur.rid) : n.add(cur.rid)
          return n
        })
      } else if (k === 'u') {
        e.preventDefault()
        void undo()
      } else if (k === 's' && cur) {
        e.preventDefault()
        move(1)
        say('Kept open')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  useRowFocus(focusId)

  return (
    <div className="rv-queue">
      <div className="rv-blurb">
        <meta.icon />
        <p>{meta.blurb}</p>
      </div>

      {kind === 'leads' && (
        <div className="rv-toolbar">
          <span className="spacer" />
          <Button
            size="sm"
            icon={Copy}
            disabled={!liveItems.length}
            tip="Copy as a table to paste into an email or a spreadsheet"
            onClick={() => void copyLeads(selected.size ? liveItems.filter((i) => selected.has(i.rid)) : liveItems)}
          >
            {selected.size ? `Copy ${selected.size} selected` : 'Copy links'}
          </Button>
        </div>
      )}

      {error ? (
        <ErrorNote error={error} retry={retry} />
      ) : loading ? (
        <div className="col" style={{ gap: 10 }}>
          {[0, 1, 2].map((i) => (
            <div key={i} className="rv-card" style={{ cursor: 'default' }}>
              <Skeleton w="55%" h={16} />
              <Skeleton h={12} style={{ marginTop: 10 }} />
              <Skeleton w="70%" h={12} style={{ marginTop: 6 }} />
            </div>
          ))}
        </div>
      ) : !visible.length ? (
        <Empty
          icon={CheckCircle2}
          title={handledHere ? `All clear — ${plural(handledHere, 'item')} handled` : 'Nothing to review here'}
          action={<GoNext kind={kind} counts={counts} go={go} />}
        >
          {handledHere ? 'Handled items are listed under Handled, where any of them can be brought back.' : meta.empty}
        </Empty>
      ) : (
        <div className="rv-list">
          {visible.map((it) => (
            <Card
              key={it.rid}
              item={it}
              kind={kind}
              focused={it.rid === focusId}
              selected={selected.has(it.rid)}
              leaving={leaving.has(it.rid)}
              onFocus={() => setFocus(it.rid)}
              onToggle={() =>
                setSelected((s) => {
                  const n = new Set(s)
                  n.has(it.rid) ? n.delete(it.rid) : n.add(it.rid)
                  return n
                })
              }
              onHandle={() => handle([it.rid])}
              onDecide={DECIDED.includes(it.kind) ? () => onDecide(it) : undefined}
              onKeep={() => {
                move(1)
                say('Kept open')
              }}
              onOpen={() => openItem(it)}
              onPlace={it.kind === 'alerts' || DECIDED.includes(it.kind) ? undefined : () => void place(it)}
            />
          ))}
        </div>
      )}

      {/* the legend doubles as the bulk bar and the undo snackbar */}
      <div className="rv-legend">
        {selected.size > 0 ? (
          <>
            <b className="tnum">{selected.size}</b>
            <span className="muted">selected</span>
            <Button size="sm" variant="primary" icon={Check} onClick={() => handle([...selected])}>
              {`Mark ${selected.size} handled`}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>
              Clear
            </Button>
            <span className="spacer" />
            <Button size="sm" variant="ghost" onClick={() => setSelected(new Set(selectable.map((i) => i.rid)))}>
              Select all {selectable.length}
            </Button>
          </>
        ) : flash ? (
          <>
            <CheckCircle2 className="rv-flash-icon" />
            <span>{flash.text}</span>
            {flash.undo && triage.canUndo && (
              <Button size="sm" variant="soft" icon={Undo2} onClick={() => void undo()}>
                Undo
              </Button>
            )}
          </>
        ) : (
          <>
            <Key k="J" k2="K" label="move" />
            <Key k="H" label="mark handled" />
            <Key k="O" label="open" />
            <Key k="S" label="keep open, next" />
            <Key k="X" label="select" />
            <Key k="U" label="undo" />
            <span className="spacer" />
            {visible.length > 1 && <span className="faint tnum">{Math.max(1, focusIdx + 1)} of {visible.length}</span>}
          </>
        )}
      </div>
    </div>
  )
}

/** The way on from an emptied queue: the first other queue with something in it. */
function GoNext({ kind, counts, go }: { kind: QueueKind; counts: Record<QueueKind, number>; go: (t: Tab) => void }) {
  const next = QUEUE_ORDER.find((k) => k !== kind && counts[k] > 0)
  if (!next || kind === 'worth' || kind === 'open') return null
  return (
    <Button variant="primary" iconRight={ArrowUpRight} onClick={() => go(next)}>
      Go to {KIND_META[next].label.toLowerCase()} ({counts[next]})
    </Button>
  )
}

function renderTitle(title: string): ReactNode {
  const dash = title.indexOf(' — ')
  const [head, tail] = dash > 0 ? [title.slice(0, dash), title.slice(dash + 3)] : [title, '']
  const bits = (s: string) =>
    s.split(/(`[^`]+`)/).map((p, i) => (p.startsWith('`') && p.endsWith('`') ? <mark key={i} className="rv-term">{p.slice(1, -1)}</mark> : <Fragment key={i}>{p}</Fragment>))
  return (
    <>
      <span className="rv-name">{bits(head)}</span>
      {tail && <span className="rv-tail"> — {bits(tail)}</span>}
    </>
  )
}

function Card({ item, kind, focused, selected, leaving, onFocus, onToggle, onHandle, onDecide, onKeep, onOpen, onPlace }: {
  item: QItem
  kind: QueueKind
  focused: boolean
  selected: boolean
  leaving: boolean
  onFocus: () => void
  onToggle: () => void
  onHandle: () => void
  /** For a pair to compare: opens it on its own list instead of marking it handled. */
  onDecide?: () => void
  onKeep: () => void
  onOpen: () => void
  onPlace?: () => void
}) {
  const openLink = useOpenWikilink()
  const listed = kind === 'worth'
  const showAsk = item.kind !== 'alerts' && !onDecide
  const cited = item.request?.cited_in ?? item.cited ?? []
  return (
    <div
      data-rid={item.rid}
      tabIndex={focused ? 0 : -1}
      className={cx('rv-card', focused && 'focused', selected && 'selected', leaving && 'leaving')}
      onMouseDown={onFocus}
    >
      <label className="rv-check" onClick={(e) => e.stopPropagation()} data-tip="Select (X)" data-tip-pos="right">
        <input type="checkbox" checked={selected} disabled={!!onDecide} onChange={onToggle} aria-label="Select" />
      </label>
      <div className="rv-body">
        <div className="rv-title">
          {item.new && <span className="rv-new" data-tip="Added by a batch since you last opened Review">New</span>}
          {listed ? <span className="rv-name">{item.title}</span> : renderTitle(item.title)}
        </div>
        {item.why && <div className="rv-why">{item.why}</div>}
        {item.detail.length > 0 && (!listed || focused) && (
          <div className={cx('rv-detail', !focused && 'clamped')}>
            {item.detail.length > 1 || /^\s*[-*]/.test(item.detail[0]) ? <Markdown compact text={item.detail.map((l) => (/^\s*([-*]|\d+\.)\s/.test(l) ? l : `- ${l}`)).join('\n')} /> : <Markdown compact text={item.detail[0]} />}
          </div>
        )}
        {kind === 'open' && item.kind !== 'notes' && <div className="faint rv-from">{ONE[item.kind]}</div>}
        {listed && !focused && <div className="faint rv-from">{item.request ? WORTH_LABEL.requests : WORTH_LABEL[item.kind as 'contradictions' | 'leads' | 'notes']}</div>}
        {cited.length > 0 && (!listed || focused) && (
          <div className="rv-cited">
            <span className="faint">{item.request ? 'Cited in' : 'Named in'}</span>
            {cited.slice(0, focused ? 12 : 3).map((c, ci) => {
              const o = c
              return (
                <button key={ci} className="rv-cite" onClick={() => (o.sha ? navigate({ view: 'document', sha: o.sha }) : o.note && void openLink(stripMd(o.note)))}>
                  {o.filename ?? o.note}
                </button>
              )
            })}
            {!focused && cited.length > 3 && <span className="faint">+{cited.length - 3}</span>}
          </div>
        )}
        {item.note && (!listed || focused) && (
          <button
            className="rv-notelink"
            onClick={(e) => {
              e.stopPropagation()
              onOpen()
            }}
          >
            <ArrowUpRight />
            {noteLabel(stripMd(item.note))}
          </button>
        )}
        {focused && (
          <div className="rv-actions">
            {onDecide ? (
              <Button size="sm" variant="primary" icon={GitCompare} onClick={onDecide}>
                Compare and decide <Kbd>H</Kbd>
              </Button>
            ) : (
              <Button size="sm" variant="primary" icon={Check} onClick={onHandle}>
                Mark handled <Kbd>H</Kbd>
              </Button>
            )}
            <Button size="sm" onClick={onKeep}>
              Keep open
            </Button>
            {onPlace && (
              <Button size="sm" icon={listed ? X : ListChecks} onClick={onPlace} tip={listed ? (item.kind === 'notes' ? 'Takes it off this list; the notes stay on the document’s page' : 'Takes it off this list and leaves it open') : 'Adds it to Worth your time, where it stays until you handle it'}>
                {listed ? 'Not worth my time' : 'Worth my time'}
              </Button>
            )}
            {item.note && (
              <Button size="sm" iconRight={ArrowUpRight} onClick={onOpen}>
                Open <Kbd>O</Kbd>
              </Button>
            )}
            {item.request && (
              <Button size="sm" icon={FilePen} onClick={() => navigate({ view: 'ask', prompt: requestPrompt([item.request!.what]) })}>
                Draft a request
              </Button>
            )}
            {showAsk && (
              <Button
                size="sm"
                variant="ghost"
                icon={MessageCircle}
                onClick={() =>
                  navigate({
                    view: 'ask',
                    prompt:
                      item.request
                        ? `This investigation does not hold this document: ${item.request.what}. What do the documents say about it, and who is likely to hold it?`
                        : item.kind === 'notes'
                        ? `Follow up this lead from the investigation's documents: ${item.title}. What do the documents say about it, and what would settle it?`
                        : item.kind === 'contradictions'
                        ? `Look into the contradiction recorded for ${nameFromTitle(listed ? item.detail[0] ?? item.title : item.title)}: ${(listed ? item.detail.slice(1) : item.detail).join('; ') || item.title}. Which documents say what, and which is more reliable?`
                        : leadPrompt(listed ? { ...item, title: item.detail[0] ?? item.title, detail: item.detail.slice(1) } : item)
                  })
                }
              >
                Ask Claude
              </Button>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

/** What one item in the mixed list is. */
const ONE: Record<ReviewKind, string> = { contradictions: 'Contradiction', leads: 'Inferred link', alerts: 'Alert', merges: 'Possible same entity', duplicates: 'Possible duplicate' }

// How an item was handled, when the label says more than "handled" (D328).
const HANDLED_AS: Record<string, string> = { copies: 'These are copies', different: 'Different documents' }

// ── handled ──────────────────────────────────────────────────────────────────────────────────
function HandledTab({ vault }: { vault: string }) {
  const q = useRpc('review.resolved', vault ? { vault } : null)
  const [busy, setBusy] = useState<string | null>(null)

  const bringBack = async (rid: string) => {
    setBusy(rid)
    try {
      await call('review.unresolve', { vault, rids: [rid] })
      invalidate('review.', 'vault.summary', 'vault.requests', 'vault.entity')
      toast({ kind: 'success', title: 'Brought back', body: 'It is open again in its queue.' })
    } catch (e) {
      toast({ kind: 'error', title: 'Could not bring it back', body: errorMessage(e) })
    } finally {
      setBusy(null)
    }
  }
  const groups = useMemo(() => {
    const g = new Map<string, NonNullable<typeof q.data>['items']>()
    q.data?.items.forEach((i) => g.set(i.kind, [...(g.get(i.kind) ?? []), i]))
    return [...g.entries()]
  }, [q.data])

  return (
    <div className="rv-queue">
      <div className="rv-blurb">
        <CheckCheck />
        <p>Everything you have acknowledged, newest first. Bring one back and it returns to its queue and to the next briefing.</p>
      </div>
      {q.error ? (
        <ErrorNote error={q.error} retry={() => void q.refetch()} />
      ) : q.isLoading ? (
        <Skeleton h={120} />
      ) : !q.data?.items.length ? (
        <Empty icon={CheckCheck} title="Nothing handled yet">
          Items you mark handled in the queues collect here.
        </Empty>
      ) : (
        groups.map(([kind, list]) => (
          <section key={kind} className="rv-hgroup">
            <div className="eyebrow">{KIND_META[kind as QueueKind]?.label ?? (kind === 'notes' ? 'Leads from documents' : 'Other')} · {list.length}</div>
            <div className="rv-hlist">
              {list.map((i) => (
                <div key={i.rid} className="rv-hrow">
                  <div className="grow">
                    <div className="truncate rv-hlabel">{i.rid}</div>
                    <div className="faint rv-hmeta">
                      {i.resolved_at ? fmtRelative(i.resolved_at) : 'Handled'}
                      {HANDLED_AS[i.label] ? ` · ${HANDLED_AS[i.label]}` : i.label ? ` · via ${i.label}` : ''}
                    </div>
                  </div>
                  <Button size="sm" icon={Undo2} loading={busy === i.rid} onClick={() => void bringBack(i.rid)}>
                    Bring back
                  </Button>
                </div>
              ))}
            </div>
          </section>
        ))
      )}
    </div>
  )
}

// ── watchlist ───────────────────────────────────────────────────────────────────────────────
/** A friendly label for the note an item links to, instead of its vault path. */
function noteLabel(path: string): string {
  if (path.startsWith('entities/')) return 'Open entity page'
  if (path.startsWith('documents/')) return 'Open document'
  if (path.startsWith('briefings/')) return 'Open briefing'
  return 'Open note'
}
