// Which investigation a background job belongs to, by name, and a way back to it. A run keeps
// going in its own investigation when the reporter opens another, so anything it raises later
// (the public-records pause, a "finished" toast, a done view) must say which investigation it is
// about whenever that is not the one open.

import type { Project } from '@shared/api'
import { call, invalidate, queryClient } from './rpc'
import { toast, useApp } from './store'
import { useChats } from './chats'

/** The investigation at `path`, from the open one or the cached investigations list. */
export function knownProject(path: string | null | undefined): Project | null {
  if (!path) return null
  const open = useApp.getState().project
  if (open?.path === path) return open
  for (const [, data] of queryClient.getQueriesData<Project[]>({ queryKey: ['projects.list'] })) {
    const hit = (data ?? []).find((p) => p.path === path)
    if (hit) return hit
  }
  return null
}

/** The investigation's name, or its folder's name when it is not in the list. */
export function investigationName(path: string | null | undefined): string {
  const p = knownProject(path)
  if (p) return p.name
  const parts = (path ?? '').split(/[\\/]/).filter(Boolean)
  return parts[parts.length - 1] ?? 'another investigation'
}

/** True when `path` names an investigation other than the open one. */
export function isElsewhere(path: string | null | undefined): boolean {
  return !!path && useApp.getState().project?.path !== path
}

/** Open the investigation at `path`. */
export async function switchTo(path: string): Promise<boolean> {
  let p = knownProject(path)
  if (!p) {
    try {
      p = (await call('projects.list', { all: true })).find((x) => x.path === path) ?? null
    } catch {
      p = null
    }
  }
  if (!p) {
    toast({ kind: 'error', title: 'That investigation is not in the list', body: 'It may have been removed or moved.' })
    return false
  }
  useApp.getState().setProject(p)
  return true
}

/** The folder that holds `path`. */
function parentFolder(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, '')
  const cut = Math.max(trimmed.lastIndexOf('/'), trimmed.lastIndexOf('\\'))
  return cut > 0 ? trimmed.slice(0, cut) : trimmed
}

/** Close the investigation's open Ask Claude chats before its folder is renamed or moved: each
 * runs in the folder. They are saved, and resume from the new place. */
export async function closeChatsIn(p: Project): Promise<void> {
  useChats.getState().forgetVault(p.path)
  await call('chat.closeVault', { vault: p.path })
}

/** After a rename or move of `old`, point the app at the investigation's new entry if it is the
 * one open, without leaving the screen the reporter is on. */
export async function refreshAfterRelocate(old: Project, slug: string): Promise<void> {
  const open = useApp.getState().project
  if (open?.slug === old.slug) {
    const fresh = await call('projects.get', { slug })
    useApp.setState({ project: fresh })
    void window.watchdog.prefs.set('lastProject', fresh.slug)
  }
  invalidate()
}

/** Rename an investigation: its name and its folder (`projects-rename`). Renaming the folder needs
 * folder access to the folder that holds it, which an investigation allowed on its own lacks, so
 * that is asked for first; declining it renames nothing. */
export async function renameProject(p: Project, name: string): Promise<void> {
  const parent = parentFolder(p.path)
  const allowed = await window.watchdog.access.request(
    parent,
    basenameOf(parent),
    `Renaming “${p.name}” renames its folder, which is in this folder.`
  )
  if (!allowed) {
    throw new Error('Nothing was renamed. Renaming the folder needs Watchdog to be allowed in the folder that holds it.')
  }
  await closeChatsIn(p)
  const r = await call('action.run', { vault: null, op: 'projects-rename', params: { slug: p.slug, name } })
  if (r.code !== 0) throw new Error(r.error || r.log || 'That did not finish.')
  await refreshAfterRelocate(p, (r.result as { slug: string }).slug)
}

function basenameOf(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean)
  return parts[parts.length - 1] ?? path
}
