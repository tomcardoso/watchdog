// Documents that nearly match one another, listed as one with its copies (D496).
import type { DocumentRow } from '@shared/api'

type Copyable = Pick<DocumentRow, 'sha' | 'copy_of'>

/** `rows` with every near copy folded behind the document that stands for it: the earliest one, or
 * the first copy in the list when a filter left the earliest out. `copiesOf` counts what is behind
 * each. Order is kept. */
export function foldCopies<T extends Copyable>(rows: T[]): { rows: T[]; copiesOf: Map<string, number> } {
  const root = (d: T) => d.copy_of ?? d.sha
  const stands = new Map<string, string>()
  for (const d of rows) if (!stands.has(root(d)) || !d.copy_of) stands.set(root(d), d.sha)
  const copiesOf = new Map<string, number>()
  const out = rows.filter((d) => {
    const s = stands.get(root(d))!
    if (s === d.sha) return true
    copiesOf.set(s, (copiesOf.get(s) ?? 0) + 1)
    return false
  })
  return { rows: out, copiesOf }
}
