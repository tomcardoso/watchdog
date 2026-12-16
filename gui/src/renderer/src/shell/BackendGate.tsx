// Holds the app until the Python backend is ready. A computer with no engine (or an outdated one),
// or one that has not finished first-run setup, gets the onboarding screens instead; a genuine
// failure offers Retry, Repair the engine and Choose Python. An update after a new version of the app
// (setup done before) installs the matching engine behind the plain start-up card, without the setup
// screens; they come back only if the update fails and needs a decision.

import { FolderSearch, RotateCw, Wrench } from 'lucide-react'
import { ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { Button, Spinner } from '@renderer/components/ui'
import { LogoMark } from '@renderer/components/Logo'
import { call, useEvent } from '@renderer/lib/rpc'
import { gateScreen } from '@renderer/lib/gateScreen'
import OnboardingView from '@renderer/views/onboarding/OnboardingView'
import type { BackendStatus, EngineStatus } from '@shared/api'

export function BackendGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<BackendStatus | null>(null)
  const [engine, setEngine] = useState<EngineStatus | null>(null)
  const [pending, setPending] = useState<boolean | null>(null) // first-run setup started but not finished
  const [setupDone, setSetupDone] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const [runState, setRunState] = useState<string | null>(null) // the engine run's latest state, from its events
  const updateStarted = useRef(false)

  const refresh = useCallback(async () => {
    setEngine(await window.watchdog.engine.status())
  }, [])
  useEffect(() => {
    void window.watchdog.backend.status().then(setStatus)
    void refresh()
    void window.watchdog.prefs.get<{ step?: string }>('onboarding').then((p) => setPending(!!p))
  }, [refresh])
  useEvent('backend.status', setStatus)
  useEvent('engine.progress', (p) => {
    setRunState(p.state)
    if (p.state !== 'running') void refresh()
  })
  const ready = status?.state === 'ready'
  useEffect(() => {
    if (!ready) return
    void call('app.info', {}).then((i) => setSetupDone(i.setup_complete)).catch(() => setSetupDone(true))
  }, [ready])

  const act = useCallback(async (fn: () => Promise<BackendStatus>) => {
    setBusy(true)
    try {
      setStatus(await fn())
    } finally {
      setBusy(false)
    }
  }, [])

  const { screen, mode, quietUpdate } = gateScreen({ status, engine, pending, setupDone, dismissed, runState })
  const updateRunState = runState ?? engine?.run.state
  useEffect(() => {
    if (!quietUpdate || updateStarted.current || !engine?.canInstall || updateRunState !== 'idle') return
    updateStarted.current = true
    void window.watchdog.engine.install()
  }, [quietUpdate, engine?.canInstall, updateRunState])

  const done = async (next?: 'new' | 'sample') => {
    await window.watchdog.prefs.set('onboarding', null)
    setPending(false)
    setDismissed(true)
    setSetupDone(true)
    await refresh()
    // 'new' opens the sample investigation's prompt (the one behind "Sample investigation"), which
    // offers the guided tour and has a Cancel for going straight to a first investigation.
    const command = next === 'new' ? 'explore-sample' : next === 'sample' ? 'take-tour' : null
    if (command) setTimeout(() => window.dispatchEvent(new CustomEvent('wd:command', { detail: command })), 150)
  }

  // Remember that first-run setup has begun, so closing the app part-way resumes it.
  useEffect(() => {
    if (mode === 'first-run' && pending === false) {
      void window.watchdog.prefs.set('onboarding', { step: 'welcome' })
      setPending(true)
    }
  }, [mode, pending])

  if (screen.kind === 'onboarding' && engine) {
    return (
      <OnboardingView
        mode={screen.mode}
        backend={status}
        forceStep={engine.forceOnboarding && engine.forceOnboarding !== '1' ? engine.forceOnboarding : null}
        onDone={(next) => void done(next)}
        onBackendAction={act}
      />
    )
  }
  if (screen.kind === 'app') return <>{children}</>
  return (
    <div className="gate">
      <div className="gate-card">
        <div className="gate-logo">
          <LogoMark />
        </div>
        {screen.kind === 'starting' ? (
          <>
            <h1>Watchdog</h1>
            <div className="row" style={{ color: 'var(--text-2)' }}>
              <Spinner />
              {screen.text}
            </div>
          </>
        ) : (
          <>
            <h1>Watchdog could not start its engine</h1>
            <p>The program that does Watchdog’s work did not start. Try again first. If it keeps failing, repair the engine, which reinstalls it.</p>
            {status?.message && (
              <details style={{ textAlign: 'left', width: '100%' }}>
                <summary className="faint" style={{ cursor: 'pointer', fontSize: 12 }}>What happened</summary>
                <pre className="log" style={{ maxHeight: 180, marginTop: 8 }}>{status.message}{'\n'}{status.stderrTail.join('\n')}</pre>
              </details>
            )}
            <div className="row" style={{ marginTop: 6 }}>
              <Button variant="primary" icon={RotateCw} loading={busy} onClick={() => act(window.watchdog.backend.restart)}>
                Try again
              </Button>
              {engine?.canInstall && (
                <Button icon={Wrench} onClick={() => void window.watchdog.engine.reinstall()}>
                  Repair the engine
                </Button>
              )}
              <Button icon={FolderSearch} onClick={() => act(window.watchdog.backend.choosePython)}>
                Choose Python…
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
