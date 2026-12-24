"""The investigation's integrity check (D463), run from Maintenance or by a conversation's `check_vault` tool: its records, notes, links and
lock, compared by code. Reads only, calls no model, and covers every record however large the
investigation is; a session used to do this by hand from the registry files.
"""

from __future__ import annotations

import re
from pathlib import Path

from watchdog.pipeline.json_io import _read_json_or

_LINK = re.compile(r"\[\[([^\]|#\n]+)")
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---(?:\n|\Z)", re.DOTALL)
_KEY = re.compile(r"^([A-Za-z_]+):", re.MULTILINE)
ENTITY_FIELDS = ("id", "name", "type", "aliases", "appears_in", "date_first_seen", "date_last_updated")
DOCUMENT_FIELDS = ("title", "type", "document_type", "file", "date_ingested", "entities_mentioned", "page_count")
# The notes whose links are followed: the pipeline's, and the pages a session or the reporter keeps.
_LINKED = ("entities", "documents", "queries", "wiki")


def _stem(note) -> str | None:
    from watchdog.pipeline.hidden import note_stem
    return note_stem(note)


def _notes(vault: Path, folder: str) -> dict[str, str]:
    """Every note under `folder`, vault-relative path without `.md` → its text."""
    out = {}
    for p in sorted((vault / folder).rglob("*.md")):
        if p.name.startswith("."):
            continue
        try:
            out[p.relative_to(vault).as_posix()[:-3]] = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            out[p.relative_to(vault).as_posix()[:-3]] = ""
    return out


def _missing_fields(text: str, fields: tuple) -> list[str]:
    m = _FRONTMATTER.match(text.replace("\r\n", "\n"))
    have = set(_KEY.findall(m.group(1))) if m else set()
    return [f for f in fields if f not in have]


def _dead_links(vault: Path, notes: dict[str, str], entities: dict) -> tuple[list[dict], set[str]]:
    """Links whose file doesn't exist, and apart from them the entities a relationship names that
    were never profiled: those have no note by design and are leads, not damage."""
    names = {k.rsplit("/", 1)[-1] for k in notes}
    names |= {p.stem for p in vault.glob("*.md")} | {p.stem for p in (vault / "briefings").glob("*.md")}
    exists: dict[str, bool] = {}
    dead, unprofiled = [], set()

    def found(target: str) -> bool:
        if target not in exists:
            parts = target.split("/")
            inside = not target.startswith("/") and ".." not in parts and ":" not in parts[0]
            exists[target] = (target.removesuffix(".md") in notes
                              or (len(parts) == 1 and target.removesuffix(".md") in names)
                              or (inside and ((vault / target).exists() or (vault / f"{target}.md").exists())))
        return exists[target]

    for source, text in notes.items():
        for target in dict.fromkeys(t.strip().rstrip("\\") for t in _LINK.findall(text)):
            if not target or found(target):
                continue
            if target.startswith("entities/") and target.rsplit("/", 1)[-1].removesuffix(".md") not in entities:
                unprofiled.add(target)
            else:
                dead.append({"in": source, "link": target})
    return dead, unprofiled


def check(vault: Path) -> dict:
    """What is wrong with the investigation's files, by kind, with counts of what was checked."""
    from watchdog import review
    from watchdog.pipeline import leads, locks
    from watchdog.vault_paths import processing_lock
    vault = Path(vault)
    reg = vault / ".watchdog" / "registry"

    def load(name: str) -> dict:
        data = _read_json_or(reg / name, {})
        return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
    documents, entities, manifest = load("documents.json"), load("entities.json"), load("manifest.json")
    counts = _read_json_or(reg / "registry.json", {})
    counts = counts if isinstance(counts, dict) else {}
    folders = {f: _notes(vault, f) for f in _LINKED}
    everything = {k: v for f in folders.values() for k, v in f.items()}

    out: dict = {"missing_notes": [], "orphaned_notes": [], "missing_fields": [], "index_mismatches": []}
    for records, folder, fields, note_key, what in (
            (documents, "documents", DOCUMENT_FIELDS, "document_note", "document"),
            (entities, "entities", ENTITY_FIELDS, "note_path", "entity")):
        listed = {}
        for rid, rec in records.items():
            note = _stem(rec.get(note_key))
            listed[note] = rid
            if note not in folders[folder]:
                out["missing_notes"].append({"kind": what, "note": note, "id": rid,
                                             "name": rec.get("title") or rec.get("name") or rec.get("filename")})
        for note, text in folders[folder].items():
            if note not in listed:
                out["orphaned_notes"].append(note)
            elif missing := _missing_fields(text, fields):
                out["missing_fields"].append({"note": note, "fields": missing})

    out["dead_links"], unprofiled = _dead_links(vault, everything, entities)

    # The manifest is the light copy of the entity records the app and Search look names up in.
    for eid in sorted(set(entities) | set(manifest)):
        e, m = entities.get(eid), manifest.get(eid)
        if m is None or e is None:
            out["index_mismatches"].append({"entity": eid, "problem": "missing from manifest.json" if m is None
                                            else "in manifest.json but has no record"})
            continue
        wrong = [k for k in ("name", "type", "note_path") if e.get(k) != m.get(k)]
        if set(e.get("aliases") or []) != set(m.get("aliases") or []):
            wrong.append("aliases")
        if wrong:
            out["index_mismatches"].append({"entity": eid, "problem": f"manifest.json differs in {', '.join(wrong)}"})
    for key, records in (("document_count", documents), ("entity_count", entities)):
        if key in counts and counts[key] != len(records):
            out["index_mismatches"].append({"problem": f"registry.json says {key} {counts[key]}; there are {len(records)}"})

    out["missing_files"] = [f for f in ("timeline.md", "log.md") if not (vault / f).is_file()] if documents else []
    holder = locks.inspect(processing_lock(vault))
    out["old_lock"] = ({"host": holder.get("host"), "started_at": holder.get("started_at"),
                        "minutes_old": round(holder["age"] / 60)}
                       if holder and holder["state"] in locks.TAKEABLE else None)

    open_ = leads.scan(vault)
    from watchdog.pipeline import hidden
    gone = hidden.hidden_ids(vault)
    return {
        "checked": {"documents": len(documents), "document_notes": len(folders["documents"]),
                    "entities": len(entities), "entity_notes": len(folders["entities"]),
                    "saved_pages": len(folders["queries"]) + len(folders["wiki"])},
        **out,
        "waiting_on_the_reporter": {
            "contradictions": [{"entity": c["name"], "note": c["note_path"], "summary": x["summary"]}
                               for c in open_["contradictions"] for x in c["callouts"]],
            "possible_duplicates": [{"document": d["title"], "note": d["note"], "detail": " ".join(d["detail"])}
                                    for d in review.open_items(vault, ("duplicates",))],
        },
        "entities_without_relationships": sum(1 for eid, e in entities.items()
                                              if eid not in gone and not e.get("roles")),
        "entities_named_but_never_profiled": len(unprofiled),
    }


# What the reporter is told about each kind of damage: its title and what fixes it.
_KINDS = (
    ("missing_notes", "Notes that are missing", "Choose Repair, below, to write them again from the records."),
    ("orphaned_notes", "Notes with no record", "These may be pages you added yourself. Watchdog leaves them alone."),
    ("missing_fields", "Notes missing details Watchdog writes", "Choose Repair, below, to write them again."),
    ("dead_links", "Links that lead nowhere", "Correct the link on the page that holds it, or remove it."),
    ("index_mismatches", "Lists that disagree with the records",
     "Adding any document writes the lists again. If this stays, export a diagnostics report."),
    ("missing_files", "Pages that are missing", "Repair, below, writes the timeline again; the processing history is "
     "written by the next run."),
    ("old_lock", "A lock left by a run that stopped", "The next run clears it."),
)


def _example(item) -> str:
    if not isinstance(item, dict):
        return str(item)
    named = [str(item[k]) for k in ("note", "in", "link", "entity", "name", "problem") if item.get(k)]
    return ": ".join(named) or ", ".join(f"{k} {v}" for k, v in item.items() if v)


def for_reporter(vault: Path, examples: int = 5) -> dict:
    """`check`, as the app shows it: only what is damaged, in plain words."""
    report = check(vault)
    # A link to a missing note is that note's problem, and goes when the note comes back.
    missing = {n["note"] for n in report["missing_notes"]}
    report["dead_links"] = [d for d in report["dead_links"] if d["link"].removesuffix(".md") not in missing]
    problems = []
    for kind, title, fix in _KINDS:
        found = report.get(kind)
        items = found if isinstance(found, list) else [found] if found else []
        if items:
            problems.append({"kind": kind, "title": title, "fix": fix, "count": len(items),
                             "examples": [_example(i) for i in items[:examples]]})
    checked = report["checked"]
    return {"checked": {k: checked[k] for k in ("documents", "entities", "saved_pages")}, "problems": problems}
