// The conversation screen shared by Ask and Context: past sessions on the left, the live
// conversation on the right, a composer, permissions, tool calls and cost.

import { ArrowUp, CornerDownLeft, FastForward, Plus, Square, Trash2 } from 'lucide-react'
import { ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ChatMessage, ChatMode, ChatSessionRow } from '@shared/api'
import { Badge, Button, Callout, Segmented, Skeleton, cx } from '@renderer/components/ui'
import { Markdown, useOpenWikilink } from '@renderer/components/Markdown'
import { call, errorMessage, invalidate, useEvent, useRpc, type RpcFailure } from '@renderer/lib/rpc'
import { answered, useChats } from '@renderer/lib/chats'
import { splitAbout, withAbout, type About } from '@renderer/lib/askAbout'
import { chatLinks, commandFromHref } from '@renderer/lib/chatLinks'
import { fmtCost, fmtRelative } from '@renderer/lib/format'
import { navigate, toast, useApp } from '@renderer/lib/store'
import { askReady } from '@renderer/lib/askReady'
import { PermissionCard, PermissionRequest, SLASH, splitCommand, Thinking, ToolRow } from './ChatParts'
import { SAMPLE_LABEL, SampleEmpty, SampleQuestions, useSamplePlayback } from './SamplePlayback'
import { Excerpt, parseExcerpt } from './Excerpt'
import './chat.css'

type ModelChoice = 'sonnet' | 'haiku'

export interface WorkspaceApi {
  /** Start a session (or send into the open one). `startMode` overrides the workspace's mode. */
  begin: (text: string, startMode?: ChatMode) => Promise<void>
  /** Put text in the composer and focus it. */
  prefill: (text: string) => void
  active: string | null
  live: boolean
  busy: boolean
  /** Close the live session; resolves with the research sources it queued. */
  end: () => Promise<number>
}

interface Props {
  /** Modes whose past sessions are listed here. */
  modes: ChatMode[]
  /** The mode a new session starts in. */
  mode: ChatMode
  title: string
  placeholder: string
  /** Shown when there is no conversation yet. */
  empty: (api: WorkspaceApi) => ReactNode
  /** Rendered between the header and the messages (sources from the web, for example). */
  strip?: (api: WorkspaceApi) => ReactNode
  /** Route to open sessions under. */
  view: 'ask' | 'context'
  session?: string
  prompt?: string
  /** Open an empty box for a question about this page (D507). */
  about?: About
  /** Start a session of this mode as soon as the screen opens (the Overview's “Read it”). */
  autoStart?: ChatMode
  onSessionEnded?: (queued: number) => void
  onMessage?: () => void
  /** In the sample investigation, offer prepared conversations in place of a live session (D309). */
  samplePlayback?: boolean
}

let localId = 1
// Set once the reporter has been told that their own questions in the sample go to Claude.
const SAMPLE_COST_NOTED = 'watchdog.sampleAskCostNoted'

function AboutLink({ about }: { about: About }) {
  const open = useOpenWikilink()
  return <button type="button" className="chat-about" onClick={() => void open(about.ref)}>About: {about.title}</button>
}

/** A sent message with a leading command shown by its label, as the shortcuts name it. */
function userText(text: string): ReactNode {
  const { command, rest } = splitCommand(text)
  const { about, rest: asked } = splitAbout(command?.name === '/watchdog-query' ? rest : text)
  if (about) return <><AboutLink about={about} />{asked}</>
  if (!command) return text
  return <><span className="chat-user-cmd" title={command.name}>{command.label}</span>{rest && <> {rest}</>}</>
}

// Unsent text in the composer, per investigation, screen and conversation ('' for a new one), so
// leaving Ask Claude and coming back finds it again. Memory only: it lasts until
// the app quits and is never written to disk, since a draft can quote a document.
const DRAFTS = new Map<string, string>()

export default function ChatWorkspace(p: Props) {
  const project = useApp((s) => s.project)!
  const vault = project.path
  const info = useRpc('app.info', {})
  const sessions = useRpc('chat.list', { vault })
  // In the sample, Ask offers prepared conversations (D309), and the reporter's own question opens
  // a real session (issue 839): `liveSample` while the conversation shown is one of those.
  // Everything else here stays off in the sample, since processing there never reaches a real
  // model (D307).
  const sampleAsk = !!project.sample && !!p.samplePlayback
  const [liveSample, setLiveSample] = useState(false)
  const demo = sampleAsk && !liveSample
  const off = !!project.sample && !sampleAsk
  const auth = useRpc('auth.status', off ? null : {})
  const [setupNeeded, setSetupNeeded] = useState(false)
  const questions = useRpc('sample.questions', demo ? { vault } : null)

  const [active, setActive] = useState<string | null>(null)
  const [live, setLive] = useState(false)
  const [msgs, setMsgs] = useState<ChatMessage[]>([])
  const [perms, setPerms] = useState<PermissionRequest[]>([])
  const [state, setState] = useState<'idle' | 'thinking' | 'closed' | 'error'>('idle')
  const [, setDetail] = useState<string | null>(null)
  const [cost, setCost] = useState<number | null>(null)
  // The conversation's spending limit and the last answer's cost (issue 875), and whether the limit stopped it.
  const [limit, setLimit] = useState<number | null>(null)
  const [turnCost, setTurnCost] = useState<number | null>(null)
  const [limitHit, setLimitHit] = useState(false)
  const [model, setModel] = useState<ModelChoice>('sonnet')
  const draftKey = `${vault}\u0000${p.view}\u0000${active ?? ''}`
  const [text, setTextState] = useState(() => DRAFTS.get(draftKey) ?? '')
  const shownKey = useRef(draftKey)
  const setText = useCallback((t: string) => {
    setTextState(t)
    if (t) DRAFTS.set(shownKey.current, t)
    else DRAFTS.delete(shownKey.current)
  }, [])
  useEffect(() => {
    if (shownKey.current === draftKey) return
    shownKey.current = draftKey
    setTextState(DRAFTS.get(draftKey) ?? '')
  }, [draftKey])
  const [about, setAbout] = useState<About | null>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  const liveChats = useChats((s) => s.chats)
  const sessionRef = useRef<string | null>(null)
  const liveRef = useRef(false)
  const startingRef = useRef(false)
  // Counts status events for the conversation shown, so a slow `chat.get` never undoes a newer one.
  const statusSeen = useRef(0)
  const buf = useRef<{ kind: 'delta' | 'message' | 'permission' | 'status'; data: never }[]>([])
  const scroller = useRef<HTMLDivElement>(null)
  const stick = useRef(true)
  const composer = useRef<HTMLTextAreaElement>(null)
  const handledPrompt = useRef(false)
  const lastPrompt = useRef<string | null>(null)

  // ── event application ──────────────────────────────────────────────────────
  const applyDelta = useCallback((d: { message_id: string; text: string }) => {
    setMsgs((ms) => {
      const i = ms.findIndex((m) => m.id === d.message_id)
      if (i < 0) return [...ms, { id: d.message_id, role: 'assistant', text: d.text, ts: new Date().toISOString() }]
      const next = ms.slice()
      next[i] = { ...next[i], text: next[i].text + d.text }
      return next
    })
  }, [])
  const applyMessage = useCallback((m: ChatMessage) => {
    setMsgs((ms) => {
      let list = ms
      if (m.role === 'user') {
        const k = list.findIndex((x) => x.id.startsWith('local-'))
        if (k >= 0) list = list.filter((_, j) => j !== k)
      }
      const i = list.findIndex((x) => x.id === m.id)
      if (i >= 0) {
        const next = list.slice()
        next[i] = m
        return next
      }
      return [...list, m]
    })
    p.onMessage?.()
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  const applyStatus = useCallback((s: { state: 'thinking' | 'idle' | 'closed' | 'error'; detail: string | null; cost_usd: number | null; limit_usd?: number | null; turn_cost_usd?: number | null; reason?: string | null }) => {
    statusSeen.current++
    setState(s.state)
    setDetail(s.detail)
    if (s.cost_usd !== null && s.cost_usd !== undefined) setCost(s.cost_usd)
    if (s.limit_usd !== undefined) setLimit(s.limit_usd)
    if (s.turn_cost_usd !== undefined) setTurnCost(s.turn_cost_usd)
    setLimitHit(s.state === 'error' && s.reason === 'cost_limit')
    if (s.state === 'closed' || s.state === 'error') {
      setLive(false)
      liveRef.current = false
    }
    if (s.state === 'error') setFailure(s.detail ?? 'The session stopped with an error.')
    // A turn may have saved a page to Reports (a thread, an answer), so its list and count refresh.
    if (s.state === 'idle' || s.state === 'closed') invalidate('chat.list', 'vault.notes', 'vault.briefings', 'research.')
  }, [])
  const apply = useCallback(
    (kind: string, data: never) => {
      if (kind === 'delta') applyDelta(data)
      else if (kind === 'message') applyMessage((data as { message: ChatMessage }).message)
      else if (kind === 'permission') setPerms((ps) => (ps.some((x) => x.request_id === (data as PermissionRequest).request_id) ? ps : [...ps, data as PermissionRequest]))
      else applyStatus(data)
    },
    [applyDelta, applyMessage, applyStatus]
  )
  const playback = useSamplePlayback(vault, apply, {
    onStart: (session) => {
      leave()
      setLiveSample(false)
      setSetupNeeded(false)
      reset()
      sessionRef.current = session
      setActive(session)
      setLive(false)
      liveRef.current = false
    },
    onError: (m) => setFailure(m)
  })
  const route = <K extends 'delta' | 'message' | 'permission' | 'status'>(kind: K, d: { session: string }) => {
    if (sessionRef.current === null && startingRef.current) buf.current.push({ kind, data: d as never })
    else if (d.session === sessionRef.current) apply(kind, d as never)
  }
  useEvent('chat.delta', (d) => route('delta', d))
  useEvent('chat.message', (d) => route('message', d))
  useEvent('chat.permission', (d) => route('permission', d))
  useEvent('chat.status', (d) => route('status', d))

  // ── session control ────────────────────────────────────────────────────────
  const reset = () => {
    setMsgs([])
    setPerms([])
    setState('idle')
    setDetail(null)
    setCost(null)
    setLimit(null)
    setTurnCost(null)
    setLimitHit(false)
    setFailure(null)
    stick.current = true
  }
  const close = useCallback(async (): Promise<number> => {
    const id = sessionRef.current
    if (!id || !liveRef.current) return 0
    liveRef.current = false
    setLive(false)
    try {
      const r = await call('chat.close', { session: id })
      invalidate('chat.list', 'research.')
      return r.research_queued ?? 0
    } catch {
      return 0
    }
  }, [])

  /** Show something else: Claude finishes what it is doing, and the sidebar says when (D501). */
  const leave = useCallback(() => {
    const id = sessionRef.current
    if (!id || !liveRef.current) return
    liveRef.current = false
    void call('chat.leave', { session: id })
      .then(() => invalidate('research.', 'chat.list'))
      .catch(() => undefined)
  }, [])

  const attach = (id: string, isLive: boolean) => {
    sessionRef.current = id
    setActive(id)
    liveRef.current = isLive
    setLive(isLive)
  }

  const begin = useCallback(
    async (input: string, startMode?: ChatMode) => {
      const t = input.trim()
      if (!t && (startMode ?? p.mode) !== 'context') return
      setFailure(null)
      setBusy(true)
      try {
        let id = sessionRef.current
        if (id && !liveRef.current) {
          // A saved session: reopen it, then send.
          const r = await call('chat.resume', { session: id })
          attach(r.session, true)
          id = r.session
        }
        const optimistic = (txt: string) => setMsgs((ms) => [...ms, { id: `local-${localId++}`, role: 'user', text: txt, ts: new Date().toISOString() }])
        if (id) {
          optimistic(t)
          stick.current = true
          setState('thinking')
          await call('chat.send', { session: id, text: t })
        } else {
          reset()
          startingRef.current = true
          buf.current = []
          const mode = startMode ?? p.mode
          // A plain first question goes in as the prompt, which the server wraps for the query
          // skill. A prompt that is already a slash command is sent as a
          // message once the session is open, so it is never wrapped.
          const asPrompt = !!t && !t.startsWith('/') && mode !== 'context'
          const start = { vault, mode, model, prompt: asPrompt ? t : undefined }
          const r = await call('chat.start', start).catch(async (e) => {
            // Only local models have read this investigation: its text is about to leave the
            // computer for the first time, so the reporter decides (D514).
            if ((e as RpcFailure | null)?.code !== 'first_cloud_use') throw e
            const ok = await window.watchdog.dialog.confirm({
              title: 'Send text from this investigation to Anthropic?',
              message: 'So far only a model on your own computer or network has read these documents. Claude runs at Anthropic, so answering means sending it your question and the parts of the documents and notes it reads.',
              detail: 'Go ahead only if the documents are public records. You are asked once for each investigation.',
              confirm: 'Send to Claude'
            })
            return ok ? call('chat.start', { ...start, confirmed: true }) : null
          })
          if (!r) {
            startingRef.current = false
            setState('idle')
            if (t) setText(input)
            return
          }
          attach(r.session, true)
          if (t) optimistic(t)
          setState('thinking')
          const pending = buf.current
          buf.current = []
          startingRef.current = false
          for (const ev of pending) if ((ev.data as { session: string }).session === r.session) apply(ev.kind, ev.data)
          if (t && !asPrompt) await call('chat.send', { session: r.session, text: t })
          navigate({ view: p.view, session: r.session }, { replace: true })
          invalidate('chat.list')
        }
      } catch (e) {
        startingRef.current = false
        setFailure(errorMessage(e))
        setLimitHit((e as RpcFailure | null)?.code === 'cost_limit')
        setState('idle')
      } finally {
        setBusy(false)
      }
    },
    [vault, model, p.mode, p.view, apply] // eslint-disable-line react-hooks/exhaustive-deps
  )

  const openSaved = useCallback(
    async (id: string) => {
      if (id === sessionRef.current) return
      leave()
      reset()
      sessionRef.current = id
      setActive(id)
      setLive(false)
      liveRef.current = false
      // Every saved conversation is a real one, the sample's included.
      setLiveSample(true)
      setLoading(true)
      try {
        const seen = statusSeen.current
        const r = await call('chat.get', { session: id })
        if (sessionRef.current !== id) return
        // What arrived while this loaded is newer than the copy: keep it.
        setMsgs((now) => [
          ...r.messages.map((m) => {
            const n = now.find((x) => x.id === m.id)
            return n && (m.role === 'tool' ? n.tool?.result != null : n.text.length > m.text.length) ? n : m
          }),
          ...now.filter((n) => !r.messages.some((m) => m.id === n.id))
        ])
        if (r.live) {
          attach(id, true)
          const asked = r.permissions ?? []
          setPerms((ps) => [...ps, ...asked.filter((a) => !ps.some((x) => x.request_id === a.request_id))])
          if (statusSeen.current === seen) {
            setState(r.state ?? 'idle')
            setCost(r.cost_usd ?? null)
            setLimit(r.limit_usd ?? null)
            setTurnCost(r.turn_cost_usd ?? null)
          }
        }
      } catch (e) {
        setFailure(errorMessage(e))
      } finally {
        setLoading(false)
      }
    },
    [leave]
  )

  const fresh = () => {
    playback.stop()
    setLiveSample(false)
    setSetupNeeded(false)
    leave()
    sessionRef.current = null
    setActive(null)
    setLive(false)
    reset()
    setText('')
    setAbout(null)
    navigate({ view: p.view }, { replace: true })
    setTimeout(() => composer.current?.focus(), 0)
  }

  // Route-driven: open a given session, or start one with a prompt.
  useEffect(() => {
    if (p.session && p.session !== sessionRef.current) void openSaved(p.session)
  }, [p.session]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    // A prompt arriving while a conversation is open (the palette's "Ask Claude") goes into it,
    // as if typed.
    // In the sample a question of the reporter's own waits in the box (D309): sending it is a
    // deliberate step there, with its cost explained.
    if (p.prompt && demo && !p.about) {
      setText(splitCommand(p.prompt).command?.name === '/watchdog-query' ? splitCommand(p.prompt).rest : p.prompt)
      setTimeout(() => composer.current?.focus(), 0)
    }
    if (!p.prompt || demo || p.about) lastPrompt.current = null
    else if (p.prompt !== lastPrompt.current) {
      lastPrompt.current = p.prompt
      handledPrompt.current = true
      void begin(p.prompt)
    }
  }, [p.prompt]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!p.about) return
    const page = p.about
    fresh()
    setAbout(page)
    if (p.prompt) {
      // Suggested wording waits in the box, to be changed or sent.
      DRAFTS.set(`${vault}\u0000${p.view}\u0000`, p.prompt)
      setTextState(p.prompt)
    }
  }, [p.about]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (p.autoStart && !handledPrompt.current && !sessionRef.current && !p.session) {
      handledPrompt.current = true
      void begin('', p.autoStart)
    }
  }, [p.autoStart]) // eslint-disable-line react-hooks/exhaustive-deps
  // Opened with nothing in particular to show while Claude is working, or has just answered, in a
  // conversation of this kind: go back to it (D501).
  useEffect(() => {
    if (p.session || p.prompt || p.about || p.autoStart) return
    const back = Object.values(useChats.getState().chats).filter((c) => c.vault === vault && p.modes.includes(c.mode)).pop()
    if (back) navigate({ view: p.view, session: back.session }, { replace: true })
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  // Leaving the screen never stops Claude: the answer is finished and saved (D501).
  useEffect(() => leave, [leave])
  // Which conversation is on screen, so its answers aren't announced.
  useEffect(() => {
    useChats.getState().show(active)
    return () => useChats.getState().show(null)
  }, [active])

  const answer = async (req: PermissionRequest, allow: boolean, forConversation?: boolean) => {
    if (demo) {
      setPerms((ps) => ps.filter((x) => x.request_id !== req.request_id))
      await playback.answer(req.request_id, allow)
      return
    }
    try {
      await call('chat.permission', { session: sessionRef.current!, request_id: req.request_id, allow, for_conversation: forConversation })
      setPerms((ps) => ps.filter((x) => x.request_id !== req.request_id))
      answered(sessionRef.current!)
    } catch (e) {
      toast({ kind: 'error', title: 'Could not send your answer', body: errorMessage(e) })
    }
  }
  const stop = () => {
    if (sessionRef.current) void call('chat.interrupt', { session: sessionRef.current })
  }
  const remove = async (row: ChatSessionRow) => {
    const ok = await window.watchdog.dialog.confirm({
      title: 'Delete this conversation?',
      message: `“${row.title || 'Untitled'}” will be removed from this computer.`,
      detail: 'Pages Claude already saved, such as the answers in Reports, are not affected.',
      confirm: 'Delete',
      destructive: true
    })
    if (!ok) return
    try {
      useChats.getState().forget(row.session)
      await call('chat.delete', { session: row.session })
      if (row.session === sessionRef.current) fresh()
      invalidate('chat.list')
    } catch (e) {
      toast({ kind: 'error', title: 'Could not delete', body: errorMessage(e) })
    }
  }

  // ── scrolling & composer ───────────────────────────────────────────────────
  useEffect(() => {
    const el = scroller.current
    if (el && stick.current && (msgs.length || perms.length)) el.scrollTop = el.scrollHeight
  }, [msgs, perms, state])
  const resize = () => {
    const el = composer.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 220) + 'px'
    // A scrollbar only once the box is at its tallest: below that, a fraction of a pixel of
    // rounding between the line height and scrollHeight drew one beside a single line.
    el.style.overflowY = el.scrollHeight > 220 ? 'auto' : 'hidden'
  }
  useEffect(resize, [text])
  const send = () => {
    const typed = text.trim()
    if (!typed || busy || state === 'thinking') return
    const t = about && !typed.startsWith('/') ? withAbout(about, typed) : typed
    setAbout(null)
    if (demo) {
      void askOwn(t)
      return
    }
    setText('')
    void begin(t)
  }
  // The reporter's own question in the sample (issue 839): it needs Claude set up, and the first
  // one says that, unlike the prepared answers, it goes to Claude and is paid for.
  const askOwn = async (t: string) => {
    const s = auth.data ?? (await auth.refetch()).data
    if (!s || !askReady(s)) {
      setSetupNeeded(true)
      return
    }
    if (!localStorage.getItem(SAMPLE_COST_NOTED)) {
      const ok = await window.watchdog.dialog.confirm({
        title: 'Send your question to Claude?',
        message: 'Unlike the prepared answers, your own questions go to Claude, which reads the sample’s documents to answer.',
        detail: 'On an API key this is charged to that key, as in any investigation; on a Claude subscription it counts towards your plan’s usage. You will not be asked again.',
        confirm: 'Send'
      })
      if (!ok) return
      localStorage.setItem(SAMPLE_COST_NOTED, '1')
    }
    playback.stop()
    setSetupNeeded(false)
    setLiveSample(true)
    if (sessionRef.current && !liveRef.current) {
      // A prepared conversation is showing: the question starts a new, real one.
      sessionRef.current = null
      setActive(null)
    }
    setText('')
    void begin(t)
  }
  // A command at the start of the box ("/watchdog-query …", from a shortcut or a button elsewhere)
  // is shown as its label beside the box, and only the rest is editable text; what is sent is
  // unchanged.
  const lead = useMemo(() => {
    const m = /^(\/[\w-]+) /.exec(text)
    const command = m ? SLASH.find((c) => c.name === m[1].toLowerCase()) : undefined
    return command ? { command, rest: text.slice(m![0].length) } : null
  }, [text])
  const sugg = useMemo(() => (/^\/[^\s]*$/.test(text) ? SLASH.filter((s) => s.offered && s.name.startsWith(text.toLowerCase())) : []), [text])

  const api: WorkspaceApi = {
    begin,
    prefill: (t) => {
      setText(t)
      setTimeout(() => {
        composer.current?.focus()
        composer.current?.setSelectionRange(t.length, t.length)
      }, 0)
    },
    active,
    live,
    busy,
    end: async () => {
      const n = await close()
      setState('closed')
      p.onSessionEnded?.(n)
      return n
    }
  }

  // A command Claude suggests in an answer is a button that puts it in the box, ready to send (or
  // to add to first); a page it saved is a link to it in Reports (lib/chatLinks.ts).
  const commandButton = useCallback(
    (href: string) => {
      const text = commandFromHref(href)
      const { command, rest } = splitCommand(text)
      if (!command) return <code>{text}</code>
      return (
        <button
          type="button"
          className="chat-cmd-btn"
          disabled={demo || off}
          data-tip={`Puts ${command.name} in the box below. ${command.text}`}
          onClick={() => {
            setText(`${command.name} ${rest}`.trimEnd() + ' ')
            setTimeout(() => composer.current?.focus(), 0)
          }}
        >
          <CornerDownLeft />
          {command.label}
          {rest && <span className="chat-cmd-btn-arg">{rest}</span>}
        </button>
      )
    },
    [demo, off]
  )
  const slashNames = useMemo(() => SLASH.map((c) => c.name), [])

  const rows = (sessions.data ?? []).filter((r) => p.modes.includes(r.mode))
  const cc = info.data?.claude_code
  // A hint, not a gate: the check is best-effort, and a session that really can't start reports
  // why through chat.status. Nothing is said until both answers are in.
  const signinWarning = !demo && !off && !!cc && !!auth.data && (!cc.installed || !askReady(auth.data))
  const authReason = auth.data?.claude.session_reason ?? auth.data?.claude.reason
  const conversation = msgs.length > 0 || !!active
  const thinking = state === 'thinking'

  return (
    <div className="chat-root">
      <aside className="chat-side">
        <div className="chat-side-head">
          <Button icon={Plus} onClick={fresh} style={{ width: '100%' }}>
            New conversation
          </Button>
        </div>
        <div className="chat-side-list">
          {sessions.isLoading && Array.from({ length: 4 }, (_, i) => <Skeleton key={i} h={44} style={{ margin: '6px 0' }} />)}
          {!sessions.isLoading && rows.length === 0 && <div className="chat-side-empty">{demo ? 'The prepared conversations are not kept. Questions of your own are, and appear here, so you can pick one up again.' : 'Past conversations for this investigation appear here, so you can pick one up again.'}</div>}
          {rows.map((r) => (
            <div key={r.session} className={cx('chat-sess', r.session === active && 'on')}>
              <button className="chat-sess-main" onClick={() => navigate({ view: p.view, session: r.session })}>
                <span className="chat-sess-title clamp-2">{r.title || 'Untitled conversation'}</span>
                <span className="chat-sess-sub">
                  {r.mode === 'context' && <Badge>Context</Badge>}
                  {r.session !== active && liveChats[r.session]?.state === 'working' && <><span className="spinner" style={{ width: 10, height: 10 }} />Working · </>}
                  {r.session !== active && liveChats[r.session]?.state === 'waiting' && <Badge tone="warning">Needs your answer</Badge>}
                  {r.session !== active && liveChats[r.session]?.state === 'done' && <Badge tone="accent">New answer</Badge>}
                  {fmtRelative(r.updated || r.started)}
                  {r.model ? ` · ${r.model}` : ''}
                </span>
              </button>
              <Button className="chat-sess-del" size="sm" variant="ghost" icon={Trash2} tip="Delete" onClick={() => void remove(r)} />
            </div>
          ))}
        </div>
      </aside>

      <section className="chat-main">
        <header className="chat-head">
          <div className="grow">
            <div className="chat-head-title truncate">{p.title}</div>
            <div className="chat-head-sub">
              {demo ? 'Prepared conversations cost nothing; a question of your own goes to Claude' : live ? (thinking ? 'Working…' : 'Open — ask a follow-up any time') : active ? 'Saved conversation — send a message to reopen it' : 'Runs on the Claude you are signed in with'}
              {cost !== null && (
                <span className="tnum" data-tip="Cost so far. On a subscription this is what it would cost at published rates, not what is billed, unless extra usage paid for it.">
                  {' · '}{fmtCost(cost)}{limit !== null ? ` of ${fmtCost(limit)} limit` : ''}
                  {turnCost !== null && !thinking ? ` · last answer ${fmtCost(turnCost)}` : ''}
                </span>
              )}
            </div>
          </div>
          {!demo && <Segmented<ModelChoice>
            value={model}
            onChange={setModel}
            options={[
              { value: 'sonnet', label: 'Sonnet' },
              { value: 'haiku', label: 'Haiku', tip: 'Cheaper and faster, for simple questions' }
            ]}
          />}
        </header>
        {active && rows.find((r) => r.session === active)?.model !== model && <div className="chat-model-note">The model applies to new conversations. This one keeps the model it started with.</div>}

        {signinWarning && (
          <Callout tone="warning" title={!cc!.installed ? 'Claude is missing from the engine' : 'This screen has no way to reach Claude'} style={{ margin: '12px 20px 0' }} action={<Button size="sm" onClick={() => navigate({ view: 'settings', tab: 'auth' })}>Open settings</Button>}>
            {!cc!.installed ? 'The engine needs repairing: see Settings → Setup.' : (authReason ?? 'Sign in to Claude, or add an Anthropic API key, under Settings → Models & keys.')}
          </Callout>
        )}
        {!demo && !off && p.strip?.(api)}

        <div
          className="chat-scroll"
          ref={scroller}
          onScroll={(e) => {
            const el = e.currentTarget
            stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60
          }}
        >
          <div className="chat-col" data-tour={demo ? 'sample-ask' : undefined}>
            {!conversation && !loading && (demo ? <SampleEmpty name={project.name} questions={questions.data ?? []} onPick={(id) => void playback.play(id)} /> : p.empty(api))}
            {loading && <Skeleton h={80} />}
            {msgs.map((m) => {
              if (m.role === 'tool') {
                // A passage Claude showed the reporter is drawn from the page, not listed as a call.
                const excerpt = m.tool?.name === 'mcp__watchdog__show_excerpt' && !m.tool.is_error ? parseExcerpt(m.tool.result) : null
                return excerpt && vault ? <Excerpt key={m.id} data={excerpt} vault={vault} /> : <ToolRow key={m.id} msg={m} vault={vault} />
              }
              if (m.role === 'system') return <div key={m.id} className="chat-system">{m.text}</div>
              if (m.role === 'user')
                return (
                  <div key={m.id} className="chat-user">
                    <div className="chat-user-bubble selectable">{userText(m.text)}</div>
                  </div>
                )
              return m.text.trim() ? (
                <div key={m.id} className="chat-assistant">
                  <Markdown text={chatLinks(m.text, slashNames)} compact command={commandButton} />
                </div>
              ) : null
            })}
            {perms.map((r) => (
              <PermissionCard key={r.request_id} req={r} onAnswer={(a, forConversation) => void answer(r, a, forConversation)} />
            ))}
            {thinking && perms.length === 0 && <Thinking />}
            {demo && playback.current && !playback.playing && perms.length === 0 && !thinking && (
              <SampleQuestions compact questions={questions.data ?? []} exclude={playback.current} onPick={(id) => void playback.play(id)} />
            )}
            {failure && limitHit && (
              <Callout
                tone="warning"
                title="Spending limit reached"
                action={<Button size="sm" onClick={() => navigate({ view: 'settings', tab: 'cost-and-approval' })}>Change the limit</Button>}
              >
                <span className="selectable">{failure}</span>
              </Callout>
            )}
            {failure && !limitHit && (
              <Callout
                tone="danger"
                title="The session hit a problem"
                action={
                  <Button size="sm" onClick={() => navigate({ view: 'settings', tab: 'auth' })}>
                    Check sign-in
                  </Button>
                }
              >
                <span className="selectable">{failure}</span> If it keeps happening, check that Claude is signed in under Settings → Models & keys.
              </Callout>
            )}
          </div>
        </div>

        <footer className="chat-composer-wrap">
          <div className="chat-col">
            {demo && (
              <Callout tone="info" title="Sample conversation">
                {SAMPLE_LABEL}
              </Callout>
            )}
            {off && (
              <Callout tone="info" title="Not available in the sample">
                Setting the context would send the sample to a real model, so it is switched off here. Create your own investigation to use it.
              </Callout>
            )}
            {setupNeeded && (
              <Callout
                tone="warning"
                title="Set up Claude to ask your own question"
                action={<Button size="sm" onClick={() => navigate({ view: 'settings', tab: 'auth' })}>Set up Claude</Button>}
              >
                The prepared questions work without it. Your own question goes to Claude, so it needs a Claude subscription to sign in with or an Anthropic API key, under Settings → Models & keys.
              </Callout>
            )}
            {sugg.length > 0 && (
              <div className="chat-sugg">
                {sugg.map((s) => (
                  <button key={s.name} onClick={() => api.prefill(s.name + ' ')}>
                    <span style={{ fontWeight: 600 }}>{s.label}</span>
                    <span className="muted grow truncate">{s.text}</span>
                    <span className="mono faint">{s.name}</span>
                  </button>
                ))}
              </div>
            )}
            <div className="chat-composer">
              {about && !lead && (
                <span className="chat-cmd-chip" title={`Your question is about ${about.title}`}>
                  <span className="truncate">About: {about.title}</span>
                  <button type="button" aria-label="Ask about the whole investigation instead" onClick={() => setAbout(null)}>×</button>
                </span>
              )}
              {lead && (
                <span className="chat-cmd-chip" title={lead.command.name}>
                  {lead.command.label}
                  <button type="button" aria-label={`Remove ${lead.command.label}`} onClick={() => setText(lead.rest)}>×</button>
                </span>
              )}
              <textarea
                ref={composer}
                rows={1}
                value={lead ? lead.rest : text}
                placeholder={demo ? 'Ask your own question, or choose a prepared one' : off ? 'This is off in the sample investigation' : lead ? (lead.command.takesInput ? 'Add your question, or press Enter' : 'Press Enter to run it, or say what to look for') : p.placeholder}
                disabled={off}
                onChange={(e) => setText(lead ? `${lead.command.name} ${e.target.value}` : e.target.value)}
                onKeyDown={(e) => {
                  // Backspace at the very start removes the command label, as it would a character.
                  if (lead && e.key === 'Backspace' && e.currentTarget.selectionStart === 0 && e.currentTarget.selectionEnd === 0) {
                    e.preventDefault()
                    setText(lead.rest)
                    return
                  }
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    send()
                  }
                }}
              />
              {demo && playback.playing ? (
                <Button icon={FastForward} onClick={playback.skip} tip="Show the rest of this answer at once">
                  Show it all
                </Button>
              ) : thinking && !demo ? (
                <Button variant="danger" icon={Square} onClick={stop} tip="Stop Claude's current turn">
                  Stop
                </Button>
              ) : (
                <Button variant="primary" icon={ArrowUp} disabled={!text.trim() || busy || off} loading={busy} onClick={send} tip="Send (Enter)" />
              )}
            </div>
            <div className="chat-hint">
              {demo ? <span>Links in an answer open the document at the fact they cite.</span> : <span><kbd className="kbd">Enter</kbd> to send · <kbd className="kbd">Shift</kbd> <kbd className="kbd">Enter</kbd> for a new line · type <span className="mono">/</span> for commands</span>}
              {live && (
                <button className="chat-end" onClick={() => void api.end()}>
                  End session
                </button>
              )}
            </div>
          </div>
        </footer>
      </section>
    </div>
  )
}

