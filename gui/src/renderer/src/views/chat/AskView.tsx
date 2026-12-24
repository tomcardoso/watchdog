// Ask: a Claude Code session inside the investigation, for questions. Setting its context has its
// own screen (ContextView, D342).

import { navigate, useApp } from '@renderer/lib/store'
import ChatWorkspace, { WorkspaceApi } from './ChatWorkspace'
import { WebSources } from './WebSources'

// Ways to start (D508), in the reporter's words. Each goes in the box to be read, changed and sent:
// nothing here spends money on a click.
const STARTS = [
  { name: 'What’s in the latest documents', text: 'The substance of what you added last, and what is new in it.', ask: 'What is in the documents I added most recently? Tell me what matters in them, and what they change about what we already knew.' },
  { name: 'What’s worth chasing', text: 'The few leads that matter most, and the next step for each.', ask: 'What is worth chasing next in this investigation, and why?' },
  { name: 'What connects', text: 'The few links across the whole investigation that matter most. Reads widely, so it costs more than a question, up to this conversation’s limit.', ask: '/watchdog-surface ' },
  { name: 'Draft a records request', text: 'A letter for a record you are missing, ready for you to check and send.', ask: '/watchdog-request ' }
]

function Empty({ api, name }: { api: WorkspaceApi; name: string }) {
  return (
    <div className="chat-empty">
      <h2>Ask about {name}</h2>
      <p>
        Claude answers from your documents and cites the page for each claim. When they can’t settle a question, it can look on the web, asking you first, and keeps what it finds there apart. Substantial answers are saved to <button className="chat-empty-link" onClick={() => navigate({ view: 'briefings' })}>Reports</button>. Type a question below, or start from one of these.
      </p>
      <div className="chat-chips">
        {STARTS.map((s) => (
          <button key={s.name} className="chat-chip" onClick={() => api.prefill(s.ask)}>
            <span className="chat-chip-name">{s.name}</span>
            <span className="chat-chip-text">{s.text}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

export default function AskView() {
  const project = useApp((s) => s.project)
  const route = useApp((s) => s.route)
  if (!project) return null
  const r = route.view === 'ask' ? route : { view: 'ask' as const }
  return (
    <ChatWorkspace
      key={project.slug}
      view="ask"
      modes={['ask', 'research']}
      mode="ask"
      title="Ask Claude"
      placeholder="Ask a question about the documents…"
      session={r.session}
      prompt={r.prompt}
      about={r.about}
      empty={(api) => <Empty api={api} name={project.name} />}
      strip={(api) => <WebSources live={api.live} />}
      samplePlayback
    />
  )
}
