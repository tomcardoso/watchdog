#!/usr/bin/env python3
"""Build the entity-synthesis bundle and apply the synthesized prose (D26, D129, D238, D280).

Gathers the entities touched this batch that matter to the investigation (`chosen`, D511) and
hands the model each entity's FACTS — read from the stored extractions (`entity_facts`), each with
its D271 id as a short citation, date, document, page and warnings — not its earlier prose. A large
entity's facts are cut to a budget (this batch's facts, the reporter's verified ones, then the most
recent), and the bundle says so. Facts the reporter marked Disputed are shown, labelled. `apply_bundle`
stores the returned prose in the registry (`synthesis`) with what it was written from, and
re-renders the note. `write_one` writes a single summary the reporter asked for. Library functions
only, called from `orchestrate` and `watchdog/ops`."""

import json
import math
import re
import sys
from pathlib import Path

from watchdog.pipeline import entity_facts
from watchdog.pipeline.finalize_entity import apply_one
from watchdog.pipeline.write_vault import (
    _write_json_atomic,
    _defang,
    _figure_verification_note,
    _update_manifest,
)

# A synthesis call sees at most this many of an entity's facts, and at most this many characters of
# them, so a hub entity named in hundreds of documents stays one bounded call (D280).
FACT_MAX = 120
FACT_BUDGET_CHARS = 24_000
_ROLE_MAX = 15

# Who gets a summary without being asked (D511). At most this many a run, apart from summaries a
# merge or an undo left wrong; the rest are written when the reporter asks for one.
AUTO_MAX = 25
_HUB_TYPES = frozenset({"person", "organization", "public-body"})
_HUB_DOCS, _HUB_SHARE = 4, 0.1

BUSY = "Watchdog is adding documents to this investigation. Write the summary when that has finished."


def fact_flags(f: dict) -> list[str]:
    """The warnings and the reporter's mark a model is shown beside a fact: `inferred`, a figure
    warning, `verified`, `the reporter could not verify this`, `disputed by the reporter`."""
    flags = []
    if f.get("basis") == "inferred":
        flags.append("inferred")
    figure = _figure_verification_note(f).strip().removeprefix("*(").removesuffix(")*")
    if figure:
        flags.append(figure)
    status = (f.get("mark") or {}).get("status")
    if status == "verified":
        flags.append("verified")
    elif status == "unverifiable":
        flags.append("the reporter could not verify this")
    elif status == "disputed":
        flags.append("disputed by the reporter")
    return flags


def _fact_line(f: dict, ref: str, new: bool) -> str:
    bits = [f"[{ref}]"]
    if f.get("date"):
        bits.append(f"({f['date']})")
    bits.append(_defang(f.get("fact") or ""))
    src = _defang(f.get("title") or "")
    # What kind of document it is says how far to trust it: a statement of claim is one side's word.
    kind = _defang(f.get("document_type") or "")
    if kind and kind.casefold() not in src.casefold():
        src += f" ({kind})"
    if f.get("doc_date"):
        src += f", {f['doc_date']}"
    if f.get("page"):
        src += f", p. {f['page']}"
    bits.append(f"— {src}")
    flags = fact_flags(f)
    if new:
        flags.append("new")
    if flags:
        bits.append("[" + "; ".join(flags) + "]")
    return " ".join(bits)


def select_facts(facts: list[dict], batch: set[str], max_facts: int | None = None,
                 budget: int | None = None) -> list[dict]:
    """The facts one synthesis call is shown, in date order: all of them when they fit; else this
    batch's facts first, then the reporter's verified ones, then the most recent, until `max_facts`
    or `budget` characters is reached. Disputed facts are shown, labelled (the owner's call: a
    disputed fact stays visible everywhere, marked as disputed)."""
    max_facts = FACT_MAX if max_facts is None else max_facts
    budget = FACT_BUDGET_CHARS if budget is None else budget
    usable = list(facts)
    if len(usable) <= max_facts and sum(len(f.get("fact") or "") + 60 for f in usable) <= budget:
        return entity_facts.chronological(usable)
    recent_first = list(reversed(entity_facts.chronological(usable)))

    def rank(f):
        return (f["sha"] not in batch, (f.get("mark") or {}).get("status") != "verified")
    chosen, size = [], 0
    for f in sorted(recent_first, key=rank):     # stable: recency breaks ties within a rank
        cost = len(f.get("fact") or "") + 60
        if len(chosen) >= max_facts or (chosen and size + cost > budget):
            break
        chosen.append(f)
        size += cost
    return entity_facts.chronological(chosen)


def _touched(vault_path: Path, shas, index: entity_facts.FactIndex) -> dict[str, set[str]]:
    """The entities the staged extractions of `shas` name, each with the documents naming it."""
    touched: dict[str, set[str]] = {}
    for sha in sorted(shas):
        try:
            artifact = json.loads((vault_path / ".watchdog" / "extracted" / f"{sha}.json")
                                  .read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for incoming in artifact.get("entities") or []:
            eid = incoming.get("id")
            if eid:
                touched.setdefault(index.resolve(sha, eid) or eid, set()).add(sha)
    return touched


def chosen(vault_path: Path, candidates, index: entity_facts.FactIndex, brief: str | None) -> list[str]:
    """Which of `candidates` get a summary without being asked, the most wanted first (D511): a
    record whose summary a merge or an undo left wrong, always; then, up to `AUTO_MAX`, one whose
    summary the reporter asked for or had Claude write, one the context names or the watchlist
    matches, one that a document is mainly about, and a person or body named in many of the
    documents. Except for the first two, only where two documents or more name it: what one document
    says of someone is in that document's own summary."""
    from watchdog.pipeline import watchlist
    from watchdog.triage import graph_inputs
    # An entity the reporter removed from the views counts as any other: it changes no model input (I17).
    names, _degree, subjects = graph_inputs(index.entities, index.documents, frozenset())
    terms = [t["regex"] for t in watchlist.load_terms(vault_path)]
    context = " ".join(re.sub(r"<!--.*?-->", " ", brief or "", flags=re.S).casefold().split())
    many = max(_HUB_DOCS, math.ceil(_HUB_SHARE * len(index.documents)))

    def in_context(name: str) -> bool:
        words = " ".join(name.casefold().split())
        return len(words) > 3 and re.search(rf"(?<!\w){re.escape(words)}(?!\w)", context) is not None

    fix, ranked = [], []
    for eid in sorted(candidates):
        rec = index.entities.get(eid) or {}
        if not rec.get("note_path"):
            continue
        summary = rec.get("synthesis") or {}
        documents = len(rec.get("appears_in") or [])
        if summary.get("stale"):
            fix.append(eid)
        elif summary.get("requested") or summary.get("by") == "session":
            ranked.append((0, -documents, eid))
        elif documents < 2:
            continue
        elif any(in_context(n) or any(t.search(n) for t in terms) for n in names.get(eid) or []):
            ranked.append((1, -documents, eid))
        elif subjects.get(eid):
            ranked.append((2, -documents, eid))
        elif documents >= many and rec.get("type") in _HUB_TYPES:
            ranked.append((3, -documents, eid))
    return fix + [eid for *_, eid in sorted(ranked)[:AUTO_MAX]]


def build_bundle(vault_path: Path, shas: list[str], only: list[str] | None = None) -> dict:
    """The facts of the entities to summarize, as one synthesis bundle (#140, D280): of those named
    in one of `shas`, the ones that matter (`chosen`), or exactly the entities `only` names.

    ``shas`` is deliberately the current batch's result shas, not ``_pending_commits(vault)``:
    on a resume (synthesis rate-limited after commit already landed), the docs are already in
    the registry, so `_pending_commits` is empty, but the batch's ``result_*.json`` files persist
    and a re-run must still re-synthesize them.

    Returns ``{"entities": [...], "meta": {id: {...}}}``: the first is what the model sees, the
    second what `apply_bundle` stores beside the prose (counts and the citation map)."""
    from watchdog.pipeline.orchestrate import _read_brief
    index = entity_facts.FactIndex(vault_path)
    batch = set(shas)
    if only is None:
        # A summary written before a merge into its record, or the undo of one, is out of date and
        # says so in its note; it is rewritten at the next run whether or not the batch names it.
        stale = {eid for eid, rec in index.entities.items()
                 if isinstance(rec, dict) and (rec.get("synthesis") or {}).get("stale")} if shas else set()
        only = chosen(vault_path, set(_touched(vault_path, shas, index)) | stale, index, _read_brief(vault_path))

    entities, meta = [], {}
    for eid in sorted(only):
        rec = index.entities.get(eid) or {}
        facts = index.facts_for(eid)
        shown = select_facts(facts, batch)
        disputed = sum(1 for f in facts if (f.get("mark") or {}).get("status") == "disputed")
        refs = entity_facts.short_refs(shown)
        usable = len(facts)
        if len(shown) < usable:
            selection = (f"{len(shown)} of the entity's {usable} facts are shown: this batch's, the "
                         f"reporter's verified ones, then the most recent. {usable - len(shown)} "
                         "older facts are not shown.")
        else:
            selection = "All of the entity's facts are shown."
        roles = [f"{r.get('relationship', '')} {r.get('target_name', '')}".strip()
                 for r in rec.get("roles") or [] if not r.get("is_reverse")][:_ROLE_MAX]
        entities.append({
            "entity_id": eid, "name": rec.get("name", ""), "type": rec.get("type", ""),
            "aliases": (rec.get("aliases") or [])[:10],
            "documents": len(rec.get("appears_in") or []),
            "selection": selection,
            "roles": roles,
            "facts": [_fact_line(f, refs[f["id"]], f["sha"] in batch) for f in shown],
        })
        meta[eid] = {"facts_total": len(facts), "facts_shown": len(shown),
                     "disputed": disputed, "documents": sorted(rec.get("appears_in") or []),
                     "fact_refs": {refs[f["id"]]: f["id"] for f in shown}}

    entities.sort(key=lambda e: e["name"].lower())
    return {"entities": entities, "meta": meta}


def _apply_bundle_unlocked(result_path: Path, vault_path: Path, meta: dict | None = None) -> dict:
    """Store synthesized prose from the model's result JSON and re-render each note.

    Validates conservatively: unknown entity ids and entries with an empty summary are skipped
    (the entity keeps the synthesis it had). `meta` (from `build_bundle`) is stored beside each
    summary; an item's `model` names the model that wrote it. Writes entities.json + manifest
    once after all entities are applied. Citations are stored as the model wrote them, with the
    map from each short id to its D271 id; checking and linking them is a later step."""
    result = json.loads(result_path.read_text(encoding="utf-8"))
    syntheses = result.get("entity_syntheses", [])

    registry_dir   = vault_path / ".watchdog" / "registry"
    entities_path  = registry_dir / "entities.json"
    documents_path = registry_dir / "documents.json"
    if not entities_path.exists():
        sys.exit("Error: entities.json not found — is this a Watchdog vault?")

    entities_reg  = json.loads(entities_path.read_text())
    documents_reg = json.loads(documents_path.read_text()) if documents_path.exists() else {}

    applied, skipped = [], []
    for item in syntheses:
        eid = item.get("entity_id")
        summary = (item.get("summary") or "").strip()
        if not eid or not summary:
            skipped.append(eid or "<missing id>")
            continue
        analysis = (item.get("analysis") or "").strip()
        info = {**((meta or {}).get(eid) or {}), "by": "model", "model": item.get("model")}
        mixed = item.get("mixed")
        if isinstance(mixed, str) and mixed.strip():
            info["mixed"] = mixed.strip()       # listed in Review → Merges (D496)
        if apply_one(eid, summary, analysis, vault_path, entities_reg, documents_reg, meta=info):
            applied.append(eid)
        else:
            skipped.append(eid)

    if applied:
        _write_json_atomic(entities_path, entities_reg)
        _update_manifest(vault_path, entities_reg)

    return {"applied": applied, "skipped": skipped}


def apply_bundle(result_path: Path, vault_path: Path, meta: dict | None = None) -> dict:
    """`_apply_bundle_unlocked` under the registry lock every registry writer takes (D258). It can run
    from a Claude Code session or a second terminal while post-processing (`bark`) commits, and an
    unlocked read-modify-write here could write back a stale `entities.json` over that commit."""
    from watchdog.pipeline.write_vault import _registry_lock
    registry_dir = Path(vault_path) / ".watchdog" / "registry"
    if not registry_dir.is_dir():
        return _apply_bundle_unlocked(result_path, vault_path, meta)
    with _registry_lock(registry_dir):
        return _apply_bundle_unlocked(result_path, vault_path, meta)


def mark_behind(vault_path: Path, shas) -> set[str]:
    """Note, on every summary this batch's documents bear on and that was not written again, which
    of those documents it leaves out (`synthesis.behind`), so the entity says so. Returns the ids
    marked. Writing the summary again drops the mark."""
    from watchdog.pipeline import entity_notes
    from watchdog.pipeline.write_vault import _registry_lock
    registry = Path(vault_path) / ".watchdog" / "registry"
    marked = set()
    with _registry_lock(registry):
        index = entity_facts.FactIndex(vault_path)
        for eid, named in _touched(Path(vault_path), shas, index).items():
            summary = (index.entities.get(eid) or {}).get("synthesis")
            if not isinstance(summary, dict) or not (summary.get("summary") or "").strip():
                continue
            left_out = named - set(summary.get("documents") or []) - set(summary.get("behind") or [])
            if left_out:
                summary["behind"] = sorted(set(summary.get("behind") or []) | left_out)
                marked.add(eid)
        if marked:
            _write_json_atomic(registry / "entities.json", index.entities)
    entity_notes.refresh(vault_path, marked)
    return marked


def est_tokens(vault_path: Path, eid: str) -> int:
    """chars/4 of the prompt that would write `eid`'s summary now."""
    from watchdog.pipeline import prompts
    entities = build_bundle(vault_path, [], [eid])["entities"]
    return len(prompts.build_synthesis_prompt({"entities": entities})) // 4


def write_one(vault_path: Path, eid: str, *, say=print, **stage) -> dict:
    """Write one entity's summary from its facts because the reporter asked (`on_request.run`, which
    `stage` is passed to), and keep it up to date from then on. Returns `{"entity", "written",
    "error", "spending_limit"}`. Raises LookupError for an entity that isn't there or has no facts,
    and `on_request.Busy` when a run holds the investigation."""
    from watchdog.pipeline import on_request, orchestrate, prompts, schemas
    vault_path = Path(vault_path)
    name = (entity_facts.FactIndex(vault_path).entities.get(eid) or {}).get("name") or eid

    async def work(backend, model, effort):
        bundle = build_bundle(vault_path, [], [eid])
        if not bundle["entities"] or not bundle["entities"][0]["facts"]:
            raise LookupError(f"There are no facts about {name} to write from.")
        say(f"Writing a summary of {name}…")
        r = await orchestrate._call_model(
            task="entity-synthesis", model=model, backend=backend, schema=schemas.SYNTHESIS,
            prompt=prompts.build_synthesis_prompt({"entities": bundle["entities"]}), effort=effort,
            detail=name, vault=vault_path)
        path = vault_path / ".watchdog" / "tmp" / "synthesis-result.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"entity_syntheses": [
            {**item, "model": r.model} for item in r.parsed.get("entity_syntheses") or []
            if isinstance(item, dict) and item.get("entity_id") == eid]}, ensure_ascii=False), encoding="utf-8")
        meta = {eid: {**bundle["meta"][eid], "requested": True}}
        return bool(apply_bundle(path, vault_path, meta=meta)["applied"])

    out = on_request.run(vault_path, label="write-summary", stage="synthesis", busy=BUSY,
                         cause={"kind": "summary", "name": name}, work=work, **stage)
    return {"entity": eid, "written": bool(out.pop("result")), **out}
