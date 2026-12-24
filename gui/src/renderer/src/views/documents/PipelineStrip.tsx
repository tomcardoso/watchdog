// "Not yet added": everything vault.pipeline reports that hasn't become a document note —
// files waiting, queued or staged work, failures, set-aside files, a run in progress here or on another
// computer, and a run that stopped before it finished. Locks clear themselves (D293): nothing here
// offers to release one.

import { AlertTriangle, ChevronRight, Copy, FileWarning, Hourglass, Inbox, Laptop, Loader, RotateCw, Trash2, TriangleAlert, Workflow } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Badge, Button, Modal } from '@renderer/components/ui'
import { documentFailure, NOT_SAVED_GUIDE } from '@renderer/lib/failure'
import { GuideLink } from '@renderer/components/GuideLink'
import { fmtBytes, plural } from '@renderer/lib/format'
import { runAction } from '@renderer/lib/jobs'
import { runLockState } from '@renderer/lib/runlock'
import { useEngineGate } from '@renderer/lib/engine'
import { EngineWait } from '@renderer/components/EngineWait'
import { errorMessage, invalidate } from '@renderer/lib/rpc'
import { toast, useApp } from '@renderer/lib/store'
import type { PipelineState, SetAsideFolder } from '@shared/api'
import { EditDetailsButton, type DetailsTarget } from './EditDetails'

const SHOW = 40
const UNREADABLE = 'https://tomcardoso.github.io/watchdog/troubleshooting.html#a-file-could-not-be-read'

function FileList({ rows }: { rows: { key: string; name: string; why?: string | null; note?: { text: string; guide?: string; raw: string }; edit?: DetailsTarget }[] }) {
  return (
    <div className="pipe-files selectable">
      {rows.slice(0, SHOW).map((r) => (
        <div className="pipe-file" key={r.key}>
          <span className="name truncate" title={r.name}>{r.name}</span>
          {r.why && <span className="why truncate" title={r.why}>{r.why}</span>}
          {r.edit && <EditDetailsButton small target={r.edit} label={r.name} />}
          {r.note && <span className="note" title={r.note.raw}>{r.note.text}{r.note.guide && <> <GuideLink href={r.note.guide}>What to do</GuideLink></>}</span>}
        </div>
      ))}
      {rows.length > SHOW && <div className="pipe-more">and {rows.length - SHOW} more</div>}
    </div>
  )
}

/** Why a file is here, in plain words where Watchdog knows them; the recorded reason is on hover. */
function failureNote(reason: string | null | undefined, none: string) {
  const f = documentFailure(reason)
  return { text: f?.body ?? reason ?? none, guide: f?.guide, raw: reason ?? none }
}

export function PipelineStrip({ pipeline }: { pipeline: PipelineState }) {
  const openAdd = useApp((s) => s.openAdd)
  const vault = useApp((s) => s.project?.path ?? null)
  const engine = useEngineGate()
  const [open, setOpen] = useState<boolean | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [confirmRemove, setConfirmRemove] = useState<SetAsideFolder | null>(null)

  const p = pipeline
  const waiting = p.queued.filter((q) => !q.staged)
  const staged = p.queued.filter((q) => q.staged)
  const finalizing = p.pending_finalization
  const run = runLockState(p.locks)
  const remote = run !== null && (p.locks.chew?.where === 'elsewhere' || p.locks.ingest?.where === 'elsewhere')
  const groups =
    (p.incoming.length ? 1 : 0) + (waiting.length ? 1 : 0) + (staged.length || finalizing ? 1 : 0) +
    (p.failed.length ? 1 : 0) + (p.chew_failed.length ? 1 : 0) + (p.skipped.length ? 1 : 0) + (run ? 1 : 0) + (p.stopped_run ? 1 : 0)
  const attention = p.failed.length > 0 || p.chew_failed.length > 0 || !!p.stopped_run

  useEffect(() => {
    window.watchdog.prefs.get<boolean>('docsPipelineOpen').then((v) => setOpen(v === null || v === undefined ? attention : !!v)).catch(() => setOpen(attention))
  }, [attention])

  if (!groups) return null
  const expanded = open ?? false
  const toggle = () => {
    setOpen(!expanded)
    void window.watchdog.prefs.set('docsPipelineOpen', !expanded)
  }

  const requeue = async () => {
    setBusy('requeue')
    try {
      await runAction('requeue', {})
      toast({ kind: 'success', title: 'Put back with the documents waiting', body: 'Add documents again when you want them retried.' })
      invalidate('vault.', 'projects.', 'ingest.')
    } catch (e) {
      toast({ kind: 'error', title: 'Could not put them back', body: errorMessage(e) })
    } finally {
      setBusy(null)
    }
  }

  // Files that could not be read: back with the files waiting, then Add documents reads them again.
  const retryUnreadable = async () => {
    setBusy('unreadable-retry')
    try {
      await runAction('unreadable-retry', {})
      invalidate('vault.', 'projects.', 'ingest.')
      openAdd()
    } catch (e) {
      toast({ kind: 'error', title: 'Could not try them again', body: errorMessage(e) })
    } finally {
      setBusy(null)
    }
  }

  const removeSetAside = async (folder: SetAsideFolder) => {
    setBusy('remove')
    try {
      if (!vault) return
      const removed = await window.watchdog.files.trashSetAside(vault, folder)
      toast({ kind: 'success', title: `Moved ${plural(removed, 'file')} to the trash` })
      invalidate('vault.', 'projects.', 'ingest.')
      setConfirmRemove(null)
    } catch (e) {
      toast({ kind: 'error', title: 'Could not remove them', body: errorMessage(e) })
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="pipe" aria-label="Documents not yet added">
      <button className="pipe-head" aria-expanded={expanded} onClick={toggle}>
        <ChevronRight />
        <Workflow style={{ color: 'var(--text-2)' }} />
        <span className="pipe-title">Not yet added</span>
        <span className="pipe-summary">
          {p.incoming.length > 0 && <Badge icon={Inbox}>{p.incoming.length} waiting</Badge>}
          {waiting.length > 0 && <Badge icon={Hourglass}>{waiting.length} to send</Badge>}
          {(staged.length > 0 || finalizing) && <Badge icon={Hourglass}>{finalizing?.docs ?? staged.length} to finish</Badge>}
          {p.failed.length > 0 && <Badge tone="danger" icon={AlertTriangle}>{p.failed.length} failed</Badge>}
          {p.chew_failed.length > 0 && <Badge tone="warning" icon={FileWarning}>{p.chew_failed.length} unreadable</Badge>}
          {p.skipped.length > 0 && <Badge icon={Copy}>{p.skipped.length} set aside</Badge>}
          {run && <Badge tone="info" icon={remote ? Laptop : Loader}>{run.badge}</Badge>}
          {p.stopped_run && <Badge tone="warning" icon={TriangleAlert}>stopped early</Badge>}
        </span>
        <span className="spacer" />
        <span className="faint" style={{ fontSize: 'var(--fs-sm)' }}>{expanded ? 'Hide' : 'Show'}</span>
      </button>

      {expanded && (
        <div className="pipe-body">
          {!engine.ready && <EngineWait style={{ gridColumn: '1 / -1' }} />}
          {run && (
            <div className="pipe-group wide">
              <div className="pipe-group-head">{remote ? <Laptop style={{ color: 'var(--info)' }} /> : <Loader style={{ color: 'var(--info)' }} />}{run.title}</div>
              <p>{run.detail}</p>
            </div>
          )}

          {p.stopped_run && (
            <div className="pipe-group wide">
              <div className="pipe-group-head"><TriangleAlert style={{ color: 'var(--warning)' }} />Stopped before finishing</div>
              <p>{p.stopped_run}</p>
            </div>
          )}

          {p.incoming.length > 0 && (
            <div className="pipe-group">
              <div className="pipe-group-head"><Inbox style={{ color: 'var(--info)' }} />Waiting to be added <span className="n">{p.incoming.length}</span></div>
              <p>Files you have added or downloaded that haven't been read yet. Edit details sets where one came from before it is added.</p>
              <FileList rows={p.incoming.map((f) => ({ key: f.path, name: f.name, why: [fmtBytes(f.size), f.sidecar ? 'with details' : ''].filter(Boolean).join(' · '), edit: { path: f.path } }))} />
              <div className="pipe-actions"><Button size="sm" variant="primary" disabled={!engine.ready} onClick={() => openAdd()}>Add them</Button></div>
            </div>
          )}

          {waiting.length > 0 && (
            <div className="pipe-group">
              <div className="pipe-group-head"><Hourglass style={{ color: 'var(--text-2)' }} />Read, waiting for the model <span className="n">{waiting.length}</span></div>
              <p>Converted to text on this computer. The model has not read them yet.</p>
              <FileList rows={waiting.map((q) => ({ key: q.sha, name: q.filename, why: q.page_count ? plural(q.page_count, 'page') : null, edit: { sha: q.sha } }))} />
              <div className="pipe-actions"><Button size="sm" variant="primary" disabled={!engine.ready} onClick={() => openAdd()}>Extract them</Button></div>
            </div>
          )}

          {(staged.length > 0 || finalizing) && (
            <div className="pipe-group">
              <div className="pipe-group-head"><Hourglass style={{ color: 'var(--text-2)' }} />Read by the model, waiting to be written up <span className="n">{finalizing?.docs ?? staged.length}</span></div>
              <p>
                Their facts are kept but not yet in the investigation. Finishing merges duplicate entities, writes the notes and produces the briefing
                {finalizing ? ` (${plural(finalizing.docs, 'document')}, ${plural(finalizing.entities, 'entity', 'entities')})` : ''}. It is safe to run more than once, and nothing is lost.
              </p>
              {staged.length > 0 && <FileList rows={staged.map((q) => ({ key: q.sha, name: q.filename, why: !q.reason && q.page_count ? plural(q.page_count, 'page') : null, note: q.reason ? { text: `Could not be saved: ${q.reason}`, guide: NOT_SAVED_GUIDE, raw: q.reason } : undefined }))} />}
              <div className="pipe-actions"><Button size="sm" variant="primary" disabled={!engine.ready} onClick={() => openAdd()}>Finish them</Button></div>
            </div>
          )}

          {p.failed.length > 0 && (
            <div className="pipe-group">
              <div className="pipe-group-head"><AlertTriangle style={{ color: 'var(--danger)' }} />Could not be processed <span className="n">{p.failed.length}</span></div>
              <p>
                These were set aside so the rest of the batch could finish. Retry sends them to the model again now. Put back leaves them waiting for the next time you add documents.
              </p>
              <FileList rows={p.failed.map((f) => ({ key: f.sha, name: f.filename, note: failureNote(f.reason, 'No reason was recorded. Activity has the run’s output.') }))} />
              <div className="pipe-actions">
                <Button size="sm" variant="primary" icon={RotateCw} disabled={!engine.ready} onClick={() => window.dispatchEvent(new CustomEvent('wd:add', { detail: { retry: true } }))}>Retry</Button>
                <Button size="sm" loading={busy === 'requeue'} disabled={!engine.ready} onClick={requeue}>Put back</Button>
              </div>
            </div>
          )}

          {p.chew_failed.length > 0 && (
            <div className="pipe-group">
              <div className="pipe-group-head"><FileWarning style={{ color: 'var(--warning)' }} />Couldn't be read <span className="n">{p.chew_failed.length}</span></div>
              <p>
                Watchdog could not convert these to text, so they were set aside. Common causes are a password-protected PDF, a corrupted file or an unsupported format. If you fixed the file (removed the password, or downloaded or exported it again), remove these and add the fixed copy. Try again reads the same files again, for a cause that has passed, such as a download that failed.
              </p>
              <FileList rows={p.chew_failed.map((f) => ({ key: f.path, name: f.name, why: f.reason ? null : fmtBytes(f.size), note: f.reason ? { text: f.reason, guide: UNREADABLE, raw: f.reason } : undefined }))} />
              <div className="pipe-actions">
                <Button size="sm" variant="primary" icon={RotateCw} loading={busy === 'unreadable-retry'} disabled={!engine.ready} onClick={retryUnreadable}>Try again</Button>
                <Button size="sm" icon={Trash2} onClick={() => setConfirmRemove('failed')}>Remove</Button>
              </div>
            </div>
          )}

          {p.skipped.length > 0 && (
            <div className="pipe-group">
              <div className="pipe-group-head"><Copy style={{ color: 'var(--text-2)' }} />Set aside <span className="n">{p.skipped.length}</span></div>
              <p>
                Neither is an error. An exact copy of a document already added is set aside rather than processed twice. A file with no readable text, even after OCR, is set aside too. Open the original to check a very poor scan. Remove clears this list; the documents already added are not touched.
              </p>
              <FileList rows={p.skipped.map((f) => ({ key: f.path, name: f.name, why: f.reason ?? 'no readable text' }))} />
              <div className="pipe-actions">
                <Button size="sm" icon={Trash2} onClick={() => setConfirmRemove('skipped')}>Remove</Button>
              </div>
            </div>
          )}
        </div>
      )}
      <Modal
        open={confirmRemove !== null}
        onClose={() => setConfirmRemove(null)}
        title={confirmRemove === 'skipped' ? `Move ${plural(p.skipped.length, 'set-aside file')} to the trash?` : `Move ${plural(p.chew_failed.length, 'unreadable file')} to the trash?`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmRemove(null)}>Cancel</Button>
            <Button variant="danger" icon={Trash2} loading={busy === 'remove'} onClick={() => confirmRemove && void removeSetAside(confirmRemove)}>Move to trash</Button>
          </>
        }
      >
        <p style={{ margin: 0 }}>
          Watchdog’s copies of these files go to your computer’s trash, from where you can put them back until it is emptied. A file you chose with Add documents is still wherever you keep it.
        </p>
      </Modal>
    </section>
  )
}
