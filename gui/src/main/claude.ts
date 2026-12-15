// Signing in to Claude with a subscription, using the Claude Code program that ships inside the
// claude-agent-sdk package (the same copy the in-app chat runs). `claude auth login --claudeai`
// opens the browser; this module then polls `claude auth status --json` until it reports a login.

import { ChildProcess, execFile, spawn as nodeSpawn, spawnSync } from 'node:child_process'
import { delimiter } from 'node:path'
import { createInterface } from 'node:readline'

/** How Claude Code on this computer is signed in. `claude.ai` is a subscription login (what
 * `claude auth login --claudeai` makes); `token` is any other sign-in token (an Anthropic Console
 * account's sign-in, or a token from the environment), which is not treated as the subscription; `api_key` is an Anthropic API key. Anything else (a cloud provider, a gateway) is `other`. */
export type ClaudeMethod = 'subscription' | 'token' | 'api_key' | 'other'
export interface ClaudeStatus {
  installed: boolean
  loggedIn: boolean
  /** Null when not signed in. */
  method: ClaudeMethod | null
  /** The subscription plan (for example `pro` or `max`), when the program reports one. */
  plan: string | null
  email: string | null
}

const NOT_SIGNED_IN: ClaudeStatus = { installed: true, loggedIn: false, method: null, plan: null, email: null }

/** True for a login that runs on a Claude subscription. Only a claude.ai sign-in does: a token
 * (`oauth_token`) is also what an Anthropic Console account's sign-in reports, and that bills the
 * Console account (#872, D407). */
export const usesSubscription = (s: Pick<ClaudeStatus, 'loggedIn' | 'method'>): boolean => s.loggedIn && s.method === 'subscription'

/** Read the JSON of `claude auth status --json`. */
export function parseAuthStatus(stdout: string): ClaudeStatus {
  try {
    const j = JSON.parse(stdout) as Record<string, unknown>
    if (j.loggedIn !== true) return NOT_SIGNED_IN
    const text = (v: unknown) => (typeof v === 'string' && v.trim() ? v.trim() : null)
    const method: ClaudeMethod = j.authMethod === 'claude.ai' ? 'subscription' : j.authMethod === 'oauth_token' ? 'token' : j.authMethod === 'api_key' ? 'api_key' : 'other'
    return { installed: true, loggedIn: true, method, plan: text(j.subscriptionType), email: text(j.email) }
  } catch {
    return NOT_SIGNED_IN
  }
}

const POLL_MS = 2000
const GIVE_UP_MS = 10 * 60 * 1000
/** Shown when GIVE_UP_MS runs out. The browser is not told, so a person who finishes there later
 * lands on a page that will not load; this tells them what to do on coming back (#840). */
export const TIMED_OUT_MESSAGE = 'Sign-in timed out after 10 minutes. If you finished signing in in your browser after that, press Sign in again.'
// Once the status reports the login, how long the login command is left to exit by itself before
// it is stopped (#840). Kept as a precaution: Claude Code 2.1.308 answers the browser's localhost
// request before it saves the login, so the status cannot report the login while the browser is
// still waiting on that page, and stopping at once would not break it (D411).
const EXIT_GRACE_MS = 8000

export class ClaudeSignIn {
  private cli: () => string | null
  private onUrl: (url: string | null) => void
  private env: () => NodeJS.ProcessEnv
  private child: ChildProcess | null = null
  private stop: (() => void) | null = null
  private simulate: boolean
  private spawn: typeof nodeSpawn
  // The sign-in in progress and the link it printed, so a second Sign in joins it (#840).
  private pending: Promise<{ ok: boolean; message: string | null }> | null = null
  private url: string | null = null
  // In the simulated sign-in, finishes it when a code is pasted.
  private code: ((code: string) => void) | null = null

  constructor(cli: () => string | null, onUrl: (url: string | null) => void, env: () => NodeJS.ProcessEnv, simulate: boolean, spawn: typeof nodeSpawn = nodeSpawn) {
    this.cli = cli
    this.onUrl = onUrl
    this.env = env
    this.simulate = simulate
    this.spawn = spawn
  }

  /** True while a sign-in is waiting for the browser, so a screen opened meanwhile can show it. */
  inProgress(): boolean {
    return this.pending !== null
  }

  /** The sign-in check while a login is in progress; blocks, so only used where nothing else waits on it. */
  status(): ClaudeStatus {
    if (this.simulate) return NOT_SIGNED_IN
    const cli = this.cli()
    if (!cli) return { ...NOT_SIGNED_IN, installed: false }
    const r = spawnSync(cli, ['auth', 'status', '--json'], { encoding: 'utf8', timeout: 20000, env: this.env() })
    return parseAuthStatus(r.stdout ?? '')
  }

  /** The same check without blocking the main process, for the screen that asks on load. */
  statusAsync(): Promise<ClaudeStatus> {
    if (this.simulate) return Promise.resolve(NOT_SIGNED_IN)
    const cli = this.cli()
    if (!cli) return Promise.resolve({ ...NOT_SIGNED_IN, installed: false })
    return new Promise((resolve) => {
      execFile(cli, ['auth', 'status', '--json'], { encoding: 'utf8', timeout: 20000, env: this.env(), windowsHide: true }, (_err, stdout) => resolve(parseAuthStatus(stdout ?? '')))
    })
  }

  cancel(): void {
    this.stop?.()
  }

  /** Pass the code the manual sign-in page shows to the waiting login (#876). That page is the
   * link the app shows when the browser did not open; it ends on a code, `<code>#<state>`, which
   * `claude auth login` reads from its standard input, a line at a time. A code the login
   * refuses ends the sign-in with its reason, as any failed login does. */
  submitCode(raw: string): { ok: boolean; message: string | null } {
    const code = raw.trim()
    const [c, state] = code.split('#')
    if (!c || !state || /\s/.test(code)) return { ok: false, message: 'That is not a whole code. Copy the full code the sign-in page shows, then paste it again.' }
    if (!this.pending) return { ok: false, message: 'No sign-in is waiting. Press Sign in to start one.' }
    if (this.simulate) {
      this.code?.(code)
      return { ok: true, message: null }
    }
    const stdin = this.child?.stdin
    if (!stdin || stdin.destroyed || !stdin.writable) return { ok: false, message: 'The sign-in is no longer waiting. Press Cancel and sign in again.' }
    stdin.write(`${code}\n`)
    return { ok: true, message: null }
  }

  /** Start a sign-in, or join the one already waiting. A second press does not restart it: that
   * would stop the first login's localhost listener, and a browser tab still finishing the first
   * would then land on a page that will not load (#840, D411). Cancel starts afresh. */
  signIn(): Promise<{ ok: boolean; message: string | null }> {
    if (this.pending) {
      if (this.url) this.onUrl(this.url)
      return this.pending
    }
    const p = this.start().finally(() => {
      if (this.pending === p) {
        this.pending = null
        this.url = null
      }
    })
    this.pending = p
    return p
  }

  private start(): Promise<{ ok: boolean; message: string | null }> {
    if (this.simulate) {
      return new Promise((resolve) => {
        this.url = 'https://claude.ai/login'
        this.onUrl(this.url)
        const t = setTimeout(() => end({ ok: true, message: null }), 2500)
        const end = (r: { ok: boolean; message: string | null }) => {
          clearTimeout(t)
          this.stop = null
          this.code = null
          resolve(r)
        }
        this.stop = () => end({ ok: false, message: 'Sign-in was cancelled.' })
        this.code = () => end({ ok: true, message: null })
      })
    }
    const cli = this.cli()
    if (!cli) return Promise.resolve({ ok: false, message: 'Claude was not found in the engine. Repair the engine in Settings, then try again.' })
    return new Promise((resolve) => {
      let done = false
      const finish = (r: { ok: boolean; message: string | null }) => {
        if (done) return
        done = true
        clearInterval(poll)
        clearTimeout(giveUp)
        clearTimeout(grace)
        const c = this.child
        this.child = null
        this.stop = null
        if (c && c.exitCode === null) c.kill()
        this.url = null
        this.pending = null
        this.onUrl(null)
        resolve(r)
      }
      const env = { ...this.env(), PATH: [this.env().PATH ?? '', '/usr/bin'].join(delimiter) }
      // Standard input stays open for the code from the manual sign-in page (`submitCode`, #876).
      const child = this.spawn(cli, ['auth', 'login', '--claudeai'], { env, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true })
      this.child = child
      child.stdin?.on('error', () => {})
      const tail: string[] = []
      const watch = (line: string) => {
        tail.push(line)
        if (tail.length > 10) tail.shift()
        const m = line.match(/https:\/\/\S+/)
        if (m) {
          this.url = m[0]
          this.onUrl(m[0])
        }
      }
      createInterface({ input: child.stdout! }).on('line', watch)
      createInterface({ input: child.stderr! }).on('line', watch)
      child.on('error', (e) => finish({ ok: false, message: `Claude could not be started: ${e.message}` }))
      child.on('close', (code) => {
        if (done) return
        // The command can exit once the browser step is complete; the status is the truth.
        if (usesSubscription(this.status())) finish({ ok: true, message: null })
        else finish({ ok: false, message: code === 0 ? 'Sign-in did not complete.' : tail.slice(-2).join(' ') || 'Sign-in did not complete.' })
      })
      let grace: ReturnType<typeof setTimeout> | undefined
      const poll = setInterval(() => {
        if (!usesSubscription(this.status())) return
        // Signed in. The command usually exits now, and its `close` above finishes; if it has
        // not after the grace period, finish and stop it.
        clearInterval(poll)
        grace = setTimeout(() => finish({ ok: true, message: null }), EXIT_GRACE_MS)
      }, POLL_MS)
      const giveUp = setTimeout(() => finish({ ok: false, message: TIMED_OUT_MESSAGE }), GIVE_UP_MS)
      this.stop = () => finish({ ok: false, message: 'Sign-in was cancelled.' })
    })
  }
}
