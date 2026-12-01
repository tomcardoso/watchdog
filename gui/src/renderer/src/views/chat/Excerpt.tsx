// A passage Claude chose to show the reporter (`show_excerpt`, D415): that part of the original
// page, drawn from the file in the investigation, with the words highlighted. Claude never sees
// the picture; the session checked the words are on the page. The words are found the way the
// document viewer's find box finds them (lib/findText.ts): in the PDF's own text, else in the
// page's saved OCR lines. Where they can't be placed (a format with no page to draw, or text
// the page doesn't hold the same way) the card shows the quotation and a link to the page.

import { ExternalLink, FileText } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Button } from '@renderer/components/ui'
import { matchSegments } from '@renderer/lib/findText'
import { call } from '@renderer/lib/rpc'
import { navigate } from '@renderer/lib/store'

export interface ExcerptData {
  sha: string
  page: number
  quote: string
  caption?: string | null
  document?: string | null
  original?: string | null
}

/** The tool's result, when it is one this card can show. */
export function parseExcerpt(result: string | null | undefined): ExcerptData | null {
  try {
    const r = JSON.parse(result ?? '')
    return r && r.shown && typeof r.sha === 'string' && typeof r.page === 'number' && typeof r.quote === 'string' ? r : null
  } catch {
    return null
  }
}

type Box = [number, number, number, number] // left, top, right, bottom, in page pixels at `scale`

const IMAGE = /\.(png|jpe?g|gif|webp|bmp)$/i
const WIDTH = 720 // CSS pixels the excerpt is drawn for; it scales down with the column
const PAD = 30 // CSS pixels of the page above and below the highlighted lines, before snapping to lines

async function ocrBoxes(vault: string, sha: string, page: number, quote: string, w: number, h: number): Promise<{ hits: Box[]; lines: Box[] }> {
  try {
    const r = await call('vault.textPositions', { vault, sha, pages: [page] })
    const pos = r.boxes[String(page)]
    if (!pos) return { hits: [], lines: [] }
    const fx = w / pos.width
    const fy = h / pos.height
    const lines = pos.lines.map(([l, t, rr, b]) => [l * fx, t * fy, rr * fx, b * fy] as Box)
    const { bySegment } = matchSegments(pos.lines.map((l) => l[4]), quote)
    return { hits: [...bySegment.keys()].map((i) => lines[i]), lines }
  } catch {
    return { hits: [], lines: [] }
  }
}

/** Draw the part of `source` (a rendered page) that holds `boxes`, with the boxes highlighted,
 * into `out`. The crop runs across the page's text block (`lines`, every line's box) and its top
 * and bottom are moved out to whole lines, so no row of text or table is cut in half. */
function drawCrop(out: HTMLCanvasElement, source: CanvasImageSource, w: number, h: number, boxes: Box[], lines: Box[]) {
  const unit = w / WIDTH // page pixels per CSS pixel
  let top = Math.max(0, Math.min(...boxes.map((b) => b[1])) - PAD * unit)
  let bottom = Math.min(h, Math.max(...boxes.map((b) => b[3])) + PAD * unit)
  for (const [, t, , b] of lines) {
    if (t < top && b > top) top = Math.max(0, t - 4 * unit)
    if (t < bottom && b > bottom) bottom = Math.min(h, b + 4 * unit)
  }
  const all = lines.length ? lines : boxes
  const left = Math.max(0, Math.min(...all.map((b) => b[0])) - 16 * unit)
  const right = Math.min(w, Math.max(...all.map((b) => b[2])) + 16 * unit)
  out.width = Math.round(right - left)
  out.height = Math.round(bottom - top)
  const ctx = out.getContext('2d')!
  ctx.drawImage(source, left, top, right - left, bottom - top, 0, 0, right - left, bottom - top)
  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--highlight').trim()
  ctx.globalCompositeOperation = 'multiply'
  for (const [l, t, r, b] of boxes) ctx.fillRect(l - left - 2 * unit, t - top - unit, r - l + 4 * unit, b - t + 2 * unit)
}

export function Excerpt({ data, vault }: { data: ExcerptData; vault: string }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [state, setState] = useState<'drawing' | 'drawn' | 'text'>('drawing')

  useEffect(() => {
    let cancelled = false
    const abs = data.original ? `${vault}/${data.original}` : null
    const dpr = window.devicePixelRatio || 1
    ;(async () => {
      if (!abs) throw new Error('no original')
      if (/\.pdf$/i.test(abs)) {
        const { openPdf } = await import('@renderer/lib/pdf')
        const pdf = await openPdf(abs)
        const pg = await pdf.getPage(data.page)
        const base = pg.getViewport({ scale: 1 })
        const vp = pg.getViewport({ scale: (WIDTH * dpr) / base.width })
        const content = await pg.getTextContent()
        const items = content.items.filter((it): it is typeof it & { str: string; transform: number[]; width: number } => 'str' in it)
        const { bySegment } = matchSegments(items.map((it) => it.str), data.quote)
        const { pdfjs } = await import('@renderer/lib/pdf')
        const box = (i: number, from = 0, to = 1): Box => {
          const it = items[i]
          const tx = pdfjs.Util.transform(vp.transform, it.transform)
          const height = Math.hypot(tx[2], tx[3])
          const width = it.width * vp.scale
          return [tx[4] + width * from, tx[5] - height, tx[4] + width * to, tx[5] + height * 0.22]
        }
        let lines: Box[] = items.map((it, i) => (it.str.trim() ? box(i) : null)).filter((b): b is Box => !!b)
        let boxes: Box[] = [...bySegment.entries()].map(([i, hits]) => {
          const len = Math.max(1, items[i].str.length)
          return box(i, Math.min(...hits.map((x) => x.from)) / len, Math.max(...hits.map((x) => x.to)) / len)
        })
        if (!boxes.length) ({ hits: boxes, lines } = await ocrBoxes(vault, data.sha, data.page, data.quote, vp.width, vp.height))
        if (!boxes.length) throw new Error('not placed')
        const page = document.createElement('canvas')
        page.width = Math.ceil(vp.width)
        page.height = Math.ceil(vp.height)
        const ctx = page.getContext('2d')!
        ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--pdf-page').trim()
        ctx.fillRect(0, 0, page.width, page.height)
        await pg.render({ canvasContext: ctx, viewport: vp, canvas: page }).promise
        if (cancelled || !canvas.current) return
        drawCrop(canvas.current, page, page.width, page.height, boxes, lines)
      } else if (IMAGE.test(abs)) {
        const img = new Image()
        img.src = window.watchdog.files.url(abs)
        await img.decode()
        const w = WIDTH * dpr
        const h = (img.naturalHeight / img.naturalWidth) * w
        const { hits: boxes, lines } = await ocrBoxes(vault, data.sha, data.page, data.quote, w, h)
        if (!boxes.length) throw new Error('not placed')
        if (cancelled || !canvas.current) return
        const page = document.createElement('canvas')
        page.width = Math.ceil(w)
        page.height = Math.ceil(h)
        page.getContext('2d')!.drawImage(img, 0, 0, w, h)
        drawCrop(canvas.current, page, page.width, page.height, boxes, lines)
      } else {
        throw new Error('no page to draw')
      }
      if (!cancelled) setState('drawn')
    })().catch(() => {
      if (!cancelled) setState('text')
    })
    return () => {
      cancelled = true
    }
    // The fields, not the object: the chat parses the tool's result on every render, so `data` is a
    // new object each time, and the page must be drawn once, not on every streamed chunk.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.sha, data.page, data.quote, data.original, vault])

  const open = () => navigate({ view: 'document', sha: data.sha, page: data.page })
  return (
    <figure className="chat-excerpt">
      <figcaption className="chat-excerpt-head">
        <FileText />
        <span className="grow truncate">
          {data.caption ? <strong>{data.caption}</strong> : null}
          <span className="muted">{data.caption ? ' · ' : ''}{data.document ?? 'Document'}, p. {data.page}</span>
        </span>
        <Button size="sm" variant="ghost" icon={ExternalLink} onClick={open}>
          Open page
        </Button>
      </figcaption>
      {state !== 'text' && (
        <button type="button" className="chat-excerpt-page" onClick={open} aria-label={`Open ${data.document ?? 'the document'} at page ${data.page}`} data-state={state}>
          <canvas ref={canvas} />
        </button>
      )}
      {state === 'text' && <blockquote className="chat-excerpt-quote selectable">{data.quote}</blockquote>}
    </figure>
  )
}
