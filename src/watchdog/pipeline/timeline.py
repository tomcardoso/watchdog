"""
Watchdog timeline tools.

timeline-collisions  Promote pending raw files to canonical; return collision JSON.
rebuild-timeline     Read all canonical {date}.ndjson files; render timeline.md.

File naming convention in .watchdog/timeline/:
  {date}.ndjson             — canonical (orchestrator-maintained, deduplicated)
  {date}_{sha256[:7]}.ndjson — raw per-document output; always written by the extraction task

Canonical files have no underscore in the stem (dates use hyphens only).
"""

import hashlib
import json
import sys
from pathlib import Path

from watchdog.pipeline.json_io import _read_json_or, write_text_atomic


def _timeline_dir(vault: Path) -> Path:
    return vault / ".watchdog" / "timeline"


def _group_files(timeline_dir: Path) -> dict[str, dict]:
    """Return {date: {"canonical": Path|None, "raw": [Path, ...]}} for all NDJSON files."""
    groups: dict[str, dict] = {}
    for f in sorted(timeline_dir.glob("*.ndjson")):
        stem = f.stem
        if "_" in stem:
            date = stem.split("_", 1)[0]
            groups.setdefault(date, {"canonical": None, "raw": []})["raw"].append(f)
        else:
            date = stem
            groups.setdefault(date, {"canonical": None, "raw": []})["canonical"] = f
    return groups


def _read_ndjson_lines(path: Path) -> list[str]:
    # Not `splitlines`: a fact's text may hold U+2028, which JSON leaves as it is and `splitlines`
    # breaks a record at, so the event would be dropped from the timeline.
    return [line for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def _stage_dedup_key(date: str, event: str, end: str = "") -> str:
    """Match write_vault's dedup convention: date + full event text (not a prefix — a
    truncated key can collide on a long fact's shared opening while its divergent, material
    part lands past the cutoff). A range's end is part of the key (D330): two events are the same
    only when both ends match."""
    return f"{date}|{event.lower()}" + (f"|{end}" if end else "")


def event_end(ev: dict) -> str:
    """A timeline record's range end, or "" for a single date."""
    end = ev.get("date_end")
    return end.strip() if isinstance(end, str) else ""


def line_key(rec: dict) -> str:
    """A short key for one event line, by its document, date and wording."""
    text = " ".join((rec.get("event") or "").split()).lower()
    raw = f"{rec.get('source_sha256')}|{(rec.get('date') or '').strip()}|{text}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def events_naming(vault: Path, eid: str, other: str) -> dict[str, bool]:
    """`line_key` of every event naming `eid`, and whether it names `other` too. A merge keeps this
    for its undo: an event can name someone its own fact does not, when a vaguer restatement was
    folded into it (`apply_precision_matches`), so the facts alone can't give it back (D500)."""
    td = Path(vault) / ".watchdog" / "timeline"
    out: dict[str, bool] = {}
    for f in sorted(td.glob("*.ndjson")) if td.exists() else ():
        for line in _read_ndjson_lines(f):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ids = rec.get("entity_ids")
            if isinstance(ids, list) and eid in ids:
                out[line_key(rec)] = other in ids
    return out


def remap_entity_ids(vault: Path, mapping: dict[str, str], sha: str | None = None) -> int:
    """Rewrite entity ids in timeline NDJSON records through `mapping` (old id -> surviving id),
    deduplicating each record's `entity_ids`. With `sha`, only that document's raw files
    (`{date}_{sha[:7]}.ndjson`, records whose `source_sha256` is `sha`) are touched — the shape a
    pre-commit fold or merge needs, since timeline events are staged at extraction time and would
    otherwise keep naming an id that no longer exists (rendered as bare text in timeline.md).
    Without `sha`, every file is rewritten (a post-commit `merge-entities`). Returns the number of
    records changed."""
    td = vault / ".watchdog" / "timeline"
    if not mapping or not td.exists():
        return 0
    files = sorted(td.glob(f"*_{sha[:7]}.ndjson" if sha else "*.ndjson"))
    changed = 0
    for f in files:
        out_lines: list[str] = []
        touched = False
        for line in _read_ndjson_lines(f):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                out_lines.append(line)   # leave a malformed line untouched rather than drop it
                continue
            eids = rec.get("entity_ids")
            if (isinstance(eids, list) and any(e in mapping for e in eids)
                    and (sha is None or rec.get("source_sha256") == sha)):
                remapped: list[str] = []
                for eid in eids:
                    eid = mapping.get(eid, eid)
                    if eid not in remapped:
                        remapped.append(eid)
                rec["entity_ids"] = remapped
                touched = True
                changed += 1
            out_lines.append(json.dumps(rec, ensure_ascii=False))
        if touched:
            write_text_atomic(f, "\n".join(out_lines) + "\n", durable=False)
    return changed


def stage_timeline_events(vault: Path, extraction: dict) -> int:
    """Write raw per-date NDJSON timeline files from an extraction blob.

    Reads the dated facts on ``document.key_facts`` (#140): every key_fact carrying a ``date`` is a
    timeline event, with its ``entities`` tags supplying the contributing entity ids and its
    ``page`` the source page. Attaches the document sha, deduplicates within the document by (date,
    event text) while unioning entity ids, groups by date, and writes one raw
    ``.watchdog/timeline/{date}_{sha[:7]}.ndjson`` file per date. The ``timeline-collisions`` /
    ``rebuild-timeline`` flow consumes these; the unified renderer resolves ``source_sha256`` /
    ``page`` / ``entity_ids`` into document and entity attribution (#237).

    Returns the number of dates written.
    """
    doc = extraction.get("document") or {}
    sha = doc.get("sha256", "")
    if not sha:
        return 0

    # date -> dedup_key -> record
    by_date: dict[str, dict[str, dict]] = {}
    for fact in doc.get("key_facts", []):
        date = (fact.get("date") or "").strip()
        event_text = (fact.get("fact") or "").strip()
        if not date or not event_text:
            continue
        tags = list(dict.fromkeys(e for e in (fact.get("entities") or []) if e))
        key = _stage_dedup_key(date, event_text, event_end(fact))
        bucket = by_date.setdefault(date, {})
        if key in bucket:
            for eid in tags:
                if eid not in bucket[key]["entity_ids"]:
                    bucket[key]["entity_ids"].append(eid)
        else:
            bucket[key] = {
                "date": date,
                "event": event_text,
                "source_sha256": sha,
                "page": fact.get("page"),
                "entity_ids": list(tags),
                "basis": fact.get("basis", "stated"),
            }
            # A range's end, the printed wording, and whether the model settled the date (D330).
            for k in ("date_end", "date_text", "date_basis"):
                if fact.get(k):
                    bucket[key][k] = fact[k]

    if not by_date:
        return 0

    td = _timeline_dir(vault)
    td.mkdir(parents=True, exist_ok=True)
    short = sha[:7]
    for date, bucket in by_date.items():
        path = td / f"{date}_{short}.ndjson"
        lines = [json.dumps(rec, ensure_ascii=False) for rec in bucket.values()]
        write_text_atomic(path, "\n".join(lines) + "\n", durable=False)

    return len(by_date)


def restage_document(vault: Path, extraction: dict) -> int:
    """Stage a document's raw timeline files again from its extraction, after its dates changed
    before the commit (the date pass, D330): its earlier raw records are removed first, so an
    event whose date moved is not left behind under the old one. Returns the dates written."""
    sha = (extraction.get("document") or {}).get("sha256") or ""
    td = _timeline_dir(vault)
    if sha and td.exists():
        for f in td.glob(f"*_{sha[:7]}.ndjson"):
            keep = []
            for line in _read_ndjson_lines(f):
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    rec = None
                if not (isinstance(rec, dict) and rec.get("source_sha256") == sha):
                    keep.append(line)
            if keep:
                write_text_atomic(f, "\n".join(keep) + "\n", durable=False)
            else:
                f.unlink(missing_ok=True)
    return stage_timeline_events(vault, extraction)


def replace_document(vault: Path, extraction: dict, others: list[str], index) -> dict:
    """Make the timeline say what a document's new extraction says (Retry extraction, D451). Its new
    events are already staged in raw files; what is left is the deduplicated files' records of the
    earlier attempt. One the new extraction repeats stays, and its raw copy goes, so it is not
    compared with itself; any other is removed. `index` is an `entity_facts.FactIndex`. A removed record may have stood for the same event
    in another document, so events of `others` (committed shas) dated that day, or that month, that
    no file holds are staged again, for the next post-processing to deduplicate. Safe to repeat.
    Returns ``{"removed", "restaged"}``."""
    doc = extraction.get("document") or {}
    sha = doc.get("sha256") or ""
    td = _timeline_dir(vault)
    out = {"removed": 0, "restaged": 0}
    if not sha or not td.exists():
        return out

    def records(f: Path):
        for line in _read_ndjson_lines(f):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                rec = None
            yield line, rec if isinstance(rec, dict) else None

    def key(rec: dict) -> tuple:
        return event_key(rec.get("date"), rec.get("event"), event_end(rec))

    said = {event_key(f.get("date"), f.get("fact"), event_end(f))
            for f in doc.get("key_facts") or [] if isinstance(f, dict) and f.get("date")}
    kept: set[tuple] = set()
    dates: set[str] = set()
    for f in sorted(p for p in td.glob("*.ndjson") if "_" not in p.stem):
        lines, touched = [], False
        for line, rec in records(f):
            if rec is None or rec.get("source_sha256") != sha:
                lines.append(line)
            elif key(rec) in said:
                kept.add(key(rec))
                lines.append(line)
            else:
                touched = True
                out["removed"] += 1
                dates.add(rec.get("date") or "")
        if touched:
            _rewrite(f, lines)
    if kept:
        for f in sorted(td.glob(f"*_{sha[:7]}.ndjson")):
            rows = list(records(f))
            lines = [line for line, rec in rows
                     if rec is None or rec.get("source_sha256") != sha or key(rec) not in kept]
            if len(lines) != len(rows):
                _rewrite(f, lines)
    dates |= {d[:7] for d in dates}
    dates.discard("")
    if not dates:
        return out
    held = {(rec.get("source_sha256"), *key(rec)) for f in td.glob("*.ndjson")
            for _line, rec in records(f) if rec is not None}
    changes: dict[str, list[tuple]] = {}
    for other in others:
        for f in (index.document(other) or {}).get("facts") or []:
            text = (f.get("fact") or "").strip()
            if not text or f.get("date") not in dates:
                continue
            if (other, *event_key(f["date"], text, event_end(f))) in held:
                continue
            tags = [r for t in f.get("entities") or [] if isinstance(t, str)
                    for r in [index.resolve(other, t)] if r]
            changes.setdefault(other, []).append((None, {
                "date": f["date"], "event": text, "page": f.get("page"),
                "entity_ids": list(dict.fromkeys(tags)), "basis": f.get("basis") or "stated",
                **{k: f[k] for k in ("date_end", "date_text", "date_basis") if f.get(k)}}))
    out["restaged"] = sync_document_events(vault, changes)["added"]
    return out


def _rewrite(f: Path, lines: list[str]) -> None:
    """A timeline file with these lines, or no file when none is left."""
    if lines:
        write_text_atomic(f, "\n".join(lines) + "\n", durable=False)
    else:
        f.unlink(missing_ok=True)


def event_key(date: str, event: str, end: str = "") -> tuple[str, str, str]:
    """What makes two records of one document the same event: its date, its range end and its
    text, case folded (as `_stage_dedup_key`)."""
    return ((date or "").strip(), (end or "").strip(), (event or "").strip().lower())


def sync_document_events(vault: Path, changes: dict[str, list[tuple]]) -> dict:
    """Bring committed documents' timeline records in line with facts whose date, page or tags a
    migration changed (D336), in one pass over the timeline folder. `changes` maps a sha to
    ``(old key or None, new record or None)`` pairs: a record with the old key (in a canonical or
    a raw file) whose key is unchanged is updated in place (page, entity ids, date wording), so it
    keeps its place in the deduplicated timeline; one whose key changed is removed, and the new
    record is added to the document's raw file for its date, which the next post-processing
    deduplicates like any other (until then `rebuild_timeline` shows it, D260). Returns
    ``{"updated", "removed", "added"}``."""
    td = _timeline_dir(vault)
    out = {"updated": 0, "removed": 0, "added": 0}
    if not changes:
        return out
    by_old: dict[tuple, dict] = {}
    for sha, pairs in changes.items():
        for old, new in pairs:
            if old is not None:
                by_old[(sha, *old)] = new
    placed: set[tuple] = set()
    if td.exists() and by_old:
        for f in sorted(td.glob("*.ndjson")):
            lines, touched = [], False
            for line in _read_ndjson_lines(f):
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    lines.append(line)
                    continue
                sha = rec.get("source_sha256") if isinstance(rec, dict) else None
                k = (sha, *event_key(rec.get("date"), rec.get("event"), event_end(rec))) if sha else None
                if k is None or k not in by_old:
                    lines.append(line)
                    continue
                new = by_old[k]
                touched = True
                if new is not None and (sha, *event_key(new["date"], new["event"], event_end(new))) == k:
                    rec.update({key: new[key] for key in ("page", "entity_ids", "basis") if key in new})
                    for key in ("date_end", "date_text", "date_basis"):
                        if new.get(key):
                            rec[key] = new[key]
                        else:
                            rec.pop(key, None)
                    lines.append(json.dumps(rec, ensure_ascii=False))
                    placed.add(k)
                    out["updated"] += 1
                else:
                    out["removed"] += 1
            if touched:
                if lines:
                    write_text_atomic(f, "\n".join(lines) + "\n", durable=False)
                else:
                    f.unlink(missing_ok=True)
    for sha, pairs in changes.items():
        for _old, new in pairs:
            if new is None:
                continue
            k = (sha, *event_key(new["date"], new["event"], event_end(new)))
            if k in placed:
                continue
            td.mkdir(parents=True, exist_ok=True)
            raw = td / f"{new['date']}_{sha[:7]}.ndjson"
            existing = _read_ndjson_lines(raw) if raw.exists() else []
            have = set()
            for line in existing:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                have.add((r.get("source_sha256"), *event_key(r.get("date"), r.get("event"), event_end(r))))
            if k not in have:
                existing.append(json.dumps({**new, "source_sha256": sha}, ensure_ascii=False))
                write_text_atomic(raw, "\n".join(existing) + "\n", durable=False)
                out["added"] += 1
            placed.add(k)
    return out


def collisions(vault: Path) -> list[dict]:
    """Promote no-canonical dates to canonical; return the remaining collisions.

    For a date with a single raw file and no canonical: promote it — write the canonical, then
    delete the raw (consumed, not retained — otherwise the next ingest re-reports the date as a
    collision against its own already-promoted raw). For a date that already had a canonical:
    return ``{date, canonical, raw}`` for semantic dedup by the caller, which deletes those raws
    only after a *successful* dedup write.

    A date with **several** raw files and no canonical — two or more documents of one batch
    dating events to the same day — is a collision too (#696). Merging them straight into a
    canonical, as this used to, kept every cross-document restatement within a batch, so one large
    first ingest built a timeline full of duplicates the dedup call never saw. The first raw (in
    sorted order) is promoted to the canonical and the rest are returned as its collision, so they
    take exactly the cross-batch path: deduped on success, left in place for a retry on failure.
    """
    td = _timeline_dir(vault)
    if not td.exists():
        td.mkdir(parents=True, exist_ok=True)
        return []

    groups = _group_files(td)
    result = []
    for date, g in sorted(groups.items()):
        raw_files = sorted(g["raw"])
        if not raw_files:
            continue
        if g["canonical"] is None:
            first, others = raw_files[0], raw_files[1:]
            canonical = td / f"{date}.ndjson"
            write_text_atomic(canonical, "\n".join(_read_ndjson_lines(first)) + "\n", durable=False)
            # Consume the promoted raw so a later ingest doesn't re-litigate this date as a
            # phantom collision (canonical vs. its own already-promoted raw).
            first.unlink()
            if others:
                result.append({
                    "date": date,
                    "canonical": canonical.relative_to(vault).as_posix(),
                    "raw": [rf.relative_to(vault).as_posix() for rf in others],
                })
        else:
            result.append({
                "date": date,
                "canonical": g["canonical"].relative_to(vault).as_posix(),
                "raw": [rf.relative_to(vault).as_posix() for rf in raw_files],
            })
    return result


def missing_ranges(vault: Path, candidates: list[tuple[str, dict]]) -> dict[str, list[dict]]:
    """Of the ``(sha, record)`` date ranges in committed documents' facts, those the timeline has
    lost, by sha (D443). A range counts as lost only when no record with the same two ends is left
    in any timeline file: one that was deduplicated into another document's leaves that behind."""
    td = _timeline_dir(vault)
    present: set[tuple[str, str]] = set()
    if td.exists():
        for f in td.glob("*.ndjson"):
            for line in _read_ndjson_lines(f):
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict) and event_end(rec):
                    present.add(((rec.get("date") or "").strip(), event_end(rec)))
    out: dict[str, list[dict]] = {}
    for sha, rec in candidates:
        if event_end(rec) and (rec["date"], event_end(rec)) not in present:
            out.setdefault(sha, []).append(rec)
    return out


def _valid_index(i, n: int) -> bool:
    return isinstance(i, int) and not isinstance(i, bool) and 0 <= i < n


def _precision_lines(path: Path) -> list[tuple[str, dict | None]]:
    """A canonical file's lines, each with its record when cross-precision reconciliation compares
    it, else None: a range is neither a coarse restatement of one day nor a day of one (D330), and
    a malformed line is left alone."""
    out: list[tuple[str, dict | None]] = []
    for line in _read_ndjson_lines(path):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            rec = None
        out.append((line, rec if isinstance(rec, dict) and not event_end(rec) else None))
    return out


def month_precision_groups(vault: Path) -> list[dict]:
    """Find months holding both a month-precision (``YYYY-MM``) event and day-precision
    (``YYYY-MM-DD``) events — the only shape where a coarse date could restate a precise one
    (#239, D63). Date-keyed bucketing never hands these two precisions to the same dedup call, so a
    coarse restatement and the specific day it refines survive as separate lines with un-unioned
    attribution. Returns one group per such month: ``{"month", "coarse": [...], "precise": [...]}``,
    events read from the canonical NDJSON only. Year-precision (``YYYY``) events are deliberately
    excluded — a bare year spans too many days to match a specific occurrence safely."""
    td = _timeline_dir(vault)
    if not td.exists():
        return []
    by_month: dict[str, dict[str, list]] = {}
    for cf in sorted(f for f in td.glob("*.ndjson") if "_" not in f.stem):
        date = cf.stem
        if len(date) == 7:      # YYYY-MM
            bucket, month = "coarse", date
        elif len(date) == 10:   # YYYY-MM-DD
            bucket, month = "precise", date[:7]
        else:
            continue            # YYYY or unparseable — no month-level reconciliation
        recs = [rec for _line, rec in _precision_lines(cf) if rec is not None]
        by_month.setdefault(month, {"coarse": [], "precise": []})[bucket].extend(recs)
    return [
        {"month": m, "coarse": g["coarse"], "precise": g["precise"]}
        for m, g in sorted(by_month.items())
        if g["coarse"] and g["precise"]
    ]


def apply_precision_matches(vault: Path, group: dict, matches: list[dict]) -> int:
    """Fold a month's matched coarse events into the specific day each one restates (#239, D63).

    Each ``{"coarse": i, "precise": j}`` unions ``coarse[i]``'s ``entity_ids`` onto ``precise[j]``
    and drops ``coarse[i]``. Rewrites the affected canonical NDJSON — the month file with its
    survivors (deleted when it empties), each touched day file with the grown attribution. Lines the
    comparison left out (date ranges, D443) are written back as they stood. Ignores
    out-of-range or repeat coarse indices (each coarse event folds at most once). A precise event is
    never dropped and two precise events never collapse into each other — the pass can only ever
    remove a coarse restatement. Returns the number of coarse events folded."""
    coarse, precise = group["coarse"], group["precise"]
    nc, npr = len(coarse), len(precise)
    folded: set[int] = set()
    grown: set[int] = set()
    for m in matches:
        if not isinstance(m, dict):
            continue
        ci, pj = m.get("coarse"), m.get("precise")
        if not (_valid_index(ci, nc) and _valid_index(pj, npr)) or ci in folded:
            continue
        eids = precise[pj].get("entity_ids") or []
        for eid in coarse[ci].get("entity_ids", []):
            if eid not in eids:
                eids.append(eid)
        precise[pj]["entity_ids"] = eids
        folded.add(ci)
        grown.add(pj)

    if not folded:
        return 0

    td = _timeline_dir(vault)
    coarse_path = td / f"{group['month']}.ndjson"
    kept, i = [], 0
    for line, rec in _precision_lines(coarse_path):
        if rec is not None:
            i += 1
            if i - 1 in folded:
                continue
        kept.append(line)
    if kept:
        write_text_atomic(coarse_path, "\n".join(kept) + "\n", durable=False)
    else:
        coarse_path.unlink(missing_ok=True)

    # The day files in the order `month_precision_groups` read them, so `j` is the same index.
    j = 0
    for path in sorted(f for f in td.glob(f"{group['month']}-*.ndjson") if "_" not in f.stem):
        lines, touched = [], False
        for line, rec in _precision_lines(path):
            if rec is not None:
                if j in grown:
                    line, touched = json.dumps(precise[j], ensure_ascii=False), True
                j += 1
            lines.append(line)
        if touched:
            write_text_atomic(path, "\n".join(lines) + "\n", durable=False)
    return len(folded)


# Prepended to every rendered timeline.md. The file is fully regenerated from the canonical
# .watchdog/timeline/ NDJSON on each rebuild, so hand edits are silently lost — say so up top.
_TIMELINE_HEADER = (
    "# Timeline\n\n"
    "*Auto-generated from `.watchdog/timeline/`. Do not edit by hand — this file is "
    "overwritten the next time documents are added.*\n\n"
)


def _write_timeline_md(vault: Path, content: str) -> None:
    write_text_atomic(vault / "timeline.md", content, durable=False)
    try:
        from watchdog.pipeline.fulltext import add_note as fts_add_note
        fts_add_note(vault, "timeline", "timeline", "Timeline", content)
    except Exception as e:
        print(f"  Warning: full-text index update failed for timeline: {e}", file=sys.stderr)


def _load_registry(path: Path) -> dict:
    return _read_json_or(path, {})


def event_disputed(ev: dict, index) -> bool:
    """True when the reporter has marked the fact behind timeline event `ev` Disputed (D285: a
    disputed fact is shown, labelled, wherever a fact is shown). `index` is an
    `entity_facts.FactIndex`; an event whose fact can no longer be found is not labelled."""
    from watchdog.pipeline.citations import is_disputed
    if index is None:
        return False
    return is_disputed(index.matching(ev.get("source_sha256") or "", ev.get("event") or "",
                                      ev.get("page")))


DISPUTED_LABEL = " · ✗ disputed"       # the label entity notes put on a disputed fact's line


def _render_event_line(ev: dict, docs_reg: dict, manifest: dict, index=None) -> str:
    """Render one canonical NDJSON record as a timeline bullet with entity and
    document attribution — the same shape write_vault's entity-note timeline uses,
    extended to link *every* entity a cross-document-deduped event concerns (#237). With a
    `FactIndex`, an event whose fact the reporter disputes ends in the "disputed" label."""
    from watchdog.pipeline import dates
    from watchdog.pipeline.write_vault import _defang, _page_link

    rendered_date = dates.render_span(ev.get("date", ""), event_end(ev))
    basis_note = " *(inferred)*" if ev.get("basis") == "inferred" else ""
    basis_note += dates.inferred_note(ev)
    if event_disputed(ev, index):
        basis_note += DISPUTED_LABEL

    # Entity links: resolve each tagged id against the manifest (id → name, note_path).
    # An id missing from the manifest (e.g. a stale record) falls back to bare text.
    links: list[str] = []
    for eid in ev.get("entity_ids", []):
        entry = manifest.get(eid)
        if entry and entry.get("note_path") and entry.get("name"):
            links.append(f"[[{entry['note_path']}|{entry['name']}]]")
        elif eid:
            links.append(eid)
    entity_part = f" — {', '.join(links)}" if links else ""

    doc_entry = docs_reg.get(ev.get("source_sha256", ""), {})
    doc_note = doc_entry.get("document_note", "")
    doc_title = doc_entry.get("title") or doc_entry.get("filename", "")
    if doc_note and doc_title:
        pg = _page_link(doc_entry.get("morgue_path", ""), ev.get("page"))
        page_part = f", {pg}" if pg else ""
        source_part = f" — *[[{doc_note}|{doc_title}]]{page_part}*"
    else:
        source_part = ""

    return f"- **{rendered_date}**{entity_part} — {_defang(ev.get('event', ''))}{source_part}{basis_note}"


def rebuild_timeline(vault: Path, quiet: bool = False) -> tuple[int, int]:
    """Read all canonical {date}.ndjson files, plus committed documents' raw files a failed dedup
    left behind, and render timeline.md.

    The single global-timeline renderer (#237): reads the cross-document-deduped canonical
    NDJSON and resolves each record's ``source_sha256`` / ``page`` / ``entity_ids`` into
    document links and entity links, grouped by year. Every command that touches the vault
    (``ingest``, ``merge-entities``, a session's entity refresh, standalone `the timeline rebuild`)
    renders through here, so ``timeline.md``'s shape no longer depends on which ran last.

    Returns (date_count, event_count) so callers can report progress.
    """
    from watchdog.pipeline.write_vault import _date_sort_key

    td = _timeline_dir(vault)
    registry_dir = vault / ".watchdog" / "registry"
    docs_reg = _load_registry(registry_dir / "documents.json")
    manifest = _load_registry(registry_dir / "manifest.json")

    # Canonical files only: no underscore in stem
    canonical_files = sorted(
        f for f in td.glob("*.ndjson") if "_" not in f.stem
    ) if td.exists() else []

    events: list[dict] = []
    for cf in canonical_files:
        for line in _read_ndjson_lines(cf):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    # Raw per-document files a failed dedup left behind (D260). Without them, a date whose
    # collision couldn't be resolved this run showed only the one document that was promoted, and
    # the timeline rebuild couldn't bring the rest back. Only committed documents' raws are shown —
    # raws are staged at extraction, before the commit (I7) — and an event already in the canonical
    # file isn't repeated. A committed document that a forced run has re-extracted is staged, not
    # committed, until `bark`: its queue file is waiting and its per-run result was written after
    # it. A queue file alone isn't enough — a forced run writes it before extracting, and a
    # result can outlive an earlier run whose briefing failed — and a run that never happens must
    # not hide the document's events. Until the next successful dedup a date may show
    # near-duplicate lines.
    queue_dir, tmp_dir = vault / ".watchdog" / "queue", vault / ".watchdog" / "tmp"

    def _re_extracted(sha: str) -> bool:
        try:
            return ((tmp_dir / f"result_{sha}.json").stat().st_mtime
                    >= (queue_dir / f"{sha}.json").stat().st_mtime)
        except OSError:
            return False

    committed = {sha for sha in docs_reg if not _re_extracted(sha)}
    seen = {(e.get("date"), event_end(e), e.get("event"), e.get("source_sha256")) for e in events}
    raw_files = sorted(f for f in td.glob("*_*.ndjson")) if td.exists() else []
    for rf in raw_files:
        for line in _read_ndjson_lines(rf):
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("source_sha256") not in committed:
                continue
            key = (ev.get("date"), event_end(ev), ev.get("event"), ev.get("source_sha256"))
            if key not in seen:
                seen.add(key)
                events.append(ev)

    if not events:
        _write_timeline_md(vault, _TIMELINE_HEADER + "*No events yet.*\n")
        if not quiet:
            print("timeline.md written — no events yet")
        return (0, 0)

    events.sort(key=lambda e: _date_sort_key(e.get("date", "")))
    from watchdog.pipeline.entity_facts import FactIndex
    index = FactIndex(vault, documents=docs_reg)
    lines_by_year: dict[str, list[str]] = {}
    for ev in events:
        date_str = ev.get("date", "")
        year = date_str[:4] if date_str else "Unknown"
        lines_by_year.setdefault(year, []).append(_render_event_line(ev, docs_reg, manifest, index))

    sections = [f"## {year}\n" + "\n".join(lines_by_year[year]) for year in sorted(lines_by_year)]
    content = _TIMELINE_HEADER + "\n\n".join(sections) + "\n"
    _write_timeline_md(vault, content)
    if not quiet:
        print(f"timeline.md rebuilt — {len(canonical_files)} date(s), "
              f"{len(events)} event(s)")
    return (len(canonical_files), len(events))
