"""The pages conversations save: answers and request letters in `queries/`, threads in `wiki/` (D508).

They are the reporter's own accumulated conclusions, so a later conversation has to be able to find
them: the primer lists them, search covers them, and a page older than the documents since added
about its subjects says so."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from watchdog.pipeline.json_io import replace

_FOLDERS = (("queries", "query"), ("wiki", "wiki"))
_LINK = re.compile(r"\[\[((?:entities|documents)/[^\]|#]+)")
_STATE = "saved-pages.json"
_lock = threading.Lock()


def files(vault: Path) -> list[tuple[Path, str]]:
    """(file, kind) of every saved page; kind is `query`, `request` or `wiki`."""
    out = []
    for folder, kind in _FOLDERS:
        d = vault / folder
        if not d.is_dir():
            continue
        for f in d.rglob("*.md"):
            if any(part.startswith(".") for part in f.relative_to(d).parts):
                continue
            # A records-request draft is filed to queries/ as `request-<slug>.md` (watchdog-request).
            out.append((f, "request" if kind == "query" and f.name.startswith("request-") else kind))
    return out


def title(fm: dict, body: str, stem: str) -> str:
    """A page's headline: its `title` (or an older page's `# heading`), else, for a page saved
    before the query skill asked for a title, the question it answers; else the file name in
    words (`who-owns-lot-14` → "Who owns lot 14")."""
    from watchdog.gui import vaultio
    own = vaultio.note_title(fm, body)
    if own:
        return own
    question = fm.get("question")
    if isinstance(question, str) and question.strip():
        return " ".join(question.split())
    words = re.sub(r"[-_]+", " ", stem).strip()
    return words[:1].upper() + words[1:] if words else stem


def _registry(vault: Path, name: str) -> dict:
    try:
        data = json.loads((vault / ".watchdog" / "registry" / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _added(stamp):
    """A record's time as a POSIX timestamp, or None."""
    import datetime
    try:
        when = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (when if when.tzinfo else when.replace(tzinfo=datetime.timezone.utc)).timestamp()


def _written(fm: dict, modified: float) -> float:
    """When the page's answer was last written. Saving the page stamps `last_updated` with the day,
    so a note the reporter adds later doesn't make an old answer look current; a page with no such
    day, or changed on that day only, uses the file's own time."""
    import datetime
    try:
        day = datetime.date.fromisoformat(str(fm.get("last_updated") or "")[:10])
    except ValueError:
        return modified
    end = datetime.datetime.combine(day, datetime.time.max).astimezone().timestamp()
    return min(end, modified)


def stamp(text: str) -> str:
    """The page with today's date as its `last_updated`, whatever date the model wrote."""
    import datetime
    head, sep, rest = text[3:].partition("\n---")
    if not text.startswith("---") or not sep:
        return text
    line = f"last_updated: {datetime.date.today().isoformat()}"
    head, n = re.subn(r"(?m)^last_updated:.*$", line, head, count=1)
    return "---" + (head if n else f"{head}\n{line}") + sep + rest


def pages(vault: Path, documents: dict | None = None, entities: dict | None = None) -> list[dict]:
    """Every saved page, most recently changed first: `path`, `kind`, `title`, `modified` (a POSIX
    time) and `newer`, how many documents that name one of its subjects were added since its answer
    was last written. The subjects are the entities the page links to. A document the page already links
    to is not counted. A request letter is not an answer, so nothing makes it out of date."""
    from watchdog.gui import vaultio
    docs = documents if documents is not None else _registry(vault, "documents.json")
    ents = entities if entities is not None else _registry(vault, "entities.json")
    by_note = {e.get("note_path"): e for e in ents.values() if isinstance(e, dict) and e.get("note_path")}
    added = {sha: _added(r.get("ingested_at")) for sha, r in docs.items() if isinstance(r, dict)}
    out = []
    for f, kind in files(vault):
        try:
            text, modified = vaultio.read_text(f), f.stat().st_mtime
        except OSError:
            continue
        fm, body = vaultio.split_frontmatter(text)
        newer = 0
        if kind != "request":
            links = {link.strip().removesuffix(".md") for link in _LINK.findall(text)}
            about = {sha for link in links if link in by_note for sha in by_note[link].get("appears_in") or []}
            written = _written(fm, modified)
            newer = sum(1 for sha in about if (added.get(sha) or 0) > written
                        and docs[sha].get("document_note") not in links)
        out.append({"path": f.relative_to(vault).as_posix(), "kind": kind, "title": title(fm, body, f.stem),
                    "modified": modified, "newer": newer})
    out.sort(key=lambda p: p["modified"], reverse=True)
    return out


def refresh_index(vault: Path, meaning: bool = True) -> None:
    """Bring the search indexes up to date with the saved pages on disk, whoever changed them (a
    conversation, the reporter in the app or in Obsidian). Called by each search, so a page saved
    before pages were indexed needs no migration. Only changed pages are read. `meaning` also
    updates the index that searches by meaning, which needs its model. Best effort: a page that
    can't be indexed must not fail the search."""
    from watchdog.gui import vaultio
    from watchdog.pipeline import embed, fulltext
    from watchdog.pipeline.json_io import _read_json_or
    # A rebuild deletes this folder, and the record with it, so the pages are indexed again.
    state_file = vault / ".fulltext" / _STATE
    if not state_file.parent.is_dir():
        return
    with _lock:
        try:
            state = _read_json_or(state_file, {})
            seen, changed = {}, False
            for f, kind in files(vault):
                rel = f.relative_to(vault).as_posix()
                st = f.stat()
                was = state.get(rel) or {}
                now = {"kind": kind, "mtime": st.st_mtime_ns, "size": st.st_size, "meaning": bool(was.get("meaning"))}
                same = was.get("mtime") == now["mtime"] and was.get("size") == now["size"]
                if same and (now["meaning"] or not meaning):
                    seen[rel] = was
                    continue
                text = vaultio.read_text(f)
                fm, body = vaultio.split_frontmatter(text)
                name = title(fm, body, f.stem)
                question = " ".join(str(fm.get("question") or "").split())
                # The reporter's own notes stay out: a search result goes to Claude.
                body = re.split(r"(?m)^## Notes[ \t]*$", body, maxsplit=1)[0]
                whole = "\n\n".join(p for p in (name, question if question != name else "", body.strip()) if p)
                if not same:
                    fulltext.add_note(vault, rel[:-3], kind, name, whole)
                    now["meaning"] = False
                if meaning:
                    embed.add_note(vault, rel[:-3], whole)
                    now["meaning"] = True
                seen[rel] = now
                changed = True
            for rel, was in state.items():
                if rel not in seen:
                    fulltext.add_note(vault, rel[:-3], was.get("kind") or "query", "", "")
                    embed.remove_note(vault, rel[:-3])
                    changed = True
            if changed:
                tmp = state_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
                replace(tmp, state_file)
        except Exception as e:  # noqa: BLE001
            import sys
            print(f"  Warning: saved pages could not be added to the search index: {e}", file=sys.stderr)
