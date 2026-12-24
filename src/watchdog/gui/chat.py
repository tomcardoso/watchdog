"""Claude Code sessions inside the app, run through the Claude Agent SDK in the vault's folder.

Ask Claude and setting the context run here: the session
starts in the vault with `setting_sources=["project"]`, so the vault's own `.claude/` settings,
`CLAUDE.md` and `/watchdog-*` commands apply, and the first prompt wraps a question for the query skill. Watchdog's own tools come from an in-process MCP server (`watchdog/session_tools.py`),
its hooks are Python callbacks here, and the session has no shell (D299).

Every session runs on one asyncio event loop in a daemon thread; RPC handlers (which run on a
thread pool) submit coroutines with `run_coroutine_threadsafe`. Tool permissions are asked of the
app: `can_use_tool` emits `chat.permission` and waits on a future the app's `chat.permission`
answer resolves. Leaving the screen never stops a turn: the session finishes it, and closes once it
has been idle and unwatched for `IDLE_CLOSE_S` (D501). Transcripts are saved as JSON under `~/.watchdog/gui/chats/<session>.json` with the
SDK's own session id, so a saved chat can be resumed.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
import threading
import uuid
from pathlib import Path

from watchdog.gui import rpc, web_access
from watchdog.gui.rpc import RpcError

# `research` is a conversation from the separate Web research screen, before the web became part of
# asking (D509). It can be read and carried on, never started.
MODES = ("ask", "context")
# The models a conversation can run on (D313). Always named, never left to Claude Code, whose own
# default can be Opus.
CHAT_MODELS = ("sonnet", "haiku")
DEFAULT_CHAT_MODEL = "sonnet"
# The most one message from the Claude process may hold (D349). The SDK's own limit is 1 MB, which
# one read of a large file or a page image already passes; the session then dies with "JSON message
# exceeded maximum buffer size".
MAX_MESSAGE_BYTES = 64 * 1024 * 1024
# How long a conversation nobody is looking at stays open once it is idle (D501). An idle session
# sends nothing to the model, but it holds a Claude Code process.
IDLE_CLOSE_S = 600
# How long closing a conversation waits for an interrupted turn to report what it cost.
STOP_WAIT_S = 8
_AUTH_HINT = ("Claude is not signed in. Sign in under Settings → Models & keys, then try again.")
_KEY_HINT = ("Anthropic did not accept the API key. Check it under Settings → Models & keys, then try "
             "again.")
_MISSING_HINT = ("Claude, which comes with Watchdog's engine, could not be started. Repair the "
                 "engine under Settings → Setup, then try again.")


def relocate_saved(old: Path, new: Path) -> int:
    """Point the saved chats of an investigation renamed or moved from `old` to `new`, so Ask
    Claude still lists them and can resume them. `old` may be resolved before the folder moved.
    Returns the chats changed. Claude Code finds a session by its id from any folder, so the
    conversation itself needs nothing."""
    from watchdog.pipeline.json_io import write_private_json
    d = chats_dir()
    if not d.is_dir():
        return 0
    olds = {str(old), str(Path(old).resolve())}
    changed = 0
    for path in d.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        saved = data.get("vault") if isinstance(data, dict) else None
        if not isinstance(saved, str) or not saved or (saved not in olds and str(Path(saved).resolve()) not in olds):
            continue
        data["vault"] = str(new)
        write_private_json(path, data)
        changed += 1
    return changed


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def chats_dir() -> Path:
    from watchdog import traces
    return traces.chats_dir()


def make_client(options):
    """The SDK client for a session. Replaced in tests."""
    from claude_agent_sdk import ClaudeSDKClient
    return ClaudeSDKClient(options)


def session_auth_env(session: "Session") -> dict:
    """The Anthropic key a session in API-key mode runs on: the one this investigation chose, or
    the default (D290), passed as ANTHROPIC_API_KEY. On a subscription nothing is added and
    Claude Code uses its own login. Sessions follow their own billing choice (D318), which can
    differ from the one processing uses. Raises `auth.KeyChoiceError` when the chosen key isn't on
    this computer, before the session starts, rather than billing another account."""
    from watchdog import auth
    a = auth.resolve_auth("anthropic", session.vault, session=True)
    if a.get("mode") != "api-key" or not a.get("key"):
        session.key_label = None
        session.subscription = True     # held to the login, like processing (#872, D406)
        return {}
    session.subscription = False
    session.key_label = auth.label_for_key("anthropic", a["key"])
    return {"ANTHROPIC_API_KEY": a["key"]}


def build_options(session: "Session", can_use_tool):
    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher
    from watchdog import session_tools
    from watchdog.primer import session_text
    from watchdog.model_catalog import resolve_model_id
    # The primer (D285) goes into the system prompt when the session connects (D299): the Python
    # SDK has no SessionStart hook, and the system prompt, unlike a hook's output, survives
    # compaction.
    system_prompt = {"type": "preset", "preset": "claude_code"}
    primer = session_text(session.vault)
    if primer:
        system_prompt["append"] = primer
    from watchdog.vault import session_settings
    kwargs = dict(cwd=str(session.vault),
                  # The vault's CLAUDE.md and `/watchdog-*` commands load only with the project
                  # source. Its settings file loads too, but the settings below outrank it.
                  setting_sources=["project"],
                  # The session's rules, passed by the app rather than read from the vault, so a
                  # vault's settings file can't add hooks or loosen them (D304).
                  settings=json.dumps(session_settings()),
                  # Only Watchdog's own server: never a vault's `.mcp.json` (D304).
                  strict_mcp_config=True,
                  include_partial_messages=True,
                  # Every call not pre-approved goes to `can_use_tool`, the reporter's card. Named
                  # because Claude Code's own default can be its "auto" mode, where a model of its
                  # own decides instead (D304).
                  permission_mode="default",
                  system_prompt=system_prompt, can_use_tool=can_use_tool,
                  # Watchdog's tools, in this process and bound to this investigation (D299).
                  mcp_servers={session_tools.SERVER: session_tools.sdk_server(session.vault)},
                  # The built-in tools a session has at all (D304): an allowlist, so a tool a later
                  # Claude Code adds stays off until it is reviewed here.
                  tools=list(SESSION_TOOLS),
                  # Only the read-only Watchdog tools run without asking; the four that write go
                  # through `can_use_tool`, the app's permission card (D304). The web's
                  # tools go through it too, which remembers the reporter's yes (D509).
                  allowed_tools=[session_tools.tool_name(t) for t in session_tools.PREAPPROVED],
                  disallowed_tools=list(DISALLOWED_TOOLS))
    from watchdog.model_client import CLAUDE_QUIET_ENV
    kwargs["env"] = {**CLAUDE_QUIET_ENV, **session_auth_env(session)}
    # Claude Code ends a turn once this process has spent the budget (#875): it counts every model
    # call, subagents and web search fees included, from the process's start, so the budget is
    # what is left of the limit. A resumed session's earlier spend is not counted again.
    session.budget_limit = ceiling(session)
    if session.budget_limit is not None:
        kwargs["max_budget_usd"] = max(session.budget_limit - session.cost, 0.01)
    kwargs["max_buffer_size"] = MAX_MESSAGE_BYTES
    from watchdog.gui.engine_setup import bundled_claude_path
    if bundled_claude_path():
        kwargs["cli_path"] = bundled_claude_path()
    kwargs["model"] = resolve_model_id(session.model if session.model in CHAT_MODELS else DEFAULT_CHAT_MODEL)
    if session.sdk_session_id:
        kwargs["resume"] = session.sdk_session_id
    kwargs["hooks"] = {
        "PreToolUse": [
            HookMatcher(matcher="|".join(_EDIT_TOOLS), hooks=[_vault_only_edits(session.vault)]),
            HookMatcher(matcher=PAGE_NOTES_MATCHER, hooks=[_page_notes("pre")]),
            HookMatcher(matcher="Read", hooks=[_private_reads(session.vault)]),
        ],
        "PostToolUse": [HookMatcher(matcher=PAGE_NOTES_MATCHER, hooks=[_page_notes("post")])],
        "UserPromptSubmit": [HookMatcher(hooks=[_prompt_status(session.vault)])],
    }
    return ClaudeAgentOptions(**kwargs)


# The built-in Claude Code tools a session has (D304). Reading and searching the vault, editing its
# session pages (the edit hook below refuses anything else), the web (see `gui/web_access.py` for
# when it asks), a to-do list, and Skill, which a command uses to hand over to another
# (`/watchdog-surface` suggests `/watchdog-query`). No Grep: it would search the reporter's own
# notes, so Watchdog's `find_text` takes its place (D513).
SESSION_TOOLS = ("Read", "Glob", "Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch",
                 "TodoWrite", "Skill")

# Belt and braces behind the allowlist: a session has no shell (D299) and nothing that starts other
# agents, schedules prompts, runs workflow scripts or moves the session to another folder (D304),
# whatever a later Claude Code adds by default. Every tool that runs a command goes: Bash,
# PowerShell (Windows), Monitor (a background command) and the two that manage a background shell.
DISALLOWED_TOOLS = ("Bash", "PowerShell", "Monitor", "BashOutput", "KillShell",
                    "Agent", "Task", "Workflow", "CronCreate", "CronDelete", "CronList",
                    "ScheduleWakeup", "EnterWorktree", "ExitWorktree", "SendMessage",
                    "PushNotification", "DesignSync", "ListAgents", "RemoteTrigger")


# ── hooks (D299): Python callbacks in this process, no command and no PATH ──────────────────────

# Around a session's Write, Edit or MultiEdit, the reporter's Notes on a saved page are put aside
# before and put back after if the edit dropped them (D296).
PAGE_NOTES_MATCHER = "Write|Edit|MultiEdit"


def _page_notes(stage: str):
    async def hook(input_data, tool_use_id, context):
        from watchdog.pipeline import page_notes
        out = await asyncio.to_thread(page_notes.run_hook, stage, json.dumps(input_data or {}))
        return json.loads(out) if out else {}
    return hook


def prompt_status(vault: Path) -> str | None:
    """The one-line note added to each prompt while documents wait for a stage, or None."""
    from watchdog.vault import count_awaiting_post, count_awaiting_processing
    waiting, staged = count_awaiting_processing(vault), count_awaiting_post(vault)
    parts = []
    if waiting:
        parts.append(f"{waiting} file(s) waiting for processing")
    if staged:
        parts.append(f"{staged} file(s) processed and waiting for post-processing")
    return ("WATCHDOG: " + "; ".join(parts) + " (the reporter adds documents in the app; they are "
            "not in the vault's notes yet)") if parts else None


def _prompt_status(vault: Path):
    async def hook(input_data, tool_use_id, context):
        try:
            line = await asyncio.to_thread(prompt_status, vault)
        except Exception:  # noqa: BLE001 — the note must never fail a prompt
            line = None
        if not line:
            return {}
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": line}}
    return hook


# Claude Code's file-editing tools and the input key naming the file each one changes.
_EDIT_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path",
               "NotebookEdit": "notebook_path"}


def _vault_relative(vault: Path, raw: str) -> str | None:
    """`raw` (absolute, or relative to the vault) as a vault-relative path with forward slashes,
    symlinks resolved; None when it is outside the vault. "" is the vault folder itself."""
    target = Path(raw) if Path(raw).is_absolute() else Path(vault) / raw
    real_target = Path(os.path.realpath(target))
    root = Path(os.path.realpath(vault))
    if real_target == root:
        return ""
    if root not in real_target.parents:
        return None
    return real_target.relative_to(root).as_posix()


def edit_outside_vault(vault: Path, tool: str, tool_input: dict) -> str | None:
    """Why `tool` may not run, or None. A session edits only its own pages in its own
    investigation folder (`vault.SESSION_WRITABLE`), and only when the user has allowed Watchdog
    there (watchdog/access.py) — whatever the vault's settings or an "Allow for this conversation" answer would
    otherwise permit. Everything else in the folder belongs to the pipeline (the registry, the
    notes, the queue, the history) or to Claude Code's own setup (`.claude/`, `.mcp.json`), which
    a session that could write it could use to run commands in the next one (D304). A document
    that tries to steer the session into writing elsewhere is refused here."""
    from watchdog import access
    from watchdog.vault import SESSION_WRITABLE, session_may_write
    key = _EDIT_TOOLS.get(tool)
    raw = (tool_input or {}).get(key) if key else None
    if not key:
        return None
    if not isinstance(raw, str) or not raw:
        return f"{tool} needs a file path inside the investigation folder."
    rel = _vault_relative(vault, raw)
    if rel is None:
        return (f"Watchdog only lets a session change files inside this investigation's folder; "
                f"{raw} is outside it.")
    if not session_may_write(rel):
        return (f"A session may only change its own pages ({', '.join(SESSION_WRITABLE)}); "
                f"{rel or raw} belongs to Watchdog or to Claude Code's setup. Use Watchdog's tools "
                "to change the investigation's records.")
    root = Path(os.path.realpath(vault))
    if access.enforced() and not access.is_granted(root):
        return "Watchdog hasn't been allowed to work in this investigation's folder."
    from watchdog import private_notes
    if (reason := private_notes.write_guard(rel)) is not None:
        return reason
    # A new memo or report never replaces one: Write swaps a file whole, unread and without a word,
    # so a second report on the same day erased the first (D460). Edit still changes one in place.
    if tool == "Write" and rel.startswith("briefings/") and (root / rel).exists():
        return (f"{rel} already exists and Write would replace it. Save a new report under another "
                "name, or change this one with Edit.")
    return None


def _vault_only_edits(vault: Path):
    async def hook(input_data, tool_use_id, context):
        reason = edit_outside_vault(vault, input_data.get("tool_name", ""),
                                    input_data.get("tool_input") or {})
        if reason is None:
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "permissionDecision": "deny",
                                       "permissionDecisionReason": reason}}
    return hook


def _private_reads(vault: Path):
    """Keeps the reporter's own notes out of what Read returns (D513). A failure refuses the read."""
    async def hook(input_data, tool_use_id, context):
        from watchdog import private_notes
        tool_input = input_data.get("tool_input") or {}
        try:
            rel = _vault_relative(vault, str(tool_input.get("file_path") or ""))
            if rel is None:        # outside the vault: Claude Code's own rules decide
                return {}
            reason, changed = await asyncio.to_thread(private_notes.read_guard, vault, rel, tool_input)
        except Exception as e:  # noqa: BLE001
            reason, changed = f"Watchdog could not check this file for the reporter's notes: {e}", None
        out: dict = {"hookEventName": "PreToolUse"}
        if reason is not None:
            out.update(permissionDecision="deny", permissionDecisionReason=reason)
        elif changed is not None:
            out.update(permissionDecision="allow", updatedInput=changed)
        else:
            return {}
        return {"hookSpecificOutput": out}
    return hook


def refresh_setup(vault: Path) -> None:
    """Bring the investigation's `.claude/` up to this version of Watchdog before a conversation
    starts or resumes, so its commands and instructions are the ones this release ships (D354).
    Skipped without folder access (D268); a failure never stops the conversation, which then runs
    on the files already there."""
    from watchdog import access, projects
    from watchdog.vault import refresh_claude_setup
    try:
        if access.enforced() and not access.is_granted(vault):
            return
        refresh_claude_setup(vault, projects.name_for(vault))
    except Exception:  # noqa: BLE001 — an out-of-date setup is better than no conversation
        pass


def first_prompt(vault: Path, mode: str, text: str | None) -> str | None:
    """The session's opening prompt: for Ask, the query skill on the question (the bare question
    when the vault has no `/watchdog-query`, since an unknown slash command would lose it)."""
    # Line breaks stay: a pasted list or table is unreadable as one line (D507).
    text = "\n".join(line.rstrip() for line in (text or "").strip().splitlines())
    if mode != "context":
        if not text:
            return None
        has_skill = (vault / ".claude" / "commands" / "watchdog-query.md").exists()
        return f"/watchdog-query {text}" if has_skill else text
    _seed_context(vault)
    return "/watchdog-context"


# Commands an earlier version had, and what each now asks for (D509), so one typed from habit or
# suggested in an older answer still works.
_RETIRED = {
    "watchdog-research": "Look on the web, and in the documents, for this: {}",
    "watchdog-wiki": "Bring what the documents show about this together on one saved page: {}",
    "watchdog-health": "Check this investigation's records for damage with the check_vault tool, and tell me "
                       "what it found and what fixes it. {}",
}
_RETIRED_ALONE = {
    "watchdog-research": "Which of this investigation's open questions could the web help with? Look into the "
                         "most useful one.",
    "watchdog-wiki": "Which line of inquiry has grown enough to deserve a saved page of its own? Write it.",
}


def current_command(text: str) -> str:
    """`text`, with a command that no longer exists turned into the question it stood for."""
    m = re.match(r"/([\w-]+)\s*([\s\S]*)", text.strip())
    if not m or m[1] not in _RETIRED:
        return text
    rest = m[2].strip()
    ask = _RETIRED[m[1]].format(rest).strip() if rest or m[1] not in _RETIRED_ALONE else _RETIRED_ALONE[m[1]]
    return f"/watchdog-query {ask}"


def _with_earlier(s: "Session", text: str) -> str:
    """`text`, after what the reporter asked earlier in a conversation Claude never got to answer."""
    earlier = [q for m in s.messages if m.get("role") == "user"
               for q in [re.sub(r"^/[\w-]+\s*", "", m.get("text") or "").strip()] if q]
    if not earlier:
        return text
    return ("Earlier in this conversation, before it was cut off, I asked: " + " / ".join(earlier)
            + " — now: " + text)


def _seed_context(vault: Path) -> None:
    """Before the interview, save the investigation's one-line description as its brief when it has
    none, so the question the reporter typed is there whatever becomes of the conversation. With
    nothing typed, nothing is written: a blank form is not a brief."""
    from watchdog import brief
    from watchdog.projects import load as load_projects
    info = next((v for v in load_projects().values() if Path(v["path"]).resolve() == vault.resolve()), None) or {}
    brief.start(vault, info.get("name") or vault.name, info.get("description") or "")


def _block_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content if isinstance(part, dict))


def _record_session(vault: Path, kind: str = "session") -> None:
    """Around each turn, record the vault's history (D286): before it, anything changed since the
    last version; after it, what the session changed — its own pages, and, unless a run is
    writing the vault, anything else it changed through Watchdog's tools."""
    from watchdog.pipeline import history
    scope = ["queries/", "wiki/", "context.md"] if history.run_in_progress(vault) else None
    history.safe_snapshot(vault, {"kind": kind}, scope)


# The first line of a question asked about one thing, as the app writes it (lib/askAbout.ts).
_ABOUT_RE = re.compile(r"^About “(.+?)” \((?:briefings|documents|entities|queries|wiki)/[^)]*\): ")


# A conversation that opens with a command is named for what it does.
_COMMAND_TITLES = {"watchdog-request": "Records request", "watchdog-surface": "Find connections",
                   "watchdog-entity": "Refresh a summary", "watchdog-wiki": "Thread pages",
                   "watchdog-health": "Check the investigation", "watchdog-research": "Research",
                   "watchdog-context": "Seed context"}


def _title(mode: str, text: str | None) -> str:
    text = _ABOUT_RE.sub("", " ".join((text or "").split()))
    command = re.match(r"/([\w-]+)\s*(.*)", text)
    if command:
        name, rest = _COMMAND_TITLES.get(command[1]), command[2]
        return (f"{name}: {rest}" if name and rest else name or rest or "Ask")[:60]
    base = {"ask": "Ask", "context": "Seed context", "research": "Research"}[mode]
    if mode == "context" or not text:
        return base
    return text[:60]


_SESSION_KEY_NOTE = ("This conversation is set to use your Claude subscription, but Claude Code on "
                     "this computer is using an API key ({source}), which is billed per token, so "
                     "Watchdog stopped it. Sign in again with your Claude account under Settings → "
                     "Models & keys, then start a new conversation.")
_SESSION_WRONG_KEY_NOTE = ("Claude Code did not use the Anthropic key Watchdog gave it, but another "
                           "credential ({source}), so this conversation would not be billed to the "
                           "key you chose. Watchdog stopped it. Remove the other credential, then "
                           "start a new conversation.")
_SESSION_OVERAGE_NOTE = ("Your Claude subscription's usage limit has been reached, and Claude Code "
                         "reports that extra usage, which is billed, is now paying for this "
                         "conversation, so Watchdog stopped it. Start a new conversation after the "
                         "limit resets, or turn off extra usage in your Claude account's settings. "
                         "To let conversations carry on and pay for extra usage instead, turn on "
                         "Allow extra usage under Settings → Cost and approval.")


_LIMIT_REACHED_NOTE = ("This conversation has reached its spending limit of ${limit:,.2f}. To carry "
                       "on, raise the limit under Settings → Cost and approval, or start a new "
                       "conversation.")
_LIMIT_STOPPED_NOTE = ("Watchdog stopped this answer because the conversation reached its spending "
                       "limit of ${limit:,.2f}. To carry on, raise the limit under Settings → "
                       "Cost and approval, or start a new conversation.")


def cost_limit() -> float | None:
    """The most a conversation may cost (#875), or None when it is set to 0, for no limit."""
    from watchdog import config
    from watchdog.settings import SETTINGS
    key = "ask_cost_limit_usd"
    raw = config.get(key)
    try:
        value = float(raw if raw is not None else SETTINGS[key]["default"])
    except (TypeError, ValueError):
        value = float(SETTINGS[key]["default"])
    return value if value > 0 else None


def ceiling(session: "Session") -> float | None:
    """The spending limit that holds this conversation (#875), or None. On an API key, the
    conversation's limit. On the subscription, the limit only while Allow extra usage is on:
    with it off, extra usage already stops a conversation (D406), and Claude Code's budget, which
    counts every answer at published rates, would stop conversations that cost nothing."""
    limit = cost_limit()
    if limit is None:
        return None
    if session.subscription:
        from watchdog import auth
        if not auth.extra_usage_allowed():
            return None
    return limit


def _friendly(error: Exception | str) -> str:
    text = str(error)
    low = text.lower()
    if type(error).__name__ == "CLINotFoundError":
        return _MISSING_HINT
    if any(w in low for w in ("not logged in", "/login", "authenticat", "invalid api key", "401")):
        from watchdog import auth
        return _KEY_HINT if auth.session_mode() == "api-key" else _AUTH_HINT
    return text or "The session ended unexpectedly."


class Session:
    def __init__(self, vault: Path, mode: str, model: str | None, title: str, sid: str | None = None):
        self.id = sid or uuid.uuid4().hex
        self.vault = vault
        self.mode = mode
        self.model = model
        self.title = title
        self.started = _now()
        self.updated = self.started
        self.messages: list[dict] = []
        self.sdk_session_id: str | None = None
        # The id Claude Code files its transcript under, known from the start of the first turn, so
        # a conversation stopped before any answer can still have it deleted (D511).
        self.transcript_id: str | None = None
        self.client = None
        self.lock: asyncio.Lock | None = None
        self.permissions: dict[str, asyncio.Future] = {}
        # "Allow for this conversation" answers (D308): the permission card's scope keys. Held here
        # only, never saved with the chat, so they end when the chat is closed or the app quits,
        # and a resumed chat asks again.
        self.allowed: set[str] = set()
        # The web (D509): the addresses this conversation has been given, in `web_access.normal`
        # form, and whether the reporter has said no since their last message.
        self.web_seen: set[str] = set()
        self.web_refused = False
        self.tools: dict[str, dict] = {}           # tool_use id -> its message
        self.stream_id: str | None = None
        self.stream_text = ""                      # the text streamed so far under `stream_id`
        self.cost = 0.0
        self.key_label: str | None = None    # the labelled Anthropic key the session bills (#690)
        self.auth_mode: str | None = None    # "api-key" or "subscription", from Claude Code's init message
        self.key_source: str | None = None   # that message's own `apiKeySource`, recorded with each turn (#872)
        # A subscription session runs on the login or stops (#872, D406): `billing_stop` is why it
        # stopped and refuses every later turn; `turn_overage` marks a turn extra usage paid for,
        # recorded even if its result never arrives; `stop_pending` interrupts the turn.
        self.subscription = False
        self.claude_auth_method: str | None = None   # `authMethod` from the check before each turn (D407)
        self.billing_stop: str | None = None
        self.turn_overage = False
        self.stop_pending = False
        self.usage_totals: dict | None = None  # the SDK's running totals at the last result (D296)
        # The spending limit (#875): the one Claude Code was started with (`max_budget_usd` is
        # fixed per process, so a changed limit reconnects), the one shown, the last turn's cost,
        # and a turn that Claude Code stopped at the budget, whose process is then dropped.
        self.budget_limit: float | None = None
        self.limit: float | None = None
        self.turn_cost: float | None = None
        self.budget_stopped = False
        self.closed = False
        # A turn queued or running, whether the screen is showing this conversation, the cards it is
        # waiting on, and the timer that closes it once idle and unwatched (D501).
        self.turns = 0
        self.watched = True
        self.asked: dict[str, dict] = {}
        self.idle_timer: asyncio.TimerHandle | None = None

    @property
    def busy(self) -> bool:
        return self.turns > 0

    def record(self) -> dict:
        return {"session": self.id, "vault": str(self.vault), "mode": self.mode, "title": self.title,
                "started": self.started, "updated": self.updated, "model": self.model,
                "sdk_session_id": self.sdk_session_id, "transcript_id": self.transcript_id, "cost_usd": self.cost, "key_label": self.key_label,
                "usage_totals": self.usage_totals, "messages": self.messages}


# The Watchdog tools, in plain words for the permission card (D304).
_WATCHDOG_TOOL_TITLES = {
    "timeline": "Rebuild the timeline",
    "write_entity": "Rewrite an entity's summary",
    "watchlist_add": "Add to the watchlist",
    "contradiction_add": "Record a contradiction",
    "search": "Search the documents",
    "find_text": "Find words in the notes",
    "facts": "Look up facts",
    "find_entities": "List entities",
    "find_documents": "List documents",
    "read_page": "Read a page of a document",
    "view_page": "Look at a page of a document",
    "show_excerpt": "Show you a passage on a page",
    "save_page": "Save a page to Reports",
    "leads": "List leads",
    "record_advice": "Look up advice on a kind of record",
    "connections": "Look for shared addresses and people",
    "check_citations": "Check citations",
    "check_vault": "Check the investigation's files",
    "fetch_data": "Fetch data from the web",
    "research_seen": "List sources already captured",
    "research_queue": "Queue sources to download",
    "read_background": "Read a background file",
    "wayback_archive": "Save a page to the Wayback Machine",
}

# What "Allow for this conversation" covers for a Watchdog tool that writes (D308): the whole tool,
# every entity included. `contradiction_add` has no entry: it is asked about every time.
_WATCHDOG_TOOL_SCOPES = {
    "write_entity": "rewriting any entity's summary",
    "watchlist_add": "adding terms to the watchlist",
    "timeline": "rebuilding the timeline",
    "wayback_archive": "saving pages to the Wayback Machine",
}

_UNTIL = "until this conversation closes (ten minutes after you leave it, or when you quit Watchdog)"
_HISTORY = "Every change is recorded in version history, so you can see what was there before."


_WEB_REFUSED = ("The reporter does not want the web used for this. Don't try again in this answer: answer from the "
                "investigation's documents, and say what they can't settle.")
_SITE_REFUSED = ("The reporter does not want that request sent. Carry on without it, or use an address a search "
                 "result gave you.")


def _entity_name(vault: Path, entity_id) -> str:
    from watchdog.pipeline.json_io import _read_json_or
    entry = _read_json_or(Path(vault) / ".watchdog" / "registry" / "entities.json", {}).get(entity_id)
    name = entry.get("name") if isinstance(entry, dict) else None
    return name or str(entity_id)


def _web_request(tool: str, tool_input: dict, seen: set[str]) -> dict:
    """The card for the web (D509): one yes for looking around, and one per site for an address
    that Claude put together itself."""
    given = web_access.address(tool_input)
    if tool == web_access.SEARCH or web_access.normal(given) in seen:
        what = (f"Search the web for “{(tool_input or {}).get('query', '')}”." if tool == web_access.SEARCH
                else f"Open {given}")
        scope = "searching the web and opening the pages it finds"
        return {"title": "Look on the web", "description": what, "scope": scope, "once_only": False,
                "for_conversation_first": True, "scope_key": web_access.WEB_KEY,
                "note": f"“Allow for this conversation” covers {scope}, {_UNTIL}. What it searches for is sent "
                        "to the search service. It still asks before it sends a request of its own to a new site."}
    host = web_access.host(given)
    scope = f"requests to {host}"
    return {"title": f"Send a request to {host}", "scope": scope, "once_only": False,
            "description": f"Open {given}\nClaude put this address together itself. Everything in it is sent to that site.",
            "scope_key": f"site:{host}",
            "note": f"“Allow for this conversation” covers {scope}, {_UNTIL}."}


def permission_request(vault: Path, tool: str, tool_input: dict, seen: set[str] | None = None) -> dict:
    """What the permission card says about a tool call, and what an "Allow for this conversation"
    answer covers (D304, D308). For the Watchdog tools that write, it covers the whole tool (every
    entity) until the chat is closed; `contradiction_add` is never remembered, so each one is a
    deliberate yes. For a built-in tool it covers the tool within one scope: a folder of the vault
    for a file tool, one command for Skill. The web has its own rules (`_web_request`); `seen` is the
    addresses the conversation has been given.

    Returns `{title, description, scope, scope_key, once_only, note}`: `scope` is the plain-words
    label for what a conversation-long answer covers (None for the whole tool, or when `once_only`),
    `note` the sentence the card shows under the buttons."""
    if tool in web_access.TOOLS:
        return _web_request(tool, tool_input, seen or set())
    inp = tool_input if isinstance(tool_input, dict) else {}
    title, description, scope, part = tool, None, None, None
    once_only, changes = False, False
    prefix = "mcp__watchdog__"
    if tool.startswith(prefix):
        name = tool[len(prefix):]
        title = _WATCHDOG_TOOL_TITLES.get(name, name.replace("_", " "))
        changes = name != "wayback_archive"
        scope = _WATCHDOG_TOOL_SCOPES.get(name)
        if name == "write_entity":
            entity = _entity_name(vault, inp.get("entity_id"))
            description = f"Replace the summary of {entity} with the text below. Its timeline and facts stay as they are."
        elif name == "contradiction_add":
            once_only = True
            entity = _entity_name(vault, inp.get("entity_id"))
            description = (f"Add a contradiction to {entity}: “{inp.get('label', '')}”, "
                           f"{inp.get('a', '')} ({inp.get('a_doc', '')}) against "
                           f"{inp.get('b', '')} ({inp.get('b_doc', '')}).")
        elif name == "watchlist_add":
            terms = [str(t) for t in inp.get("terms") or []]
            description = "Add to the watchlist: " + ", ".join(terms[:10]) + ("…" if len(terms) > 10 else "")
        elif name == "timeline":
            description = "Write the timeline page again from the stored events."
        elif name == "wayback_archive":
            description = (f"Ask the Internet Archive to save {inp.get('url', '')}. Watchdog sends it "
                           "with your Wayback Machine keys; Claude gets back only the archive link.")
    elif tool in _EDIT_TOOLS:
        raw = inp.get(_EDIT_TOOLS[tool])
        rel = _vault_relative(vault, raw) if isinstance(raw, str) and raw else None
        folder = (rel.split("/")[0] + "/") if rel and "/" in rel else (rel or "?")
        part = f"path:{folder}"
        scope = f"changes to files in {folder}" if folder.endswith("/") else f"changes to {folder}"
        description = f"Change {rel or raw}."
        changes = True
    elif tool == "Skill":
        name = str(inp.get("skill") or inp.get("command") or "?")
        part, scope = f"skill:{name}", f"running /{name.lstrip('/')}"
        description = f"Run the /{name.lstrip('/')} command."
    if once_only:
        scope = None
        note = ("Watchdog asks about each contradiction separately, so recording one is always your "
                "own decision.")
    else:
        what = scope or f"every use of {title}"
        note = f"“Allow for this conversation” covers {what}, {_UNTIL}."
    if changes:
        note += " " + _HISTORY
    return {"title": title, "description": description, "scope": scope, "once_only": once_only,
            "note": note, "scope_key": f"{tool}|{part}" if part else tool}


def _check_session_key(vault: Path, mode: str = "ask") -> None:
    """Refuse to open a session whose investigation chose an Anthropic key this computer lacks.
    In the sample investigation only Ask Claude opens, for the reporter's own questions (#839):
    processing there never reaches a real model (D307), and neither does setting the context."""
    from watchdog import auth
    from watchdog.ops import sample
    if mode != "ask" and sample.is_sample_folder(vault):
        raise RpcError(sample.CHAT_REFUSAL, code="sample")
    try:
        a = auth.resolve_auth("anthropic", vault, session=True)
    except auth.KeyChoiceError as e:
        raise RpcError(str(e), code="key_missing") from None
    _check_key_limit(a.get("key") if a.get("mode") == "api-key" else None)


def _check_key_limit(key: str | None) -> None:
    """Refuse a new conversation, or a new question in one, once the Anthropic key that would pay
    has reached its spending limit (D347)."""
    if not key:
        return
    from watchdog import key_spend
    msg = key_spend.check_key("anthropic", key)
    if msg:
        raise RpcError(msg, code="key_limit")


def _run_loop(loop: asyncio.AbstractEventLoop) -> None:
    """The chat thread's body. Every open session lives on this one loop, so nothing a session does
    may end it (D304): a `SystemExit` or `KeyboardInterrupt` that escapes a task (asyncio lets those
    two through `run_forever`) is reported and the loop goes on, keeping the other sessions alive.
    It returns only when the loop is stopped."""
    import sys
    import traceback
    while True:
        try:
            loop.run_forever()
            return
        except BaseException:  # noqa: BLE001 — the loop must outlive any one session's failure
            sys.stderr.write("A chat session raised an error the loop caught:\n" + traceback.format_exc())


class ChatManager:
    def __init__(self):
        self.sessions: dict[str, Session] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    # ── plumbing ────────────────────────────────────────────────────────────────────────
    def loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None:
                loop = asyncio.new_event_loop()
                threading.Thread(target=_run_loop, args=(loop,), name="chat-loop", daemon=True).start()
                self._loop = loop
            return self._loop

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop())

    def status(self, s: Session, state: str, detail: str | None = None, cost: float | None = None,
               reason: str | None = None) -> None:
        # `reason` is "cost_limit" when the conversation's spending limit stopped it (#875).
        rpc.emit("chat.status", {"session": s.id, "vault": str(s.vault), "mode": s.mode, "title": s.title,
                                 "state": state, "detail": detail, "cost_usd": cost,
                                 "limit_usd": s.limit, "turn_cost_usd": s.turn_cost, "reason": reason})

    def add_message(self, s: Session, role: str, text: str = "", tool: dict | None = None,
                    mid: str | None = None) -> dict:
        msg = {"id": mid or uuid.uuid4().hex, "role": role, "text": text, "ts": _now()}
        if tool is not None:
            msg["tool"] = tool
        s.messages.append(msg)
        s.updated = msg["ts"]
        rpc.emit("chat.message", {"session": s.id, "message": msg})
        return msg

    def save(self, s: Session) -> None:
        """Write the conversation, readable only by its owner, in a folder only they can open:
        it holds the reporter's questions and what the documents say (D511)."""
        from watchdog.pipeline.json_io import write_private_json
        try:
            d = chats_dir()
            d.mkdir(parents=True, exist_ok=True)
            d.chmod(0o700)
            write_private_json(d / f"{s.id}.json", s.record())
        except OSError:
            pass

    # ── a turn ──────────────────────────────────────────────────────────────────────────
    async def _can_use_tool(self, s: Session, tool: str, tool_input: dict, ctx):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
        web = tool in web_access.TOOLS
        ask = permission_request(s.vault, tool, tool_input, s.web_seen)
        key = ask["scope_key"]
        if web and s.web_refused:
            return PermissionResultDeny(message=_WEB_REFUSED)
        if not ask["once_only"] and key in s.allowed:
            return PermissionResultAllow()
        request_id = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        s.permissions[request_id] = fut
        description = ask["description"] or getattr(ctx, "title", None) or f"Claude wants to use {tool}."
        # Kept until answered, so a reporter who comes back to the conversation finds the card (D501).
        s.asked[request_id] = {"session": s.id, "request_id": request_id, "tool": tool,
                               "input": tool_input, "description": description, "scope_key": key,
                               "title": ask["title"], "scope": ask["scope"],
                               "once_only": ask["once_only"], "note": ask["note"],
                               "for_conversation_first": ask.get("for_conversation_first", False)}
        rpc.emit("chat.permission", {**s.asked[request_id], "vault": str(s.vault), "mode": s.mode,
                                     "chat_title": s.title})
        try:
            allow, for_conversation = await fut
        finally:
            s.permissions.pop(request_id, None)
            s.asked.pop(request_id, None)
        if allow:
            if for_conversation and not ask["once_only"]:
                s.allowed.add(key)
                if key == web_access.WEB_KEY:
                    self._answer_alike(s, key)
            return PermissionResultAllow()
        if web:
            if key != web_access.WEB_KEY:
                return PermissionResultDeny(message=_SITE_REFUSED)
            s.web_refused = True
            return PermissionResultDeny(message=_WEB_REFUSED)
        return PermissionResultDeny(message="The user declined this action.")

    def _answer_alike(self, s: Session, key: str) -> None:
        """Claude often starts several searches at once: a yes for the conversation answers the
        cards already waiting on the same question."""
        for rid, asked in list(s.asked.items()):
            fut = s.permissions.get(rid)
            if asked.get("scope_key") == key and fut is not None and not fut.done():
                fut.set_result((True, False))

    async def _connect(self, s: Session) -> None:
        if s.client is not None:
            return

        async def can_use(tool, tool_input, ctx):
            return await self._can_use_tool(s, tool, tool_input, ctx)

        client = make_client(build_options(s, can_use))
        await client.connect()
        s.client = client

    def _start_turn(self, s: Session, prompt: str) -> None:
        s.turns += 1

        async def go():
            try:
                await self._turn(s, prompt)
            finally:
                s.turns -= 1
                self._close_when_idle(s)
        self.submit(go())

    def _close_when_idle(self, s: Session) -> None:
        """On the chat loop: start the timer that closes a conversation nobody is looking at."""
        if s.idle_timer is not None:
            s.idle_timer.cancel()
            s.idle_timer = None
        if s.watched or s.busy or s.closed:
            return
        loop = asyncio.get_running_loop()

        def due():
            s.idle_timer = None
            if not (s.watched or s.busy or s.closed):
                loop.run_in_executor(None, self._close_quietly, s.id)
        s.idle_timer = loop.call_later(IDLE_CLOSE_S, due)

    def _close_quietly(self, sid: str) -> None:
        try:
            self.close(sid)
        except RpcError:            # already closed
            pass

    async def _turn(self, s: Session, prompt: str) -> None:
        if s.lock is None:
            s.lock = asyncio.Lock()
        async with s.lock:
            if s.closed:
                return
            if s.billing_stop:
                self.status(s, "error", s.billing_stop, s.cost)
                return
            s.turn_cost = None
            self.status(s, "thinking")
            await asyncio.to_thread(_record_session, s.vault, "found")
            try:
                await self._connect(s)
                if s.closed:                # closed while Claude Code was starting
                    await self._drop_client(s)
                    return
                from watchdog import auth, private_notes
                if s.subscription:
                    # The same check as processing's (D406, D407, D408): nothing in the environment
                    # that bypasses the login, no unacknowledged extra-usage stop here, and Claude
                    # Code signed in with a Claude account.
                    problem, s.claude_auth_method = await asyncio.to_thread(
                        auth.subscription_check, "this conversation", s.vault)
                else:
                    # On a key, nothing in the environment may outrank it (D408).
                    conflict = auth.key_env_conflict()
                    problem = auth.key_env_message(conflict, "this conversation") if conflict else None
                if problem:
                    s.billing_stop = problem
                    self.status(s, "error", s.billing_stop, s.cost)
                    return
                if not await self._within_limit(s):
                    return
                await s.client.query(private_notes.plain_mentions(prompt))
                async for message in s.client.receive_response():
                    self._handle(s, message)
                    if s.stop_pending:
                        s.stop_pending = False
                        await s.client.interrupt()
            except asyncio.CancelledError:
                raise
            except (Exception, SystemExit) as e:  # noqa: BLE001 — every failure reaches the app as a status
                self.status(s, "error", s.billing_stop or _friendly(e))
            finally:
                if s.stream_id and s.stream_text.strip():
                    # Stopped partway: what Claude had written stays in the conversation.
                    self.add_message(s, "assistant", s.stream_text, mid=s.stream_id)
                s.stream_id, s.stream_text = None, ""
                if s.budget_stopped:
                    # The process has spent its budget and would stop every later turn at once:
                    # the next turn starts a new one, with the limit as it is then.
                    s.budget_stopped = False
                    await self._drop_client(s)
                if s.turn_overage:
                    # Extra usage paid for this turn and no result reported it: record it anyway.
                    self._record_usage(s, None)
                if s.billing_stop:
                    s.stop_pending = False
                    self.status(s, "error", s.billing_stop, s.cost)
                self.save(s)
                await asyncio.to_thread(_record_session, s.vault)

    async def _drop_client(self, s: Session) -> None:
        if s.client is None:
            return
        try:
            await s.client.disconnect()
        except Exception:  # noqa: BLE001 — a reconnect follows either way
            pass
        s.client = None

    async def _within_limit(self, s: Session) -> bool:
        """Refuse the turn once the conversation has reached its spending limit (#875), and start
        Claude Code again when the limit changed since it started, since its budget is fixed."""
        limit = await asyncio.to_thread(ceiling, s)
        s.limit = limit
        if limit is not None and s.cost >= limit - 1e-9:
            self.status(s, "error", _LIMIT_REACHED_NOTE.format(limit=limit), s.cost, reason="cost_limit")
            return False
        if limit != s.budget_limit:
            await self._drop_client(s)
            await self._connect(s)
        return True

    def _handle(self, s: Session, message) -> None:
        from claude_agent_sdk import (AssistantMessage, ResultMessage, StreamEvent, SystemMessage,
                                      TextBlock, ToolResultBlock, ToolUseBlock, UserMessage)
        if isinstance(message, SystemMessage):
            if message.subtype == "init" and isinstance(message.data, dict):
                from watchdog.pipeline import session_usage
                s.auth_mode = session_usage.auth_mode_from_source(message.data.get("apiKeySource")) or s.auth_mode
                if isinstance(message.data.get("session_id"), str):
                    s.transcript_id = message.data["session_id"]
                source = message.data.get("apiKeySource")
                if not s.sdk_session_id and isinstance(message.data.get("session_id"), str):
                    # Known before the first answer, so a conversation cut off there can carry on.
                    s.sdk_session_id = message.data["session_id"]
                    self.save(s)
                s.key_source = source if isinstance(source, str) else s.key_source
                from watchdog import model_client
                if s.subscription and s.key_source in model_client.METERED_KEY_SOURCES:
                    s.billing_stop = _SESSION_KEY_NOTE.format(source=s.key_source)
                    s.stop_pending = True
                elif not s.subscription and s.key_source not in (None, "ANTHROPIC_API_KEY"):
                    # Watchdog passed a key, and Claude Code is billing something else (D408).
                    s.billing_stop = _SESSION_WRONG_KEY_NOTE.format(source=s.key_source)
                    s.stop_pending = True
        elif type(message).__name__ == "RateLimitEvent":
            from watchdog import auth, model_client
            if s.subscription and model_client._overage_in_use(getattr(message, "rate_limit_info", None)):
                s.turn_overage = True
                if not auth.extra_usage_allowed():     # allowed: carry on, recorded as paid (D410)
                    s.billing_stop = _SESSION_OVERAGE_NOTE
                    s.stop_pending = True
        elif isinstance(message, StreamEvent):
            event = message.event or {}
            delta = event.get("delta") or {}
            if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                if s.stream_id is None:
                    s.stream_id, s.stream_text = uuid.uuid4().hex, ""
                s.stream_text += delta.get("text", "")
                rpc.emit("chat.delta", {"session": s.id, "message_id": s.stream_id,
                                        "text": delta.get("text", "")})
        elif isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    self.add_message(s, "assistant", block.text, mid=s.stream_id)
                    s.stream_id = None
                elif isinstance(block, ToolUseBlock):
                    msg = self.add_message(s, "tool", "", tool={"name": block.name, "input": block.input,
                                                                "result": None, "is_error": False},
                                           mid=block.id)
                    s.tools[block.id] = msg
            s.stream_id = None
        elif isinstance(message, UserMessage):
            blocks = message.content if isinstance(message.content, list) else []
            for block in blocks:
                if isinstance(block, ToolResultBlock) and block.tool_use_id in s.tools:
                    msg = s.tools[block.tool_use_id]
                    msg["tool"]["result"] = _block_text(block.content)
                    msg["tool"]["is_error"] = bool(block.is_error)
                    if not block.is_error and msg["tool"]["name"] in web_access.TOOLS:
                        s.web_seen |= web_access.found(msg["tool"]["name"], msg["tool"]["input"], msg["tool"]["result"])
                    rpc.emit("chat.message", {"session": s.id, "message": msg})
        elif isinstance(message, ResultMessage):
            if message.session_id:
                s.sdk_session_id = message.session_id
            self._record_usage(s, message)
            if s.billing_stop:
                self.status(s, "error", s.billing_stop, s.cost)
            elif message.subtype == "error_max_budget_usd":
                s.budget_stopped = True
                self.status(s, "error", _LIMIT_STOPPED_NOTE.format(limit=s.budget_limit or s.limit or 0), s.cost,
                            reason="cost_limit")
            elif message.is_error:
                detail = _friendly(message.result or "; ".join(message.errors or []) or "")
                self.status(s, "error", detail, s.cost)
            else:
                self.status(s, "idle", None, s.cost)

    def _record_usage(self, s: Session, message) -> None:
        """Add this turn's share of the SDK's running totals to the chat's cost and record it in
        the vault's usage files and telemetry as an `ask` or `research` call (D296). The SDK's
        totals are cumulative across turns, so only the difference is this turn's."""
        from watchdog.pipeline import session_usage
        overage, s.turn_overage = s.turn_overage, False
        if message is None:      # a turn stopped on extra usage whose result never came (#872)
            share = {"models": {}, "cost_usd": 0.0}
        else:
            share, s.usage_totals = session_usage.turn(s.usage_totals, message)
        s.cost += share["cost_usd"]
        s.turn_cost = (s.turn_cost or 0.0) + share["cost_usd"]
        if not overage and not share["models"] and not share["cost_usd"] and not message.usage:
            return
        auth_mode = s.auth_mode or ("api-key" if s.key_label else "subscription")
        try:
            call = session_usage.call_record(share, message, task=session_usage.task_for(s.mode),
                                             session_id=s.id, model=s.model, auth_mode=auth_mode,
                                             key_label=s.key_label, key_source=s.key_source,
                                             overage=overage, auth_method=s.claude_auth_method,
                                             stopped=overage and s.billing_stop is not None)
            session_usage.record(s.vault, session_id=s.id, mode=s.mode, title=s.title, call=call)
        except Exception:  # noqa: BLE001 — recording usage never breaks a conversation
            pass

    # ── RPC operations ──────────────────────────────────────────────────────────────────
    def start(self, vault: Path, mode: str, model: str | None, prompt: str | None,
              confirmed: bool = False) -> dict:
        if mode not in MODES:
            raise RpcError(f"mode must be one of {', '.join(MODES)}.", code="bad_params")
        model = model or DEFAULT_CHAT_MODEL
        if model not in CHAT_MODELS:
            raise RpcError(f"model must be one of {', '.join(CHAT_MODELS)}.", code="bad_params")
        _check_session_key(vault, mode)
        from watchdog.usage import only_local_models
        if not confirmed and only_local_models(vault) and not self.list(vault):
            raise RpcError("Only local models have read this investigation so far. A conversation sends "
                           "text from it to Anthropic.", code="first_cloud_use")
        refresh_setup(vault)
        opening = first_prompt(vault, mode, prompt)
        s = Session(vault, mode, model, _title(mode, prompt))
        self.sessions[s.id] = s
        self.save(s)
        if opening:
            opening = current_command(opening)
            s.web_seen |= {web_access.normal(u) for u in web_access.urls(prompt or "")}
            self.add_message(s, "user", opening)
            self._start_turn(s, opening)
        else:
            self.status(s, "idle")
        return {"session": s.id}

    def _get(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if s is None:
            raise RpcError("That chat is not open.", code="not_found")
        return s

    def send(self, sid: str, text: str) -> None:
        s = self._get(sid)
        if not (text or "").strip():
            raise RpcError("Nothing to send.", code="bad_params")
        if s.key_label:
            from watchdog import key_spend
            key = key_spend.ref_for_label("anthropic", s.key_label)
            msg = key_spend.stop_message("anthropic", s.key_label, key) if key else None
            if msg:
                raise RpcError(msg, code="key_limit")
        if s.client is not None:
            # Known once Claude Code has started (its billing decides the limit, #875): refuse
            # here, so the question is not added to a conversation that cannot answer it.
            limit = ceiling(s)
            if limit is not None and s.cost >= limit - 1e-9:
                raise RpcError(_LIMIT_REACHED_NOTE.format(limit=limit), code="cost_limit")
        prompt = current_command(text)
        s.web_refused = False
        s.web_seen |= {web_access.normal(u) for u in web_access.urls(text)}
        if not s.sdk_session_id and s.client is None and not text.lstrip().startswith("/"):
            # Reopened with nothing on Claude's side to resume: start again on what was asked.
            prompt = first_prompt(s.vault, s.mode, _with_earlier(s, text)) or text
        if not any(m.get("role") == "user" for m in s.messages):
            s.title = _title(s.mode, text)      # opened on a command, or before anything was typed
        self.add_message(s, "user", text)
        self._start_turn(s, prompt)

    def interrupt(self, sid: str) -> None:
        s = self._get(sid)
        if s.client is None:
            return

        async def go():
            try:
                await s.client.interrupt()
            except Exception:  # noqa: BLE001
                pass
        self.submit(go())

    def answer(self, sid: str, request_id: str, allow: bool, for_conversation: bool) -> None:
        s = self._get(sid)
        fut = s.permissions.get(request_id)
        if fut is None:
            raise RpcError("That permission request is no longer waiting.", code="not_found")
        self.loop().call_soon_threadsafe(lambda: fut.done() or fut.set_result((bool(allow), bool(for_conversation))))

    def leave(self, sid: str) -> dict:
        """The screen no longer shows this conversation (D501). A turn in progress carries on; once
        idle, the conversation closes after `IDLE_CLOSE_S` unless the reporter comes back."""
        s = self._get(sid)
        s.watched = False
        self.loop().call_soon_threadsafe(self._close_when_idle, s)
        from watchdog.pipeline import research
        return {"working": s.busy, "research_queued": research.pending_count(s.vault)}

    def _watch(self, s: Session) -> None:
        s.watched = True
        self.loop().call_soon_threadsafe(self._close_when_idle, s)

    def working(self) -> list[dict]:
        """Every conversation Claude is working in, for the question asked before quitting."""
        return [{"session": s.id, "title": s.title, "vault": str(s.vault)}
                for s in list(self.sessions.values()) if s.busy]

    async def _stop(self, s: Session, wait: float) -> None:
        """End the session's process. A turn in progress is interrupted first and given `wait`
        seconds to report, since Watchdog learns what a turn cost only from its result."""
        for fut in list(s.permissions.values()):
            if not fut.done():
                fut.set_result((False, False))
        if s.client is None:
            return
        if s.lock is not None and s.lock.locked():
            try:
                await asyncio.wait_for(s.client.interrupt(), wait)
                await asyncio.wait_for(s.lock.acquire(), wait)
                s.lock.release()
            except Exception:  # noqa: BLE001 — the disconnect below ends it either way
                pass
        await self._drop_client(s)

    def close(self, sid: str) -> dict:
        s = self._get(sid)
        s.closed = True
        try:
            self.submit(self._stop(s, STOP_WAIT_S)).result(timeout=2 * STOP_WAIT_S + 5)
        except Exception:  # noqa: BLE001
            pass
        self.save(s)
        self.sessions.pop(sid, None)            # before the screens hear of it and ask again
        self.status(s, "closed", None, s.cost)
        from watchdog.pipeline import research
        return {"ok": True, "research_queued": research.pending_count(s.vault)}

    def close_vault(self, vault: Path) -> int:
        """Close every open chat in `vault`, before its folder is renamed or moved: a session's
        Claude Code process runs in the folder. Each is saved and can be resumed from the new
        place. Returns how many were closed."""
        target = Path(vault).resolve()
        ids = [sid for sid, s in list(self.sessions.items()) if Path(s.vault).resolve() == target]
        for sid in ids:
            self.close(sid)
        return len(ids)

    def resume(self, sid: str) -> dict:
        if sid in self.sessions:
            self._watch(self.sessions[sid])
            return {"session": sid}
        data = self.load(sid)
        # The same folder checks as `start`: the saved folder may have moved, stopped being an
        # investigation or lost its folder access since the chat was saved.
        from watchdog.gui.vaultio import require_vault
        vault = require_vault(data.get("vault"))
        s = Session(vault, data["mode"], data.get("model"), data.get("title") or "Chat", sid)
        s.started, s.updated = data.get("started", s.started), data.get("updated", s.updated)
        s.messages = data.get("messages") or []
        s.sdk_session_id = data.get("sdk_session_id")
        s.transcript_id = data.get("transcript_id")
        s.cost = data.get("cost_usd") or 0.0
        s.key_label = data.get("key_label")
        s.usage_totals = data.get("usage_totals")
        for m in s.messages:
            if m.get("role") == "user":
                s.web_seen |= {web_access.normal(u) for u in web_access.urls(m.get("text"))}
            elif (m.get("tool") or {}).get("name") in web_access.TOOLS and not m["tool"].get("is_error"):
                t = m["tool"]
                s.web_seen |= web_access.found(t["name"], t.get("input") or {}, t.get("result") or "")
        _check_session_key(s.vault, s.mode)
        refresh_setup(s.vault)
        self.sessions[sid] = s
        self.status(s, "idle", None, s.cost)
        return {"session": sid}

    def load(self, sid: str) -> dict:
        if not sid or not all(c.isalnum() for c in sid):
            raise RpcError("No such chat.", code="not_found")
        path = chats_dir() / f"{sid}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise RpcError("No such chat.", code="not_found") from e

    def list(self, vault: Path) -> list[dict]:
        out = []
        for path in chats_dir().glob("*.json") if chats_dir().is_dir() else []:
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if Path(d.get("vault", "")).resolve() != vault.resolve():
                continue
            live = self.sessions.get(d["session"])
            if live:
                d = live.record()
            out.append({k: d.get(k) for k in ("session", "mode", "title", "started", "updated", "model")})
        return sorted(out, key=lambda r: r["updated"] or "", reverse=True)

    def get(self, sid: str) -> dict:
        """A conversation as the screen shows it. One still open is watched from here on, and comes
        with what is under way: the answer so far, the cards waiting and the cost (D501)."""
        s = self.sessions.get(sid)
        d = s.record() if s else self.load(sid)
        out = {"session": sid, "mode": d["mode"], "title": d["title"], "messages": list(d["messages"]),
               "live": s is not None}
        if s is not None:
            self._watch(s)
            if s.stream_id and s.stream_text:
                out["messages"].append({"id": s.stream_id, "role": "assistant", "text": s.stream_text, "ts": _now()})
            out.update(state="thinking" if s.busy else "idle", permissions=list(s.asked.values()),
                       cost_usd=s.cost, limit_usd=s.limit, turn_cost_usd=s.turn_cost)
        return out

    def delete(self, sid: str) -> None:
        if sid in self.sessions:
            try:
                self.close(sid)
            except RpcError:
                pass
        from watchdog import traces
        try:
            data = self.load(sid)
            traces.forget_transcripts_of(data)
            (chats_dir() / f"{sid}.json").unlink()
        except (RpcError, OSError):
            pass

    def shutdown(self) -> None:
        for sid in list(self.sessions):
            try:
                s = self.sessions[sid]
                s.closed = True
                if s.client is not None and self._loop is not None:
                    self.submit(self._stop(s, 2)).result(timeout=6)
                self.save(s)
            except Exception:  # noqa: BLE001
                pass


MANAGER = ChatManager()
