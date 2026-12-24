// One line on what a provider may do with the text it receives, with a link to its own page.
import { PROVIDER_TERMS, TERMS_CHECKED } from '@renderer/lib/providerTerms'

export function TermsNote({ provider }: { provider: string }) {
  const t = PROVIDER_TERMS[provider]
  if (!t) return null
  return (
    <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>
      {t.text}{' '}
      <a href={t.url} onClick={(e) => { e.preventDefault(); void window.watchdog.shell.openExternal(t.url) }}>{t.link}</a>
      {' '}(as of {TERMS_CHECKED}).
    </div>
  )
}
