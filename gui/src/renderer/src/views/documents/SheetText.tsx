// A page of extracted text, drawn as it reads: the headings, lists and tables Watchdog's
// conversion writes as Markdown, with the find box's matches marked as in `Marked`.

import { useMemo } from 'react'
import { blocks, pieces } from '@renderer/lib/sheet'
import type { Range } from '@renderer/lib/findText'
import { Marked } from './FindBox'

/** Files taken in as they are, not converted: a "#" or "|" in one is the file's own. */
const VERBATIM = new Set(['txt', 'csv'])

export function SheetText({ text, ext, ranges, offset = 0, current = -1 }: { text: string; ext: string; ranges: Range[]; offset?: number; current?: number }) {
  const verbatim = VERBATIM.has(ext)
  const parts = useMemo(() => (verbatim ? [] : blocks(text)), [text, verbatim])
  if (verbatim) return <Marked text={text} ranges={ranges} offset={offset} current={current} />
  const seg = (at: Range) =>
    pieces(text, at, ranges).map((p, i) =>
      p.hit === null ? p.text : <mark key={i} className={'find-hit' + (offset + p.hit === current ? ' current' : '')} data-hit={offset + p.hit}>{p.text}</mark>
    )
  return (
    <div className="sheet-md">
      {parts.map((b, i) =>
        b.kind === 'table' ? (
          <div className="sheet-table" key={i}>
            <table>
              {b.head && <thead><tr>{b.rows[0].map((c, j) => <th key={j}>{seg(c)}</th>)}</tr></thead>}
              <tbody>
                {(b.head ? b.rows.slice(1) : b.rows).map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j}>{seg(c)}</td>)}</tr>)}
              </tbody>
            </table>
          </div>
        ) : b.kind === 'heading' ? (
          <p className="sheet-h" key={i}>{seg(b.at)}</p>
        ) : b.kind === 'item' ? (
          <p className="sheet-li" key={i}><span aria-hidden>{b.marker}</span><span>{seg(b.at)}</span></p>
        ) : (
          <p key={i}>{seg(b.at)}</p>
        )
      )}
    </div>
  )
}
