// An entity's facts (D280): every fact tagged to it in the stored extractions, in date order or
// grouped by document, each a line (FactLine) with its source page and warnings that opens on the
// source passage and the reporter's own check. The first few are listed; the rest are a click away.

import { FileText, Info, ListChecks } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Badge, Button, Empty, Kbd, Segmented } from '@renderer/components/ui'
import { docKind, fmtDate, fmtNum } from '@renderer/lib/format'
import { navigate } from '@renderer/lib/store'
import type { EntityFact } from '@shared/api'
import { FactLine, useFactLines } from '../documents/FactLine'
import { FactWarnings, Passage } from '../documents/FactsTab'
import '../documents/documents.css'

type Mode = 'all' | 'unchecked' | 'disputed' | 'inferred' | 'figures'
type Order = 'date' | 'document'
// Facts listed before "Show all": in date order, and under each document.
const PAGE = 10
const PER_DOCUMENT = 5
// An entity with no more facts than this has each one written out in full.
const FEW = 6

function docLabel(f: EntityFact) {
  return f.title || 'Untitled document'
}

export function EntityFacts({ facts }: { facts: EntityFact[] }) {
  const [mode, setMode] = useState<Mode>('all')
  const [order, setOrder] = useState<Order>('date')
  const [all, setAll] = useState(false)
  const [whole, setWhole] = useState<ReadonlySet<string>>(new Set())
  const lines = useFactLines()
  const { marks } = lines
  const markOf = (f: EntityFact) => marks.get(f.id, f.mark)

  const counts = {
    unchecked: facts.filter((f) => !markOf(f)).length,
    disputed: facts.filter((f) => markOf(f)?.status === 'disputed').length,
    inferred: facts.filter((f) => f.basis === 'inferred').length,
    figures: facts.filter((f) => f.figure_note || f.quote_note).length
  }
  const shown = facts.filter((f) =>
    mode === 'all' ? true : mode === 'unchecked' ? !markOf(f) : mode === 'disputed' ? markOf(f)?.status === 'disputed' : mode === 'inferred' ? f.basis === 'inferred' : !!(f.figure_note || f.quote_note)
  )
  const groups = useMemo(() => {
    if (order === 'date') return null
    const g = new Map<string, EntityFact[]>()
    for (const f of shown) {
      if (!g.has(f.sha)) g.set(f.sha, [])
      g.get(f.sha)!.push(f)
    }
    return [...g.entries()]
  }, [order, shown])

  if (!facts.length)
    return (
      <Empty icon={ListChecks} title="No facts yet">
        No fact in this investigation's documents is tagged to this entity. It may only appear in relationships.
      </Empty>
    )

  // The first `n`, and any further down that the reporter marked: a mark is never folded away.
  const first = (fs: EntityFact[], n: number) => fs.filter((f, i) => i < n || markOf(f))
  const limited = all ? shown : first(shown, PAGE)
  const few = facts.length <= FEW

  const row = (f: EntityFact, withSource: boolean) => (
    <FactLine
      key={f.id}
      f={f}
      lines={lines}
      full={few}
      label={`Fact from ${docLabel(f)}${f.page ? `, page ${f.page}` : ''}`}
      source={
        <button className="fact-page ent-fact-src" onClick={() => navigate({ view: 'document', sha: f.sha, page: f.page ?? undefined })} data-tip={`Open ${docLabel(f)}${f.page ? ` at page ${f.page}` : ''}`}>
          <FileText />
          <span className="truncate">{withSource ? `${docKind(f.document_type, f.title) ? `${docKind(f.document_type, f.title)}: ` : ''}${docLabel(f)}` : 'Open'}{f.page ? ` · p. ${f.page}` : ''}</span>
        </button>
      }
      badges={f.link_inferred && <Badge tone="info" icon={Info} tip="The document named this entity by a label it did not define; an AI model matched the label to this entity. Check the page.">link inferred</Badge>}
    >
      <Passage f={f} jump={(t) => navigate({ view: 'document', sha: f.sha, page: t.page })} hasViewer />
      <FactWarnings f={f} />
    </FactLine>
  )

  return (
    <>
      <div className="facts-bar">
        <Segmented
          value={mode}
          onChange={(v) => {
            setMode(v)
            setAll(false)
          }}
          options={[
            { value: 'all', label: `All ${fmtNum(facts.length)}` },
            { value: 'unchecked', label: `Not checked ${fmtNum(counts.unchecked)}`, tip: 'Facts you have not yet marked Verified, Disputed or Can’t verify' },
            ...(counts.disputed ? [{ value: 'disputed' as Mode, label: `Disputed ${fmtNum(counts.disputed)}` }] : []),
            ...(counts.inferred ? [{ value: 'inferred' as Mode, label: `Inferred ${fmtNum(counts.inferred)}` }] : []),
            ...(counts.figures ? [{ value: 'figures' as Mode, label: `Figures ${fmtNum(counts.figures)}`, tip: 'Facts with a figure or quotation Watchdog could not confirm on the page' }] : [])
          ]}
        />
        <Segmented
          value={order}
          onChange={setOrder}
          options={[
            { value: 'date', label: 'By date', tip: 'In the order things happened: by the fact’s date, else its document’s date' },
            { value: 'document', label: 'By document' }
          ]}
        />
        <span className="faint" style={{ fontSize: 'var(--fs-xs)' }} data-tip="Select a fact, then press Enter to open it, V, D or C to mark it, N for a note, J and K to move">
          <Kbd>V</Kbd> <Kbd>D</Kbd> <Kbd>C</Kbd>
        </span>
      </div>
      {shown.length === 0 && <div className="ent-empty-line">No facts in this group.</div>}
      <div data-fact-list>
        {groups
          ? groups.map(([sha, fs]) => (
              <div key={sha} className="ent-fact-group">
                <div className="ent-fact-group-head">
                  <FileText />
                  <button className="ent-src" onClick={() => navigate({ view: 'document', sha })}>
                    <span className="truncate">{docLabel(fs[0])}</span>
                  </button>
                  {fs[0].doc_date && <span className="faint">{fmtDate(fs[0].doc_date)}</span>}
                  <span className="count">{fmtNum(fs.length)}</span>
                </div>
                {(whole.has(sha) ? fs : first(fs, PER_DOCUMENT)).map((f) => row(f, false))}
                {first(fs, PER_DOCUMENT).length < fs.length && !whole.has(sha) && (
                  <Button size="sm" variant="ghost" onClick={() => setWhole((w) => new Set(w).add(sha))}>
                    Show all {fmtNum(fs.length)} from this document
                  </Button>
                )}
              </div>
            ))
          : limited.map((f) => row(f, true))}
      </div>
      {!groups && limited.length < shown.length && (
        <Button size="sm" variant="ghost" onClick={() => setAll(true)}>
          Show all {fmtNum(shown.length)} facts
        </Button>
      )}
    </>
  )
}
