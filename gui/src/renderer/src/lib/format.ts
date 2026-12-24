// Formatting helpers: dates, numbers, sizes, plurals. Canadian English throughout.

const dateFmt = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: 'short', day: 'numeric' })
const dateTimeFmt = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
const numFmt = new Intl.NumberFormat('en-CA')

/** A date string as the pipeline writes it (2024, 2024-03, 2024-03-15, or ISO) → readable. */
export function fmtDate(s: string | null | undefined): string {
  if (!s) return ''
  const m = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?$/.exec(s.trim())
  if (m) {
    const [, y, mo, d] = m
    if (!mo) return y
    const date = new Date(Number(y), Number(mo) - 1, d ? Number(d) : 1)
    if (!d) return date.toLocaleDateString('en-CA', { year: 'numeric', month: 'long' })
    return dateFmt.format(date)
  }
  // Only a full timestamp is parsed. A date kept as printed ("03/04/2019") is shown as printed:
  // Date.parse would read it month first (D472).
  const t = /^\d{4}-\d{2}-\d{2}[T ]\d/.test(s.trim()) ? Date.parse(s) : NaN
  return Number.isNaN(t) ? s : dateFmt.format(new Date(t))
}

/** A document date as a sort key: ISO as it is, one kept as printed by the only year it names,
 *  null when it names none or several. */
export function docDateKey(s: string | null | undefined): string | null {
  const t = (s ?? '').trim()
  if (/^\d{4}(-\d{2}){0,2}$/.test(t)) return t
  const years = new Set(t.match(/(?<!\d)(?:1\d|20|21)\d{2}(?!\d)/g) ?? [])
  return years.size === 1 ? [...years][0]! : null
}

export function fmtDateTime(s: string | null | undefined): string {
  if (!s) return ''
  const t = Date.parse(s)
  return Number.isNaN(t) ? s : dateTimeFmt.format(new Date(t))
}

/** A run's file stamp (20260809T152301Z, or an older 2026-08-09T15-23-01) → readable local time.
 *  The pipeline writes these stamps in UTC; a trailing Z says so, and is kept so the time is
 *  shown in the reader's own time zone (issue 892). A stamp without one is read as local time. */
export function fmtStamp(ts: string): string {
  const m = /^(\d{4})-?(\d{2})-?(\d{2})[T_-]?(\d{2})[:-]?(\d{2})[:-]?(\d{2})(Z?)/.exec(ts)
  return m ? fmtDateTime(`${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}${m[7]}`) : ts
}

export function fmtRelative(s: string | null | undefined): string {
  if (!s) return ''
  const t = Date.parse(s)
  if (Number.isNaN(t)) return s
  const diff = (Date.now() - t) / 1000
  if (diff < 45) return 'just now'
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`
  if (diff < 86400 * 7) {
    const d = Math.round(diff / 86400)
    return d === 1 ? 'yesterday' : `${d} days ago`
  }
  return fmtDate(s)
}

export function fmtNum(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : numFmt.format(n)
}

export function fmtTokens(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n >= 10_000_000 ? 0 : 1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(n >= 10_000 ? 0 : 1)}K`
  return String(n)
}

export function fmtCost(usd: number | null | undefined): string {
  if (usd === null || usd === undefined) return '—'
  if (usd === 0) return '$0'
  if (usd < 0.01) return '<$0.01'
  return `$${usd.toFixed(usd < 10 ? 2 : 0)}`
}

export function fmtBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = n
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(v < 10 && i > 0 ? 1 : 0)} ${units[i]}`
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return '—'
  const s = Math.round(seconds)
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

/** plural(3, 'document') → '3 documents'; plural(1, 'entity', 'entities') → '1 entity'. */
export function plural(n: number, one: string, many?: string): string {
  return `${fmtNum(n)} ${n === 1 ? one : many ?? one + 's'}`
}

export function basename(p: string): string {
  return p.split(/[\\/]/).pop() ?? p
}

/** A document's type to show beside its title ("Statement of claim"), which says how far to trust
 * what it states. Null when it has none or the title already says it. */
export function docKind(type: string | null | undefined, title?: string | null): string | null {
  const t = (type ?? '').replace(/[-_]+/g, ' ').trim()
  if (!t || (title ?? '').toLowerCase().includes(t.toLowerCase())) return null
  return t.charAt(0).toUpperCase() + t.slice(1)
}
