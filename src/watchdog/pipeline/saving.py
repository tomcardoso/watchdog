"""Saving a batch: the staged extractions waiting to be saved, folding their entities together, and
writing each document to the investigation (I7). `orchestrate.finalize` calls it between the
reconciliation and the finishing steps."""

from __future__ import annotations

import json
import os
from pathlib import Path

from watchdog import progress
from watchdog.pipeline import timeline
from watchdog.pipeline.json_io import DISK_FULL, _read_json, _read_json_or, write_json_atomic, write_text_atomic
from watchdog.pipeline.run_state import _log, _queued_filename, _run, _say

# Commit passes of at most this many documents persist the registries after every document, as
# they always did; larger ones persist every 50 (`write_vault.RegistryBatch`, D239).
_PER_DOCUMENT_FLUSH_MAX = 50


# ── Commit pass (#403 phase 1) ───────────────────────────────────────────────────────────────
#
# Extraction stages its output (postflight.run) instead of writing to the vault; this pass
# runs a deterministic exact-name entity fold over every staged-but-uncommitted artifact
# (`_batch_exact_fold`, #403 phase 2), then replays the writer (write_vault.run) over each one in
# the same sorted order, before any post-ingest model call. It runs at the top of `finalize`, so
# it covers all three entry paths that call it: the tail of an ingest run (a processing run,
# or processing (`dig`) + post-processing (`bark`)), a standalone post-processing (`bark`), and a resumed run after a
# rate-limit stop.

def _batch_exact_fold(vault: Path, shas: list[str]) -> None:
    """Fold high-confidence entity matches across the staged batch before anything commits (D127,
    D279).

    Walks `shas` in sorted order over an in-memory copy of the registry, applying the same
    `_reconcile_entity_ids`/`_new_entity`/`_merge_entity` the commit uses, so later documents match
    earlier ones without touching the registry on disk. Each would-be fold is judged by
    `identity.classify` with the documents' evidence: only a high-confidence match folds, and each
    fold is staged as a merge-log entry in the artifact's `identity` block, written to
    `registry/merges.json` when the document commits. A medium or low match is left as two records
    (a same-slug one under a fresh slug) for the reconcile pass to route to the model or to Review.
    Rewrites each staged extraction in place (ids, aliases, role targets, `morgue_entity_id`,
    `key_facts[].entities`, keeping each fact's original tags in `extracted_entities`) so the
    commit replays already-folded entities."""
    from watchdog.pipeline import identity, merge_log
    from watchdog.pipeline.entity_type import canonical_type
    from watchdog.pipeline.write_vault import (
        NameIndex, _merge_entity, _new_entity, _reconcile_entity_ids,
    )

    # Freshly parsed from disk, so this is already an in-memory copy independent of the real
    # registry file — mutating it below (reconcile/merge) can never write through to disk.
    entities_path = vault / ".watchdog" / "registry" / "entities.json"
    pseudo_reg: dict = (
        json.loads(entities_path.read_text(encoding="utf-8")) if entities_path.exists() else {}
    )

    extracted_dir = vault / ".watchdog" / "extracted"
    # Kept current as the fold walks the batch rather than rebuilt per document (#696).
    name_index = NameIndex(pseudo_reg)
    evidence = identity.Evidence(vault, pseudo_reg)
    profiles: dict[str, identity.Profile] = {}     # existing id -> what the vault says about it
    for sha in shas:
        artifact_path = extracted_dir / f"{sha}.json"
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        entities = artifact.get("entities") or []
        evidence.staged = {sha: artifact}

        def judge(entity: dict, existing_id: str, sha=sha, artifact=artifact) -> bool:
            entry = pseudo_reg[existing_id]
            if existing_id not in profiles:
                profiles[existing_id] = evidence.registry_profile(existing_id, entry, exclude={sha})
            ids = {entity["id"], entity.get("extracted_id", entity["id"])}
            incoming = evidence.profile(entity["id"], entity["name"], entity["type"], [sha],
                                        aliases=entity.get("aliases") or (), ids=ids)
            verdict = identity.classify(incoming, profiles[existing_id], evidence.dismissed())
            if not verdict or verdict["tier"] != "high":
                return False
            entry_log = merge_log.merge_entry(
                keep={"id": existing_id, "name": entry["name"], "type": canonical_type(entry["type"])},
                merged={"id": entity.get("extracted_id", entity["id"]), "name": entity["name"],
                        "type": canonical_type(entity["type"])},
                tier="high", decided_by="rule", rule=verdict["rule"], reason=verdict["reason"],
                occurrence=identity.evidence_record(verdict, incoming, sha),
                undo={"version": merge_log.UNDO_VERSION,
                      "extracted_id": entity.get("extracted_id", entity["id"]), "documents": [sha],
                      "changes": [c for c in [merge_log.carried_items(
                          artifact, sha, {entity["id"], entity.get("extracted_id", entity["id"])})] if c]},
                run=_run.run_id)
            stage_identity_log(artifact, entry_log)
            profiles[existing_id].absorb(incoming)
            return True

        remap = _reconcile_entity_ids(entities, pseudo_reg, name_index, judge=judge)
        if remap:
            # Staged at extraction time, so its events still name the pre-fold ids (D243).
            timeline.remap_entity_ids(vault, remap, sha=sha)
            if artifact.get("morgue_entity_id") in remap:
                artifact["morgue_entity_id"] = remap[artifact["morgue_entity_id"]]
            for fact in artifact.get("document", {}).get("key_facts", []):
                tags = fact.get("entities")
                if tags and any(t in remap for t in tags):
                    fact.setdefault("extracted_entities", list(tags))
                    fact["entities"] = [remap.get(t, t) for t in tags]

        for entity in entities:
            eid = entity["id"]
            if eid in pseudo_reg:
                _merge_entity(pseudo_reg[eid], entity, sha)
            else:
                pseudo_reg[eid] = _new_entity(entity, sha)
            name_index.add(eid, pseudo_reg[eid])

        write_text_atomic(artifact_path, json.dumps(artifact, ensure_ascii=False, indent=2))
    evidence.staged = {}


def stage_identity_log(artifact: dict, entry: dict) -> None:
    """Stage a merge-log entry on a staged extraction, written to `registry/merges.json` when the
    document commits (I7). A re-run of the same fold stages nothing new."""
    block = artifact.setdefault("identity", {"version": 1, "log": []})
    log = block.setdefault("log", [])
    sha = ((entry.get("occurrences") or [{}])[0]).get("sha")
    for existing in log:
        if existing.get("id") == entry["id"] and \
                ((existing.get("occurrences") or [{}])[0]).get("sha") == sha:
            existing.update({k: v for k, v in entry.items() if k not in ("first_at", "last_at", "occurrences")})
            return
    log.append(entry)


def _pending_commits(vault: Path) -> list[str]:
    """Every sha with a durable extraction artifact (`.watchdog/extracted/<sha>.json`) that is
    not yet a key in `registry/documents.json` — sorted, so the commit pass that consumes this
    runs in a fixed order regardless of which document happened to extract first.

    A committed document re-extracted since its queue descriptor was put back (`force`, or Retry
    extraction, D367) is pending again: its descriptor is still queued, and its artifact is newer
    than it. The commit removes the descriptor, so it is committed once."""
    extracted_dir = vault / ".watchdog" / "extracted"
    if not extracted_dir.exists():
        return []
    documents_path = vault / ".watchdog" / "registry" / "documents.json"
    committed = set(_read_json_or(documents_path, []))
    queue_dir = vault / ".watchdog" / "queue"

    def re_extracted(p: Path) -> bool:
        try:
            return p.stat().st_mtime >= (queue_dir / p.name).stat().st_mtime
        except OSError:
            return False

    return sorted(p.stem for p in extracted_dir.glob("*.json")
                  if p.stem not in committed or re_extracted(p))


class NotSaved(Exception):
    """One document could not be written; its message is the reason, for the reporter."""


def _why(e: BaseException, vault: Path) -> str:
    """The reason a document could not be written, for the reporter: "Permission denied
    (documents/a.md)" rather than Python's "[Errno 13] Permission denied: '/Users/…'"."""
    if isinstance(e, OSError) and e.strerror:
        if not e.filename:
            return e.strerror
        path = Path(os.fsdecode(e.filename))
        try:
            path = path.relative_to(vault)
        except ValueError:
            pass
        return f"{e.strerror} ({path.as_posix()})"
    return str(e).removeprefix("Error: ") or type(e).__name__


def _commit_extracted(vault: Path, sha: str, batch=None) -> dict | None:
    """Replay `write_vault.run` over one staged extraction. Returns `write_vault`'s
    `{"new_entities", "updated_entities"}`, or None if there is no artifact. Raises `NotSaved` when
    the write failed, leaving the artifact and queue file for the next finalize.

    The queue file is removed after a successful write — with `batch`, only once the batch has
    flushed this document's registry entries."""
    extracted_path = vault / ".watchdog" / "extracted" / f"{sha}.json"
    if not extracted_path.exists():
        return None
    queue_file = vault / ".watchdog" / "queue" / f"{sha}.json"
    neardup_data = _read_json_or(queue_file, {}).get("near_dup", {})
    from watchdog.pipeline.write_vault import run as wv_run
    try:
        written = wv_run(extraction_path=extracted_path, vault_path=vault,
                         neardup_data=neardup_data, quiet=True, batch=batch)
    except (SystemExit, Exception) as e:
        if batch is not None:
            batch.rollback()
        raise NotSaved(_why(e, vault)) from e
    # A thin extraction keeps its queue descriptor for Retry extraction (D367); one that is not
    # thin drops any copy an earlier, thin extraction of it left.
    from watchdog.pipeline.ingest_setup import keep_for_retry
    staged_doc = _read_json_or(extracted_path, {}).get("document") or {}
    keep_for_retry(vault, sha, bool(staged_doc.get("thin_extraction")))
    if batch is not None:
        batch.committed(after_flush=lambda: queue_file.unlink(missing_ok=True))
    else:
        queue_file.unlink(missing_ok=True)
    return written


def _report_not_saved(vault: Path, sha: str, reason: str) -> None:
    name = _queued_filename(vault, sha) or sha[:12]
    _say(f"✗  {name} could not be saved: {reason}")
    progress.emit("doc", sha=sha, filename=name, state="failed", detail=f"could not be saved: {reason}")
    _log(vault, f"NOT SAVED {name}: {reason}")


def unreadable(vault: Path, shas: list[str]) -> dict[str, str]:
    """`{sha: reason}` for the staged extractions that can't be read. Each is said and left out of
    the batch: every step before saving reads them all. A damaged one that can be made again is
    removed, so the next run extracts its document."""
    out = {}
    for sha in shas:
        path = vault / ".watchdog" / "extracted" / f"{sha}.json"
        try:
            data = _read_json(path)
            if isinstance(data, dict) and isinstance(data.get("document"), dict):
                continue
        except OSError as e:
            out[sha] = f"its stored extraction could not be opened ({e.strerror or e})"
            _report_not_saved(vault, sha, out[sha])
            continue
        except ValueError:
            pass
        committed = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
        if sha not in committed and (vault / ".watchdog" / "queue" / f"{sha}.json").exists():
            path.unlink()
            (vault / ".watchdog" / "tmp" / f"result_{sha}.json").unlink(missing_ok=True)
            out[sha] = "its stored extraction was damaged, so the next run extracts it again"
        else:
            out[sha] = "its stored extraction is damaged"
        _report_not_saved(vault, sha, out[sha])
    return out


# ── contradictions found before saving ────────────────────────────────────────────────

def _contradictions_path(vault: Path) -> Path:
    return vault / ".watchdog" / "pending-contradictions.json"


def keep_contradictions(vault: Path, items: list[dict], remap: dict) -> None:
    """Keep what reconciliation found until it is applied, under the ids its merges leave."""
    if items:
        write_json_atomic(_contradictions_path(vault), {"version": 1, "items": [
            {**c, "entity_id": remap.get(c.get("entity_id"), c.get("entity_id"))} for c in items]})


def pending_contradictions(vault: Path, remap: dict) -> list[dict]:
    """Those an interrupted run found and never applied. One citing a document that was not saved
    is left out: that document is compared again before it is."""
    data = _read_json_or(_contradictions_path(vault), {})
    items = data.get("items") if isinstance(data, dict) else None
    if not items:
        return []
    documents = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    saved = {str(d.get("document_note") or "").removeprefix("documents/") for d in documents.values()}
    return [{**c, "entity_id": remap.get(c.get("entity_id"), c.get("entity_id"))} for c in items
            if isinstance(c, dict)
            and all(str(c.get(k) or "").strip().removeprefix("documents/") in saved for k in ("a_doc", "b_doc"))]


def clear_pending_contradictions(vault: Path) -> None:
    _contradictions_path(vault).unlink(missing_ok=True)


def _commit_pending(vault: Path, shas: list[str] | None = None) -> dict:
    """Commit every staged-but-uncommitted extraction to the vault, in sorted sha order, before
    any post-ingest model call runs. Patches each committed document's persisted
    `result_<sha>.json` with the writer's new/updated entity split, if that file still exists —
    at extraction time `_finish_extraction` could not know it (write_vault hadn't run yet), so
    the briefing prompt would otherwise never see it (#150's `key_facts` still ride along either
    way).

    `shas`, when given (by `finalize`, which has already computed and exact-folded them ahead of
    its own pre-commit reconciliation pass), is used as-is — no redundant re-fold. Standalone
    callers (tests; a bare commit pass with no reconciliation) can omit it and get the old
    self-contained behaviour: compute the pending set and fold it here.

    Returns ``{"committed": n, "written": {sha: {"new_entities", "updated_entities"}, ...},
    "failed": {sha: reason}}``; a document that can't be written stops none of the others. The
    per-sha split is also returned (not just patched to disk) so `run()` can sync it onto
    its own in-memory `results` list, which is built before this pass ever runs and would
    otherwise keep reporting an empty new/updated split for the life of that call."""
    # The first documents of a new investigation are processed by this version of the pipeline,
    # so an investigation older than the stamp (D336) starts with every migration applied.
    from watchdog.pipeline import migrations
    migrations.stamp_if_new(vault)
    if shas is None:
        shas = _pending_commits(vault)
        if not shas:
            return {"committed": 0, "written": {}, "failed": {}}
        _batch_exact_fold(vault, shas)
    elif not shas:
        return {"committed": 0, "written": {}, "failed": {}}
    _say(f"→  committing {len(shas)} document{'s' if len(shas) != 1 else ''} "
         f"to the vault…")
    tmp_dir = vault / ".watchdog" / "tmp"
    written_map: dict[str, dict] = {}
    failed: dict[str, str] = {}
    from watchdog.pipeline.write_vault import RegistryBatch
    # One in-memory registry for the whole pass, flushed every few dozen documents (#696) — not
    # re-read and rewritten in full for each one. A small batch still persists after every
    # document, as before: the rewrite cost only matters at scale, and per-document commits keep
    # a crash from undoing any document that had already finished.
    flush_every = 1 if len(shas) <= _PER_DOCUMENT_FLUSH_MAX else 50
    with RegistryBatch(vault, flush_every=flush_every) as batch:
        for n, sha in enumerate(shas, 1):
            progress.emit("stage", stage="commit", done=n - 1, total=len(shas))
            try:
                written = _commit_extracted(vault, sha, batch=batch)
            except NotSaved as e:
                if isinstance(e.__cause__, OSError) and e.__cause__.errno in DISK_FULL:
                    raise e.__cause__        # every document after it would fail the same way
                failed[sha] = str(e)
                _report_not_saved(vault, sha, failed[sha])
                continue
            if written:
                written_map[sha] = written
    for sha, written in written_map.items():
        result_path = tmp_dir / f"result_{sha}.json"
        if not result_path.exists():
            continue
        try:
            result = _read_json(result_path)
        except (OSError, json.JSONDecodeError):
            continue
        result["new_entities"] = written.get("new_entities", [])
        result["updated_entities"] = written.get("updated_entities", [])
        result_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return {"committed": len(shas) - len(failed), "written": written_map, "failed": failed}


def _clear_post_ingest_inputs(vault: Path, keep=()) -> None:
    """Remove the per-run post-ingest inputs once they have been finalized cleanly, but for the
    documents in `keep`, which were not saved."""
    tmp = vault / ".watchdog" / "tmp"
    for prefix, suffix in (("result_", ".json"), ("notes_", ".md")):
        for p in list(tmp.glob(f"{prefix}*{suffix}")):
            if p.stem.removeprefix(prefix) not in keep:
                p.unlink(missing_ok=True)


def has_pending_finalization(vault: Path) -> bool:
    """True if an extracted-but-not-finalized batch is waiting: per-document results in tmp (e.g. a
    rate-limited run), or a staged extraction not yet committed to the vault. The second matters on
    its own — results can be gone while the staged artifact remains, and a document in that state
    used to be skipped by `dig` ("already extracted") and refused by `bark` ("nothing to finalize")
    indefinitely."""
    return (any((vault / ".watchdog" / "tmp").glob("result_*.json")) or bool(_pending_commits(vault))
            or _contradictions_path(vault).exists())


def _load_results(vault: Path) -> list:
    """Load persisted per-doc results (used by a standalone finalize run)."""
    out = []
    for p in sorted((vault / ".watchdog" / "tmp").glob("result_*.json")):
        try:
            out.append(_read_json(p))
        except (OSError, json.JSONDecodeError):
            pass
    return out


def pending_finalization(vault: Path) -> dict:
    """Best-effort counts for an extracted-but-not-finalized batch sitting in tmp.

    The entities are those `synthesis_bundle.chosen` would have summarized among the ones this
    batch's staged extractions name (``.watchdog/extracted/<sha>.json``, one per
    ``result_<sha>.json``)."""
    tmp = vault / ".watchdog" / "tmp"
    results = list(tmp.glob("result_*.json"))
    entities = 0
    try:
        from watchdog.pipeline import entity_facts, orchestrate, synthesis_bundle
        index = entity_facts.FactIndex(vault)
        shas = [p.stem[len("result_"):] for p in results]
        entities = len(synthesis_bundle.chosen(vault, synthesis_bundle._touched(vault, shas, index), index,
                                               orchestrate._read_brief(vault)))
    except (OSError, json.JSONDecodeError):
        pass
    return {"docs": len(results), "entities": entities}
