"""What Watchdog keeps about an investigation outside its folder goes when it is deleted (D511, I24)."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from watchdog import ops, traces
from watchdog.ops import CollectingReporter
from tests.gui_support import wdg_home  # noqa: F401

SID = "11111111-2222-4333-8444-555555555555"
OTHER = "99999999-2222-4333-8444-555555555555"


@pytest.fixture
def claude(tmp_path, monkeypatch, wdg_home):  # noqa: F811
    folder = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    return folder / "projects"


def _investigation(tmp_path, name):
    (tmp_path / "inv").mkdir(exist_ok=True)
    made = ops.run("projects-new", {"name": name, "dir": str(tmp_path / "inv")}, CollectingReporter())
    return made["slug"], Path(made["path"])


def _chat(vault, sid="chat1", session=SID, **more):
    path = traces.chats_dir() / f"{sid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"session": sid, "vault": str(vault), "mode": "ask", "title": "t",
                                "sdk_session_id": session, "messages": [], **more}))
    return path


def _job(vault, jid="job1"):
    path = traces.jobs_dir() / f"{jid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": jid, "op": "add", "vault": str(vault)}))
    return path


def _transcript(claude, folder, ran_in, session):
    path = claude / folder / f"{session}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"type": "queue-operation"}) + "\n"
                    + json.dumps({"type": "user", "cwd": str(ran_in), "message": "x"}) + "\n")
    (path.with_suffix("") / "tool-results").mkdir(parents=True)
    (path.with_suffix("") / "tool-results" / "a.txt").write_text("long result")
    return path


def _claude_name(path):
    return "".join(c if c.isalnum() else "-" for c in os.path.realpath(path))


def test_deleting_an_investigation_removes_its_traces_and_no_others(tmp_path, claude):
    slug, vault = _investigation(tmp_path, "Dock Leases")
    _, kept = _investigation(tmp_path, "Dock Leases Two")
    (vault / ".watchdog" / "registry" / "documents.json").write_text(json.dumps({"ab" * 32: {}}))
    mine = [_chat(vault), _job(vault), _transcript(claude, _claude_name(vault), vault, SID)]
    # Claude Code gives two folders one name when they differ only by punctuation.
    same_name = _transcript(claude, _claude_name(vault), str(vault).replace("-", "/"), OTHER)
    others = [_chat(kept, "chat2", OTHER), _job(kept, "job2"), same_name]
    done = ops.run("projects-delete", {"slug": slug, "purge": True}, CollectingReporter())
    assert not vault.exists() and not [p for p in mine if p.exists()]
    assert not mine[2].with_suffix("").exists()
    assert all(p.exists() for p in others) and kept.exists()
    assert done["documents"] == ["ab" * 32] and done["left"] == [] and str(vault) in done["forgotten"]


def test_a_renamed_investigations_earlier_transcript_goes_too(tmp_path, claude):
    slug, vault = _investigation(tmp_path, "Dock Leases")
    _chat(vault, transcript_id=OTHER)
    earlier = [_transcript(claude, "-old-name", "/old/name", SID), _transcript(claude, "-old-name", "/old/name", OTHER)]
    ops.run("projects-delete", {"slug": slug, "purge": True}, CollectingReporter())
    assert not [p for p in earlier if p.exists()]


def test_removing_from_the_list_keeps_everything(tmp_path, claude):
    slug, vault = _investigation(tmp_path, "Dock Leases")
    kept = [_chat(vault), _job(vault), _transcript(claude, _claude_name(vault), vault, SID)]
    ops.run("projects-delete", {"slug": slug}, CollectingReporter())
    assert vault.exists() and all(p.exists() for p in kept)


def test_leftovers_are_only_of_folders_that_are_gone(tmp_path, claude):
    _, listed = _investigation(tmp_path, "Listed")
    unlisted, gone = tmp_path / "inv" / "unlisted", tmp_path / "inv" / "gone"
    unlisted.mkdir()
    # A drive that isn't connected: the folder that would hold it is missing too.
    away = tmp_path / "drive" / "case"
    for i, folder in enumerate((listed, unlisted, gone, away)):
        _chat(folder, f"c{i}", None)
    shutil.rmtree(listed)
    assert traces.leftovers() == [str(gone)]
    done = ops.run("forget-leftovers", {"folders": [str(gone), str(unlisted)]}, CollectingReporter())
    assert done == {"forgotten": [str(gone)], "left": []}
    assert sorted(p.stem for p in traces.chats_dir().glob("*.json")) == ["c0", "c1", "c3"]


def test_deleting_a_chat_removes_claude_codes_copy(tmp_path, claude):
    from watchdog.gui import chat
    _, vault = _investigation(tmp_path, "Dock Leases")
    path, copy = _chat(vault), _transcript(claude, "-x", vault, SID)
    other = _transcript(claude, "-x", vault, OTHER)
    chat.ChatManager().delete("chat1")
    assert not path.exists() and not copy.exists() and other.exists()


def test_only_a_transcript_id_is_ever_used_as_a_file_name(claude):
    victim = claude / "x" / "notes.jsonl"
    victim.parent.mkdir(parents=True)
    victim.write_text("{}")
    assert traces.forget_transcript("notes") == traces.forget_transcript("../x/notes") == 0
    assert victim.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_saved_chats_are_private(tmp_path, claude):
    from watchdog.gui import chat
    _, vault = _investigation(tmp_path, "Dock Leases")
    m = chat.ChatManager()
    s = chat.Session(vault, "ask", None, "t")
    m.save(s)
    path = traces.chats_dir() / f"{s.id}.json"
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
