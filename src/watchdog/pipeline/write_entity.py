"""Store an entity summary written in an Ask Claude session (`/watchdog-entity`), through the
`write_entity` tool (`watchdog/session_tools.py`, D299).

Only the summary is replaced. The entity's timeline, facts and relationships are built from what
processing recorded and are never taken from a session (D461): a refresh used to replace the
timeline with the session's own list, which lost dates, ranges and sources.
"""

import json
import re
from pathlib import Path

from watchdog.pipeline.write_vault import (
    _now_iso,
    _registry_lock,
    _today,
    _update_manifest,
    _write_json_atomic,
)


def apply(vault_path: Path, entity_id: str, summary: str) -> dict:
    """Store a session's summary of one entity and re-render its note. Returns `{"entity_id",
    "name", "citations"}`, the last being the summary's citation counts and the links that name no
    recorded fact. Raises ValueError when the summary is empty, the vault has no entity registry or
    the entity isn't in it."""
    from watchdog.pipeline import citations, entity_facts, entity_notes
    vault_path = Path(vault_path)
    if not isinstance(entity_id, str) or not entity_id:
        raise ValueError("entity_id is required")
    summary = str(summary or "").strip()
    if not summary:
        raise ValueError("the summary is empty, so nothing was changed")
    if re.search(r"^\s{0,3}#{1,2}\s", summary, re.MULTILINE):
        # The note's own sections are `##`: a `## Notes` here would be read as the reporter's.
        raise ValueError("a summary can't hold a # or ## heading; use ### or plain paragraphs")

    registry_dir   = vault_path / ".watchdog" / "registry"
    entities_path  = registry_dir / "entities.json"
    documents_path = registry_dir / "documents.json"
    if not entities_path.exists():
        raise ValueError("entities.json not found — is this a Watchdog vault?")

    # Under the same lock every other registry writer takes, and written atomically: a session
    # can overlap a post-processing run committing a batch.
    with _registry_lock(registry_dir):
        entities_reg  = json.loads(entities_path.read_text(encoding="utf-8"))
        documents_reg = json.loads(documents_path.read_text(encoding="utf-8")) if documents_path.exists() else {}
        if entity_id not in entities_reg:
            raise ValueError(f"entity '{entity_id}' not found in entities.json")
        entry = entities_reg[entity_id]
        entry["date_last_updated"] = _today()

        # Only links to notes the registry knows survive, so its text can't forge one; citations
        # are checked again each time it is shown (D283). The earlier analysis stays, with the map
        # its own short citations need.
        known = {d.get("document_note") for d in documents_reg.values() if isinstance(d, dict)}
        old = entry.get("synthesis") or {}
        entry["synthesis"] = {
            "version": entity_notes.SYNTHESIS_VERSION, "summary": entity_notes.safe_prose(summary, known),
            "analysis": old.get("analysis") or "",
            "by": "session", "model": None, "made_at": _now_iso(),
            "facts_total": None, "facts_shown": None,
            "fact_refs": (old.get("fact_refs") or {}) if old.get("analysis") else {},
        }
        index = entity_facts.FactIndex(vault_path, entities_reg, documents_reg)
        resolver = citations.Resolver(vault_path, index)
        links = citations.FACT_LINK_RE.findall(summary)
        missing = [f"{note}#^{block}" for note, block, _ in links if resolver.resolve(note, block) is None]
        written = entity_notes.write_entities(vault_path, [entity_id], entities_reg, documents_reg, index=index)
        _write_json_atomic(entities_path, entities_reg)
        _update_manifest(vault_path, entities_reg)

    entity_notes.index_notes(vault_path, written)
    return {"entity_id": entity_id, "name": entry.get("name"),
            "citations": {"found": len(links) - len(missing), "not_found": missing}}
