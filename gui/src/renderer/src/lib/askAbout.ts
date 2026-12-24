// A question asked from a page (a briefing, a document, an entity) names that page in its first
// words, so Claude knows what "these documents" or "it" means (D502). The engine reads the same
// form for a conversation's title (`_ABOUT_RE` in gui/chat.py), and the query command explains it.

/** `ref` is the page's path in the investigation without `.md`: `briefings/…`, `documents/…`, `entities/…`,
 * or a saved page, `queries/…` or `wiki/…`. */
export interface About { title: string; ref: string }

const RE = /^About “(.+?)” \(((?:briefings|documents|entities|queries|wiki)\/[^)]*)\): ([\s\S]*)$/

export function withAbout(about: About, question: string): string {
  return `About “${about.title.replace(/[“”]/g, '"').replace(/\s+/g, ' ').trim()}” (${about.ref.replace(/\.md$/, '')}): ${question}`
}

export function splitAbout(text: string): { about: About | null; rest: string } {
  const m = RE.exec(text)
  return m ? { about: { title: m[1], ref: m[2] }, rest: m[3] } : { about: null, rest: text }
}
