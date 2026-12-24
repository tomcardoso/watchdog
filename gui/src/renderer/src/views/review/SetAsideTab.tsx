// Set aside (D492): items the sorting pass took out of the queues because they are not news to the
// reporter, grouped by why. Nothing is deleted, and each one can be put back.

import { Archive, ArrowUpRight, Check, CheckCircle2, Undo2 } from 'lucide-react'
import { useState } from 'react'
import type { SetAside } from '@shared/api'
import { Button, Empty, ErrorNote, Skeleton } from '@renderer/components/ui'
import { Markdown, useOpenWikilink } from '@renderer/components/Markdown'
import { navigate } from '@renderer/lib/store'
import type { QItem } from './ReviewView'

const REASONS: { place: SetAside; label: string; what: string }[] = [
  { place: 'have', label: 'You may already have this', what: 'Document requests that look like something already in this investigation.' },
  { place: 'sides', label: 'What each side says', what: 'Two parties giving their own versions, as they do in a dispute. Neither document is wrong about what its author claims.' },
  { place: 'slip', label: 'Likely typos and reading errors', what: 'Small differences in a name, date or number that look like a slip in a document or in reading a scan.' },
  { place: 'repeat', label: 'Repeats', what: 'The same conflict, already listed under another person, company or place.' }
]

const FIRST = 8

export function SetAsideTab({ items, loading, error, retry, onBack, onHandle }: { items: QItem[]; loading: boolean; error: unknown; retry: () => void; onBack: (rid: string) => Promise<boolean>; onHandle: (rid: string) => void }) {
  const openLink = useOpenWikilink()
  const [busy, setBusy] = useState<string | null>(null)
  const [all, setAll] = useState<Set<SetAside>>(new Set())
  const back = async (rid: string) => {
    setBusy(rid)
    await onBack(rid)
    setBusy(null)
  }
  return (
    <div className="rv-queue">
      <div className="rv-blurb">
        <Archive />
        <p>What the AI model judged you don’t need to look at, and why. It can be wrong: put anything back and it returns to the open items and stays there.</p>
      </div>
      {error ? (
        <ErrorNote error={error} retry={retry} />
      ) : loading ? (
        <Skeleton h={120} />
      ) : !items.length ? (
        <Empty icon={CheckCircle2} title="Nothing set aside" />
      ) : (
        REASONS.map(({ place, label, what }) => {
          const list = items.filter((i) => i.set_aside === place)
          if (!list.length) return null
          const shown = all.has(place) ? list : list.slice(0, FIRST)
          return (
            <section key={place} className="rv-hgroup">
              <div className="eyebrow">{label} · {list.length}</div>
              <p className="faint rv-aside-what">{what}</p>
              <div className="rv-hlist">
                {shown.map((i) => (
                  <div key={i.rid} data-rid={i.rid} className="rv-hrow">
                    <div className="grow">
                      <div className="rv-aside-title">{i.title}</div>
                      {!i.request && i.detail.length > 0 && (
                        <div className="rv-aside-detail">
                          <Markdown compact text={i.detail.map((d) => (/^\s*[-*]\s/.test(d) ? d : `- ${d}`)).join('\n')} />
                        </div>
                      )}
                      {(i.request?.held ?? []).length > 0 && (
                        <div className="rv-cited">
                          <span className="faint">Looks like</span>
                          {i.request!.held.map((h) => (
                            <button key={h.sha} className="rv-cite" onClick={() => navigate({ view: 'document', sha: h.sha })}>{h.title}</button>
                          ))}
                        </div>
                      )}
                    </div>
                    {i.note && (
                      <Button size="sm" variant="ghost" iconRight={ArrowUpRight} onClick={() => void openLink(i.note!.replace(/\.md$/, ''))}>
                        Open
                      </Button>
                    )}
                    <Button size="sm" icon={Undo2} loading={busy === i.rid} onClick={() => void back(i.rid)}>
                      Put back
                    </Button>
                    <Button size="sm" variant="ghost" icon={Check} tip="Mark handled" aria-label="Mark handled" onClick={() => onHandle(i.rid)} />
                  </div>
                ))}
              </div>
              {list.length > shown.length && (
                <Button size="sm" variant="ghost" onClick={() => setAll((s) => new Set([...s, place]))}>Show all {list.length}</Button>
              )}
            </section>
          )
        })
      )}
    </div>
  )
}
