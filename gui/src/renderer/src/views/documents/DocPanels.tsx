// The right-hand tabs of the document reader: summary, facts, entities, text, details, notes.

import { Check, ChevronRight, Copy, FileText, Search } from 'lucide-react'
import { ReactNode, useMemo, useState } from 'react'
import { findRanges, foldQuery, type Range } from '@renderer/lib/findText'
import { SheetText } from './SheetText'
import { EntityChip } from '@renderer/components/EntityChip'
import { Markdown } from '@renderer/components/Markdown'
import { NotesEditor, splitNotes } from '@renderer/components/NotesEditor'
import { Button, Callout, Empty } from '@renderer/components/ui'
import { withoutGenerated } from '@renderer/lib/documentNote'
import { TYPE_META, typeMeta } from '@renderer/lib/entityTypes'
import { fmtDate, fmtDateTime, plural } from '@renderer/lib/format'
import { useRpc } from '@renderer/lib/rpc'
import { navigate, useVault } from '@renderer/lib/store'
import { fmtDuration, pageLabel } from '@renderer/lib/media'
import { pageRanges, readIn } from '@renderer/lib/readIn'
import { readWith } from '@renderer/lib/readWith'
import type { DocumentDetail, MediaInfo } from '@shared/api'
import type { JumpTarget } from './PdfViewer'
import { EditDetailsButton } from './EditDetails'

type Jump = (t: Omit<JumpTarget, 'nonce'>) => void

// ── Summary ──────────────────────────────────────────────────────────────────

// The note's own Summary, Key facts and Entities mentioned repeat this screen's tabs, so only
// what is left of it, such as a section the reporter added, is shown under the summary (D484).
export function SummaryTab({ d }: { d: DocumentDetail }) {
  const { rest } = useMemo(() => splitNotes(d.body ?? ''), [d.body])
  const body = useMemo(() => withoutGenerated(rest), [rest])
  return (
    <>
      {d.summary && <Markdown text={d.summary_md ?? d.summary} className="docv-summary" />}
      {d.reading_notes.length > 0 && (
        <section className="docv-leads">
          <h4>Worth following up</h4>
          <p className="faint">Leads and questions the model noted as it read this document. They are suggestions, not facts.</p>
          <Markdown text={d.reading_notes.map((l) => `- ${l}`).join('\n')} />
        </section>
      )}
      {body ? <Markdown text={body} /> : !d.summary && <Empty icon={FileText} title="No summary yet">This document has no summary or note body.</Empty>}
      <RecordAdvice skill={d.record_skill} />
    </>
  )
}

/** What a reporter easily misses in this kind of record, and where to look next, from the record
 *  skill the document was read with. General guidance, so it stays folded. */
function RecordAdvice({ skill }: { skill: string | null }) {
  const q = useRpc('skills.advice', skill ? { name: skill } : null)
  const a = q.data
  if (!a) return null
  return (
    <details className="docv-advice">
      <summary>What to look for in this kind of record</summary>
      <p className="muted">General advice for this kind of record, not something Watchdog found in this one.</p>
      {a.look_for && <><h3>Easy to miss</h3><Markdown text={a.look_for} /></>}
      {a.sources && <><h3>Where to look next</h3><Markdown text={a.sources} /></>}
    </details>
  )
}

// ── Entities ─────────────────────────────────────────────────────────────────
export function EntitiesTab({ entities }: { entities: DocumentDetail['entities'] }) {
  const groups = useMemo(() => {
    const order = [...Object.keys(TYPE_META), '__other']
    const m = new Map<string, DocumentDetail['entities']>()
    for (const e of entities) {
      const k = TYPE_META[e.type] ? e.type : '__other'
      m.set(k, [...(m.get(k) ?? []), e])
    }
    return order.filter((k) => m.has(k)).map((k) => [k, m.get(k)!.sort((a, b) => a.name.localeCompare(b.name))] as const)
  }, [entities])
  if (!entities.length) return <Empty icon={FileText} title="No entities">No people, organizations or other entities are tied to this document.</Empty>
  return (
    <>
      {groups.map(([k, list]) => {
        const m = typeMeta(k)
        return (
          <section className="doc-ent-group" key={k}>
            <div className="doc-ent-group-head" style={{ color: m.color }}>
              <m.icon />
              {list.length > 1 ? m.plural : m.label} · {list.length}
            </div>
            {list.map((e) => (
              <div className="doc-ent-row" key={e.id}>
                <EntityChip id={e.id} name={e.name} type={e.type} />
                {e.role && <span className="role">{e.role}</span>}
              </div>
            ))}
          </section>
        )
      })}
    </>
  )
}

// ── Text ─────────────────────────────────────────────────────────────────────
const NO_RANGES: Range[] = []

export function TextTab({ pages, ext, jump, hasViewer, media, initialQuery = '' }: { pages: DocumentDetail['pages']; ext: string; jump: Jump; hasViewer: boolean; media?: MediaInfo | null; initialQuery?: string }) {
  const [q, setQ] = useState(initialQuery)
  // The same matcher as the viewer's find box: case, accents, quotes, dashes and spaces aside.
  const needle = foldQuery(q) ? q : ''
  const ranges = useMemo(() => (needle ? pages.map((p) => findRanges(p.text, needle)) : null), [pages, needle])
  const counts = ranges?.map((r) => r.length) ?? null
  const total = counts?.reduce((a, b) => a + b, 0) ?? 0
  if (!pages.length) return <Empty icon={FileText} title="No extracted text">Watchdog has no extracted text for this document.</Empty>
  return (
    <>
      <div className="facts-bar">
        <div className="input-group" style={{ flex: '1 1 220px' }}>
          <Search />
          <input className="input" placeholder="Search the extracted text" value={q} onChange={(e) => setQ(e.target.value)} style={{ userSelect: 'text' }} />
        </div>
        {counts && <span className="faint" style={{ fontSize: 'var(--fs-sm)' }}>{total ? `${plural(total, 'match', 'matches')} on ${counts.filter(Boolean).length} pages` : 'No matches'}</span>}
      </div>
      {pages.map((p, i) =>
        counts && !counts[i] ? null : (
          <section className="text-tab-page" key={p.page}>
            <button className="text-tab-page-head" onClick={() => jump({ page: p.page })} disabled={!hasViewer} style={!hasViewer ? { cursor: 'default' } : undefined}>
              {media ? `Page ${p.page} · ${pageLabel(media, p.page)}` : `p. ${p.page}`}
              {hasViewer && <ChevronRight style={{ width: 11, height: 11 }} />}
            </button>
            <div className="text-tab-page-body">
              <SheetText text={p.text} ext={ext} ranges={ranges?.[i] ?? NO_RANGES} />
            </div>
          </section>
        )
      )}
    </>
  )
}

// ── Details ──────────────────────────────────────────────────────────────────
function show(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (Array.isArray(v)) return v.map(show).join(', ')
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

function KV({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="kv selectable">
      {rows.map(([k, v]) => (
        <div key={k} style={{ display: 'contents' }}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  )
}

export function DetailsTab({ d }: { d: DocumentDetail }) {
  const [copied, setCopied] = useState(false)
  const copy = () => {
    void navigator.clipboard.writeText(d.sha).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 1400)
    })
  }
  const side = Object.entries(d.sidecar ?? {})
  const meta = Object.entries(d.file_metadata ?? {})
  const extra = Object.entries(d.metadata ?? {})
  return (
    <>
      <section className="det-section">
        <div className="det-head">
          <h4>Document</h4>
          <EditDetailsButton target={{ sha: d.sha }} label={d.title || d.filename} />
        </div>
        <KV
          rows={[
            ['Title', d.title || '—'],
            ['File name', d.filename],
            ['Document type', d.document_type || '—'],
            ['Document date', d.date_of_document ? fmtDate(d.date_of_document) : '—'],
            d.media ? ['Length', fmtDuration(d.media.duration_seconds)] : ['Pages', d.page_count ?? '—'],
            ['Source', d.source || '—'],
            ['Obtained', d.obtained ? fmtDate(d.obtained) : '—'],
            ['Added', d.ingested_at ? fmtDateTime(d.ingested_at) : '—']
          ]}
        />
      </section>
      <section className="det-section">
        <h4>Extraction</h4>
        <KV
          rows={[
            ['Record skill', d.record_skill || '—'],
            ['Skill hash', d.record_skill_hash ? <code>{d.record_skill_hash}</code> : '—'],
            ['Model', d.extract_model || '—'],
            ['Effort', d.extract_effort || '—'],
            ...(d.media
              ? ([
                  ['Transcribed with', d.media.model ? `${d.media.model} (on this computer)` : 'On this computer'],
                  ['Language', d.media.language || '—']
                ] as [string, ReactNode][])
              : ([
                  ['Text read with', readWith(d.metadata) ?? '—'],
                  ...(d.pages_without_text.length ? [['No text on', `${pageRanges(d.pages_without_text)}: blank, a picture, or missed`]] : []),
                  ...(d.ocr_unsure_pages.length ? [['Hard to read', `${pageRanges(d.ocr_unsure_pages)}: check names and figures against the page`]] : []),
                  ['Language', d.language ? [`${readIn(d.language)}.`, ...(d.language.notes ?? [])].join(' ') : '—']
                ] as [string, ReactNode][])),
            [
              'SHA-256',
              <div className="det-sha" key="sha">
                <code>{d.sha}</code>
                <Button size="sm" variant="ghost" icon={copied ? Check : Copy} tip={copied ? 'Copied' : 'Copy SHA-256'} onClick={copy} />
              </div>
            ]
          ]}
        />
      </section>
      {d.near_duplicate_of || d.duplicates.length > 0 ? (
        <section className="det-section">
          <h4>Possible duplicates</h4>
          {d.near_duplicate_of && <p className="muted" style={{ margin: '0 0 8px', fontSize: 'var(--fs-sm)' }}>Matched: {d.near_duplicate_of}</p>}
          {d.duplicates.map((x) => (
            <button key={x.sha} className="det-dup" onClick={() => navigate({ view: 'document', sha: x.sha })}>
              <Copy />
              <span className="grow">
                <div style={{ fontWeight: 580 }} className="truncate">{x.filename}</div>
                {x.note && <div className="faint" style={{ fontSize: 'var(--fs-xs)' }}>{x.note}</div>}
              </span>
              <ChevronRight />
            </button>
          ))}
        </section>
      ) : null}
      {side.length > 0 && (
        <section className="det-section">
          <h4>Sidecar</h4>
          <KV rows={side.map(([k, v]) => [k, show(v)])} />
        </section>
      )}
      {extra.length > 0 && (
        <section className="det-section">
          <h4>Capture metadata</h4>
          <KV rows={extra.map(([k, v]) => [k, show(v)])} />
        </section>
      )}
      <section className="det-section">
        <h4>Embedded file metadata</h4>
        {meta.length ? <KV rows={meta.map(([k, v]) => [k, show(v)])} /> : <div className="faint">No embedded metadata was found in the file.</div>}
        <Callout tone="info" style={{ marginTop: 12 }}>
          Treat this as a lead, not a fact. It is easy to forge and often says nothing about who actually wrote the document: a scanner's software name is not the scan's author, and a template's creation date is inherited by every document built from it.
        </Callout>
      </section>
    </>
  )
}

// ── Notes ────────────────────────────────────────────────────────────────────
export function NotesTab({ d }: { d: DocumentDetail }) {
  const vault = useVault()
  const saved = useMemo(() => splitNotes(d.body ?? '').notes, [d.body])
  if (!d.note) return <Empty icon={FileText} title="No note for this document">This document's note has not been written yet.</Empty>
  return (
    <div className="notes-editor">
      <NotesEditor key={d.note} vault={vault} path={d.note} saved={saved} label={d.title ?? d.filename} promise="Watchdog never overwrites this section, even when it rebuilds the rest of the note." placeholder="Your own annotations, questions and follow-ups on this document." />
    </div>
  )
}
