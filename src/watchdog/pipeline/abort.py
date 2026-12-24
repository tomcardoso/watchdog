"""
Clean up after a runaway or failed extraction (`run_state._fail`).

When an extraction gives up (its runaway guard fires) or returns an unparseable
result, the document must be left in a clean state so it can be re-ingested
later. A clean bail happens *before* the vault write, so the state to undo
is the per-document staging in `.watchdog/tmp/` (and any raw timeline files), any
durable extraction artifact in `.watchdog/extracted/` (#403 phase 1 — belt and braces: a
document only reaches that artifact once post-flight has already validated it, so in
practice abort fires before it exists, but discarding a document's extraction should
discard its staged output too if it somehow got that far), plus moving the queue file
out of the active queue into a holding area.

This never touches the vault registry or the morgue: the registries are the atomic
commit point for a document (write_vault persists them last, temp-then-rename), so a
document that failed before that point never entered them, and one that reached it
succeeded and would not be aborted. What this command does *not* undo is a partial
write_vault crash *before* the commit: entity/document notes are written ahead of the
registry persist (#259), so an abort may leave rewritten notes and search-index rows
whose registry entry was rolled back. Those are self-healing — re-ingesting the same
document replaces its note and fragment contribution idempotently (keyed by doc-note /
sha), and the `reindex` operation rebuilds the indexes from the registry — so this command
leaves them in place rather than half-deleting a note a journalist may have annotated.
The source file stays wherever pre-processing (`chew`) already put it, in `.watchdog/staging/<sha256>/` — this command never touches it.

To process it again later, the `requeue` operation (Put back, on the Documents screen) moves the queue
file back; the next processing run then extracts it.
"""

from datetime import datetime, timezone
from pathlib import Path
from watchdog.vault_paths import processing_log



def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _committed(vault: Path, sha256: str) -> bool:
    import json
    try:
        docs = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(docs, dict) and sha256 in docs


def run(vault: Path, sha256: str, *, keep_section_checkpoints: bool = False) -> dict:
    """`keep_section_checkpoints` (#498) skips the per-section extraction checkpoints
    (`section_ex_{sha256}_*.json`) — set by the automatic failure path (`run_state._fail`) so a
    document that failed mid-sectioned-extraction can resume from its already-completed sections
    on the next processing (`dig`) rather than re-paying for them. The default is a full wipe."""
    tmp = vault / ".watchdog" / "tmp"
    timeline = vault / ".watchdog" / "timeline"
    queue = vault / ".watchdog" / "queue"
    removed: list[str] = []
    # A document already committed is being re-extracted (`force`, or Retry extraction, D367): its
    # stored extraction and raw timeline files belong to the committed record, so a failed
    # re-extraction leaves them alone and the document stays as it was.
    committed = _committed(vault, sha256)

    # Per-document staging files in .watchdog/tmp/
    fixed = [
        tmp / f"wdg_ex_{sha256}.json",
        tmp / f"wdg_nd_{sha256}.json",
        tmp / f"notes_{sha256}.md",
        tmp / f"preflight_{sha256}_pages.md",
    ]
    globs = [f"section_{sha256}_*.md"]
    if not keep_section_checkpoints:
        globs.append(f"section_ex_{sha256}_*.json")
    for p in fixed:
        if p.exists():
            p.unlink()
            removed.append(p.relative_to(vault).as_posix())
    if tmp.exists():
        for pattern in globs:
            for p in sorted(tmp.glob(pattern)):
                p.unlink()
                removed.append(p.relative_to(vault).as_posix())

    # Durable extraction artifact (#403 phase 1). Aborting a document means discarding its
    # extraction, so this goes too if present — in practice abort fires on extraction *failure*,
    # before post-flight ever writes it, so this is belt and braces, not a behaviour change.
    extracted_file = vault / ".watchdog" / "extracted" / f"{sha256}.json"
    if extracted_file.exists() and not committed:
        extracted_file.unlink()
        removed.append(extracted_file.relative_to(vault).as_posix())

    # Raw timeline files for this sha (named {date}_{sha[:7]}.ndjson). Canonical
    # files have no sha suffix, so they are never matched here.
    if timeline.exists() and not committed:
        for p in sorted(timeline.glob(f"*_{sha256[:7]}.ndjson")):
            p.unlink()
            removed.append(p.relative_to(vault).as_posix())

    # Move the queue file out of the active queue into a holding area so it is
    # preserved (re-ingestable) but not retried automatically.
    requeue_path = None
    queue_file = queue / f"{sha256}.json"
    if queue_file.exists() and committed and (queue / "_kept" / queue_file.name).exists():
        # A copy is kept for Retry extraction (D367): the document is not a failed one.
        queue_file.unlink()
    elif queue_file.exists():
        failed_dir = queue / "_failed"
        failed_dir.mkdir(parents=True, exist_ok=True)
        dest = failed_dir / queue_file.name
        queue_file.replace(dest)
        requeue_path = dest.relative_to(vault).as_posix()

    log = processing_log(vault)
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[{_iso_now()}] ABORT {sha256} — removed {len(removed)} artifact(s)\n")
    except OSError:
        pass

    return {"ok": True, "sha256": sha256, "removed": removed, "requeue_path": requeue_path}
