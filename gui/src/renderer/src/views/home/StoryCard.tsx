// The story so far (D508): the standing account of the whole investigation, at the top of the
// Overview. Each run rewrites it; `WriteStory` writes it in between, with the cost shown first.

import { ArrowRight } from 'lucide-react'
import type { Summary } from '@shared/api'
import { Markdown } from '@renderer/components/Markdown'
import { WriteNow } from '@renderer/components/WriteNow'
import { Button, Skeleton } from '@renderer/components/ui'
import { fmtDate, plural } from '@renderer/lib/format'
import { call, useRpc } from '@renderer/lib/rpc'
import { navigate, useVault } from '@renderer/lib/store'

export const STORY = 'story.md'

/** Write or update the story now: what it would cost, then the job. */
export function WriteStory({ update }: { update: boolean }) {
  const vault = useVault()
  return (
    <WriteNow
      label={update ? 'Update' : 'Write the story so far'}
      title={update ? 'Update the story so far' : 'Write the story so far'}
      verb={update ? 'Update' : 'Write it'}
      estimate="story.estimate"
      params={{ vault }}
      start={() => call('jobs.writeStory', { vault })}
    >
      An AI model reads the most telling facts from every document, with your context, and writes about a page on where the investigation stands. Watchdog also does this by itself whenever you add documents.
      {update && ' The new version replaces this one, which stays in its history.'}
    </WriteNow>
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
