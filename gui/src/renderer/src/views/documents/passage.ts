// Turning a fact's saved passage into words a viewer can find on its page.

import { bestPhrase } from '@renderer/lib/findText'
import type { Fact } from '@shared/api'

/** The opening words of a passage, to find it on the rendered page. */
export function passageSnippet(q: string): string {
  const words = q.replace(/[“”"…]|\.\.\./g, ' ').replace(/\s+/g, ' ').trim().split(' ')
  return words.slice(0, 7).join(' ')
}

/** What to mark for a fact on `page`: its quote, or the passage matched to it, when that passage is
 * on that page. */
export function passageFor(f: Fact, page: number): string | undefined {
  const words = f.quote || (f.passage_method === 'matched' ? f.passage : null)
  return words && (f.passage_page ?? f.page) === page ? words : undefined
}

/** The words to search `text` for so that `passage` is marked in it. */
export function wordsToFind(text: string, passage: string): string {
  return bestPhrase(text, passage) ?? passageSnippet(passage)
}
