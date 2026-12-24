// Quitting while runs are going (D422): several investigations can be adding documents at once,
// and quitting stops every one of them, so the app asks first and, if the reporter goes ahead,
// stops them with Stop's own graceful signal (finished documents are kept) before it exits.

import { basename } from 'node:path'

export interface WorkingChat { session: string; title: string; vault: string }
export interface RunningJob { id: string; label: string; vault: string | null; state: string }

/** The question to ask before quitting, or null when nothing is running and Claude is not
 * answering anywhere (D501). */
export function quitQuestion(jobs: RunningJob[], chats: WorkingChat[] = []): { message: string; detail: string } | null {
  const running = jobs.filter((j) => j.state === 'running')
  const answering = chats.map((c) => `Claude is answering “${c.title}” (${basename(c.vault)})`)
  const kept = 'What Claude has written so far is kept, and you can carry on the conversation later.'
  if (!running.length) {
    if (!answering.length) return null
    return { message: 'Stop Claude and quit?', detail: `${answering.join('\n')}\n\n${kept}` }
  }
  const lines = [...running.map((j) => (j.vault ? `${j.label} (${basename(j.vault)})` : j.label)), ...answering]
  const one = running.length === 1
  return {
    message: one ? 'Stop this run and quit?' : `Stop ${running.length} runs and quit?`,
    detail: `${lines.join('\n')}\n\nQuitting stops ${one ? 'it' : 'them'}. Documents already finished are kept; add documents again later to finish the rest.${answering.length ? ` ${kept}` : ''}`
  }
}

/** Ask, and on yes stop every running job and wait (at most `waitMs`) for them to end. Resolves
 * true when the app may quit. Anything that fails on the way (the backend already gone) lets the
 * app quit, as it did before. */
export async function confirmQuit(
  call: (method: string, params: unknown) => Promise<unknown>,
  ask: (q: { message: string; detail: string }) => Promise<boolean>,
  waitMs = 15_000
): Promise<boolean> {
  let jobs: RunningJob[]
  try {
    jobs = (await call('jobs.list', {})) as RunningJob[]
  } catch {
    return true
  }
  const chats = (await call('chat.working', {}).catch(() => [])) as WorkingChat[]
  const q = quitQuestion(jobs, chats)
  if (!q) return true
  if (!(await ask(q))) return false
  const running = jobs.filter((j) => j.state === 'running')
  try {
    await Promise.all(running.map((j) => call('jobs.cancel', { id: j.id })))
    const end = Date.now() + waitMs
    while (Date.now() < end) {
      const now = (await call('jobs.list', {})) as RunningJob[]
      if (!now.some((j) => j.state === 'running' && running.some((r) => r.id === j.id))) break
      await new Promise((r) => setTimeout(r, 250))
    }
  } catch {
    // the backend went away: nothing left to stop
  }
  return true
}
