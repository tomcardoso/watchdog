// What the window may have the computer open (D514): a folder, or a document of a kind Watchdog
// reads, inside a folder the reporter has allowed or Watchdog's own. Opening hands a file to
// whatever program the computer uses for it, and for a program or script that means running it, so
// anything else is only shown in its folder.

import { realpathSync, statSync } from 'node:fs'
import { extname, isAbsolute, relative, sep } from 'node:path'

// The file kinds pre-processing reads (`preprocess.py`'s suffix sets).
const DOCUMENTS = new Set([
  'aac', 'adoc', 'asciidoc', 'avi', 'bmp', 'csv', 'docx', 'flac', 'htm', 'html', 'jpeg', 'jpg', 'm4a', 'm4v', 'md', 'mkv', 'mov',
  'mp3', 'mp4', 'oga', 'ogg', 'opus', 'pdf', 'png', 'pptx', 'tex', 'tif', 'tiff', 'txt', 'vtt', 'wav', 'webm', 'webp', 'xhtml', 'xlsx', 'xml'
])
// Folders macOS runs or installs rather than shows.
const PACKAGES = new Set(['app', 'pkg', 'mpkg', 'workflow', 'action', 'prefpane', 'qlgenerator', 'saver', 'plugin', 'bundle', 'component', 'terminal'])

export function inside(root: string, path: string): boolean {
  const rel = relative(root, path)
  return rel === '' || (rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel))
}

/** `open`, `show` in its folder, or `missing`. `roots` are the folders the reporter allowed and
 * Watchdog's own; links are followed first, so a link out of one doesn't count as inside it. */
export function openDecision(path: unknown, roots: string[]): 'open' | 'show' | 'missing' {
  if (typeof path !== 'string' || !isAbsolute(path)) return 'missing'
  let real: string
  let folder: boolean
  try {
    real = realpathSync.native(path)
    folder = statSync(real).isDirectory()
  } catch {
    return 'missing'
  }
  const known = roots.some((r) => {
    try {
      return inside(realpathSync.native(r), real)
    } catch {
      return false
    }
  })
  const ext = extname(real).slice(1).toLowerCase()
  return known && (folder ? !PACKAGES.has(ext) : DOCUMENTS.has(ext)) ? 'open' : 'show'
}
