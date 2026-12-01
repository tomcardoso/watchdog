// What makes an Ask Claude answer actionable: a slash command Claude suggests ("run
// `/watchdog-wiki` next") becomes a button that puts it in the composer, and a page it saved
// (`wiki/<slug>.md`, `queries/<slug>.md`, `briefings/…`) becomes a link that opens it in Reports.
// Plain text in, markdown out; code blocks are left as written.

const CODE = /(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`)/g
const PAGE = /^(?:queries|wiki|briefings)\/[^\s`|[\]]+\.md$/
const BARE_PAGE = /(^|[\s])((?:queries|wiki|briefings)\/[\w./-]+?\.md)(?=$|[\s.,;:!?)])/g

/** `wdcmd:` link for a command and its arguments, as the Markdown component expects. */
export const commandHref = (text: string) => 'wdcmd:' + encodeURIComponent(text)
export const commandFromHref = (href: string) => decodeURIComponent(href.slice('wdcmd:'.length))

export function chatLinks(md: string, commands: string[]): string {
  const known = new Set(commands)
  const escape = (s: string) => s.replace(/([[\]\\])/g, '\\$1')
  const bareCommand = new RegExp(`(^|[\\s(])(${commands.map((c) => c.replace(/[-/]/g, '\\$&')).join('|')})(?![\\w-])`, 'g')
  return md
    .split(CODE)
    .map((part, i) => {
      if (i % 2) {
        if (!part.startsWith('`') || part.startsWith('```')) return part
        const inner = part.slice(1, -1).trim()
        const cmd = /^(\/[\w-]+)(?:\s+(.*))?$/.exec(inner)
        if (cmd && known.has(cmd[1].toLowerCase())) return `[${escape(inner)}](${commandHref(inner)})`
        if (PAGE.test(inner)) return `[[${inner}|${inner}]]`
        return part
      }
      let out = part.replace(BARE_PAGE, (_m, pre: string, path: string) => `${pre}[[${path}|${path}]]`)
      if (commands.length) out = out.replace(bareCommand, (_m, pre: string, name: string) => `${pre}[${name}](${commandHref(name)})`)
      return out
    })
    .join('')
}
