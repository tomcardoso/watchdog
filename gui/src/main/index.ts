// Electron main process: one window, the Python backend, and the bridge between them.

import { BrowserWindow, app, dialog, nativeTheme, screen, session, shell } from 'electron'
import { join } from 'node:path'
import { buildMenu } from './menu'
import { getPref, setPref } from './prefs'
import { blockWindowNetwork, handleProtocol, registerSchemePrivileges } from './protocol'
import { PythonBackend, bundledSource } from './python'
import { Engine } from './engine'
import { ClaudeSignIn } from './claude'
import { spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { loadRoots, registerIpc, resumeEngine } from './ipc'
import { registerUpdater } from './updater'
import { provideSecrets } from './secrets'
import { childEnv } from './childEnv'
import { confirmQuit } from './quitGuard'

registerSchemePrivileges()
app.setName('Watchdog')
// The end-to-end tests give each app its own preferences folder. On macOS the default ignores the
// HOME they set, so without this they read the reporter's own preferences, and side by side every
// app but the first loses the single-instance lock below and quits.
if (process.env.WATCHDOG_USER_DATA) app.setPath('userData', process.env.WATCHDOG_USER_DATA)

// One copy of the app at a time: two would run two backends over the same investigations and race
// on the same files. A second launch focuses the window that's already open.
if (!app.requestSingleInstanceLock()) app.quit()
app.on('second-instance', () => {
  if (!win) return
  if (win.isMinimized()) win.restore()
  win.focus()
})

// Spell-checking uses the system's checker on macOS. Elsewhere Electron's own checker downloads
// its dictionaries from a Google server at launch, which a reporter may not want the app to
// contact, so there it is off (D308). Switching it off in `webPreferences` is not enough: the
// session starts the download as it is created, before the app is ready, unless its language list
// is empty by then (checked under Xvfb with a net log; an empty list also replaces a language a
// profile saved earlier).
const SPELLCHECK = process.platform === 'darwin'
app.on('session-created', (ses) => {
  if (SPELLCHECK) return
  ses.setSpellCheckerLanguages([])
  ses.setSpellCheckerEnabled(false)
})

let win: BrowserWindow | null = null
// Quitting closes the window first, so a save of the reporter's notes still in flight reaches the
// backend (and the renderer can ask to wait) before the backend is stopped.
let quitting = false
// Runs going in any investigation stop with the app, so quitting asks first, once per quit (D422).
let quitConfirmed = false

const send = (event: string, data: unknown) => win?.webContents.send('event', event, data)

const engine = new Engine({
  userData: app.getPath('userData'),
  // Packaged: electron-builder puts bin/ and python-wheel/ under process.resourcesPath.
  resources: app.isPackaged ? process.resourcesPath : join(__dirname, '..', '..', 'resources'),
  isPackaged: app.isPackaged,
  repoRoot: existsSync(join(__dirname, '..', '..', '..', 'pyproject.toml')) ? join(__dirname, '..', '..', '..') : null,
  emit: (e) => send('engine.progress', e),
  childEnv: (env) => childEnv(env)
})

const backend = new PythonBackend((event, data) => send(event, data), (status) => send('backend.status', status), engine, provideSecrets)

/** Path to the Claude Code program inside the engine's claude-agent-sdk, asked of the running Python. */
const cliCache = new Map<string, string | null>()
function claudeCli(): string | null {
  const python = backend.status.python ?? engine.managedPython()
  if (!python) return null
  if (cliCache.has(python)) return cliCache.get(python)!
  const found = lookupClaudeCli(python)
  if (found) cliCache.set(python, found)
  return found
}
function lookupClaudeCli(python: string): string | null {
  const r = spawnSync(python, ['-m', 'watchdog.gui.engine_setup', 'claude-path'], {
    encoding: 'utf8',
    timeout: 30000,
    env: { ...childEnv(), ...(engine.isDev && bundledSource() ? { PYTHONPATH: bundledSource()! } : {}) }
  })
  return r.status === 0 && r.stdout.trim() ? r.stdout.trim() : null
}
// The sign-in runs Claude Code with the same environment the backend gives it (D409), so the
// login it records is the one every call later finds.
const claude = new ClaudeSignIn(claudeCli, (url) => send('claude.signin', { url }), () => childEnv(), !!engine.simulate)

interface Bounds { x?: number; y?: number; width: number; height: number; maximized?: boolean }

async function createWindow(): Promise<void> {
  const saved = (await getPref<Bounds>('windowBounds')) ?? { width: 1440, height: 920 }
  const area = screen.getPrimaryDisplay().workAreaSize
  win = new BrowserWindow({
    width: Math.min(saved.width, area.width),
    height: Math.min(saved.height, area.height),
    x: saved.x,
    y: saved.y,
    minWidth: 980,
    minHeight: 640,
    show: false,
    title: 'Watchdog',
    // macOS and Windows take the icon from the app bundle; Linux window managers need it here.
    icon: process.platform === 'linux' ? join(app.getAppPath(), 'resources', 'icon.png') : undefined,
    // --bg from the renderer's tokens.css, so the window doesn't flash another colour while it loads.
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#111113' : '#f4f4f5',
    // The window buttons sit lower and further in than macOS's default, with room around them like
    // Notes' (centres about 25pt from the top). The sidebar and first-run setup leave room below them.
    titleBarStyle: process.platform === 'darwin' ? 'hidden' : 'default',
    trafficLightPosition: { x: 18, y: 18 },
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      // Electron's default, kept explicit: the preload needs only contextBridge, ipcRenderer,
      // webUtils and process.platform, all available sandboxed, and it must stay one CommonJS
      // file that requires nothing but `electron` (D417).
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: SPELLCHECK
    }
  })
  if (saved.maximized) win.maximize()
  win.once('ready-to-show', () => win?.show())

  const save = () => {
    if (!win) return
    const b = win.getNormalBounds()
    void setPref('windowBounds', { ...b, maximized: win.isMaximized() })
  }
  win.on('resize', save)
  win.on('move', save)
  // Closing the window quits on Windows and Linux: go through the same question as Quit.
  win.on('close', (e) => {
    if (quitting || quitConfirmed || process.platform === 'darwin') return
    e.preventDefault()
    app.quit()
  })
  win.on('closed', () => {
    win = null
    if (quitting) app.quit()
  })
  // The renderer prevents closing while a reporter's notes are still being saved
  // (lib/notesSaver.ts); Electron would then refuse silently, so ask.
  win.webContents.on('will-prevent-unload', (e) => {
    const choice = dialog.showMessageBoxSync(win!, {
      type: 'warning',
      buttons: ['Wait', 'Close without saving'],
      defaultId: 0,
      cancelId: 0,
      message: 'Your notes are not saved yet',
      detail: 'Watchdog is still saving notes you wrote. Wait a moment and close again, or close now and lose the last changes.'
    })
    if (choice === 1) e.preventDefault()
    else {
      quitting = false
      quitConfirmed = false
    }
  })

  // Links to the web open in the browser, never inside the app window.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) void shell.openExternal(url)
    return { action: 'deny' }
  })
  win.webContents.on('will-navigate', (e, url) => {
    if (!url.startsWith('http://localhost') && !url.startsWith('file:')) {
      e.preventDefault()
      if (/^https?:/i.test(url)) void shell.openExternal(url)
    }
  })

  if (process.env.ELECTRON_RENDERER_URL) await win.loadURL(process.env.ELECTRON_RENDERER_URL)
  else await win.loadFile(join(__dirname, '../renderer/index.html'))
}

app.whenReady().then(async () => {
  handleProtocol()
  await blockWindowNetwork(session.defaultSession)
  app.setAboutPanelOptions({
    applicationName: 'Watchdog',
    applicationVersion: app.getVersion(),
    website: 'https://github.com/tomcardoso/watchdog',
    copyright: `© ${new Date().getFullYear()} Tom Cardoso. MIT licence.`
  })
  registerIpc(backend, engine, claude, () => win)
  registerUpdater()
  buildMenu(() => win)
  await createWindow()
  await backend.start()
  void loadRoots(backend)
  // An engine whose background phase was interrupted (the app quit, the network dropped) or that an
  // update has replaced finishes in the background, without asking (D272).
  void resumeEngine(backend, engine)
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) void createWindow()
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})

app.on('before-quit', (e) => {
  if (win && !quitting) {
    e.preventDefault()
    if (!quitConfirmed) {
      void confirmQuit((m, p) => backend.call(m, p), async (q) => {
        if (!win) return true
        const r = await dialog.showMessageBox(win, { type: 'warning', buttons: ['Keep running', 'Stop and quit'], defaultId: 0, cancelId: 0, message: q.message, detail: q.detail })
        return r.response === 1
      }).then((ok) => {
        if (!ok) return
        quitConfirmed = true
        app.quit()
      })
      return
    }
    quitting = true
    win.close()
    return
  }
  // A download in progress stops with the app and resumes at the next launch; left running, it
  // would race the next launch's own run over the same environment.
  engine.cancel()
  backend.stop()
})
