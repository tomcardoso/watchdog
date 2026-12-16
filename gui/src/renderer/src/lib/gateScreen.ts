// Which screen the start-up gate (shell/BackendGate.tsx) shows. Pure, so it is unit-tested
// (gateScreen.test.ts).
//
// While the engine updates itself after a new version of the app (D272), the backend is stopped on
// purpose: its status is an error (no usable engine, then "Installing the engine…") until the new
// engine starts it again. That is not a failure, so the plain start-up card stays up through it
// (D440). Only a backend that could not start or stopped on its own gets the failure card.
// A missing engine is never a failure here either: it leads to setup, an update or a repair.

import type { BackendStatus, EngineStatus } from '@shared/api'
import type { OnboardingMode } from '@renderer/views/onboarding/OnboardingView'

export interface GateInput {
  status: BackendStatus | null
  engine: Pick<EngineStatus, 'engine' | 'canInstall' | 'setupConfigExists' | 'installedVersion' | 'forceOnboarding'> & {
    run: Pick<EngineStatus['run'], 'state'>
  } | null
  /** First-run setup started but not finished (null until read). */
  pending: boolean | null
  /** The backend's own record that setup is complete (null until read). */
  setupDone: boolean | null
  /** First-run setup was just finished in this window. */
  dismissed: boolean
  /** The engine run's latest state, from its events. */
  runState: string | null
}

export type GateScreen =
  | { kind: 'onboarding'; mode: OnboardingMode }
  | { kind: 'app' }
  | { kind: 'starting'; text: string }
  | { kind: 'failed' }

export interface GateDecision {
  screen: GateScreen
  mode: OnboardingMode | null
  /** An engine update installing behind the start-up card, with no decision asked. */
  quietUpdate: boolean
}

export function gateScreen({ status, engine, pending, setupDone, dismissed, runState }: GateInput): GateDecision {
  const ready = status?.state === 'ready'
  const forced = !!engine?.forceOnboarding && !dismissed
  const unfinished = pending === true || (ready && setupDone === false) || forced
  let mode: OnboardingMode | null = null
  if (status?.needsEngine) {
    // No usable engine. If the app never installed one here, or there is no settings file, this is
    // a first run: a settings file alone can be left over from the old command-line version. An
    // engine that is out of date updates itself; anything else is a repair.
    const neverSetUp = engine && (!engine.setupConfigExists || engine.installedVersion === null)
    mode = unfinished || neverSetUp ? 'first-run' : engine?.engine === 'outdated' ? 'update' : 'repair'
  } else if (ready && unfinished) {
    mode = 'first-run'
  }

  // An update needs no decision (D272): it installs behind the start-up card. Only a run that
  // failed or was cancelled, or an app that cannot install, brings the update screen instead.
  const updateRunState = runState ?? engine?.run.state
  const quietUpdate =
    mode === 'update' && !!engine?.canInstall && updateRunState !== 'failed' && updateRunState !== 'cancelled'

  let screen: GateScreen
  if (mode && pending !== null && engine && !quietUpdate) screen = { kind: 'onboarding', mode }
  else if (ready && setupDone !== null) screen = { kind: 'app' }
  else if (quietUpdate) screen = { kind: 'starting', text: 'Setting up the engine for this version…' }
  // No usable engine always leads to setup, an update or a repair once the engine's status is
  // read; until then it is still starting, not a failure.
  else if ((status?.state === 'error' || status?.state === 'stopped') && !status.needsEngine) screen = { kind: 'failed' }
  else screen = { kind: 'starting', text: status?.message ?? 'Starting…' }
  return { screen, mode, quietUpdate }
}
