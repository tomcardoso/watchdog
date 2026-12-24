// Skills, appearance, vault check, setup and about.

import { RepairRecords } from '@renderer/components/RepairRecords'
import { BookOpen, CheckCircle2, ExternalLink, FolderOpen, MinusCircle, Monitor, Moon, RefreshCw, Search, Sun, Wrench, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { BackendStatus, SetupModels } from '@shared/api'
import { EngineActions, EngineProgressView, useEngine } from '@renderer/views/onboarding/EngineInstall'
import { Badge, Button, Callout, Empty, ErrorNote, Modal, Progress, Segmented, Skeleton, Spinner } from '@renderer/components/ui'
import { Markdown } from '@renderer/components/Markdown'
import { toast, useApp, Theme } from '@renderer/lib/store'
import { call, errorMessage, useEvent, useRpc } from '@renderer/lib/rpc'
import { plural } from '@renderer/lib/format'
import { runAction } from '@renderer/lib/jobs'

export function SkillsPanel() {
  const q = useRpc('skills.list', {})
  const [open, setOpen] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  const text = useRpc('skills.read', open ? { name: open } : null)
  if (q.isLoading) return <Skeleton h={300} />
  if (q.error) return <ErrorNote error={q.error} retry={() => void q.refetch()} />
  const { skills, user_dir } = q.data!
  const shown = skills.filter((s) => `${s.name} ${s.description}`.toLowerCase().includes(filter.toLowerCase()))
  return (
    <div className="col" style={{ gap: 18 }}>
      <Callout tone="info" title="Record skills tell the extractor how to read a kind of document">
        Each skill describes what matters in, say, a court filing or a procurement contract. Watchdog picks one per document, or you can pin one. Add your own by placing a markdown file in{' '}
        <span className="mono selectable">{user_dir}</span>.
        <div style={{ marginTop: 8 }}>
          <Button size="sm" icon={FolderOpen} onClick={() => window.watchdog.shell.openPath(user_dir)}>Show in folder</Button>
        </div>
      </Callout>
      <div className="input-group" style={{ maxWidth: 360 }}>
        <Search />
        <input className="input" placeholder="Filter skills" value={filter} onChange={(e) => setFilter(e.target.value)} />
      </div>
      <div className="set-skills">
        {shown.map((s) => (
          <button key={s.name} className="set-skill" onClick={() => setOpen(s.name)}>
            <div className="row">
              <span style={{ fontWeight: 600 }} className="grow truncate">{s.name}</span>
              {s.source === 'user' && <Badge tone="accent">Yours</Badge>}
            </div>
            <div className="muted clamp-2" style={{ fontSize: 'var(--fs-sm)' }}>{s.description}</div>
          </button>
        ))}
        {!shown.length && <Empty icon={BookOpen} title="No skill matches">Try a different word.</Empty>}
      </div>
      <Modal open={!!open} onClose={() => setOpen(null)} title={open ?? ''} sub="Record skill" width="xwide">
        {text.isLoading ? <Spinner size="lg" /> : text.error ? <ErrorNote error={text.error} /> : <Markdown text={text.data?.text ?? ''} />}
      </Modal>
    </div>
  )
}

export function AppearancePanel() {
  const theme = useApp((s) => s.theme)
  const setTheme = useApp((s) => s.setTheme)
  const info = useRpc('app.info', {})
  const [be, setBe] = useState<BackendStatus | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    void window.watchdog.backend.status().then(setBe).catch(() => undefined)
  }, [])
  const run = async (fn: () => Promise<BackendStatus>) => {
    setBusy(true)
    try {
      setBe(await fn())
    } catch (e) {
      toast({ kind: 'error', title: 'Backend', body: errorMessage(e) })
    } finally {
      setBusy(false)
    }
  }
  const i = info.data
  return (
    <div className="col" style={{ gap: 22 }}>
      <section className="card set-card">
        <div className="set-card-head"><div><div className="card-title">Theme</div><div className="card-sub">System follows your computer’s light or dark setting.</div></div></div>
        <div style={{ padding: '4px 18px 18px' }}>
          <Segmented<Theme> value={theme} onChange={setTheme} options={[{ value: 'system', label: 'System', icon: Monitor }, { value: 'light', label: 'Light', icon: Sun }, { value: 'dark', label: 'Dark', icon: Moon }]} />
        </div>
      </section>
      <section className="card set-card">
        <div className="set-card-head">
          <div><div className="card-title">Python backend</div><div className="card-sub">The Watchdog program the app runs behind the scenes.</div></div>
          <span className="spacer" />
          {be && <Badge tone={be.state === 'ready' ? 'success' : be.state === 'error' ? 'danger' : undefined}>{be.state === 'ready' ? 'Running' : be.state}</Badge>}
        </div>
        <dl className="kv" style={{ padding: '4px 18px 8px' }}>
          <dt>Python</dt><dd className="mono selectable">{i?.python ?? be?.python ?? '—'}</dd>
          <dt>Version</dt><dd>{i?.python_version ?? '—'}</dd>
          <dt>Found through</dt><dd>{be?.source ? { env: 'WATCHDOG_PYTHON', settings: 'your choice in this app', managed: 'Watchdog’s own engine', path: 'the system path', dev: 'development checkout' }[be.source] ?? be.source : '—'}</dd>
          <dt>Platform</dt><dd>{i?.platform ?? '—'}</dd>
          <dt>Settings file</dt><dd className="mono selectable">{i?.config_file ?? '—'}</dd>
          <dt>Data folder</dt><dd className="mono selectable">{i?.watchdog_home ?? '—'}</dd>
        </dl>
        {be?.message && be.state === 'error' && <Callout tone="danger" style={{ margin: '0 18px 12px' }}>{be.message}</Callout>}
        <div className="row" style={{ padding: '4px 18px 18px', gap: 8 }}>
          <Button icon={RefreshCw} loading={busy} onClick={() => void run(() => window.watchdog.backend.restart())}>Restart backend</Button>
          <Button onClick={() => void run(() => window.watchdog.backend.choosePython())}>Choose Python…</Button>
        </div>
      </section>
    </div>
  )
}

export function DoctorPanel() {
  const q = useRpc('projects.doctor', {})
  const [checked, setChecked] = useState(0)
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="muted" style={{ maxWidth: '64ch', lineHeight: 1.55 }}>
        Checks every registered investigation for a folder that has moved or been deleted, or one that is no longer a Watchdog vault. Nothing is changed; each problem comes with the fix.
      </div>
      <div><Button icon={RefreshCw} loading={q.isFetching} onClick={() => { setChecked(checked + 1); void q.refetch() }}>Check again</Button></div>
      <Leftovers />
      {q.isLoading ? <Skeleton h={120} /> : q.error ? <ErrorNote error={q.error} retry={() => void q.refetch()} /> : q.data!.issues.length === 0 ? (
        <Callout tone="success" title="Every investigation looks healthy" />
      ) : (
        <div className="col" style={{ gap: 10 }}>
          <div className="faint">{plural(q.data!.issues.length, 'problem')} found</div>
          {q.data!.issues.map((it, n) => (
            <div key={n} className="card card-pad">
              <div style={{ fontWeight: 620 }}>{it.name}</div>
              <div className="mono faint selectable" style={{ fontSize: 11.5, margin: '2px 0 8px' }}>{it.path}</div>
              <div style={{ color: 'var(--danger)' }}>{it.problem}</div>
              <div className="muted" style={{ marginTop: 4 }}>{it.suggestion}</div>
              <RepairRecords issue={it} />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/** Conversations and run output of investigations deleted before Watchdog removed them with the
 * folder (D506). Shown only when there are any. */
function Leftovers() {
  const q = useRpc('projects.leftovers', {})
  const [busy, setBusy] = useState(false)
  const folders = q.data ?? []
  if (!folders.length) return null
  const remove = async () => {
    setBusy(true)
    try {
      const done = await runAction<{ left: string[] }>('forget-leftovers', { folders }, null)
      useApp.getState().setJobs(await call('jobs.list', {}))
      if (done.left.length) toast({ kind: 'error', title: 'Some files could not be removed', body: done.left.join('\n'), sticky: true })
      else toast({ kind: 'success', title: 'Conversations and run output deleted' })
    } catch (e) {
      toast({ kind: 'error', title: 'They could not be deleted', body: errorMessage(e) })
    } finally {
      setBusy(false)
      void q.refetch()
    }
  }
  return (
    <Callout tone="warning" title="Conversations left from deleted investigations">
      Watchdog still holds conversations or the output of past runs for {plural(folders.length, 'investigation')} whose folder is gone. If you moved the folder instead, add it back to the list or leave these.
      <ul className="mono selectable" style={{ margin: '6px 0 8px', paddingLeft: 18, fontSize: 11.5 }}>
        {folders.map((f) => <li key={f}>{f}</li>)}
      </ul>
      <Button size="sm" variant="danger" loading={busy} onClick={() => void remove()}>Delete permanently</Button>
    </Callout>
  )
}

const HELPER_NOTES: Record<string, string> = {
  qpdf: 'Optional. Used only to repair damaged or protected PDFs. Without it, Watchdog skips that fallback.',
  ghostscript: 'Optional. Used only to re-render problem PDFs. Without it, Watchdog skips that fallback.',
  'Tesseract OCR': 'Optional. Watchdog reads scanned pages with its own built-in engine.'
}
const MODEL_LABELS: [keyof SetupModels, string, string][] = [
  ['docling', 'Document conversion models (Docling)', 'Reads PDFs and scans. Downloaded the first time a document is converted if missing.'],
  ['gliner', 'Name-detection model (GLiNER)', 'Finds people, organizations and places on your computer. Downloaded on first use if missing.'],
  ['embedding', 'Search embedding model', 'Ranks passages by meaning. Downloaded on first use if missing.'],
  ['reranker', 'Search reranker', 'Orders the best matches. Downloaded on first use if missing.']
]

/** A piece downloaded from here as a job (`setup.downloadModel`, D273, D357): its progress while it
 * runs, and a toast when it ends. */
function useDownloadJob(model: 'transcription' | 'capture', say: { done: string; failed: string }, onDone: () => void) {
  const [jobId, setJobId] = useState<string | null>(null)
  const job = useApp((s) => (jobId ? s.jobs[jobId] : undefined))
  const running = !!jobId && (!job || job.state === 'running')
  useEvent('job.finished', (e) => {
    if (e.job.id !== jobId) return
    setJobId(null)
    onDone()
    if (e.job.state === 'done') toast({ kind: 'success', title: say.done })
    else if (e.job.state === 'failed') toast({ kind: 'error', title: say.failed, body: 'Check the internet connection and try again. Activity has the details.' })
  })
  const start = async () => {
    try {
      const j = await call('setup.downloadModel', { model })
      setJobId(j.id)
    } catch (e) {
      toast({ kind: 'error', title: 'Could not start the download', body: errorMessage(e) })
    }
  }
  return { job, running, start }
}

/** The speech-to-text model (D273): fetched the first time a recording is added, or here ahead of
 * time, for example before travelling somewhere without a reliable connection. */
function TranscriptionModel({ m, onDone }: { m: SetupModels; onDone: () => void }) {
  const { job, running, start } = useDownloadJob(
    'transcription',
    { done: 'Transcription model downloaded', failed: 'The transcription model could not be downloaded' },
    onDone
  )
  const size = m.transcription_size_mb ? `${m.transcription_size_mb.toLocaleString('en-CA')} MB` : ''
  return (
    <div className="set-check">
      {m.transcription ? <CheckCircle2 style={{ color: 'var(--success)' }} /> : <MinusCircle style={{ color: 'var(--text-3)' }} />}
      <div className="grow">
        <div style={{ fontWeight: 560 }}>Transcription model ({m.transcription_model}{size ? `, ${size}` : ''})</div>
        {!m.transcription && (
          <div className="muted" style={{ fontSize: 'var(--fs-sm)', marginTop: 2 }}>
            Turns audio and video into text on this computer. Downloaded the first time you add a recording, or now.
          </div>
        )}
        {running && job && (
          <div style={{ marginTop: 8 }}>
            <Progress value={job.progress.done} max={job.progress.total ?? 1} indeterminate={!job.progress.total} />
            <div className="faint" style={{ fontSize: 'var(--fs-xs)', marginTop: 4 }}>{job.progress.current ?? 'Starting'}</div>
          </div>
        )}
      </div>
      {!m.transcription && (
        <Button size="sm" loading={running} disabled={running} onClick={() => void start()}>
          Download now
        </Button>
      )}
    </div>
  )
}

/** The capture browser (D357): Playwright and Chromium, installed from here because nothing else
 * installs them. No byte progress, so a spinner on the button stands for it. */
function CaptureBrowser({ ok, onDone }: { ok: boolean; onDone: () => void }) {
  const { running, start } = useDownloadJob(
    'capture',
    { done: 'Capture browser installed', failed: 'The capture browser could not be installed' },
    onDone
  )
  return (
    <div className="set-check">
      {ok ? <CheckCircle2 style={{ color: 'var(--success)' }} /> : <MinusCircle style={{ color: 'var(--text-3)' }} />}
      <div className="grow">
        <div style={{ fontWeight: 560 }}>Capture browser (about 150 MB)</div>
        {!ok && (
          <div className="muted" style={{ fontSize: 'var(--fs-sm)', marginTop: 2 }}>
            {running
              ? 'Installing. This can take a few minutes.'
              : 'Lets web pages be saved as full snapshots, with images and client-rendered content. Without it, pages are saved as sanitized text.'}
          </div>
        )}
      </div>
      {!ok && (
        <Button size="sm" loading={running} disabled={running} onClick={() => void start()}>
          Download now
        </Button>
      )}
    </div>
  )
}

export function SetupPanel() {
  const q = useRpc('setup.check', {})
  const models = useRpc('setup.models', {})
  const install = useEngine()
  const eng = install.status
  const run = install.run
  // The background phase (D272), or a run that stopped: shown first, with its steps and log.
  // A run that finished with a download warning counts as complete, but keeps its card: the
  // warning and the log that explains it (a certificate error, say) are shown nowhere else.
  const warned = run?.state === 'done' && run.steps.some((s) => s.state === 'warning')
  const missed = warned && run.steps.some((s) => s.state === 'warning' && !s.broken)
  const unfinished = !!eng && (!eng.complete || run?.state === 'running' || run?.state === 'failed' || run?.state === 'cancelled' || warned)
  useEffect(() => {
    if (run?.state === 'done') void models.refetch()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.state])
  if (q.isLoading) return <Skeleton h={300} />
  if (q.error) return <ErrorNote error={q.error} retry={() => void q.refetch()} />
  const c = q.data!
  const m = models.data
  const Item = ({ ok, label, hint, optional }: { ok: boolean; label: string; hint?: string | null; optional?: boolean }) => (
    <div className="set-check">
      {ok ? <CheckCircle2 style={{ color: 'var(--success)' }} /> : optional ? <MinusCircle style={{ color: 'var(--text-3)' }} /> : <XCircle style={{ color: 'var(--danger)' }} />}
      <div className="grow">
        <div style={{ fontWeight: 560 }}>{label}</div>
        {!ok && hint && <div className="muted" style={{ fontSize: 'var(--fs-sm)', marginTop: 2 }}>{hint}</div>}
      </div>
    </div>
  )
  const repair = async () => {
    const yes = await window.watchdog.dialog.confirm({
      title: 'Repair or reinstall the engine?',
      message: 'Watchdog will remove its private Python environment and install it again.',
      detail: 'Your investigations, settings and downloaded models are not touched. This needs an internet connection and can take several minutes.',
      confirm: 'Reinstall'
    })
    if (yes) void window.watchdog.engine.reinstall()
  }
  const fetchModels = async () => {
    await window.watchdog.engine.install()
    void models.refetch()
  }
  return (
    <div className="col" style={{ gap: 18 }}>
      {unfinished && (
        <section className="card set-card">
          <div className="set-card-head">
            <div>
              <div className="card-title">{run?.state === 'running' ? 'Finishing setup' : run?.state === 'failed' || run?.state === 'cancelled' ? 'Setup did not finish' : missed ? 'Setup finished, with some downloads missing' : warned ? 'Setup finished, but some pieces don’t work' : 'Setup is not finished'}</div>
              <div className="card-sub">
                {warned && !missed
                  ? 'Everything was downloaded, but a library Watchdog uses does not start on this computer.'
                  : warned
                  ? 'Open the details below to see what went wrong. Each missing piece is downloaded again the first time it is needed.'
                  : 'Watchdog downloads its document and search libraries and its local models in the background. Adding documents waits until they are in place; everything else works now. If the app is closed or the connection drops, setup continues the next time Watchdog opens.'}
              </div>
            </div>
          </div>
          <div style={{ padding: '4px 18px 18px' }} className="col gap-16">
            {run && run.state !== 'idle' && <EngineProgressView eng={install} />}
            <div className="row" style={{ gap: 8 }}>
              <EngineActions eng={install} primary="Finish setup" />
              {missed && <Button variant="primary" onClick={() => void fetchModels()}>Try the downloads again</Button>}
            </div>
          </div>
        </section>
      )}
      <section className="card set-card">
        <div className="set-card-head">
          <div><div className="card-title">Engine</div><div className="card-sub">The private Python environment Watchdog runs in, installed and kept up to date by the app.</div></div>
        </div>
        <dl className="kv" style={{ padding: '4px 18px 8px' }}>
          <dt>Status</dt><dd>{eng?.engine === 'ready' ? (eng.complete ? 'Installed' : 'Installed; finishing setup in the background') : eng?.usingExternal ? 'Using another Watchdog installation' : eng?.engine === 'outdated' ? 'Needs an update' : 'Not installed'}</dd>
          <dt>Version</dt><dd>{eng?.installedVersion ?? '—'}</dd>
          <dt>Location</dt><dd className="mono selectable">{eng?.usingExternal ?? eng?.dir ?? '—'}</dd>
        </dl>
        <div className="row wrap" style={{ padding: '4px 18px 18px', gap: 8 }}>
          <Button icon={Wrench} disabled={!eng?.canInstall} onClick={() => void repair()}>Repair or reinstall the engine</Button>
          <Button icon={RefreshCw} disabled={!eng?.canInstall} onClick={() => void fetchModels()}>Download missing models</Button>
        </div>
      </section>
      <section className="card set-card">
        <div className="set-card-head"><div className="card-title">Models</div></div>
        <div style={{ padding: '0 18px 10px' }}>
          {MODEL_LABELS.map(([key, label, hint]) => (m ? <Item key={key} ok={m[key] !== false} label={label} hint={hint} optional /> : null))}
          {m && <Item ok={!!m.ocr} label={m.ocr ? `Text recognition for scans (${m.ocr})` : 'Text recognition for scans'} hint="No OCR engine is installed. Repair the engine to add one." />}
          {m && m.transcription_model && <TranscriptionModel m={m} onDone={() => void models.refetch()} />}
        </div>
      </section>
      <section className="card set-card">
        <div className="set-card-head"><div className="card-title">Helper tools</div></div>
        <div style={{ padding: '0 18px 10px' }}>
          {m && <Item ok={!!m.claude_cli} label="Claude (for Ask Claude and Research)" hint="Comes with the engine. Repair the engine if it is missing." />}
          {c.deps.filter((d) => d.label !== 'Claude Code').map((d) => <Item key={d.label} ok={d.ok} label={d.ok ? d.label : `${d.label} is not installed`} hint={HELPER_NOTES[d.label] ?? d.hint} optional />)}
        </div>
      </section>
      <section className="card set-card">
        <div className="set-card-head"><div className="card-title">Add-ons</div></div>
        <div style={{ padding: '0 18px 10px' }}>
          <CaptureBrowser ok={c.playwright} onDone={() => void q.refetch()} />
        </div>
      </section>
      <section className="card set-card">
        <div className="set-card-head"><div className="card-title">Where things are</div></div>
        <div style={{ padding: '0 18px 10px' }}>
          <Item ok={!!c.projects_dir} label={c.projects_dir ? `Investigations folder: ${c.projects_dir}` : 'Investigations folder'} hint="Not chosen yet. Set it under General in Settings." />
          <Item ok={c.config_exists} label="Settings file" hint="Created the first time you save a setting." />
        </div>
      </section>
    </div>
  )
}

export function AboutPanel() {
  const info = useRpc('app.info', {})
  const link = (label: string, url: string) => (
    <Button icon={ExternalLink} onClick={() => void window.watchdog.shell.openExternal(url)}>{label}</Button>
  )
  return (
    <div className="col" style={{ gap: 18 }}>
      <section className="card card-pad">
        <div style={{ fontSize: 'var(--fs-xl)', fontWeight: 660 }}>Watchdog</div>
        <div className="muted" style={{ margin: '4px 0 14px' }}>
          Version <span className="tnum">{window.watchdog.appVersion}</span> · engine <span className="tnum">{info.data?.version ?? '—'}</span>
        </div>
        <div className="muted" style={{ maxWidth: '60ch', lineHeight: 1.55, marginBottom: 16 }}>
          Turns public-records documents into a linked, sourced investigation vault. Open source, and it runs on your computer.
        </div>
        <div className="row wrap" style={{ gap: 8 }}>
          {link('GitHub', 'https://github.com/tomcardoso/watchdog')}
          {link('Report an issue', 'https://github.com/tomcardoso/watchdog/issues')}
          {link('Install guide', 'https://tomcardoso.github.io/watchdog/install.html')}
        </div>
      </section>
    </div>
  )
}
