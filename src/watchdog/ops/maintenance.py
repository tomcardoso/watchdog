"""Maintenance operations (D298): the timeline rebuilt, an investigation repaired from its own
records, and the watchlist check. None calls a model.

The search index (`ops.reindex`), the graph export (`ops.export`), the copy for troubleshooting
(`ops.troubleshoot`) and the entity operations (`ops.merge`, `ops.entities`) live in their own
modules.
"""

from __future__ import annotations

from pathlib import Path

from watchdog.ops import op, require_vault


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


@op("rebuild-timeline")
def rebuild_timeline(rep, vault: Path) -> dict:
    """Write `timeline.md` again from the canonical event files."""
    from watchdog.pipeline import timeline
    require_vault(vault)
    dates, events = timeline.rebuild_timeline(vault)
    return {"dates": dates, "events": events}


def _put_records_back(rep, vault: Path) -> dict:
    """Each damaged record file's last good version back from the investigation's history, the
    damaged file kept (D452)."""
    from watchdog.pipeline import repair
    out = repair.repair(vault)
    for r in out["restored"]:
        rep.log(f"Put back {r['file']} as it was recorded on {(r['from'] or '')[:10]}.")
    for name in out["set_aside"]:
        rep.log(f"Set {name} aside; the next run makes it again.")
    for name in out["unrepaired"]:
        rep.warn(f"{name} has no good version in this investigation's history, so it was left as it "
                 "is. Restore it from a backup of the investigation's folder.")
    return out


@op("repair-investigation", engine="index")
def repair_investigation(rep, vault: Path) -> dict:
    """Write again, from the stored records, everything Watchdog can (D526): damaged record files,
    every entity and document note (I13, D280), the timeline page, Claude's setup and the search
    index. No model call. The reporter's own Notes sections are kept."""
    from watchdog import projects, vault as vault_setup
    from watchdog.ops.reindex import reindex
    from watchdog.pipeline import embed, entity_notes, timeline
    from watchdog.pipeline.json_io import _read_json_or
    require_vault(vault)
    projects.check_locks(vault)
    out = _put_records_back(rep, vault)
    if out["unrepaired"]:
        # Notes written from records that can't be read would lose what the good ones hold.
        rep.warn("The notes, the timeline and the search index were left as they were.")
        return {**out, "entities": 0, "documents": 0, "indexed": False}
    rep.progress("stage", stage="rebuild-notes", done=None, total=None)
    notes = entity_notes.rebuild(vault, index_search=False)
    timeline.rebuild_timeline(vault, quiet=True)
    vault_setup.refresh_claude_setup(vault, projects.name_for(vault))
    rep.log(f"Wrote {_plural(notes['entities'], 'entity note')}, {_plural(notes['documents'], 'document note')} "
            "and the timeline again from the records.")
    # The search packages may still be downloading (D272); everything else is worth having without them.
    indexed = False
    if _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {}):
        if embed.embedder_available():
            rep.progress("stage", stage="reindex", done=None, total=None)
            reindex(rep, vault)
            indexed = True
        else:
            rep.warn("The search index was left as it is: the search tools are not installed.")
    return {**out, "entities": notes["entities"], "documents": notes["documents"], "indexed": indexed}


@op("repair-records")
def repair_records(rep, vault: Path) -> dict:
    """Put damaged record files back, and the notes and timeline with them, for the check over
    every investigation in Settings."""
    from watchdog import projects
    from watchdog.pipeline import entity_notes, timeline
    require_vault(vault)
    projects.check_locks(vault)
    out = _put_records_back(rep, vault)
    if out["restored"] and not out["unrepaired"]:
        entity_notes.rebuild(vault, index_search=False)
        timeline.rebuild_timeline(vault, quiet=True)
    return out


@op("watchlist-check")
def watchlist_check(rep, vault: Path) -> dict:
    """Check every document in the investigation against the watchlist, not only the newest."""
    from watchdog.pipeline import watchlist
    from watchdog.pipeline.json_io import _read_json_or
    require_vault(vault)
    documents = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    if not documents:
        rep.log("No documents have been added yet, so there is nothing to check.")
        return {"documents": 0, "hits": 0}
    if not watchlist.load_terms(vault):
        rep.log("The watchlist is empty, so there is nothing to look for.")
        return {"documents": len(documents), "hits": 0}
    hits = watchlist.scan(vault, [{"sha256": sha, "status": "ok"} for sha in documents])
    alert = watchlist.write_alerts(vault, hits)
    if not alert:
        rep.log(f"Checked {_plural(len(documents), 'document')}: no matches.")
        return {"documents": len(documents), "hits": 0}
    relpath, n_terms, n_docs = alert
    rep.log(f"{_plural(len(hits), 'match', 'matches')} ({_plural(n_terms, 'term')}, "
            f"{_plural(n_docs, 'document')}), listed in Review → All open items → Alerts.")
    return {"documents": len(documents), "hits": len(hits), "file": relpath}
