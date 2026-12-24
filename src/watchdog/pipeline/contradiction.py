"""Promote a surface-found contradiction candidate into an entity note (#312).

`/watchdog-surface` reports cross-document contradictions as labelled *candidates* in its
report rather than writing `[!contradiction]` callouts into entity notes — those notes are
pipeline-owned, and a hand-inserted callout bypasses both extraction-time verification and the
resolutions layer (D81). That left no sanctioned way to get a *verified* candidate into the
note. This is the escape hatch D81's tradeoff note anticipated: a small deterministic writer
that emits the callout in the exact format extraction produces, through the pipeline's own
note builder, into the entity's ``## Contradictions`` section — so the journalist stays the
gate (they run the command) but the pipeline stays the sole writer of the note.

No model calls. Run from inside the vault it mutates, the same convention
`the `merge-entities` operation` / `marking an item handled in Review` use.
"""

import json
from pathlib import Path

from watchdog.pipeline import resolutions
from watchdog.pipeline.json_io import _read_json, _read_json_or
from watchdog.pipeline.write_vault import (
    _write_json_atomic,
    _defang,
    _today,
    _update_manifest,
)


def _cite(value: str, slug: str, title: str, page, block: str | None = None) -> str:
    """One callout line: ``> - **<value>** — [[documents/<slug>|<title>]], p. <n>``.

    The document title is registry-sourced, so it is defanged before interpolation into the
    wikilink display text (as every note renderer does, #305); ``value`` is journalist-typed
    and left as given. The page suffix is omitted when no page was supplied. With `block` (the
    fact's block id, D283) the link goes to that fact's line in the document note."""
    frag = f"#^{block}" if block else ""
    cite = f"[[documents/{slug}{frag}|{_defang(title)}]]"
    if page is not None:
        cite += f", p. {page}"
    return f"> - **{value}** — {cite}"


def build_callout(label, a_value, a_slug, a_title, a_page, b_value, b_slug, b_title, b_page,
                  a_block: str | None = None, b_block: str | None = None) -> str:
    """Assemble a ``[!contradiction]`` callout block in the exact shape extraction emits
    (see ``extract_instructions.md``)."""
    return (
        f"> [!contradiction] {label}\n"
        f"{_cite(a_value, a_slug, a_title, a_page, a_block)}\n"
        f"{_cite(b_value, b_slug, b_title, b_page, b_block)}"
    )


def fact_block(vault: Path, documents_reg: dict, slug: str, ref) -> tuple[str | None, int | None]:
    """The block id and page of the fact a short ref (`f:3a9c`) names within the document `slug`,
    or (None, None) when it names no single fact there (D283). Matching within the named document
    keeps a ref from ever landing on another document's fact."""
    if not ref or not isinstance(ref, str):
        return None, None
    from watchdog.pipeline import citations, entity_facts
    sha = next((s for s, d in documents_reg.items() if isinstance(d, dict)
                and d.get("document_note") == f"documents/{slug}"), None)
    if not sha:
        return None, None
    fact = citations.match_short(ref, entity_facts.FactIndex(vault, {}, documents_reg, marks={})
                                 .document_facts(sha))
    return (citations.block_id(fact["id"]), fact.get("page")) if fact else (None, None)


def _doc_index(documents_reg: dict) -> dict:
    """Map each document's slug (the segment after ``documents/`` in its note link) to its
    registry entry, so a ``--a-doc``/``--b-doc`` slug can be validated and its title resolved."""
    index: dict[str, dict] = {}
    for entry in documents_reg.values():
        note = entry.get("document_note")  # "documents/<slug>"
        if note:
            index[note.split("/")[-1]] = entry
    return index


def _resolve_doc(doc_index: dict, doc_arg: str) -> tuple[str, dict]:
    """Resolve a user-supplied document reference (bare slug or ``documents/<slug>``) to its
    (slug, entry). Raises ValueError if no document with that slug exists in the vault."""
    slug = doc_arg.strip()
    if slug.startswith("documents/"):
        slug = slug[len("documents/"):]
    entry = doc_index.get(slug)
    if entry is None:
        raise ValueError(f"document '{doc_arg}' not found — no document with slug '{slug}' in the vault")
    return slug, entry


def _run_unlocked(vault: Path, entity_id: str, label: str,
                  a_value: str, a_doc: str, a_page,
                  b_value: str, b_doc: str, b_page,
                  a_fact: str | None = None, b_fact: str | None = None) -> dict:
    """Write a verified contradiction callout into an entity's note and registry ledger.

    Validates that the entity id and both document slugs exist, builds the callout, folds it
    into the entity's registry ``contradictions`` list (deduped), and re-renders the note with
    the resolved-contradiction overlay applied — exactly as the ingest writer does. Returns a
    result dict with ``added`` (False if the callout was already present), the callout's
    resolution ``rid``, the entity name, and the note path. Raises ValueError on bad input.
    """
    from watchdog.pipeline.inline_text import require_single_line
    for value, what in ((label, "The label"), (a_value, "The first value"), (b_value, "The second value"),
                        (a_doc, "The first document"), (b_doc, "The second document"),
                        (a_fact, "The first fact"), (b_fact, "The second fact")):
        require_single_line(value, what)     # each lands inside one line of the callout (D304)

    registry_dir = vault / ".watchdog" / "registry"
    entities_path = registry_dir / "entities.json"
    documents_path = registry_dir / "documents.json"

    try:
        entities_reg = _read_json(entities_path)
    except (OSError, json.JSONDecodeError):
        raise ValueError("entities.json not found or unreadable — is this a Watchdog vault?")
    if entity_id not in entities_reg:
        raise ValueError(f"entity '{entity_id}' not found in entities.json")

    documents_reg = _read_json_or(documents_path, {})

    doc_index = _doc_index(documents_reg)
    a_slug, a_entry = _resolve_doc(doc_index, a_doc)
    b_slug, b_entry = _resolve_doc(doc_index, b_doc)

    a_title = a_entry.get("title") or a_entry.get("filename", a_slug)
    b_title = b_entry.get("title") or b_entry.get("filename", b_slug)
    # A side naming its fact (D283) links to that fact's line; a ref that names no single fact in
    # that document is ignored and the side cites the document and page, as before.
    a_block, a_fpage = fact_block(vault, documents_reg, a_slug, a_fact)
    b_block, b_fpage = fact_block(vault, documents_reg, b_slug, b_fact)
    a_page = a_fpage if a_block and a_fpage is not None else a_page
    b_page = b_fpage if b_block and b_fpage is not None else b_page
    callout = build_callout(label, a_value, a_slug, a_title, a_page, b_value, b_slug, b_title, b_page,
                            a_block, b_block)
    rid = resolutions.contradiction_id(callout)

    entry = entities_reg[entity_id]

    # The registry entry is the contradiction ledger (#282).
    existing = list(entry.get("contradictions") or [])
    already_present = rid in {resolutions.contradiction_id(c) for c in existing}
    all_callouts = resolutions.dedup_callouts(existing + [callout])
    entry["contradictions"] = all_callouts

    # Each side as the briefing repeats it: what it says, where, and the stored fact it rests on.
    sides = [{"says": value, "title": title, "note": f"documents/{slug}", "page": page, "block": block}
             for value, title, slug, page, block in ((a_value, a_title, a_slug, a_page, a_block),
                                                     (b_value, b_title, b_slug, b_page, b_block))]
    if already_present:
        return {"added": False, "rid": rid, "entity_name": entry["name"], "sources": [a_title, b_title],
                "sides": sides,
                "note_path": entry["note_path"] + ".md"}

    entry["date_last_updated"] = _today()

    # Re-render the note from data (D280): the registry ledger, with the resolved-contradiction
    # overlay applied to the body, plus the facts, synthesis, relationships and journalist notes.
    from watchdog.pipeline import entity_notes
    written = entity_notes.write_entities(vault, [entity_id], entities_reg, documents_reg)
    entity_notes.index_notes(vault, written)

    _write_json_atomic(entities_path, entities_reg)
    _update_manifest(vault, entities_reg)

    return {"added": True, "rid": rid, "entity_name": entry["name"], "sources": [a_title, b_title],
            "sides": sides,
            "note_path": entry["note_path"] + ".md"}


def run(vault: Path, entity_id: str, label: str,
        a_value: str, a_doc: str, a_page,
        b_value: str, b_doc: str, b_page,
        a_fact: str | None = None, b_fact: str | None = None) -> dict:
    """`_run_unlocked` under the registry lock every registry writer takes (D258). It can run
    from a Claude Code session or a second terminal while post-processing (`bark`) commits, and an
    unlocked read-modify-write here could write back a stale `entities.json` over that commit."""
    from watchdog.pipeline.write_vault import _registry_lock
    registry_dir = Path(vault) / ".watchdog" / "registry"
    if not registry_dir.is_dir():
        return _run_unlocked(vault, entity_id, label, a_value, a_doc, a_page, b_value, b_doc, b_page,
                             a_fact, b_fact)
    with _registry_lock(registry_dir):
        return _run_unlocked(vault, entity_id, label, a_value, a_doc, a_page, b_value, b_doc, b_page,
                             a_fact, b_fact)
