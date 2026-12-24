// Add documents: the `add` operation, the core workflow. Choose, then one track (D413): Read (local,
// no model) → the public-records gate → Extract → Write up → Brief. Nothing is sent to a model before the gate has been acknowledged
// (or auto-approve, which the run itself honours, applies). A run with every stage on a model
// server on this computer has no gate (D306): the preflight says so and the run decides it again.
// A document partly in another language always stops at the gate (D383): it asks whether to read
// those scanned pages again in their language, on this computer, before anything is sent.
// When the pause would not be shown anyway (auto-approve, or every stage on this computer), the
// run reads and extracts side by side (D431): one `add` job with `overlap`, whose documents go to
// the model as they are read. A document partly in another language is held back for the
// question, asked once the run ends.

import {
  ArrowRight, Check, ChevronDown, ChevronRight, Circle, FilePlus2, FolderInput, RefreshCw, ShieldAlert, X, CircleCheck, CircleX, Calculator
} from 'lucide-react'
import { ReactNode, useEffect, useRef, useState } from 'react'
import { Badge, Button, Callout, Empty, Field, Modal, Skeleton, Spinner, Switch } from '@renderer/components/ui'
import { costLine, timeLine } from '@renderer/lib/costLine'
import { GuideLink } from '@renderer/components/GuideLink'
import { documentFailure, NOT_SAVED_GUIDE, runFailure, type RunResult } from '@renderer/lib/failure'
import { basename, fmtCost, plural } from '@renderer/lib/format'
import { showAddFlow, startJob, stopJob, waitForJob, waitingText } from '@renderer/lib/jobs'
import { useEngineGate } from '@renderer/lib/engine'
import { EngineWait } from '@renderer/components/EngineWait'
import { BillingNote, billingBlocked } from '@renderer/components/BillingNote'
import { call, errorMessage, useRpc } from '@renderer/lib/rpc'
import { navigate, toast, useApp, useVault } from '@renderer/lib/store'
import { ElsewhereNote } from '@renderer/components/ElsewhereNote'
import { investigationName, isElsewhere, switchTo } from '@renderer/lib/investigation'
import { progressText, STAGE_LABELS } from '@renderer/shell/JobDock'
import { pageRanges } from '@renderer/lib/readIn'
import { buildTrack, stepList, type Track } from '@renderer/lib/addTrack'
import { RunTrack } from '@renderer/components/RunTrack'
import type { ChewFile, Effort, Estimate, Job, LanguageQuestion, Preflight, RunOptions, SetAsideFile } from '@shared/api'

type Phase = 'choose' | 'reading' | 'gate' | 'running' | 'done'

/** One file the Read step finished: its outcome, page count and how long it took. */
type ReadEntry = { name: string; outcome: ChewFile['outcome'] | 'folder' | 'more'; pages: number | null; secs: number | null }

const NEW_PATHS_EVENT = 'wd:add'

/** A file this reading set aside: in incoming/failed (unreadable) or incoming/skipped. */
type Blocked = SetAsideFile

/** One Add documents flow per investigation (D422): each keeps its own files, pause and run, so
 * documents can be added to several investigations at once. The open investigation's flow is the
 * one shown; the others carry on unseen and say when they need the reporter. */
export function AddDialog() {
  const vault = useVault()
  const addOpen = useApp((s) => s.addOpen)
  const [flows, setFlows] = useState<string[]>([])
  useEffect(() => {
    if (addOpen && vault) setFlows((f) => (f.includes(vault) ? f : [...f, vault]))
  }, [addOpen, vault])
  const all = vault && !flows.includes(vault) ? [...flows, vault] : flows
  return <>{all.map((v) => <AddFlow key={v} vault={v} open={v === vault} />)}</>
}

function AddFlow({ vault, open }: { vault: string; open: boolean }) {
  const addOpen = useApp((s) => s.addOpen)
  const jobs = useApp((s) => s.jobs)
  const hasProject = useApp((s) => s.project !== null)
  const visible = addOpen !== null && hasProject && open
  // Whether this flow's investigation is the open one: only that flow takes the dialog's files.
  const openRef = useRef(open)
  openRef.current = open
  const engine = useEngineGate()

  const [phase, setPhase] = useState<Phase>('choose')
  // When this flow's reading began, for Read's time left (issue 842).
  const [readSince, setReadSince] = useState<number | null>(null)
  const [paths, setPaths] = useState<string[]>([])
  const [retry, setRetry] = useState(false)
  const [options, setOptions] = useState<RunOptions>({})
  const [readState, setReadState] = useState<{ i: number; n: number; job: string | null; label: string; items: string[]; paths: (string | null)[]; incoming: number; logged: boolean } | null>(null)
  const [readLog, setReadLog] = useState<ReadEntry[]>([])
  // Files the Read step has finished in all: the log lists at most the latest of a large batch.
  const [readDone, setReadDone] = useState(0)
  // How the pause went: shown and answered, or passed without asking (D413's track draws both).
  const [confirmMode, setConfirmMode] = useState<'asked' | 'auto' | null>(null)
  const [readIssues, setReadIssues] = useState<string[]>([])
  const [folders, setFolders] = useState<string[]>([])
  const [gate, setGate] = useState<{ pf: Preflight; blocked: Blocked[] } | null>(null)
  const [addJob, setAddJob] = useState<string | null>(null)
  // Why the public-records pause was not shown (auto-approve, or every stage on this computer).
  const [autoNote, setAutoNote] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [rereading, setRereading] = useState(false)
  // Files dropped while documents are read or a run is under way: they cannot join that step, so
  // they are held and read next.
  const [later, setLater] = useState<string[]>([])
  const laterRef = useRef(later)
  laterRef.current = later
  // Files set aside since the last pause, for the next one to name once (D450). Ones set aside in
  // earlier runs are on the Documents screen only.
  const asideRef = useRef<SetAsideFile[]>([])
  const dragging = useApp((s) => s.dragging)
  const phaseRef = useRef(phase)
  phaseRef.current = phase

  // Opening: start fresh unless a run is under way (the dialog can be closed and reopened). New
  // files at the pause go back to the first step: what was read stays queued, listed as already
  // waiting, and the pause that follows covers it all. During reading or a run they are held.
  useEffect(() => {
    if (!addOpen || !openRef.current) return
    if (phaseRef.current === 'gate' && addOpen.paths.length) {
      setPhase('choose')
      // Folders found while reading are passed to the run, not read: they go back on the list.
      setPaths([...new Set([...folders, ...addOpen.paths])])
      setGate(null)
      setError('')
    } else if ((phaseRef.current === 'reading' || phaseRef.current === 'running') && addOpen.paths.length) {
      setLater((prev) => [...new Set([...prev, ...addOpen.paths])])
    } else if (phaseRef.current === 'choose' || phaseRef.current === 'done') {
      setPhase('choose')
      setPaths((prev) => [...new Set([...(phaseRef.current === 'choose' ? prev : laterRef.current), ...addOpen.paths])])
      setLater([])
      if (phaseRef.current === 'done') {
        setAddJob(null)
        setRetry(false)
        setError('')
        setGate(null)
      }
    }
  }, [addOpen])

  // `wd:add` from the Overview: open with failed documents to retry.
  useEffect(() => {
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ retry?: boolean; paths?: string[] }>).detail ?? {}
      if (!openRef.current) return
      if (phaseRef.current === 'choose' || phaseRef.current === 'done') {
        setPhase('choose')
        setRetry(!!d.retry)
        setPaths(d.paths ?? [])
        setAddJob(null)
        setGate(null)
        setError('')
      }
      useApp.getState().openAdd(d.paths ?? [])
    }
    window.addEventListener(NEW_PATHS_EVENT, on)
    return () => window.removeEventListener(NEW_PATHS_EVENT, on)
  }, [])

  const close = () => useApp.getState().closeAdd()
  const job: Job | undefined = addJob ? jobs[addJob] : undefined
  const effective: Phase = phase === 'running' && job && job.state !== 'running' ? 'done' : phase
  // A finished run is 'done', so reopening the dialog (or dropping files) starts afresh.
  useEffect(() => {
    if (effective === 'done' && phase === 'running') setPhase('done')
  }, [effective, phase])
  // The clock the time left is figured from, moved on every few seconds while work is under way.
  const [now, setNow] = useState(() => Date.now())
  const ticking = effective === 'reading' || effective === 'running'
  useEffect(() => {
    if (!ticking) return
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), 5000)
    return () => clearInterval(t)
  }, [ticking])

  // The flow needs the reporter (the pause, or files dropped meanwhile to read): the dialog opens
  // when its investigation is the open one; otherwise a notice says which investigation, with a
  // way to it (D422).
  const needYou = (what: string) => {
    if (openRef.current) {
      if (!useApp.getState().addOpen) useApp.getState().openAdd()
      return
    }
    const name = investigationName(vault)
    toast({ kind: 'info', title: `${name}: ${what}`, sticky: true, action: { label: `Switch to ${name}`, run: () => void showAddFlow(vault) } })
    window.watchdog.notify(`${name}: ${what}`, 'Watchdog')
  }

  // Whatever is already waiting in the investigation.
  const { data: pf0, isLoading: pfLoading, error: pfError } = useRpc('ingest.preflight', visible && phase === 'choose' ? { vault, options: cleanOptions(options) } : null, { staleTime: 0 })


  // ── Step 2 → 3: read locally, then gate ────────────────────────────────────
  // `again`: only what is already queued, for the question a side-by-side run left (D431).
  const begin = async (again = false) => {
    setError('')
    setBusy(true)
    // Under way from here: an investigation opened from now on must not reset this flow, even
    // before the next render updates the ref.
    phaseRef.current = 'reading'
    setPhase('reading')
    setReadSince(Date.now())
    const needIncoming = !again && (pf0?.incoming ?? 0) > 0
    const chosen = again ? [] : paths
    // Nothing for the reporter to confirm, so documents go to the model as they are read (D431).
    const pre = pf0
    const sideBySide = !again && !!pre && (chosen.length > 0 || needIncoming) && pre.auth.ok && !billingBlocked(pre.billing)
      && !pre.sample && !pre.spending_limit?.warning && !(pre.language_questions?.length) && cleanOptions(options).limit == null
      && (!pre.ack_required || (pre.auto_approve.enabled && pre.auto_approve.approve))
    if (sideBySide) {
      setReadLog([])
      setReadDone(0)
      setReadState(null)
      setFolders([])
      setReadIssues([])
      setGate(null)
      asideRef.current = []
      setAutoNote(pre.ack_required ? 'Auto-approve is on for this investigation, so the public-records notice was not repeated. Change it in Settings.' : pre.ack_note)
      await run(pre, chosen, pre.ack_required, true)
      return
    }
    try {
      const chewOptions = { chew_workers: options.chew_workers, chunk_workers: options.chunk_workers }
      const issues: string[] = []
      const dirs: string[] = []
      // Everything chosen is read in one job (D437): Docling's and GLiNER's models load once, and
      // the job reads several files at a time. Files already waiting are read with them.
      const single = chosen.length === 1 && !needIncoming
      const label = single ? `Reading ${basename(chosen[0])}` : 'Reading documents'
      const items = [single ? basename(chosen[0]) : chosen.length ? plural(chosen.length, 'chosen item') : 'Documents waiting in this investigation']
      const expected = chosen.length + (needIncoming ? pf0?.incoming ?? 0 : 0)
      setReadLog([])
      setReadDone(0)
      setConfirmMode(null)
      setReadState({ i: 0, n: 1, job: null, label, items, paths: [null], incoming: expected, logged: false })
      const params = chosen.length ? { ...chewOptions, paths: chosen, waiting: needIncoming || undefined } : chewOptions
      const j = await startJob('chew', params, label, 'chew', vault)
      setReadState({ i: 0, n: 1, job: j.id, label, items, paths: [null], incoming: expected, logged: false })
      const fin = await waitForJob(j.id)
      // The files move to the log in the same update that marks the job logged, so the count never
      // drops between the job ending and the log catching up.
      const finJob = useApp.getState().jobs[j.id] ?? fin
      const entries = readEntries(finJob, single ? chosen[0] : null)
      setReadLog(entries)
      setReadDone(Math.max(finJob.progress.file_count ?? 0, entries.filter((e) => e.outcome !== 'more').length))
      setReadState((s) => (s ? { ...s, logged: true } : s))
      if (fin.state === 'cancelled') {
        setPaths((prev) => [...new Set([...prev, ...laterRef.current])])
        setLater([])
        setPhase('choose')
        setBusy(false)
        return
      }
      if (fin.state !== 'done') {
        const log = useApp.getState().jobs[j.id]?.log ?? []
        issues.push(`${single ? basename(chosen[0]) : 'The documents'}: ${lastError(log) || 'could not be read'}`)
      }
      setFolders(dirs)
      setReadIssues(issues)
      asideRef.current.push(...((finJob.result as { set_aside?: SetAsideFile[] } | null)?.set_aside ?? []))
      // Files dropped meanwhile are read before anything is confirmed, so it all goes together.
      if (laterRef.current.length) {
        setPaths([...new Set([...dirs, ...laterRef.current])])
        setLater([])
        phaseRef.current = 'choose'
        setPhase('choose')
        setBusy(false)
        needYou('more files are ready to read')
        return
      }
      const pf = await call('ingest.preflight', { vault, options: cleanOptions(options) })
      const blocked = asideRef.current
      asideRef.current = []
      setGate({ pf, blocked })
      setBusy(false)
      const ready = pf.auth.ok && !billingBlocked(pf.billing)
      const auto = pf.auto_approve.enabled && pf.auto_approve.approve && ready
      // The sample (D307) runs only its own example files; anything else stops at the pause.
      const local = !pf.ack_required && ready && !pf.sample?.unprepared.length
      const somethingToRun = countFor(pf, retry, dirs.length) > 0 || finishes(pf)
      const askLanguage = (pf.language_questions?.length ?? 0) > 0
      if (local && somethingToRun && !askLanguage) {
        setAutoNote(pf.ack_note)
        await run(pf, dirs, false)
      } else if (auto && somethingToRun && !askLanguage) {
        setAutoNote('Auto-approve is on for this investigation, so the public-records notice was not repeated. Change it in Settings.')
        await run(pf, dirs)
      } else {
        setAutoNote(null)
        setPhase('gate')
        // The gate always needs a person. Reopened with no paths: the flow already holds them, and
        // paths arriving at the gate are new files that send it back to the first step.
        needYou('ready for you to confirm before anything is sent')
      }
    } catch (e) {
      setError(errorMessage(e))
      setPhase('choose')
      setBusy(false)
    }
  }

  // ── Step 3: the answer to the language question (D383) ──────────────────────
  const reread = async (shas: string[]) => {
    setError('')
    setRereading(true)
    try {
      const j = await startJob('reread-language', { shas }, 'Reading pages again in their language', 'reread-language', vault)
      const fin = await waitForJob(j.id)
      if (fin.state !== 'done') setError(lastError(useApp.getState().jobs[j.id]?.log ?? []) || 'The pages could not be read again. They keep their first reading.')
      const pf = await call('ingest.preflight', { vault: vault, options: cleanOptions(options) })
      setGate((g) => (g ? { ...g, pf } : g))
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setRereading(false)
    }
  }

  // ── Step 3 → 4 ──────────────────────────────────────────────────────────────
  // `acknowledged` is false only for a run on this computer, which the worker lets through itself.
  // `overlap`: `dirs` is every file and folder chosen, read by the run itself as it extracts (D431).
  const run = async (pf: Preflight, dirs: string[], acknowledged = true, overlap = false) => {
    setBusy(true)
    setError('')
    setConfirmMode(phaseRef.current === 'gate' ? 'asked' : 'auto')
    try {
      const { chew_workers: _a, chunk_workers: _b, ...addOpts } = options
      void _a
      void _b
      const n = countFor(pf, retry, dirs.length)
      const label = overlap ? 'Adding documents' : n > 0 ? `Adding ${plural(n, 'document')}` : 'Finishing the batch'
      const j = await startJob('add', { ...cleanOptions(addOpts), skip_warning: acknowledged || undefined, retry: retry || undefined, paths: dirs.length ? dirs : undefined, overlap: overlap || undefined }, label, 'add', vault)
      setAddJob(j.id)
      setPhase('running')
    } catch (e) {
      setError(errorMessage(e))
      setPhase(overlap ? 'choose' : 'gate')
    } finally {
      setBusy(false)
    }
  }

  const nothingToDo = !pfLoading && pf0 && paths.length === 0 && pf0.incoming + pf0.queued + pf0.staged + (retry ? pf0.failed : 0) === 0 && !pf0.pending_finalization

  // ── render ──────────────────────────────────────────────────────────────────
  const readJob = readState?.job ? jobs[readState.job] : undefined
  const nothingToExtract = !!gate && countFor(gate.pf, retry, folders.length) === 0
  const track = buildTrack({
    phase: effective,
    read: readCounts(effective, readState, readJob, readDone),
    confirm: confirmMode,
    run: job?.progress ?? null,
    runEnded: effective === 'done' && job ? (job.state === 'done' ? 'done' : 'stopped') : null,
    nothingToExtract,
    waitingFor: waitingText(effective === 'reading' ? readJob : job),
    readSince,
    now: ticking ? now : undefined
  }, STAGE_LABELS)
  // The investigation this flow's steps run in.
  const flowPath = vault
  const flowName = investigationName(flowPath)
  const away = effective !== 'choose' && isElsewhere(flowPath)
  const inFlow = away ? ` in ${flowName}` : ''
  let body: ReactNode
  let footer: ReactNode
  let title = 'Add documents'
  let sub: ReactNode = 'Copies files into this investigation, reads them on this computer, then extracts and writes up what they contain.'

  if (effective === 'choose') {
    body = (
      <>
      <EngineWait style={{ marginBottom: 16 }} />
      <ChooseStep
        paths={paths}
        setPaths={setPaths}
        pf={pf0 ?? null}
        loading={pfLoading}
        retry={retry}
        setRetry={setRetry}
        options={options}
        setOptions={setOptions}
        error={error || (pfError ? errorMessage(pfError) : '')}
      />
      </>
    )
    footer = (
      <>
        <span className="faint grow" style={{ fontSize: 'var(--fs-sm)' }}>
          {engine.ready ? (pf0?.sample ? 'Nothing is sent to a model: the sample uses prepared answers.' : pf0?.ack_required === false ? 'Reading and processing both stay on this computer.' : 'Reading files stays on this computer. You confirm before anything goes to a model.') : 'Files you choose stay listed here, ready to read when setup finishes.'}
        </span>
        <Button variant="ghost" onClick={close}>Cancel</Button>
        <Button variant="primary" iconRight={ArrowRight} disabled={!!nothingToDo || pfLoading || !!pfError || !engine.ready} loading={busy} onClick={() => void begin()}>
          Read documents
        </Button>
      </>
    )
  } else if (effective === 'reading') {
    title = `Reading documents${inFlow}`
    sub = 'Extracting text and pages on this computer. Nothing is sent to a model in this step.'
    const rj = readJob
    body = (
      <>
        <ElsewhereNote vault={flowPath} what="Reading these documents" />
        <div className="col gap-12">
          <ReadList state={readState} job={rj} log={readLog} />
          {rj && <LiveOutput job={rj} />}
        </div>
      </>
    )
    footer = (
      <>
        <span className="faint grow" style={{ fontSize: 'var(--fs-sm)' }}>You can close this window. Reading continues, and the window reopens when it needs you.</span>
        <Button variant="ghost" onClick={close}>Hide</Button>
        {rj && <Button onClick={() => stopJob(rj.id)}>Stop</Button>}
      </>
    )
  } else if (effective === 'gate' && gate) {
    // The pause always names its investigation: it can open after the reporter has opened another.
    title = `Before sending documents from ${flowName} to a model`
    sub = undefined
    body = (
      <>
        <ElsewhereNote vault={flowPath} what="This pause" />
        <GateStep vault={flowPath} options={cleanOptions(options)} gate={gate} retry={retry} folders={folders} issues={readIssues} error={error} rereading={rereading} onReread={(shas) => void reread(shas)} />
      </>
    )
    const n = countFor(gate.pf, retry, folders.length)
    const finishing = n === 0 && finishes(gate.pf)
    const nothing = n === 0 && !finishing
    footer = (
      <>
        <Button variant="ghost" onClick={() => { setPhase('choose'); setPaths(folders); setGate(null); setError('') }}>Back</Button>
        <span className="grow" />
        <Button variant="default" onClick={close}>Cancel</Button>
        {nothing ? (
          <Button variant="primary" onClick={close}>Close</Button>
        ) : (
          <Button variant="primary" autoFocus icon={Check} loading={busy} disabled={rereading || !gate.pf.auth.ok || !engine.ready || !!billingBlocked(gate.pf.billing) || !!gate.pf.sample?.unprepared.length} onClick={() => void run(gate.pf, folders, gate.pf.ack_required)}>
            {gate.pf.ack_required ? 'Acknowledge and add' : 'Add'}
          </Button>
        )}
      </>
    )
  } else if (effective === 'running' || effective === 'done') {
    title = (effective !== 'done' ? job?.label ?? 'Adding documents' : job?.state === 'done' ? 'Finished' : job?.state === 'cancelled' ? 'Stopped' : job?.exit_code === 2 ? 'Paused' : 'Did not finish') + inFlow
    sub = undefined
    body = (
      <>
        <ElsewhereNote vault={flowPath} what={effective === 'done' ? 'This run' : 'This run, still going,'} />
        <RunStep vault={flowPath} job={job} done={effective === 'done'} autoNote={autoNote} onHeld={() => void begin(true)} />
      </>
    )
    footer =
      effective === 'running' ? (
        <>
          <span className="faint grow" style={{ fontSize: 'var(--fs-sm)' }}>Closing this window does not stop the run. Progress stays in the corner.</span>
          <Button variant="ghost" onClick={close}>Hide</Button>
          {job && <Button onClick={() => stopJob(job.id)}>Stop</Button>}
        </>
      ) : (
        <DoneFooter vault={flowPath} job={job} onAgain={() => { setPhase('choose'); setAddJob(null); setGate(null); setPaths(later); setLater([]); setRetry(false) }} />
      )
  } else {
    body = <Skeleton h={120} />
    footer = <Button onClick={close}>Close</Button>
  }

  // Off the first step, a drag says where the files will go; files held say so until read.
  const heldNote = effective === 'running' ? 'They are listed to read when this run finishes.' : 'They are read next, before anything is sent.'
  const dropNote = effective === 'gate' ? 'Drop to add these files too. They are read first, then everything is confirmed together.'
    : effective === 'done' ? 'Drop to add these files.'
    : `Drop to add these files. ${heldNote}`
  return (
    <>
    {/* Outside the dialog, so the corner card keeps the track while the dialog is closed or this
        flow's investigation is not the open one. */}
    <PublishTrack vault={vault} track={track} jobs={effective === 'reading' ? [readState?.job] : effective === 'running' ? [addJob] : []} />
    <Modal open={visible} onClose={close} title={title} sub={sub} width="wide" footer={footer}>
      <RunTrack track={track} />
      {dragging && effective !== 'choose' && <div className="add-hint over" style={{ marginBottom: 16 }}>{dropNote}</div>}
      {later.length > 0 && (
        <div style={{ marginBottom: 16 }}>
          <Callout tone="info" title={`${plural(later.length, 'more file')} to read`}>
            {effective === 'done' ? 'Dropped while this run was under way.' : heldNote}
            <ul className="add-waiting-names">{later.map((n) => <li key={n} className="truncate" title={n}>{basename(n)}</li>)}</ul>
            {effective === 'done' && (
              <Button size="sm" variant="soft" style={{ marginTop: 8 }} onClick={() => { setPhase('choose'); setAddJob(null); setGate(null); setPaths(later); setLater([]); setRetry(false) }}>
                Read these files
              </Button>
            )}
          </Callout>
        </div>
      )}
      {body}
    </Modal>
    </>
  )
}

// ── helpers ──────────────────────────────────────────────────────────────────
function cleanOptions(o: RunOptions): RunOptions {
  const out: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(o)) {
    if (v === undefined || v === null || v === '' || v === false || (typeof v === 'number' && Number.isNaN(v))) continue
    out[k] = v
  }
  return out as RunOptions
}

function countFor(pf: Preflight, retry: boolean, folderCount: number): number {
  return pf.documents_to_send + (retry ? pf.failed : 0) + folderCount * 0
}

/** Whether a run has work even with nothing to send: a batch to finish, or one to collect. */
function finishes(pf: Preflight): boolean {
  return !!pf.pending_finalization || pf.staged > 0 || (pf.in_batch ?? 0) > 0
}

function lastError(log: { stream: string; text: string }[]): string {
  const lines = log.filter((l) => l.text.trim())
  const err = [...lines].reverse().find((l) => /^\s*Error/i.test(l.text)) ?? [...lines].reverse().find((l) => l.stream === 'err')
  return (err?.text ?? '').replace(/^\s*Error:\s*/i, '').trim()
}

/** The files and pages the Read step has covered so far: for the track's Read section. */
function readCounts(phase: Phase, state: { i: number; n: number; paths: (string | null)[]; incoming: number; logged: boolean } | null, job: Job | undefined, done: number): { done: number; total: number; inner: number } | null {
  if (phase === 'choose') return null
  if (phase !== 'reading') return { done, total: done, inner: 0 }
  if (!state) return null
  // The current item can be many files (the ones already waiting); its finished files count from
  // its job until they are logged.
  const cur = job?.progress
  const curDone = state.logged ? 0 : cur?.file_count ?? cur?.files?.length ?? 0
  // Until the job reports its own count, the files already waiting count as the preflight saw them.
  const curTotal = state.logged ? 0 : Math.max(cur?.total ?? 0, curDone, state.paths[state.i] === null ? state.incoming : 1, 1)
  return { done: done + curDone, total: done + curTotal + (state.n - state.i - 1), inner: 0 }
}

/** What one Read job finished, as log entries: each file it reported, or the item itself. */
function readEntries(job: Job, path: string | null): ReadEntry[] {
  const secs = job.finished ? Math.max(0, Math.round((Date.parse(job.finished) - Date.parse(job.started)) / 1000)) : null
  const files = job.progress.files ?? []
  // A large batch lists only its latest files; the rest are one line.
  const unlisted = (job.progress.file_count ?? files.length) - files.length
  const more: ReadEntry[] = unlisted > 0 ? [{ name: `${plural(unlisted, 'earlier file')}`, outcome: 'more', pages: null, secs: null }] : []
  if (files.length) return [...more, ...files.map((f) => ({ name: basename(f.name), outcome: f.outcome, pages: f.pages, secs: files.length === 1 ? secs : null }))]
  const log = useApp.getState().jobs[job.id]?.log ?? []
  const folder = path && log.some((l) => /is a folder/i.test(l.text))
  if (!path && job.state === 'done') return []   // nothing was waiting after all
  return [{ name: path ? basename(path) : 'Documents waiting in this investigation', outcome: folder ? 'folder' : job.state === 'done' ? 'ok' : 'failed', pages: null, secs }]
}

/** Hands the track to the corner card, which shows it for the jobs this flow is running. */
function PublishTrack({ vault, track, jobs }: { vault: string; track: Track; jobs: (string | null | undefined)[] }) {
  const ids = jobs.filter((j): j is string => !!j)
  const key = JSON.stringify([track, ids])
  useEffect(() => {
    useApp.getState().setAddTrack(vault, ids.length ? { jobs: ids, track } : null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  useEffect(() => () => useApp.getState().setAddTrack(vault, null), [vault])
  return null
}

// ── Step 1 ───────────────────────────────────────────────────────────────────
/** The files behind one "Already waiting" line, scrolling past a handful. */
function WaitingNames({ names, under }: { names: string[]; under?: 'checkbox' }) {
  return (
    <ul className={under ? 'add-waiting-names under-checkbox' : 'add-waiting-names'}>
      {names.map((n, i) => <li key={`${i}:${n}`} className="truncate" title={n}>{n}</li>)}
    </ul>
  )
}

function ChooseStep({ paths, setPaths, pf, loading, retry, setRetry, options, setOptions, error }: {
  paths: string[]; setPaths: (p: string[]) => void; pf: Preflight | null; loading: boolean; retry: boolean; setRetry: (b: boolean) => void
  options: RunOptions; setOptions: (o: RunOptions) => void; error: string
}) {
  const vault = useVault()
  const dragging = useApp((s) => s.dragging)
  const [showOpts, setShowOpts] = useState(false)
  const [est, setEst] = useState<{ data?: Estimate; error?: string; loading?: boolean; all?: boolean } | null>(null)
  const pick = async (folders: boolean) => {
    const got = await window.watchdog.dialog.openFiles({ title: folders ? 'Choose a folder of documents' : 'Choose documents', folders, multi: true })
    if (got.length) setPaths([...new Set([...paths, ...got])])
  }
  const estimate = async (all: boolean) => {
    setEst({ loading: true, all })
    try {
      const data = await call('ingest.estimate', { vault, stage: 'dig', all_models: all, options: cleanOptions(options) })
      setEst({ data, all })
    } catch (e) {
      setEst({ error: errorMessage(e), all })
    }
  }
  // The names behind the counts: the same listing the Overview reads.
  const { data: pipe } = useRpc('vault.pipeline', { vault }, { staleTime: 0 })
  const waiting = pf ? ([
    pf.incoming > 0 && { text: `${plural(pf.incoming, 'file')} waiting to be added`, names: pipe?.incoming.map((f) => f.name) },
    pf.queued - pf.staged > 0 && { text: `${plural(pf.queued - pf.staged, 'document')} read, waiting for extraction${pf.in_batch ? ` (${pf.in_batch} in a submitted batch)` : ''}`, names: pipe?.queued.filter((q) => !q.staged).map((q) => q.filename) },
    pf.staged > 0 && { text: `${plural(pf.staged, 'document')} extracted, waiting to be finished`, names: pipe?.queued.filter((q) => q.staged).map((q) => q.filename) },
    pf.pending_finalization && { text: 'a batch waiting to be finished' }
  ].filter(Boolean) as { text: string; names?: string[] }[]) : []

  return (
    <div className="col gap-16">
      <section>
        <div className="add-label">Files to add</div>
        {paths.length > 0 ? (
          <ul className={dragging ? 'add-files over' : 'add-files'}>
            {paths.map((p) => (
              <li key={p}>
                <span className="n truncate">{basename(p)}</span>
                <span className="d truncate" title={p}>{p.slice(0, p.length - basename(p).length)}</span>
                <Button variant="ghost" size="sm" icon={X} tip="Remove" onClick={() => setPaths(paths.filter((x) => x !== p))} />
              </li>
            ))}
          </ul>
        ) : (
          <div className={dragging ? 'add-hint over' : 'add-hint'}>
            {dragging ? 'Drop to add these files. The originals stay where they are.' : 'Drop files anywhere on the window, or choose them here. The originals stay where they are.'}
          </div>
        )}
        <div className="row" style={{ marginTop: 10 }}>
          <Button icon={FilePlus2} onClick={() => void pick(false)}>Choose files…</Button>
          <Button icon={FolderInput} onClick={() => void pick(true)}>Choose folder…</Button>
        </div>
      </section>

      <section>
        <div className="add-label">Already waiting</div>
        {loading ? (
          <Skeleton h={18} w="60%" />
        ) : !pf ? (
          <div className="faint">Watchdog could not check this investigation. The reason is below.</div>
        ) : waiting.length ? (
          <ul className="add-waiting">
            {waiting.map((w) => (
              <li key={w.text}>
                {w.text}
                {!!w.names?.length && <WaitingNames names={w.names} />}
              </li>
            ))}
          </ul>
        ) : (
          <div className="faint">Nothing else is waiting.</div>
        )}
        {pf && pf.failed > 0 && (
          <label className="checkbox" style={{ marginTop: 10 }}>
            <input type="checkbox" checked={retry} onChange={(e) => setRetry(e.target.checked)} />
            <span>Retry {plural(pf.failed, 'document')} that failed before</span>
          </label>
        )}
        {pf && pf.failed > 0 && !!pipe?.failed.length && <WaitingNames names={pipe.failed.map((f) => f.filename)} under="checkbox" />}
      </section>

      {pf?.sample && (
        <Callout tone="info" title="Prepared answers, no cost">
          This is the sample investigation. Its example files are processed with prepared answers instead of an AI model, so nothing is sent anywhere and processing costs $0.00. Choose Read documents to add the files waiting here and watch the run.
        </Callout>
      )}

      {pf && <BillingNote billing={pf.billing} onSettings={() => useApp.getState().closeAdd()} />}

      {pf?.spending_limit?.warning && <Callout tone="warning" title="Spending limit reached">{pf.spending_limit.warning}</Callout>}

      {pf && !pf.auth.ok && (
        <Callout tone="warning" title="No model sign-in is set up" action={<Button size="sm" onClick={() => { useApp.getState().closeAdd(); navigate({ view: 'settings', tab: 'auth' }) }}>Open Settings</Button>}>
          {pf.auth.reason ?? 'Reading works without it, but extraction needs a sign-in or API key.'}
        </Callout>
      )}

      {!pf?.sample && <section>
        <button className="add-disclose" onClick={() => setShowOpts(!showOpts)} aria-expanded={showOpts}>
          {showOpts ? <ChevronDown /> : <ChevronRight />}
          Options
          <span className="faint">models, effort, checks, speed</span>
        </button>
        {showOpts && <OptionsForm options={options} setOptions={setOptions} />}
      </section>}

      {/* Files not read yet can't be priced; the confirmation always shows the cost. */}
      {!pf?.sample && pf && pf.queued - pf.staged <= 0 && (paths.length > 0 || pf.incoming > 0) && (
        <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>Once the files are read, Watchdog shows what processing them is likely to cost, before you confirm.</div>
      )}
      {!!pf && !pf.sample && pf.queued - pf.staged > 0 && <section>
        <div className="row">
          <Button icon={Calculator} loading={est?.loading && !est.all} onClick={() => void estimate(false)}>Estimate cost</Button>
          <Button variant="ghost" loading={est?.loading && !!est.all} onClick={() => void estimate(true)}>Compare all models</Button>
        </div>
        {est?.error && <Callout tone="danger" style={{ marginTop: 10 }}>{est.error}</Callout>}
        {est?.data && (
          <div style={{ marginTop: 10 }}>
            <pre className="log add-estimate">{est.data.text.trim()}</pre>
            {est.data.spending_warning && <Callout tone="warning" title="Spending limit" style={{ marginTop: 10 }}>{est.data.spending_warning}</Callout>}
            {est.data.all_models && est.data.all_models.length > 0 && (
              <table className="table add-compare">
                <thead><tr><th>Model</th><th>Provider</th><th style={{ textAlign: 'right' }}>Estimated cost</th></tr></thead>
                <tbody>
                  {est.data.all_models.map((m) => (
                    <tr key={m.label + m.provider}>
                      <td>{m.label}{m.note && <span className="faint"> · {m.note}</span>}</td>
                      <td>{m.provider}</td>
                      <td className="tnum" style={{ textAlign: 'right' }}>{fmtCost(m.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {(paths.length > 0 || (pf?.incoming ?? 0) > 0) && <div className="faint" style={{ fontSize: 'var(--fs-sm)', marginTop: 6 }}>The estimate covers documents already read. New files are priced once they are read, before you confirm.</div>}
          </div>
        )}
      </section>}

      {error && <Callout tone="danger" title="That did not work">{error}</Callout>}
    </div>
  )
}

const EFFORT_LABEL: Record<string, string> = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Maximum' }

/** The line under an effort picker left on the setting: what that setting runs at. */
function configuredEffort(e: string | null | undefined): ReactNode {
  if (!e) return undefined
  return <b>{e === 'default' ? 'Runs at the model’s own default.' : `Runs at ${(EFFORT_LABEL[e] ?? e).toLowerCase()} effort.`}</b>
}

function OptionsForm({ options, setOptions }: { options: RunOptions; setOptions: (o: RunOptions) => void }) {
  const { data: models } = useRpc('settings.models', {})
  const { data: skills } = useRpc('skills.list', {})
  // What "use the configured …" means for this run: it can move with the other fields.
  const modelOptions = cleanOptions(Object.fromEntries(Object.entries(options).filter(([k]) => /_(model|effort)$/.test(k))) as RunOptions)
  const { data: configured } = useRpc('ingest.configured', { options: modelOptions }, { staleTime: 0, placeholderData: (prev) => prev })
  const set = <K extends keyof RunOptions>(k: K, v: RunOptions[K] | undefined) => setOptions({ ...options, [k]: v })
  const groups = new Map<string, NonNullable<typeof models>['models']>()
  for (const m of models?.models ?? []) groups.set(m.provider, [...(groups.get(m.provider) ?? []), m])
  const efforts = models?.efforts ?? ['low', 'medium', 'high', 'xhigh', 'max']

  // Left on the setting, the line under the picker names what that setting runs.
  const modelSelect = (k: keyof NonNullable<typeof configured>['models'], label: string, hint?: string) => {
    const now = !options[k] && configured?.models[k]
    return (
      <Field label={label} hint={now ? <><b>Runs on {now}.</b>{hint && ` ${hint}`}</> : hint}>
        <select className="select" value={(options[k] as string) ?? ''} onChange={(e) => set(k, (e.target.value || undefined) as never)}>
          <option value="">Use the configured model</option>
          {[...groups.entries()].map(([prov, ms]) => (
            <optgroup key={prov} label={prov}>
              {ms.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            </optgroup>
          ))}
        </select>
      </Field>
    )
  }
  const effortSelect = (k: 'extractor_effort' | 'classifier_effort' | 'finalizer_effort', label: string) => (
    <Field label={label} hint={options[k] ? undefined : configuredEffort(configured?.efforts[k])}>
      <select className="select" value={options[k] ?? ''} onChange={(e) => set(k, (e.target.value || undefined) as Effort | undefined)}>
        <option value="">Use the configured effort</option>
        {efforts.map((e) => <option key={e} value={e}>{EFFORT_LABEL[e] ?? e}</option>)}
      </select>
    </Field>
  )
  const num = (k: 'concurrency' | 'classify_pages' | 'limit' | 'chew_workers' | 'chunk_workers', label: string, hint: string) => (
    <Field label={label} hint={hint}>
      <input className="input" type="number" min={1} placeholder="Default" value={options[k] ?? ''} onChange={(e) => set(k, e.target.value ? Math.max(1, Math.floor(Number(e.target.value))) : undefined)} />
    </Field>
  )

  return (
    <div className="add-opts">
      <div className="add-opt-group">
        <h4>Models</h4>
        <div className="add-grid">
          {modelSelect('extractor_model', 'Extraction', 'Reads each document and lists the facts.')}
          {modelSelect('classifier_model', 'Classification', 'Decides what kind of record each document is.')}
          {modelSelect('finalizer_model', 'Finishing step', 'Entity matching, contradictions, timeline, summaries and briefing.')}
        </div>
        <details className="add-more">
          <summary>Choose a model for the finishing step’s writing or housekeeping</summary>
          <div className="add-grid" style={{ marginTop: 10 }}>
            {modelSelect('finalizer_writing_model', 'Writing', 'Entity summaries and the briefing.')}
            {modelSelect('finalizer_housekeeping_model', 'Housekeeping', 'Entity matching, contradictions, the timeline, dates and other tidying.')}
          </div>
        </details>
      </div>
      <div className="add-opt-group">
        <h4>Effort</h4>
        <div className="add-grid">
          {effortSelect('extractor_effort', 'Extraction')}
          {effortSelect('classifier_effort', 'Classification')}
          {effortSelect('finalizer_effort', 'Finishing step')}
        </div>
      </div>
      <div className="add-opt-group">
        <h4>Checks and scope</h4>
        <div className="add-grid">
          <Field label="Second-read check" hint="A cheap second pass that adds facts the first one missed. Costs roughly 15% more.">
            <select className="select" value={options.verify === true ? 'on' : options.verify === false ? 'off' : ''} onChange={(e) => set('verify', e.target.value === 'on' ? true : e.target.value === 'off' ? false : undefined)}>
              <option value="">Use the configured setting</option>
              <option value="on">On for this run</option>
              <option value="off">Off for this run</option>
            </select>
          </Field>
          <Field label="Record skill" hint="Pin one skill for every document instead of classifying each.">
            <select className="select" value={options.skill ?? ''} onChange={(e) => set('skill', e.target.value || undefined)}>
              <option value="">Detect for each document</option>
              {(skills?.skills ?? []).map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
            </select>
          </Field>
          {num('limit', 'Limit', 'Extract at most this many documents now.')}
          {num('classify_pages', 'Pages to classify from', 'Pages shown to the classifier.')}
        </div>
      </div>
      <div className="add-opt-group">
        <h4>Speed and behaviour</h4>
        <div className="add-grid">
          {num('concurrency', 'Documents at once', 'Extracted in parallel.')}
          {num('chew_workers', 'Files read at once', 'How many files are converted to text side by side.')}
          {num('chunk_workers', 'Parts of a large PDF read at once', 'How many pieces of one file are read side by side.')}
        </div>
        <div className="col" style={{ marginTop: 10 }}>
          <label className="row add-switch">
            <Switch checked={!!options.wait} onChange={(v) => set('wait', v || undefined)} label="Wait out rate limits" />
            <span><b>Wait out rate limits</b><span className="faint"> Sleep until the limit resets and carry on, instead of stopping.</span></span>
          </label>
          <label className="row add-switch">
            <Switch checked={!!options.skip_briefing} onChange={(v) => set('skip_briefing', v || undefined)} label="Skip the briefing" />
            <span><b>Skip the briefing</b><span className="faint"> Still writes summaries and the timeline, without the final model call.</span></span>
          </label>
        </div>
      </div>
      <Button variant="ghost" size="sm" onClick={() => setOptions({})} disabled={!Object.keys(cleanOptions(options)).length}>Reset options</Button>
    </div>
  )
}

// ── Step 3 ───────────────────────────────────────────────────────────────────
/** What the run is likely to cost and how long it may take: always shown before anything is sent. */
function CostNote({ vault, options, stage, local, retried }: { vault: string; options: RunOptions; stage: 'dig' | 'bark'; local: boolean; retried: number }) {
  const est = useRpc('ingest.estimate', { vault, stage, options }, { staleTime: 0 })
  const line = est.data && costLine(est.data, local)
  const time = est.data && timeLine(est.data)
  return (
    <div className="add-cost">
      <div className="add-label">Likely cost</div>
      {est.isError ? (
        <div className="faint">Watchdog could not work out a cost: {errorMessage(est.error)}</div>
      ) : !line ? (
        <Skeleton h={20} w="45%" />
      ) : (
        <>
          <div className="add-cost-figure">{line.headline}</div>
          {line.notes.map((n) => <div className="muted" key={n}>{n}</div>)}
          {retried > 0 && <div className="muted">Documents being retried are not counted.</div>}
          {time && <div className="muted">{time}</div>}
          {est.data?.spending_warning && <Callout tone="warning" title="Spending limit" style={{ marginTop: 8 }}>{est.data.spending_warning}</Callout>}
        </>
      )}
    </div>
  )
}

function GateStep({ vault, options, gate, retry, folders, issues, error, rereading, onReread }: { vault: string; options: RunOptions; gate: { pf: Preflight; blocked: Blocked[] }; retry: boolean; folders: string[]; issues: string[]; error: string; rereading: boolean; onReread: (shas: string[]) => void }) {
  const { pf, blocked } = gate
  // A set-aside file with a reason is a duplicate; one without had no readable text.
  const failed = blocked.filter((b) => b.failed)
  const empty = blocked.filter((b) => !b.failed && !b.reason)
  const skipped = blocked.filter((b) => !b.failed && b.reason)
  const n = countFor(pf, retry, folders.length)
  const finishing = n === 0 && finishes(pf)
  const auto = pf.auto_approve
  return (
    <div className="col gap-16">
      {pf.sample && pf.sample.unprepared.length > 0 && (
        <Callout tone="danger" title="Not an example file">
          {pf.sample.refusal}
          <ul className="add-issues">
            {pf.sample.unprepared.map((n) => <li key={n}>{n}</li>)}
          </ul>
        </Callout>
      )}
      {(issues.length > 0 || failed.length > 0 || empty.length > 0) && (
        <Callout tone="warning" title="Some files could not be read">
          <ul className="add-issues">
            {issues.map((i) => <li key={i}>{i}</li>)}
            {failed.map((b) => <li key={b.name}>{b.name} was set aside{b.reason ? `: ${b.reason}` : ''}. The Documents screen lists it with what you can do.</li>)}
            {empty.map((b) => <li key={b.name}>{b.name} had no readable text and was set aside</li>)}
          </ul>
        </Callout>
      )}
      {skipped.length > 0 && (
        <Callout tone="info" title="Already in this investigation">
          These are exact copies of documents Watchdog already has, so they were set aside. Nothing needs doing: you won’t be told about them again, and the Documents screen can remove the copies.
          <ul className="add-issues">
            {skipped.map((b) => <li key={b.name}>{b.name}: {b.reason}</li>)}
          </ul>
        </Callout>
      )}
      {n === 0 && !finishing ? (
        <Empty icon={CircleCheck} title="Nothing to send">No new documents need a model. If you expected some, they may already be in this investigation, or could not be read.</Empty>
      ) : (
        <>
          <div className="add-count">
            <div className="big tnum">{n > 0 ? n : '—'}</div>
            <div>
              {n > 0 ? (
                <>
                  <b>{n === 1 ? 'document' : 'documents'}</b> will be sent to the model
                  {folders.length > 0 && <span className="muted">, plus the documents inside {plural(folders.length, 'folder')}, which are counted as they are read</span>}.
                </>
              ) : (
                <><b>No documents</b> need {pf.in_batch ? 'sending' : 'extraction'}. {pf.in_batch ? `Watchdog checks the submitted batch holding ${plural(pf.in_batch, 'document')} and collects it if it is ready. ` : ''}Only the finishing step runs: it sends what was already extracted to the model to write summaries, the timeline and the briefing.</>
              )}
              {retry && pf.failed > 0 && n > 0 && <div className="faint">Includes {plural(pf.failed, 'document')} being retried.</div>}
            </div>
          </div>

          <CostNote vault={vault} options={options} stage={pf.documents_to_send > 0 || !finishing ? 'dig' : 'bark'} local={!pf.ack_required && !pf.sample} retried={retry ? pf.failed : 0} />

          {auto.enabled && !auto.approve && auto.blocker && <Callout tone="info" title="Auto-approve is on, but not for this run">{auto.blocker}</Callout>}

          {(pf.language_questions?.length ?? 0) > 0 && <LanguageQuestions questions={pf.language_questions!} busy={rereading} onReread={onReread} />}

          {pf.ack_required ? (
            <div className="add-warning" role="alert">
              <ShieldAlert />
              <pre>{pf.warning_text.trim()}</pre>
            </div>
          ) : (
            pf.ack_note && <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>{pf.ack_note}</div>
          )}

          <BillingNote billing={pf.billing} onSettings={() => useApp.getState().closeAdd()} />

          {/* A warning only (D324): the run itself stops on recorded spend; the pause above still applies. */}
          {pf.spending_limit && (pf.spending_limit.warning ? (
            <Callout tone="warning" title="Spending limit reached">{pf.spending_limit.warning}</Callout>
          ) : pf.spending_limit.remaining_usd != null && (
            <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>
              ${pf.spending_limit.remaining_usd.toFixed(2)} left under this investigation’s ${pf.spending_limit.limit_usd?.toFixed(2)} spending limit. Processing stops when it is reached.
            </div>
          ))}

          <div>
            <div className="add-label">Where the text goes</div>
            <ul className="add-models">
              {pf.models.map((m) => (
                <li key={m.stage + m.model}>
                  <span className="s">{stageName(m.stage)}</span>
                  <span className="grow truncate">{m.label}</span>
                  {m.backend && <Badge>{m.backend}</Badge>}
                  {m.effort && <span className="faint">{m.effort}</span>}
                </li>
              ))}
            </ul>
          </div>
        </>
      )}
      {!pf.auth.ok && (
        <Callout tone="danger" title="Sign-in needed before this can run" action={<Button size="sm" onClick={() => { useApp.getState().closeAdd(); navigate({ view: 'settings', tab: 'auth' }) }}>Open Settings</Button>}>
          {pf.auth.reason ?? 'No usable sign-in or API key was found for the models above.'}
        </Callout>
      )}
      {error && <Callout tone="danger">{error}</Callout>}
    </div>
  )
}

// The question a document partly in another language asks (D383). Reading again is pre-processing:
// on this computer, free, and nothing is sent. Not answering keeps the pages as first read.
function LanguageQuestions({ questions, busy, onReread }: { questions: LanguageQuestion[]; busy: boolean; onReread: (shas: string[]) => void }) {
  const langs = [...new Set(questions.flatMap((q) => Object.keys(q.pages).map((c) => q.names[c] ?? c)))]
  const many = questions.length > 1
  return (
    <Callout
      tone="info"
      title={`${many ? 'Some documents are' : 'A document is'} partly in ${langs.join(' and ')}`}
      action={<Button size="sm" icon={RefreshCw} loading={busy} onClick={() => onReread(questions.map((q) => q.sha))}>Read again in {langs.join(' and ')}</Button>}
    >
      Their scanned pages in {langs.join(' and ')} were read as English. Watchdog can read those pages again in their language, on this computer, before anything is sent. It costs nothing and takes about as long as reading them did. Otherwise they are added as they are.
      <ul className="add-issues">
        {questions.map((q) => (
          <li key={q.sha}>
            {q.filename}: {Object.entries(q.pages).map(([code, pages]) => `${q.names[code] ?? code} on ${pageRanges(pages)}`).join('; ')}
          </li>
        ))}
      </ul>
    </Callout>
  )
}

const stageName = (s: string) => ({ classifier: 'Classify', extractor: 'Extract', finalizer: 'Finish' } as Record<string, string>)[s] ?? s.replace(/^finalizer:/, 'Finish: ')

// ── Read and run lists (D413) ──────────────────────────────────────────────────
/** Seconds as "0:42" or "1:05:12". */
function clock(secs: number): string {
  const h = Math.floor(secs / 3600)
  const m = Math.floor((secs % 3600) / 60)
  const sec = String(secs % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

/** The time now, ticking each second while `on`. */
function useNow(on: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!on) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [on])
  return now
}

const READ_OUTCOME: Record<ReadEntry['outcome'], string> = {
  ok: 'Read', skipped: 'No text found', failed: 'Could not be read', duplicate: 'Already added', folder: 'A folder, read with the run', more: 'Not listed'
}

/** The Read step's files: each finished one with its outcome, the one being read, the rest waiting. */
function ReadList({ state, job, log }: { state: { i: number; n: number; label: string; items: string[]; logged: boolean } | null; job?: Job; log: ReadEntry[] }) {
  // The current item is shown until its files are logged; after the last, nothing is current.
  const active = !!state && !state.logged && (!job || job.state === 'running')
  const running = active && job?.state === 'running'
  const now = useNow(running)
  const current = job?.progress
  const inFlight = running ? current?.files ?? [] : []
  // A many-file item (the files already waiting) is named as itself, with its count: the job
  // reports a file's name only once it has finished it.
  const many = (current?.total ?? 0) > 1
  const curName = active && state ? state.items[state.i] : null
  const curNote = current?.note ?? (many ? `${current?.file_count ?? inFlight.length} of ${current?.total}` : 'Reading')
  const elapsed = running && job ? Math.max(0, Math.round((now - Date.parse(job.started)) / 1000)) : null
  const waiting = state ? state.items.slice(state.i + 1) : []
  const done = [...log, ...inFlight.map((f) => ({ name: basename(f.name), outcome: f.outcome, pages: f.pages, secs: null }))]
  return (
    <ul className="add-docs add-files-read">
      {done.map((f, k) => (
        <li key={`d${k}`}>
          {f.outcome === 'ok' ? <CircleCheck className="ds ok" /> : f.outcome === 'failed' ? <CircleX className="ds bad" /> : <Circle className="ds idle" />}
          <span className="grow truncate" title={f.name}>{f.name}</span>
          <span className={f.outcome === 'ok' || f.outcome === 'folder' ? 'faint' : f.outcome === 'failed' ? 'add-bad' : 'faint'} style={{ flex: 'none' }}>
            {f.outcome === 'ok' && f.pages ? plural(f.pages, 'page') : READ_OUTCOME[f.outcome]}
          </span>
          <span className="faint tnum add-secs">{f.secs !== null ? clock(f.secs) : ''}</span>
        </li>
      ))}
      {curName && (
        <li className="now">
          <span className="spinner ds" style={{ width: 14, height: 14 }} />
          <span className="grow truncate" title={curName}>{curName}</span>
          <span className="faint truncate" style={{ flex: 'none', maxWidth: 260 }}>{curNote}</span>
          <span className="faint tnum add-secs">{elapsed !== null ? clock(elapsed) : ''}</span>
        </li>
      )}
      {waiting.map((n, k) => (
        <li key={`w${k}`} className="waiting">
          <Circle className="ds idle" />
          <span className="grow truncate" title={n}>{n}</span>
          <span className="faint" style={{ flex: 'none' }}>Waiting</span>
          <span className="add-secs" />
        </li>
      ))}
    </ul>
  )
}

/** The run's own output, behind a disclosure. */
function LiveOutput({ job }: { job: Job }) {
  const log = useApp((s) => s.jobs[job.id]?.log) ?? []
  const logRef = useRef<HTMLDivElement>(null)
  const [showLog, setShowLog] = useState(false)
  useEffect(() => {
    if (showLog) logRef.current?.scrollTo({ top: logRef.current.scrollHeight })
  }, [log.length, showLog])
  return (
    <div>
      <button className="add-disclose" onClick={() => setShowLog(!showLog)}>
        {showLog ? <ChevronDown /> : <ChevronRight />}Live output
      </button>
      {showLog && (
        <div className="log add-log" ref={logRef}>
          {log.length === 0 ? <span className="faint">No output yet.</span> : log.slice(-400).map((l, i) => <div key={i} className={l.stream === 'err' ? 'err' : undefined}>{l.text}</div>)}
        </div>
      )}
    </div>
  )
}

const stateLabel = (s: string) => ({ queued: 'Waiting', done: 'Done', failed: 'Failed' } as Record<string, string>)[s] ?? s

function DocState({ state }: { state: string }) {
  if (state === 'done') return <CircleCheck className="ds ok" />
  if (state === 'failed') return <CircleX className="ds bad" />
  if (state === 'queued' || state === 'waiting') return <Circle className="ds idle" />
  return <span className="spinner ds" style={{ width: 14, height: 14 }} />
}

/** What the run is doing now: its documents while extracting, then the steps of write-up or the
 * briefing, each done, passed (nothing to do), under way or waiting. */
function RunDetail({ job }: { job: Job }) {
  const prog = job.progress
  if (!prog.plan) {
    const docs = Object.entries(prog.docs ?? {})
    if (!docs.length) {
      return (
        <div className="row">
          <Spinner />
          <span className="grow">{progressText(job).text}</span>
        </div>
      )
    }
    return (
      <ul className="add-docs">
        {docs.map(([sha, d]) => (
          <li key={sha}>
            <DocState state={d.state} />
            <span className="grow truncate" title={d.filename}>{d.filename}</span>
            {/* The state never gives way to a long name: only the name is shortened. */}
            <span className="faint truncate" style={{ flex: 'none', maxWidth: 220 }}>{documentFailure(d.detail)?.title ?? d.detail ?? stateLabel(d.state)}</span>
          </li>
        ))}
      </ul>
    )
  }
  const section = stepList(prog, 'brief', null).some((s) => s.state !== 'waiting') ? 'brief' : 'write'
  return (
    <ul className="add-docs">
      {stepList(prog, section, null).map((st) => (
        <li key={st.stage} className={st.state === 'waiting' || st.state === 'passed' ? 'waiting' : undefined}>
          {st.state === 'done' ? <CircleCheck className="ds ok" /> : st.state === 'now' ? <span className="spinner ds" style={{ width: 14, height: 14 }} /> : <Circle className="ds idle" />}
          <span className="grow truncate">{STAGE_LABELS[st.stage] ?? st.stage}</span>
          <span className="faint tnum" style={{ flex: 'none' }}>
            {st.state === 'passed' ? 'Nothing to do' : st.state === 'now' && prog.total ? `${prog.done ?? 0} of ${prog.total}` : ''}
          </span>
        </li>
      ))}
    </ul>
  )
}

/** When the new documents show up in the investigation (issue 842): at the `commit` step of
 * writing up, once every document in the batch has been extracted and matched (orchestrate's
 * POST_STAGES), not when each one is extracted. */
function appearNote(job: Job): string {
  const seen = job.progress.seen ?? []
  if (seen.includes('commit')) return 'The new documents are in the investigation now. Summaries, the timeline and the briefing are still being written.'
  return 'The new documents appear in the investigation part-way through Write up, once every document in this batch has been extracted and matched with what the investigation already holds.'
}

function RunStep({ vault, job, done, autoNote, onHeld }: { vault: string; job?: Job; done: boolean; autoNote: string | null; onHeld: () => void }) {
  const openPath = useApp((s) => s.project?.path)
  const ok = job?.state === 'done'
  const { data: summary } = useRpc('vault.summary', done && ok ? { vault } : null, { staleTime: 0 })
  const log = useApp((s) => (job ? s.jobs[job.id]?.log : undefined)) ?? []
  const tail = log.slice(-40)
  const why = done && job && !ok ? runFailure(job.result as RunResult | null, lastError(log)) : null
  return (
    <div className="col gap-16">
      {autoNote && <Callout tone="info">{autoNote}</Callout>}
      {!done && !job && (
        <div className="row">
          <Spinner />
          <span className="grow">Starting</span>
        </div>
      )}
      {!done && job && (
        <div className="col gap-12">
          <div className="faint" style={{ fontSize: 'var(--fs-sm)' }}>{appearNote(job)}</div>
          <RunDetail job={job} />
          <LiveOutput job={job} />
        </div>
      )}
      {done && job && (
        <>
          {ok && (
            <Callout tone="success" title="Documents added">
              {summary ? `${openPath === vault ? 'This investigation' : investigationName(vault)} now has ${plural(summary.totals.documents, 'document')} and ${plural(summary.totals.entities, 'entity', 'entities')}.` : 'The investigation has been updated.'}
            </Callout>
          )}
          {heldForLanguage(job) > 0 && (
            <Callout tone="info" title={`${plural(heldForLanguage(job), 'document')} waiting for your answer`}>
              {heldForLanguage(job) === 1 ? 'A document' : 'Some documents'} read during the run {heldForLanguage(job) === 1 ? 'is' : 'are'} partly in another language, so {heldForLanguage(job) === 1 ? 'it was' : 'they were'} not sent. Watchdog can read those scanned pages again in their language first.
              <div style={{ marginTop: 8 }}><Button onClick={onHeld}>Answer the question</Button></div>
            </Callout>
          )}
          {!ok && job.state === 'cancelled' && <Callout tone="info" title="Stopped">The run was stopped. Anything already extracted is kept. Run Add again to continue.</Callout>}
          {!ok && job.exit_code === 2 && spendingStop(job) && (
            <Callout tone="warning" title="Stopped at the spending limit">
              {spendingStop(job)} Nothing is lost.
            </Callout>
          )}
          {!ok && notSaved(job).length > 0 && (
            <Callout tone="danger" title={`${plural(notSaved(job).length, 'document')} could not be saved`}>
              <ul className="add-unsaved">{notSaved(job).map((d) => <li key={d.sha256}><b>{d.filename}</b>: {d.reason}</li>)}</ul>
              {notSaved(job).length === 1 ? 'It is' : 'They are'} not in the investigation or the briefing. Run Add again to try once more. Anything already extracted is kept, and is not paid for twice. <GuideLink href={NOT_SAVED_GUIDE}>What to do</GuideLink>
            </Callout>
          )}
          {!ok && job.state === 'failed' && !spendingStop(job) && notSaved(job).length === 0 && (
            <>
              <Callout
                tone={job.exit_code === 2 ? 'warning' : 'danger'}
                title={why?.title ?? (job.exit_code === 2 ? 'Paused, and safe to resume' : 'The run did not finish')}
                action={why?.fix === 'keys' ? <Button size="sm" onClick={() => { useApp.getState().closeAdd(); navigate({ view: 'settings', tab: 'auth' }) }}>Open Models & keys</Button> : undefined}
              >
                {why?.body ?? (job.exit_code === 2
                  ? 'The run stopped partway. Nothing is lost. Choose Add again to continue.'
                  : `${lastError(log) || 'Something stopped the run.'} Documents already read are kept. Once the cause is fixed, choose Add again.`)}
                {why?.guide && <> <GuideLink href={why.guide}>What to do</GuideLink></>}
              </Callout>
              <details className="add-more">
                <summary>Show the run’s output</summary>
                <div className="log add-log">{tail.map((l, i) => <div key={i} className={l.stream === 'err' ? 'err' : undefined}>{l.text}</div>)}</div>
              </details>
            </>
          )}
        </>
      )}
    </div>
  )
}

/** Documents a side-by-side run read but held for the language question (D431). */
function heldForLanguage(job: Job): number {
  const r = job.result as { held_for_language?: number } | null
  return r?.held_for_language ?? 0
}

/** Documents a run extracted and could not write (D506). */
function notSaved(job: Job): { sha256: string; filename: string; reason: string }[] {
  const r = job.result as { not_saved?: { sha256: string; filename: string; reason: string }[] } | null
  return r?.not_saved ?? []
}

/** The spending-limit stop message a run's result carries (D324), or null. */
function spendingStop(job: Job): string | null {
  const r = job.result as { spending_limit?: string | null; post_ingest?: { spending_limit?: string | null } } | null
  return r?.spending_limit ?? r?.post_ingest?.spending_limit ?? null
}

function DoneFooter({ vault, job, onAgain }: { vault: string; job?: Job; onAgain: () => void }) {
  const ok = job?.state === 'done'
  const { data: summary } = useRpc('vault.summary', ok ? { vault } : null)
  // The run's own investigation, opened first when another is open now.
  const go = async (r: Parameters<typeof navigate>[0]) => {
    if (isElsewhere(vault) && !(await switchTo(vault))) return
    useApp.getState().closeAdd()
    navigate(r)
  }
  if (ok)
    return (
      <>
        <Button variant="ghost" onClick={() => useApp.getState().closeAdd()}>Close</Button>
        <Button onClick={() => void go({ view: 'review' })}>Review what was found</Button>
        {summary?.briefing ? <Button variant="primary" iconRight={ArrowRight} onClick={() => void go({ view: 'note', path: summary.briefing!.path })}>Read the briefing</Button> : <Button variant="primary" onClick={() => void go({ view: 'home' })}>Go to Overview</Button>}
      </>
    )
  return (
    <>
      <Button variant="ghost" onClick={() => useApp.getState().closeAdd()}>Close</Button>
      {job && <Button onClick={() => void go({ view: 'activity', job: job.id })}>Open full output</Button>}
      <Button variant="primary" icon={RefreshCw} onClick={onAgain}>{job?.exit_code === 2 ? 'Add again to continue' : 'Add again'}</Button>
    </>
  )
}

