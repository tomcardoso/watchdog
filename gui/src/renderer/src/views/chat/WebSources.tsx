// Sources Claude found on the web and offered to keep (D506): a strip above the conversation. Kept
// sources are downloaded into incoming/ and added like any other document, which is the only way
// anything from the web becomes part of the investigation.

import { AlertTriangle, Download, ExternalLink, Globe, RotateCw, X } from 'lucide-react'
import { useState } from 'react'
import { Badge, Button } from '@renderer/components/ui'
import { call, errorMessage, invalidate, useRpc } from '@renderer/lib/rpc'
import { startJob, waitForJob } from '@renderer/lib/jobs'
import { investigationName, isElsewhere, switchTo } from '@renderer/lib/investigation'
import { plural } from '@renderer/lib/format'
import { navigate, toast, useApp } from '@renderer/lib/store'

function useDownload() {
  const [busy, setBusy] = useState(false)
  const go = async (n: number) => {
    setBusy(true)
    try {
      const vault = useApp.getState().project?.path ?? null
      const job = await startJob('research-fetch', {}, `Download ${plural(n, 'source')}`, 'research-fetch', vault)
      toast({ kind: 'info', title: 'Downloading sources', body: 'Each is checked and saved with a note of where it came from, ready to add.', action: { label: 'Show output', run: () => navigate({ view: 'activity', job: job.id }) } })
      void waitForJob(job.id).then((j) => {
        invalidate('research.status')
        if (j.state !== 'done') return
        // The download may finish after the reporter has opened another investigation: say
        // which one the sources went to, and add them there.
        const elsewhere = isElsewhere(vault) ? investigationName(vault) : null
        toast({
          kind: 'success',
          title: elsewhere ? `Sources downloaded to ${elsewhere}` : 'Sources downloaded',
          body: elsewhere ? `Switch to ${elsewhere} to add them.` : 'Add them to read and extract them.',
          action: {
            label: elsewhere ? `Switch to ${elsewhere} and add them` : 'Add them',
            run: () => void (elsewhere && vault ? switchTo(vault) : Promise.resolve(true)).then((ok) => ok && useApp.getState().openAdd())
          }
        })
      })
    } catch (e) {
      toast({ kind: 'error', title: 'Could not start the download', body: errorMessage(e) })
    } finally {
      setBusy(false)
    }
  }
  return { busy, go }
}

/** A download error in plain words: the site refused, it didn't answer in time, or something else. */
function why(error: string): string {
  if (/HTTP 40[13]/.test(error)) return 'the site refused the download'
  if (/HTTP 404|HTTP 410/.test(error)) return 'the page no longer exists'
  if (/HTTP \d+/.test(error)) return 'the site returned an error'
  if (/timed out/i.test(error)) return 'the site took too long to answer'
  if (/only http|public|private|refused: /i.test(error) && !/fetch/i.test(error)) return 'the address can’t be downloaded'
  return 'it couldn’t be fetched'
}

export function WebSources({ live }: { live: boolean }) {
  const vault = useApp((s) => s.project!.path)
  const q = useRpc('research.status', { vault }, { refetchInterval: live ? 4000 : false })
  const dl = useDownload()
  const [open, setOpen] = useState(false)
  const [removing, setRemoving] = useState(false)
  const all = q.data?.queued ?? []
  const fresh = all.filter((s) => !s.failed)
  const failed = all.filter((s) => s.failed)
  if (!all.length) return null
  // Sources that failed stay queued so they can be tried again (D346); they are shown as failed,
  // with the reason, never as still waiting to download.
  const remove = async (urls: string[]) => {
    setRemoving(true)
    try {
      await call('research.dismiss', { vault, urls })
      invalidate('research.status')
    } catch (e) {
      toast({ kind: 'error', title: 'Could not remove them', body: errorMessage(e) })
    } finally {
      setRemoving(false)
    }
  }
  return (
    <div className="chat-strip">
      {fresh.length > 0 && (
        <div className="row" style={{ gap: 10 }}>
          <Globe style={{ width: 16, height: 16, color: 'var(--text-3)' }} />
          <button className="chat-strip-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
            {plural(fresh.length, 'source')} from the web
          </button>
          <span className="faint" style={{ fontSize: 'var(--fs-sm)' }}>Kept sources are downloaded, then added like any document.</span>
          <span className="spacer" />
          <Button size="sm" variant="primary" icon={Download} loading={dl.busy} onClick={() => void dl.go(all.length)}>
            Keep {fresh.length === 1 ? 'this source' : 'these sources'}
          </Button>
          <Button size="sm" variant="ghost" icon={X} loading={removing} onClick={() => void remove(fresh.map((s) => s.url))}>Don’t keep</Button>
        </div>
      )}
      {failed.length > 0 && (
        <div className="row" style={{ gap: 10, marginTop: fresh.length ? 8 : 0 }}>
          <AlertTriangle style={{ width: 16, height: 16, color: 'var(--warning)' }} />
          <button className="chat-strip-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
            {failed.length === 1 ? '1 source couldn’t be downloaded' : `${failed.length} sources couldn’t be downloaded`}
          </button>
          <span className="faint" style={{ fontSize: 'var(--fs-sm)' }}>{failed.length === 1 ? why(failed[0].failed!.error) : 'Show them for the reasons.'}</span>
          <span className="spacer" />
          {fresh.length === 0 && (
            <Button size="sm" icon={RotateCw} loading={dl.busy} onClick={() => void dl.go(all.length)}>Try again</Button>
          )}
          <Button size="sm" variant="ghost" icon={X} loading={removing} onClick={() => void remove(failed.map((s) => s.url))}>Remove</Button>
        </div>
      )}
      {open && (
        <ul className="chat-strip-list">
          {all.map((s) => (
            <li key={s.url}>
              <div className="grow" style={{ minWidth: 0 }}>
                <div className="truncate" style={{ fontWeight: 560 }}>{s.title || s.url}</div>
                <button className="chat-url truncate" onClick={() => void window.watchdog.shell.openExternal(s.url)}>{s.url}<ExternalLink /></button>
                {s.failed ? (
                  <div style={{ fontSize: 'var(--fs-sm)', color: 'var(--warning)' }} title={s.failed.error}>
                    Not downloaded: {why(s.failed.error)}{s.failed.attempts > 1 ? ` (tried ${s.failed.attempts} times)` : ''}. You can open it in your browser and save it yourself.
                  </div>
                ) : (
                  s.relevance && <div className="muted clamp-2" style={{ fontSize: 'var(--fs-sm)' }}>{s.relevance}</div>
                )}
              </div>
              {s.source_type && <Badge>{s.source_type.replace(/-/g, ' ')}</Badge>}
              <Button size="sm" variant="ghost" icon={X} tip="Leave this one out" disabled={removing} onClick={() => void remove([s.url])} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
