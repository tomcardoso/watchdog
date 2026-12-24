"""Folder access in the desktop app's backend: vault calls, jobs and Claude sessions refuse folders
the user hasn't allowed (watchdog/access.py). These check the in-process gates only; the audit-hook
enforcement inside subprocesses is covered by tests/test_access.py."""

import json

import pytest

from watchdog.gui import chat, jobs, rpc, server, vaultio
from tests.test_write_vault import make_vault


@pytest.fixture
def enforced(tmp_path, monkeypatch):
    server.load_api()
    access_file = tmp_path / "access.json"
    monkeypatch.setenv("WATCHDOG_ENFORCE_ACCESS", "1")
    monkeypatch.setenv("WATCHDOG_ACCESS_FILE", str(access_file))

    def grant(*paths):
        access_file.write_text(json.dumps({"version": 1, "folders": [
            {"path": str(p), "label": "t"} for p in paths]}))
    grant()
    return grant


def test_vault_calls_need_a_grant(tmp_path, enforced):
    vault = make_vault(tmp_path / "a")
    with pytest.raises(rpc.RpcError) as e:
        vaultio.require_vault(str(vault))
    assert e.value.code == "not_granted" and e.value.data == {"path": str(vault)}
    enforced(tmp_path / "a")                       # a parent folder's grant covers the vault
    assert vaultio.require_vault(str(vault)) == vault


def test_without_enforcement_every_vault_is_open(tmp_path, monkeypatch):
    monkeypatch.delenv("WATCHDOG_ENFORCE_ACCESS", raising=False)
    vault = make_vault(tmp_path / "a")
    assert vaultio.require_vault(str(vault)) == vault


def test_dispatch_reports_not_granted(tmp_path, enforced):
    vault = make_vault(tmp_path / "a")
    resp = server.handle({"id": 1, "method": "vault.summary", "params": {"vault": str(vault)}})
    assert resp["error"]["code"] == "not_granted"


def test_jobs_and_actions_refuse_an_ungranted_folder(tmp_path, enforced):
    vault = make_vault(tmp_path / "a")
    with pytest.raises(rpc.RpcError) as e:
        jobs.MANAGER.start(vault, "rebuild-timeline", {}, "t", None)
    assert e.value.code == "not_granted"
    with pytest.raises(rpc.RpcError):
        jobs.run_action(vault, "rebuild-timeline", {}, 30)
    assert not jobs.MANAGER.jobs or all(j.vault != vault for j in jobs.MANAGER.jobs.values())


def test_access_list_reads_but_never_writes(tmp_path, enforced):
    enforced(tmp_path / "a", tmp_path / "b")
    resp = server.handle({"id": 1, "method": "access.list", "params": {}})["result"]
    assert resp["enforced"] is True
    assert [f["path"] for f in resp["folders"]] == [str(tmp_path / "a"), str(tmp_path / "b")]
    assert not any(name.startswith("access.") and name != "access.list" for name in rpc.METHODS)


@pytest.mark.parametrize("tool,inp,allowed", [
    ("Write", {"file_path": "briefings/memo.md"}, True),
    ("Edit", {"file_path": "{vault}/briefings/memo.md"}, True),
    # Saved pages hold the reporter's notes and are saved with `save_page` (D513).
    ("Write", {"file_path": "queries/answer.md"}, False),
    ("Edit", {"file_path": "{vault}/wiki/thread.md"}, False),
    ("Write", {"file_path": "../elsewhere/x.md"}, False),
    ("Write", {"file_path": "/etc/passwd"}, False),
    ("MultiEdit", {"file_path": "{home}/.ssh/authorized_keys"}, False),
    ("NotebookEdit", {"notebook_path": "../nb.ipynb"}, False),
    ("Write", {}, False),
    ("Read", {"file_path": "/etc/hosts"}, True),        # reading isn't an edit; settings govern it
    # Inside the vault but not the session's to write (D304): Claude Code's own setup, which could
    # otherwise run commands at the next session's start, and everything the pipeline owns.
    ("Write", {"file_path": ".claude/settings.json"}, False),
    ("Edit", {"file_path": "{vault}/.claude/settings.local.json"}, False),
    ("Write", {"file_path": ".claude/commands/evil.md"}, False),
    ("Write", {"file_path": ".mcp.json"}, False),
    ("Write", {"file_path": ".watchdog/registry/entities.json"}, False),
    ("Write", {"file_path": ".watchdog/settings.json"}, False),
    ("Edit", {"file_path": "entities/person/someone.md"}, False),
    ("Write", {"file_path": "watchlist.md"}, False),
    ("Write", {"file_path": ".watchdog/research/queue.tsv"}, False),
    ("Write", {"file_path": "context.md"}, True),
])
def test_claude_sessions_edit_only_inside_their_vault(tmp_path, enforced, tool, inp, allowed):
    vault = make_vault(tmp_path / "a")
    enforced(vault)
    inp = {k: v.format(vault=vault, home=tmp_path) for k, v in inp.items()}
    assert (chat.edit_outside_vault(vault, tool, inp) is None) is allowed


def test_a_new_report_never_replaces_one(tmp_path, enforced):
    """D460: Write swaps a file whole, so a second memo on the same day erased the first."""
    vault = make_vault(tmp_path / "a")
    enforced(vault)
    (vault / "briefings").mkdir(exist_ok=True)
    (vault / "briefings" / "research-2026-03-04.md").write_text("first")
    memo = {"file_path": "briefings/research-2026-03-04.md"}
    assert "already exists" in chat.edit_outside_vault(vault, "Write", memo)
    assert chat.edit_outside_vault(vault, "Edit", memo) is None
    assert chat.edit_outside_vault(vault, "Write", {"file_path": "briefings/research-2026-03-04-b.md"}) is None


def test_claude_session_edits_refused_when_the_vault_itself_is_not_granted(tmp_path, enforced):
    vault = make_vault(tmp_path / "a")
    reason = chat.edit_outside_vault(vault, "Write", {"file_path": "queries/x.md"})
    assert reason and "hasn't been allowed" in reason


def test_the_pre_tool_hook_denies_with_a_reason(tmp_path, enforced):
    import asyncio
    vault = make_vault(tmp_path / "a")
    enforced(vault)
    hook = chat._vault_only_edits(vault)
    out = asyncio.run(hook({"tool_name": "Write", "tool_input": {"file_path": "/tmp/x"}}, "id", None))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert asyncio.run(hook({"tool_name": "Write", "tool_input": {"file_path": "briefings/a.md"}},
                            "id", None)) == {}


# ── no shell (D299) ───────────────────────────────────────────────────────────────────────

def test_a_session_has_no_shell_and_no_sandbox_to_depend_on(tmp_path):
    vault = make_vault(tmp_path / "a")
    opts = chat.build_options(chat.Session(vault, "ask", None, "t"), None)
    assert "Bash" in opts.disallowed_tools
    assert opts.sandbox is None
    assert not any(m.matcher == "Bash" for m in opts.hooks["PreToolUse"])


def test_a_symlinked_session_folder_cannot_reach_pipeline_files(tmp_path, enforced):
    """`queries/` pointing at the registry is judged by where it leads, not by its name."""
    vault = make_vault(tmp_path / "a")
    enforced(vault)
    (vault / "queries").symlink_to(vault / ".watchdog" / "registry", target_is_directory=True)
    reason = chat.edit_outside_vault(vault, "Write", {"file_path": "queries/entities.json"})
    assert reason and "belongs to Watchdog" in reason
