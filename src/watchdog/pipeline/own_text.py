"""Text a reporter typed in a generated note outside its `## Notes` section is kept (D453).

An entity or document note is rebuilt whole from stored data (D280), apart from `## Notes`. Text
typed anywhere else, or under a heading that is no longer `## Notes`, used to be erased by the next
rewrite without a word, and so did a page the reporter made themselves at a path a new entity then
took. Every writer of these notes now passes what is on disk through `Keeper.finish`, which moves
such text into `## Notes`, where the app and every later rewrite leave it alone.

How an edit is recognized: a note carries `note_check` in its frontmatter, a hash of the part
Watchdog wrote (between the frontmatter and `## Notes`). A note whose text no longer matches it was
edited. The edit itself is the lines that differ from what Watchdog last wrote, which version
history still holds (`history`); without that version, the lines the new note doesn't have, which
can include a few of Watchdog's own old lines: too much is kept rather than too little. A note
written before `note_check` existed is compared with its last recorded version instead. The
frontmatter is not compared: Obsidian rewrites it.
"""

from __future__ import annotations

import datetime
import difflib
import hashlib
import re
from pathlib import Path

import yaml

CHECK_KEY = "note_check"
_FRONTMATTER = re.compile(r"\A---\n(.*?\n)---\n", re.DOTALL)
_BLOCK_ID = re.compile(r"[ \t]+\^f-[0-9a-f]+(?:-\d+)?[ \t]*$")
# The causes of a history version whose text may hold the reporter's own typing.
_NOT_WATCHDOGS = frozenset({"found", "baseline", "notes", "edit", "session", "restore", "cleared"})


def _split(text: str) -> tuple[dict | None, str, str]:
    """`(frontmatter or None, generated part, Notes section with its heading)`."""
    from watchdog.pipeline.entity_notes import _NOTES_RE
    fm, body = None, text
    m = _FRONTMATTER.match(text)
    if m:
        body = text[m.end():]
        try:
            fm = yaml.safe_load(m.group(1))
        except yaml.YAMLError:
            fm = None
        fm = fm if isinstance(fm, dict) else {}
    n = _NOTES_RE.search(body)
    return fm, body[:n.start()] if n else body, body[n.start():] if n else ""


def _lines(generated: str) -> list[str]:
    return [line.rstrip() for line in generated.strip().split("\n")]


def _check(generated: str) -> str:
    # The leading letter keeps YAML from ever reading the value as a number.
    return "c" + hashlib.sha256("\n".join(_lines(generated)).encode("utf-8")).hexdigest()[:15]


def _added(base: list[str], now: list[str]) -> str:
    """The lines of `now` that `base` doesn't have, a blank line between separate places."""
    out: list[str] = []
    for op, _a1, _a2, b1, b2 in difflib.SequenceMatcher(a=base, b=now, autojunk=False).get_opcodes():
        if op not in ("insert", "replace"):
            continue
        chunk = "\n".join(_BLOCK_ID.sub("", line) for line in now[b1:b2]).strip("\n")
        if chunk.strip():
            out.append(chunk)
    return "\n\n".join(out)


class Keeper:
    """Carries the reporter's text over the notes one operation rewrites. The version history is
    read once, and only if a note needs it."""

    def __init__(self, vault: Path):
        self.vault = Path(vault)
        self._index: dict | None = None

    def _versions(self, rel: str) -> list[tuple[str, str]]:
        """`(cause kind, text)` of the note's recorded versions, newest first."""
        from watchdog.pipeline import history
        try:
            if self._index is None:
                self._index = history._load_index(history.history_dir(self.vault))
            out = []
            for v, blob in reversed((self._index["files"].get(rel) or {}).get("h") or []):
                cause = (self._index["versions"].get(str(v)) or {}).get("cause") or {}
                text = history._text(self.vault, blob)
                if text is not None:
                    out.append((cause.get("kind") or "", text.replace("\r\n", "\n")))
            return out
        except Exception:  # noqa: BLE001 — without history, more is kept, never less
            return []

    def _edits(self, rel: str, old: str, new: str) -> str:
        """What was typed in the generated part of one of Watchdog's own notes, or ""."""
        fm, generated, _notes = _split(old)
        check = (fm or {}).get(CHECK_KEY)
        now = _lines(generated)
        if check == _check(generated):
            return ""
        if check is not None:
            for _kind, text in self._versions(rel):
                was = _split(text)[1]
                if _check(was) == check:
                    return _added(_lines(was), now)
            return _added(_lines(_split(new)[1]), now)
        # A note from before `note_check`: edited only if history saw it change outside Watchdog.
        versions = self._versions(rel)
        if not versions or versions[0][0] != "found" or _lines(_split(versions[0][1])[1]) != now:
            return ""
        for kind, text in versions[1:]:
            if kind not in _NOT_WATCHDOGS:
                return _added(_lines(_split(text)[1]), now)
        return ""

    def carried(self, rel: str, old: str | None, new: str = "",
                ours=lambda fm: True) -> tuple[str, str]:
        """What to keep of the note on disk: its Notes section, heading included, and the text typed
        anywhere else in it. `ours(frontmatter)` tells one of Watchdog's notes from a page the
        reporter made; all of such a page is their text. `new` is the note replacing it."""
        if not old:
            return "", ""
        fm, _generated, notes = _split(old)
        if CHECK_KEY not in (fm or {}) and not ours(fm or {}):
            return "", _FRONTMATTER.sub("", old).strip()
        return notes, self._edits(rel, old, new)

    def finish(self, rel: str, old: str | None, new: str, ours=lambda fm: True,
               notes: str | None = None) -> str:
        """`new` (a rendered note) as it goes to disk: with the reporter's text from `old`, and its
        `note_check`. `notes` is a Notes section to use instead of the one in `old` (a merge
        carrying another record's notes over)."""
        front, generated, default = "", _split(new)[1], _split(new)[2]
        m = _FRONTMATTER.match(new)
        if m:
            front = f"---\n{m.group(1)}{CHECK_KEY}: {_check(generated)}\n---\n"
        have, moved = self.carried(rel, old, new, ours)
        return front + generated + with_moved(notes or have or default, moved)


def with_moved(notes: str, moved: str) -> str:
    """A Notes section with `moved` text added at its end, under a line saying where it is from."""
    if not moved:
        return notes
    when = datetime.date.today()
    return (f"{notes.rstrip() or '## Notes'}\n\n*Moved here on {when.day} {when:%b %Y}. It was typed in "
            f"a part of this note that Watchdog rewrites:*\n\n{moved}\n")


def written(notes: str) -> bool:
    """Whether a Notes section holds more than its heading and placeholder."""
    return bool(re.sub(r"<!--.*?-->", "", notes.partition("\n")[2], flags=re.DOTALL).strip())


def write(vault: Path, path: Path, content: str) -> None:
    """Write a finished note: through a temporary file (`json_io.write_text_atomic`), confirmed on
    disk when it holds a reporter's own notes, which nothing could rebuild."""
    from watchdog.pipeline.json_io import write_text_atomic
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, content, durable=written(_split(content)[2]))
