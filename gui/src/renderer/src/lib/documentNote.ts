// What a document note holds besides what the document screen already shows in its own tabs.

const GENERATED = new Set(['summary', 'key facts', 'entities mentioned'])

/** A document note's text without its title, its file links and the sections Watchdog writes. */
export function withoutGenerated(body: string): string {
  let keep = true
  return body
    .split('\n')
    .filter((line) => {
      const h = /^##?\s+(.*?)\s*$/.exec(line)
      if (h) keep = !GENERATED.has(h[1].toLowerCase())
      return keep && !/^#\s/.test(line) && !/^\*\*(Source file|Full text):\*\*/.test(line)
    })
    .join('\n')
    .trim()
}
