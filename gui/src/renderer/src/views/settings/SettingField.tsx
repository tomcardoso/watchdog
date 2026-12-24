// One setting as a form row: label, short description, the right control for its kind, a "More"
// disclosure for the full help, and current / default with a reset.

import { Check, ChevronRight, FolderOpen, RotateCcw } from 'lucide-react'
import { useState } from 'react'
import type { ModelChoice, SettingKey } from '@shared/api'
import { Button, Switch } from '@renderer/components/ui'
import { ModelPicker } from '@renderer/components/ModelPicker'
import { call, errorMessage, invalidate } from '@renderer/lib/rpc'

// What each setting is called. A key with no name here is spelled out, with acronyms capitalized.
const LABELS: Record<string, string> = {
  projects_dir: 'Investigations folder',
  reporter_name: 'Your name',
  ocr_languages: 'Languages of scanned pages',
  transcription_language: 'Language of recordings',
  auto_approve: 'Auto-approve',
  ask_cost_limit_usd: 'Ask Claude spending limit',
  identify_downloads: 'Tell websites Watchdog is downloading',
  wayback_save: 'Save to the Wayback Machine',
  claude_reads_notes: 'Let Claude read your notes',
  telemetry: 'Record of model calls',
  table_structure: 'Read tables in PDFs',
  chew_workers: 'Files read at once',
  chunk_workers: 'Parts of a large PDF read at once',
  default_skill: 'Record skill for every document',
  verify_extraction: 'Second-read check',
  extract_concurrency: 'Documents extracted at once',
  extract_token_budget: 'Tokens a minute',
  thin_extraction_words_per_fact: 'Few facts warning: words per fact',
  unreadable_text_letter_share: 'Unreadable text warning: share of words',
  classifier_effort: 'Effort: choosing the record type',
  extractor_effort: 'Effort: extraction',
  finalizer_effort: 'Effort: finishing',
  verifier_effort: 'Effort: second-read check',
  local_base_url: 'Local model address',
  embed_model: 'Search model',
  rerank_model: 'Search ranking model',
  dup_threshold: 'Possible duplicate threshold',
  save_reasoning: 'Save model reasoning',
  garbled_threshold: 'Garbled-text threshold',
  empty_extraction_min_words: 'Empty-extraction minimum words',
  openrouter_base_url: 'OpenRouter address',
  preprocess_timeout: 'PDF repair timeout'
}
const ACRONYMS: Record<string, string> = { ocr: 'OCR', url: 'URL', pdf: 'PDF', api: 'API' }

export const humanize = (key: string) => {
  if (LABELS[key]) return LABELS[key]
  const s = key.split('_').map((w) => ACRONYMS[w] ?? w).join(' ')
  return s.charAt(0).toUpperCase() + s.slice(1)
}
/** A stored value as words: a switch is on or off. */
const inWords = (v: string) => (v === 'true' ? 'on' : v === 'false' ? 'off' : v)
const asText = (v: unknown) => (v === null || v === undefined ? '' : String(v))

export function SettingField({ setting, models, efforts }: { setting: SettingKey & { is_set?: boolean }; models: ModelChoice[]; efforts: string[] }) {
  const { key, kind } = setting
  const saved = kind === 'secret' ? '' : asText(setting.current)
  const [draft, setDraft] = useState(saved)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [more, setMore] = useState(false)

  const save = async (value: string) => {
    setBusy(true)
    setError(null)
    try {
      await call('settings.set', { key, value })
      invalidate('settings.')
      setDone(true)
      setTimeout(() => setDone(false), 1800)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  const isSet = setting.is_set ?? (setting.current !== null && setting.current !== undefined && setting.current !== '')
  const defText = setting.default === null || setting.default === undefined || setting.default === '' ? 'not set' : inWords(String(setting.default))
  const dirty = draft !== saved

  const control = () => {
    switch (kind) {
      case 'bool': {
        const on = setting.current === null || setting.current === undefined ? !!setting.default : !!setting.current
        return <Switch checked={on} disabled={busy} onChange={(v) => void save(String(v))} label={humanize(key)} />
      }
      case 'choice':
      case 'effort': {
        const opts = setting.choices ?? (kind === 'effort' ? efforts : [])
        const cur = saved || asText(setting.default)
        return (
          <select className="select" aria-label={humanize(key)} value={cur} disabled={busy} onChange={(e) => void save(e.target.value)}>
            {opts.map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
            {cur && !opts.includes(cur) && <option value={cur}>{cur}</option>}
          </select>
        )
      }
      case 'model':
        return <ModelPicker value={saved} models={models} emptyLabel={`Default (${defText})`} onChange={(v) => void save(v)} disabled={busy} />
      default: {
        const inputType = kind === 'secret' ? 'password' : 'text'
        return (
          <div className="set-input-row">
            <input
              className="input"
              type={inputType}
              aria-label={humanize(key)}
              autoComplete="off"
              value={draft}
              inputMode={kind === 'int' || kind === 'float' ? 'decimal' : undefined}
              placeholder={kind === 'secret' ? (isSet ? `${setting.display} — type to replace` : 'Not set') : `Default: ${defText}`}
              onChange={(e) => {
                setDraft(e.target.value)
                setError(null)
              }}
              onKeyDown={(e) => e.key === 'Enter' && (dirty || kind === 'secret') && draft !== '' && void save(draft)}
            />
            {kind === 'path' && (
              <Button
                icon={FolderOpen}
                tip="Choose a folder"
                onClick={async () => {
                  const d = await window.watchdog.dialog.openFolder({ title: humanize(key), grant: key === 'projects_dir' ? 'new investigations' : undefined })
                  if (d) {
                    setDraft(d)
                    void save(d)
                  }
                }}
              />
            )}
            {(dirty || (kind === 'secret' && draft)) && (
              <Button variant="primary" loading={busy} onClick={() => void save(draft)}>
                Save
              </Button>
            )}
          </div>
        )
      }
    }
  }

  return (
    <div className="set-field">
      <div className="set-field-text">
        <div className="set-field-label">
          {humanize(key)}
          {done && (
            <span className="set-saved">
              <Check /> Saved
            </span>
          )}
        </div>
        <div className="set-field-short">{setting.short}</div>
        {setting.help && (
          <>
            <button className="set-disclose" aria-expanded={more} onClick={() => setMore(!more)} style={{ marginTop: 2 }}>
              <ChevronRight /> More
            </button>
            {more && <div className="set-help selectable">{setting.help}</div>}
          </>
        )}
      </div>
      <div className="set-field-control">
        {control()}
        {error && <div className="field-error">{error}</div>}
        <div className="set-meta">
          <span>
            {kind === 'secret' ? (isSet ? 'A value is stored' : 'Not set') : isSet ? `Current: ${inWords(setting.display)}` : `Using the default: ${defText}`}
          </span>
          {kind !== 'secret' && isSet && inWords(String(setting.current)) !== defText && (
            <button className="set-reset" disabled={busy} onClick={() => void save(setting.default === null || setting.default === undefined ? '' : String(setting.default))}>
              <RotateCcw /> Reset to default{defText !== 'not set' ? ` (${defText})` : ''}
            </button>
          )}
          {kind === 'secret' && isSet && (
            <button className="set-reset" disabled={busy} onClick={() => void save('')}>
              Remove
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
