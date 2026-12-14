// Starting and following operations, each run in a worker process (see gui/API.md § jobs, D298).

import type { Job, OpName, OpParams } from '@shared/api'
import { call, invalidate, queryClient } from './rpc'
import { toast, useApp } from './store'
import { investigationName, isElsewhere, switchTo } from './investigation'

/** Start operation `op` in the open investigation (or `vault`). Resolves once the job is running. */
export async function startJob<O extends OpName>(op: O, params: OpParams[O], label: string, kind: string = op, vault?: string | null): Promise<Job> {
  const v = vault === undefined ? useApp.getState().project?.path ?? null : vault
  const job = await call('jobs.start', { vault: v, op, params, label, kind })
  useApp.getState().upsertJob(job)
  return job
}

/** A quick operation run to completion (rename, describe, requeue…). Resolves with its result;
 * throws with the reason it gives when it fails. */
export async function runAction<R = unknown, O extends OpName = OpName>(op: O, params: OpParams[O], vault?: string | null): Promise<R> {
  const v = vault === undefined ? useApp.getState().project?.path ?? null : vault
  const r = await call('action.run', { vault: v, op, params })
  if (r.code !== 0) throw new Error(r.error || r.log || 'That did not finish.')
  return r.result as R
}

/** Wait for a job to finish; resolves with its final state. */
export function waitForJob(id: string): Promise<Job> {
  return new Promise((resolve) => {
    const check = () => {
      const j = useApp.getState().jobs[id]
      if (j && j.state !== 'running') {
        unsub()
        resolve(j)
      }
    }
    const unsub = useApp.subscribe(check)
    check()
  })
}

export const isRunning = (j: Job) => j.state === 'running'

/** What a job waits for, in words, while another investigation holds this computer's
 * pre-processing (D420) or the Claude subscription's shared extraction slots (D421); null when
 * it is not waiting. */
export function waitingText(job: Job | undefined): string | null {
  const w = job?.state === 'running' ? job.progress.waiting : null
  if (!w) return null
  const other = w.vault ? investigationName(w.vault) : null
  if (w.reason === 'subscription') return other ? `Waiting for ${other}: runs on a Claude subscription share its limit` : 'Waiting for another investigation: runs on a Claude subscription share its limit'
  return other ? `Waiting for pre-processing in ${other} to finish` : 'Waiting for another investigation to finish pre-processing'
}

/** Whether a job is running in investigation `vault`: screens showing run state poll faster then. */
export function useJobRunningIn(vault: string | null | undefined): boolean {
  return useApp((s) => !!vault && Object.values(s.jobs).some((j) => j.state === 'running' && j.vault === vault))
}

// The reads that carry a run's lock and the pipeline's state (vault.pipeline's `locks`, queue and
// failures; the summary's work counts). Overview keeps them cached while Documents is closed, so a
// plain invalidation (which refetches only what is on screen) left Documents to open on the old
// state until its own refetch landed. These are refetched at once whether on screen or not.
const RUN_STATE = new Set(['vault.pipeline', 'vault.summary', 'vault.documents'])

export function refreshRunState(): void {
  void queryClient.invalidateQueries({ predicate: (q) => RUN_STATE.has(String(q.queryKey[0])), refetchType: 'all' })
}

const seenProgress = new Set<string>()

/** A job took its lock: refetch run state on its start and again on its first progress, since the
 * worker takes the lock a moment after `job.started`. */
export function onJobStarted(): void {
  refreshRunState()
}
export function onJobProgress(id: string): void {
  if (seenProgress.has(id)) return
  seenProgress.add(id)
  refreshRunState()
}

/** Called for every job.finished event: refresh what the job may have changed, and tell the user.
 * A job that ran in an investigation other than the open one says which, with a way back to it. */
export function onJobFinished(job: Job): void {
  seenProgress.delete(job.id)
  refreshRunState()
  invalidate('vault.', 'review.', 'projects.', 'usage.', 'research.', 'search.', 'ingest.')
  const ok = job.state === 'done'
  const elsewhere = isElsewhere(job.vault) ? investigationName(job.vault) : null
  const where = elsewhere ? ` in ${elsewhere}` : ''
  const action = elsewhere && job.vault ? { label: `Switch to ${elsewhere}`, run: () => void switchTo(job.vault!) } : undefined
  if (job.state === 'cancelled') {
    toast({ kind: 'info', title: `${job.label} stopped${where}`, action })
    return
  }
  // Exit code 2 = stopped partway in a way a re-run resumes (rate limit, pending batch).
  if (job.exit_code === 2) {
    toast({ kind: 'info', title: `${job.label} paused${where}`, body: 'Run it again to continue from where it stopped.', action })
  } else {
    toast({ kind: ok ? 'success' : 'error', title: ok ? `${job.label} finished${where}` : `${job.label} failed${where}`, body: ok ? undefined : 'Open Activity to see the output.', action })
  }
  const named = job.vault ? ` (${investigationName(job.vault)})` : ''
  window.watchdog.notify(ok ? `${job.label} finished${named}` : `${job.label} needs attention${named}`, 'Watchdog')
}

/** Open the Add documents flow of investigation `vault`, switching to it first when another
 * investigation is open: each investigation has its own flow (D422). */
export async function showAddFlow(vault: string | null | undefined): Promise<void> {
  if (vault && isElsewhere(vault) && !(await switchTo(vault))) return
  useApp.getState().openAdd()
}

/** Stop a job, saying so when the stop could not be sent (the job may have ended already). */
export function stopJob(id: string): void {
  call('jobs.cancel', { id }).catch((e) => toast({ kind: 'error', title: 'Could not stop it', body: e instanceof Error ? e.message : String(e) }))
}
