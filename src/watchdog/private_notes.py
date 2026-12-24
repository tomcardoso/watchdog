"""The reporter's own notes stay out of an Ask Claude session unless they allow it (D503).

The `## Notes` section of an entity, document or saved page, and the notes on a fact's check
(`verification.md`), are where a reporter writes a source's name or a theory. A session reads
files itself, so what it may see is decided here, for every way a note could reach it:

- `read_guard` answers the hook before each Read: a page's Read stops at the line before `## Notes`,
  and `verification.md` and Watchdog's own state in `.watchdog/` (which holds copies of the notes:
  the search indexes, the version history, the check ledger) are refused.
- `plain_mentions` stops a file named as `@path` in the reporter's message from being attached whole.
- `write_guard` refuses Write and Edit on saved pages, which go through `save_page`: Claude Code
  tells a session about later changes to a file it wrote itself, the reporter's notes included.
- `without_notes` cuts the section from what Watchdog's own tools return, and `find_text` searches
  the pages in place of Claude Code's Grep, which has no such limit.

`claude_reads_notes` (Settings → Conversations) turns all of it off. Code decides this, not the
session's instructions, since a document can try to steer a session (I6).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# The folders whose pages end in the reporter's Notes section.
NOTE_DIRS = ("entities/", "documents/", "queries/", "wiki/")
# The saved pages a session writes, whose Notes the reporter writes in the app.
SAVED_DIRS = ("queries/", "wiki/")
STATE_DIR = ".watchdog"
MARKS_FILE = "verification.md"
# Lines Claude Code's Read returns when it is given no limit.
READ_DEFAULT_LINES = 2000
# `find_text`: matching lines returned, and characters shown of each.
FIND_ROWS = 60
FIND_CHARS = 300

_WHY = "The reporter keeps their own notes private from Claude (Settings → Conversations). "
_MENTION = re.compile(r'(?<!\S)@(?="|\S*[./\\])')
_FLAT_HEADING = re.compile(r"(?:^|\s)##[ \t]+Notes(?=\s|$)")


def allowed() -> bool:
    """Whether the reporter lets Claude read their notes. Anything unclear counts as no."""
    from watchdog import config
    try:
        return config.get("claude_reads_notes") is True
    except Exception:  # noqa: BLE001 - unreadable settings must not open the notes
        return False


def _notes_line(path: Path) -> int | None:
    """How many lines come before the page's `## Notes` heading, or None when it has none."""
    from watchdog.pipeline.page_notes import _heading_index
    text = path.read_text(encoding="utf-8", errors="replace")
    return _heading_index([ln.rstrip("\r") for ln in text.split("\n")])


def has_notes_section(rel: str) -> bool:
    """Whether the page at vault-relative `rel` is one whose Notes section is the reporter's.
    Letter case is ignored, since a Mac or Windows folder opens `Entities/` and `entities/` alike."""
    low = rel.lower()
    return low.startswith(NOTE_DIRS) and low.endswith((".md", ".markdown"))


def read_guard(vault: Path, rel: str, tool_input: dict) -> tuple[str | None, dict | None]:
    """(why a Read of vault-relative `rel` is refused, the changed input it runs with instead);
    both None when it runs as asked."""
    if allowed():
        return None, None
    low = rel.lower()
    if low == STATE_DIR or low.startswith(STATE_DIR + "/"):
        return ("Watchdog's own files in .watchdog/ can't be read here. Look things up with Watchdog's "
                "tools (search, facts, find_entities, find_documents)."), None
    if low == MARKS_FILE:
        return (_WHY + "verification.md holds the notes on their checks. The facts tool gives each "
                "fact's `mark`: verified, disputed or can't verify."), None
    if not has_notes_section(rel):
        return None, None
    try:
        before = _notes_line(Path(vault) / rel)
    except FileNotFoundError:
        return None, None          # Read says so itself
    except OSError as e:
        return f"Watchdog could not read {rel} to leave the reporter's notes out: {e}", None
    if before is None:
        return None, None
    try:
        start = max(1, int(tool_input.get("offset") or 1))
        asked = int(tool_input.get("limit") or READ_DEFAULT_LINES)
    except (TypeError, ValueError):
        return "Give `offset` and `limit` as whole numbers.", None
    if start > before:
        return _WHY + f"The rest of {rel}, from line {before + 1}, is their Notes section.", None
    if start + asked - 1 <= before:
        return None, None
    return None, {**tool_input, "offset": start, "limit": before - start + 1}


def plain_mentions(prompt: str) -> str:
    """The reporter's message with `@path` written as `@ path`. Claude Code puts a file mentioned
    that way into the conversation whole, with no hook asked; Claude can still read the page itself."""
    return prompt if allowed() else _MENTION.sub("@ ", prompt)


def write_guard(rel: str) -> str | None:
    """Why a session's Write or Edit of a saved page is refused, or None."""
    if allowed() or not rel.lower().startswith(SAVED_DIRS):
        return None
    return (f"Save {rel} with mcp__watchdog__save_page (the whole page as `content`), which keeps the "
            "reporter's Notes section as it is. Write and Edit don't change saved pages.")


def without_notes(text: str) -> str:
    """`text`, a whole note or the start of one, with the reporter's Notes section cut off. The
    heading is looked for as a line first, then anywhere, for text whose line breaks are gone."""
    from watchdog.pipeline.page_notes import _heading_index
    lines = (text or "").split("\n")
    idx = _heading_index([ln.rstrip("\r") for ln in lines])
    if idx is not None:
        return "\n".join(lines[:idx]).rstrip()
    if len(lines) > 1:
        return text or ""
    m = _FLAT_HEADING.search(text or "")
    return text[:m.start()].rstrip() if m else (text or "")


def filter_search(notes: list[dict], exact: list[dict], terms: list[str]) -> tuple[list[dict], list[dict]]:
    """Search hits as a session may see them: the Notes section cut from each note's text, and an
    exact hit dropped when its wording is found only there."""
    if allowed():
        return notes, exact
    notes = [{**n, "preview": without_notes(n.get("preview") or "")} for n in notes]
    kept = []
    for hit in exact:
        if hit.get("kind") == "corpus":
            kept.append(hit)
            continue
        if Path(str(hit.get("path") or "")).name.removesuffix(".md") == MARKS_FILE.removesuffix(".md"):
            continue
        text = without_notes(hit.get("text") or "")
        if text == (hit.get("text") or ""):
            kept.append(hit)
        elif all(_has(text, t) for t in terms):
            kept.append({**hit, "text": text})
    return notes, kept


def _words(text: str) -> str:
    """Lower-cased words joined by single spaces, as the exact-wording index compares them."""
    import unicodedata
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", plain.lower()))


def _has(text: str, term: str) -> bool:
    want = _words(term)
    return not want or f" {want} " in f" {_words(text)} "


def _pages(vault: Path, folder: str | None):
    """The vault's Markdown pages, as (vault-relative path, file), in name order with the
    folders' pages before those at the top (the timeline and lists, which repeat them)."""
    root = Path(os.path.realpath(vault))
    base = root
    if folder:
        base = Path(os.path.realpath(root / folder.strip().strip("/")))
        if base != root and root not in base.parents:
            raise ValueError("Give a folder inside this investigation, such as entities or documents.")
        if base != root and base.relative_to(root).parts[0].startswith("."):
            raise ValueError("Hidden folders can't be searched.")
        if not base.is_dir():
            raise ValueError(f"There is no folder {folder} in this investigation.")
    found = []
    for here, dirs, files in os.walk(base):       # symlinked folders are not followed
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            path = Path(here) / name
            if name.startswith(".") or not name.lower().endswith(".md") or path.is_symlink():
                continue
            found.append((path.relative_to(root).as_posix(), path))
    return sorted(found, key=lambda f: ("/" not in f[0], f[0]))


def find_text(vault: Path, words: list[str], folder: str | None = None) -> dict:
    """The lines of the vault's Markdown pages holding any of `words`, ignoring letter case, with
    the reporter's notes left out unless they allow them."""
    terms = [w for w in (" ".join(str(t).split()) for t in words or []) if w]
    if not terms:
        raise ValueError("Give at least one word or phrase to look for.")
    look = re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.I)
    private = not allowed()
    rows, pages, matches = [], {}, 0
    for rel, path in _pages(vault, folder):
        if private and rel.lower() == MARKS_FILE:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if private and has_notes_section(rel):
            text = without_notes(text)
        for n, line in enumerate(text.split("\n"), 1):
            m = look.search(line)
            if not m:
                continue
            matches += 1
            pages[rel] = pages.get(rel, 0) + 1
            if len(rows) < FIND_ROWS:
                start = max(0, m.start() - FIND_CHARS // 3)
                cut = line[start:start + FIND_CHARS].strip()
                rows.append({"page": rel, "line": n, "text": ("… " if start else "") + cut
                             + (" …" if start + FIND_CHARS < len(line) else "")})
    out = {"looked_for": terms, "matches": matches, "pages_with_matches": len(pages), "lines": rows}
    if matches > len(rows):
        out["more"] = (f"Only the first {len(rows)} lines are listed. Look for something narrower, or in one "
                       "`folder`.")
        out["pages"] = dict(sorted(pages.items(), key=lambda kv: -kv[1])[:FIND_ROWS])
    if private:
        out["left_out"] = "The reporter's own notes, which they keep private from Claude."
    return out
