// The only surface the renderer has onto the machine: window.watchdog (see WatchdogBridge).

import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { BackendStatus, EngineStatus, WatchdogBridge } from '@shared/api'

type Listener = (data: unknown) => void
const listeners = new Map<string, Set<Listener>>()

ipcRenderer.on('event', (_e, event: string, data: unknown) => {
  listeners.get(event)?.forEach((cb) => {
    try {
      cb(data)
    } catch (err) {
      console.error(err)
    }
  })
})

const bridge: WatchdogBridge = {
  async rpc(method, params) {
    const r = await ipcRenderer.invoke('rpc', method, params ?? {})
    if (r.ok) return r.result
    // A plain object: contextBridge keeps only the message of an Error, and the screens read the
    // code and data too. `call` (lib/rpc.ts) makes it an Error again.
    return Promise.reject({ message: r.error.message, code: r.error.code, data: r.error.data })
  },
  on(event, cb) {
    let set = listeners.get(event)
    if (!set) listeners.set(event, (set = new Set()))
    set.add(cb as Listener)
    return () => set!.delete(cb as Listener)
  },
  backend: {
    status: () => ipcRenderer.invoke('backend:status') as Promise<BackendStatus>,
    restart: () => ipcRenderer.invoke('backend:restart') as Promise<BackendStatus>,
    choosePython: () => ipcRenderer.invoke('backend:choosePython') as Promise<BackendStatus>
  },
  engine: {
    status: () => ipcRenderer.invoke('engine:status') as Promise<EngineStatus>,
    install: (opts) => ipcRenderer.invoke('engine:install', opts ?? {}) as Promise<EngineStatus>,
    cancel: () => ipcRenderer.invoke('engine:cancel') as Promise<void>,
    reinstall: () => ipcRenderer.invoke('engine:reinstall') as Promise<EngineStatus>
  },
  claude: {
    status: () => ipcRenderer.invoke('claude:status'),
    signIn: () => ipcRenderer.invoke('claude:signIn'),
    cancel: () => ipcRenderer.invoke('claude:cancel'),
    signInActive: () => ipcRenderer.invoke('claude:signInActive'),
    submitCode: (code) => ipcRenderer.invoke('claude:submitCode', code)
  },
  dialog: {
    openFiles: (opts) => ipcRenderer.invoke('dialog:openFiles', opts),
    openFolder: (opts) => ipcRenderer.invoke('dialog:openFolder', opts),
    saveFile: (opts) => ipcRenderer.invoke('dialog:saveFile', opts),
    confirm: (opts) => ipcRenderer.invoke('dialog:confirm', opts)
  },
  shell: {
    openPath: (p) => ipcRenderer.invoke('shell:openPath', p),
    showItemInFolder: (p) => ipcRenderer.send('shell:showItemInFolder', p),
    openExternal: (url) => ipcRenderer.invoke('shell:openExternal', url),
    openInObsidian: (vault, note) => ipcRenderer.invoke('shell:openInObsidian', vault, note)
  },
  files: {
    pathForFile: (file) => webUtils.getPathForFile(file),
    trashSetAside: (vault, folder) => ipcRenderer.invoke('files:trashSetAside', vault, folder),
    url: (absPath) => 'wdfile://local/' + encodeURIComponent(absPath)
  },
  thumbs: {
    get: (key) => ipcRenderer.invoke('thumbs:get', key),
    put: (key, dataUrl) => ipcRenderer.invoke('thumbs:put', key, dataUrl),
    forget: (shas) => ipcRenderer.invoke('thumbs:forget', shas)
  },
  prefs: {
    get: (key) => ipcRenderer.invoke('prefs:get', key),
    set: (key, value) => ipcRenderer.invoke('prefs:set', key, value)
  },
  notify: (title, body) => ipcRenderer.send('notify', title, body),
  access: {
    list: () => ipcRenderer.invoke('access:list'),
    covering: (path) => ipcRenderer.invoke('access:covering', path),
    request: (path, label, why) => ipcRenderer.invoke('access:request', path, label, why),
    revoke: (path) => ipcRenderer.invoke('access:revoke', path)
  },
  updates: {
    get: () => ipcRenderer.invoke('update:get'),
    check: () => ipcRenderer.invoke('update:check'),
    download: () => ipcRenderer.invoke('update:download'),
    install: () => ipcRenderer.invoke('update:install')
  },
  platform: process.platform,
  appVersion: ipcRenderer.sendSync('app:version') as string
}

contextBridge.exposeInMainWorld('watchdog', bridge)
