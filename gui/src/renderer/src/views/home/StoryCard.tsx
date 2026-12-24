// The story so far (D508): the standing account of the whole investigation, at the top of the
// Overview. Each run rewrites it; `WriteStory` writes it in between, with the cost shown first.

import { ArrowRight, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import type { Summary } from '@shared/api'
import { BillingNote, billingBlocked } from '@renderer/components/BillingNote'
import { EngineWait } from '@renderer/components/EngineWait'
import { Markdown } from '@renderer/components/Markdown'
import { Button, Callout, Modal, Skeleton } from '@renderer/components/ui'
import { useEngineGate } from '@renderer/lib/engine'
import { costText } from '@renderer/lib/cost'
import { fmtCost, fmtDate, plural } from '@renderer/lib/format'
import { useJobRunningIn } from '@renderer/lib/jobs'
import { call, errorMessage, useRpc } from '@renderer/lib/rpc'
import { navigate, toast, useApp, useVault } from '@renderer/lib/store'

export const STORY = 'story.md'

/** Write or update the story now: what it would cost, then the job. */
export function WriteStory({ update }: { update: boolean }) {
  const vault = useVault()
  const engine = useEngineGate()
  const running = useJobRunningIn(vault)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const q = useRpc('story.estimate', open ? { vault } : null)
  const e = q.data
  const verb = update ? 'Update' : 'Write it'
  const blocked = !e || e.busy || !e.auth.ok || !engine.ready || !!billingBlocked(e.billing)
  const start = async () => {
    setBusy(true)
    try {
      useApp.getState().upsertJob(await call('jobs.writeStory', { vault }))
      setOpen(false)
    } catch (err) {
      toast({ kind: 'error', title: 'Could not start writing', body: errorMessage(err) })
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Button size="sm" icon={RefreshCw} disabled={!!running} onClick={() => setOpen(true)}>{update ? 'Update' : 'Write the story so far'}</Button>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title={update ? 'Update the story so far' : 'Write the story so far'}
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" loading={busy} disabled={blocked} onClick={() => void start()}>
              {e && !e.sample && !e.subscription && e.cost_high !== null ? (e.cost_high < 0.01 ? `${verb}, under one cent` : `${verb}, up to about ${fmtCost(e.cost_high)}`) : verb}
            </Button>
          </>
        }
      >
        <div className="col" style={{ gap: 14 }}>
          <p className="muted" style={{ margin: 0 }}>
            An AI model reads the most telling facts from every document, with your context, and writes about a page on where the investigation stands. Watchdog also does this by itself whenever you add documents.
            {update && ' The new version replaces this one, which stays in its history.'}
          </p>
          <EngineWait />
          {q.isError && <Callout tone="danger" title="Could not work out the estimate">{errorMessage(q.error)}</Callout>}
          {!e && !q.isError && <Skeleton w="60%" />}
          {e && (
            <>
              <div className="col" style={{ gap: 4 }}>
                <div className="eyebrow">Estimated cost</div>
                <div>{costText(e)}</div>
                {!e.sample && <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>Model: {e.model.name}, the writing model in Settings.</div>}
              </div>
              <BillingNote billing={e.billing} onSettings={() => setOpen(false)} />
              {e.busy && <Callout tone="warning" title="Documents are being added">Do this when that has finished.</Callout>}
              {!e.auth.ok && <Callout tone="danger" title="This cannot start">{e.auth.reason ?? 'The model’s provider is not set up.'} Fix it under Settings, then try again.</Callout>}
            </>
          )}
        </div>
      </Modal>
    </>
  )
}

/** "Written December 24, 2026 from 14 documents", and how far behind it is. */
function storyLine(story: NonNullable<Summary['story']>): string {
  const base = `Written ${story.at ? fmtDate(story.at) : 'earlier'} from ${plural(story.documents, 'document')}`
  return story.behind ? `${base}. ${plural(story.behind, 'document')} added since.` : base
}

export function StoryCard({ s }: { s: Summary }) {
  const vault = useVault()
  const { data: note, isLoading } = useRpc('vault.note', s.story ? { vault, path: STORY } : null)
  if (!s.story) {
    if (!s.story_offer) return null
    return (
      <section className="card home-briefing home-story-offer">
        <div className="grow">
          <div className="eyebrow">The story so far</div>
          <p>One page on where the whole investigation stands: what the documents show, what is disputed and what is missing. It will be written the next time you add documents, or you can have it now.</p>
        </div>
        <WriteStory update={false} />
      </section>
    )
  }
  const body = (note?.body ?? '').replace(/^\s*# .*\n+/, '').trim()
  return (
    <section className="card home-briefing home-story">
      <div className="home-briefing-head">
        <div className="grow">
          <div className="eyebrow">The story so far</div>
          <h2 className="home-briefing-title">{s.story.title}</h2>
          <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>{storyLine(s.story)}</div>
        </div>
        {s.story.behind > 0 && <WriteStory update />}
        <Button iconRight={ArrowRight} onClick={() => navigate({ view: 'briefings', path: STORY })}>Read it all</Button>
      </div>
      {isLoading ? (
        <div className="col" style={{ padding: '4px 22px 22px' }}>
          <Skeleton h={14} />
          <Skeleton h={14} w="92%" />
          <Skeleton h={14} w="70%" />
        </div>
      ) : (
        <div className="home-briefing-body">
          <Markdown text={body} compact />
        </div>
      )}
    </section>
  )
}
