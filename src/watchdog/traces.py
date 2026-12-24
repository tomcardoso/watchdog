"""What is kept about an investigation outside its own folder, and removing it (D507).

Deleting an investigation used to delete the folder and leave its words elsewhere on the computer:

- Ask Claude's saved conversations, `~/.watchdog/gui/chats/<session>.json`
- the output of its finished jobs, `~/.watchdog/jobs/<id>.json`
- Claude Code's own transcripts, `<Claude's folder>/projects/<folder name>/<session>.jsonl`, which it
  writes to be able to resume a conversation. Processing's calls no longer write one
  (`model_client._agent_query`); those of earlier versions are still there.

The app keeps one more copy, pictures of documents' first pages, which its main process removes
(`gui/src/main/thumbs.ts`) from the document ids `ops.projects.delete` returns.

`forget` removes these for one investigation. `leftovers` finds conversations and jobs of
investigations that are gone: not in the list, their folder no longer on the disk.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from pathlib import Path

from watchdog import config

# Claude Code names a folder's transcripts after its path, every other character a hyphen, cut at
# this length with a hash added.
_CLAUDE_NAME_MAX = 200
# A transcript says which folder it ran in within its first entries.
_CWD_LINES = 50


def chats_dir() -> Path:
    return config.home() / "gui" / "chats"


def jobs_dir() -> Path:
    return config.home() / "jobs"


def claude_transcripts_dir() -> Path:
    """Where Claude Code keeps its conversations, honouring `CLAUDE_CONFIG_DIR` as it does."""
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "projects"


def _real(path) -> str:
    return unicodedata.normalize("NFC", os.path.normcase(os.path.realpath(path)))


def _is_in(path, folder: str) -> bool:
    """Whether `path` is the (already resolved) `folder` or inside it."""
    p = _real(path)
    return p == folder or p.startswith(folder.rstrip(os.sep) + os.sep)


def _records(folder: Path) -> list[tuple[Path, dict]]:
    """Each saved chat or job in `folder` that can be read, with its file."""
    out = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("vault"), str) and data["vault"]:
            out.append((path, data))
    return out


def _remove(path: Path, failed: list[str]) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        failed.append(str(path))
        return False


def forget_transcript(session_id: str | None, failed: list[str] | None = None) -> int:
    """Remove Claude Code's transcript of one conversation, whichever folder it is filed under (a
    renamed investigation's earlier ones stay under the old name). Returns the files removed."""
    if not session_id or not re.fullmatch(r"[0-9a-fA-F-]{36}", session_id):
        return 0
    failed = failed if failed is not None else []
    removed = 0
    root = claude_transcripts_dir()
    for path in root.glob(f"*/{session_id}.jsonl") if root.is_dir() else []:
        removed += _remove(path, failed)
        _remove_tree(path.with_suffix(""), failed)       # long tool results are kept beside it
    return removed


def forget_transcripts_of(chat: dict, failed: list[str] | None = None) -> int:
    """Remove Claude Code's transcripts of a saved conversation."""
    return sum(forget_transcript(i, failed)
               for i in {chat.get("sdk_session_id"), chat.get("transcript_id")} if i)


def _remove_tree(path: Path, failed: list[str]) -> None:
    if path.is_dir() and not path.is_symlink():
        try:
            shutil.rmtree(path)
        except OSError:
            failed.append(str(path))


def _transcript_folder(path: Path) -> str | None:
    """The folder a transcript's conversation ran in, or None when it doesn't say."""
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(_CWD_LINES), f):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get("cwd"), str):
                    return entry["cwd"]
    except OSError:
        pass
    return None


def _forget_folder_transcripts(folder: str, failed: list[str]) -> int:
    """Remove every transcript of a conversation or call that ran in `folder`. Two folders can
    share a name there (`a/b-c` and `a/b/c`), so each file is checked, never the name alone."""
    root = claude_transcripts_dir()
    if not root.is_dir():
        return 0
    prefix = re.sub(r"[^a-zA-Z0-9]", "-", folder)[:_CLAUDE_NAME_MAX].lower()
    removed = 0
    for d in sorted(root.iterdir()):
        if not d.is_dir() or not d.name.lower().startswith(prefix):
            continue
        for path in sorted(d.glob("*.jsonl")):
            ran_in = _transcript_folder(path)
            if ran_in and _is_in(ran_in, folder):
                removed += _remove(path, failed)
                _remove_tree(path.with_suffix(""), failed)
        try:
            d.rmdir()       # only when nothing is left in it
        except OSError:
            pass
    return removed


def forget(vault: Path) -> dict:
    """Remove everything kept outside the folder about the investigation at `vault`. Called while
    the folder still exists or after, with the same resolved path. Returns how many conversations,
    jobs and transcripts went, and the files that could not be removed (`failed`)."""
    folder = _real(vault)
    failed: list[str] = []
    chats = jobs = transcripts = 0
    for path, data in _records(chats_dir()):
        if _real(data["vault"]) == folder:
            transcripts += forget_transcripts_of(data, failed)
            chats += _remove(path, failed)
    for path, data in _records(jobs_dir()):
        if _real(data["vault"]) == folder:
            jobs += _remove(path, failed)
    transcripts += _forget_folder_transcripts(folder, failed)
    return {"chats": chats, "jobs": jobs, "transcripts": transcripts, "failed": failed}


def leftovers() -> list[str]:
    """The folders of investigations that are gone but whose conversations or jobs are still here:
    not in the list of investigations, and no longer on the disk while the folder that held them
    is, so one on a drive that isn't connected is never taken for a deleted one."""
    from watchdog import projects
    listed = {_real(p["path"]) for p in projects.load().values() if p.get("path")}
    gone = set()
    for _path, data in _records(chats_dir()) + _records(jobs_dir()):
        vault = Path(data["vault"])
        if _real(vault) not in listed and not vault.exists() and vault.parent.is_dir():
            gone.add(str(vault))
    return sorted(gone)
