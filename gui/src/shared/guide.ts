// The guide's sections, so the ⌘K box can find help. The index is made from docs/ when the app is
// built (electron.vite.config.ts); nothing here reads a file, so the unit test runs it as is.

export interface GuideSection {
  page: string
  heading: string
  url: string
  /** The words of the section's own text, each once, as `terms` gives them. */
  words: string[]
}

export const GUIDE_URL = 'https://tomcardoso.github.io/watchdog/'

/** The words of a question that say nothing about its subject. */
const FILLER = new Set(
  'a an and any are as at be been but by can could did do does for from get had has have help how i if in into is it its make me my not of on or our should so that the their them then there these they this to use was we were what when where which who why will with without would you your watchdog'.split(' ')
)

/** The words that carry meaning, folded so "verifying", "verified" and "verify" are one. */
export function terms(text: string): string[] {
  const out = new Set<string>()
  for (const w of text.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f’']/g, '').match(/[a-z0-9]+/g) ?? []) {
    if (FILLER.has(w)) continue
    const s = w.length < 5 ? w.replace(/(?<=..)s$/, '') : w.replace(/(ies|ied)$/, 'y').replace(/(ing|ed|es|s)$/, '')
    out.add(s.replace(/(.)\1$/, '$1').replace(/(?<=...)e$/, ''))
  }
  return [...out]
}

/** Each heading of a page with the text under it, linked as the website links it (site/build.mjs). */
export function sections(file: string, markdown: string): GuideSection[] {
  const url = GUIDE_URL + file.replace(/\.md$/, '.html')
  const seen = new Map<string, number>()
  const out: (GuideSection & { text: string })[] = []
  let page = ''
  let fenced = false
  for (const line of markdown.split('\n')) {
    if (line.startsWith('```')) fenced = !fenced
    const m = fenced ? null : /^(#{1,3}) (.+?)\s*$/.exec(line)
    if (!m) {
      if (out.length) out[out.length - 1].text += line.replace(/<[^>]*>|\]\([^)]*\)/g, ' ') + '\n'
      continue
    }
    const heading = m[2].replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/[*`]/g, '')
    const slug = heading.toLowerCase().trim().replace(/[^\p{L}\p{N}\- _]/gu, '').replace(/ /g, '-')
    const n = seen.get(slug) ?? 0
    seen.set(slug, n + 1)
    if (m[1] === '#') page = heading
    out.push({ page, heading, url: m[1] === '#' ? url : `${url}#${slug}${n ? `-${n}` : ''}`, words: [], text: '' })
  }
  return out.map(({ text, ...s }) => ({ ...s, words: terms(text) }))
}

/** The sections that best answer what was typed, best first; none when nothing fits well. */
export function findGuide(guide: GuideSection[], query: string, limit = 4): GuideSection[] {
  const asked = terms(query)
  if (!asked.length || query.trim().length < 3) return []
  const heads = guide.map((s) => terms(s.heading))
  const hit = (words: string[], t: string) => words.some((w) => w === t || (t.length > 3 && w.startsWith(t)))
  // A word found in few sections says more about what is wanted than one found in most.
  const weigh = asked.map((t) => {
    const n = guide.filter((s, i) => hit(s.words, t) || hit(heads[i], t)).length
    return { t, w: Math.log(1 + guide.length / (n || 1)) }
  })
  const all = weigh.reduce((n, { w }) => n + w, 0)
  return guide
    .map((s, i) => {
      let found = 0
      let score = 0
      for (const { t, w } of weigh) {
        const inHead = hit(heads[i], t)
        if (!inHead && !hit(s.words, t)) continue
        found += w
        score += inHead ? 3 * w : w
      }
      // Between two sections with the same words, the one that is about less else.
      return { s, found, score: score - s.words.length / 2000 - heads[i].length / 20 }
    })
    .filter((r) => r.found >= all * 0.6)
    .sort((a, b) => b.score - a.score)
    .slice(0, limit)
    .map((r) => r.s)
}
