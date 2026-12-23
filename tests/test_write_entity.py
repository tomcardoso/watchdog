import json
from pathlib import Path

import pytest

from watchdog.pipeline.write_entity import apply


def run(path: Path, vault: Path) -> dict:
    data = json.loads(path.read_text())
    return apply(vault, data["entity_id"], data["summary"])


# ── Fixtures ──────────────────────────────────────────────────────────────────

def make_vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    reg_dir = vault / ".watchdog" / "registry"
    reg_dir.mkdir(parents=True)
    (vault / "entities" / "person").mkdir(parents=True)
    (vault / "documents").mkdir()

    existing_entities = {
        "alice-smith": {
            "id": "alice-smith",
            "name": "Alice Smith",
            "type": "Person",
            "aliases": ["A. Smith"],
            "appears_in": ["sha-doc1", "sha-doc2"],
            "note_path": "entities/person/alice-smith",
            "roles": [],
            "timeline_events": [
                {"date": "2015-11-03", "event": "Old event from prior ingest",
                 "page": 1, "basis": "stated", "source_sha256": "sha-doc1"},
            ],
            "date_first_seen": "2015-11-03",
            "date_last_updated": "2015-11-03",
        }
    }
    existing_docs = {
        "sha-doc1": {"sha256": "sha-doc1", "filename": "form-79.pdf",
                     "title": "Form 79", "document_note": "documents/form-79"},
        "sha-doc2": {"sha256": "sha-doc2", "filename": "annual-report.pdf",
                     "title": "Annual Report 2019", "document_note": "documents/annual-report"},
    }

    (reg_dir / "entities.json").write_text(json.dumps(existing_entities))
    (reg_dir / "documents.json").write_text(json.dumps(existing_docs))

    existing_note = vault / "entities" / "person" / "alice-smith.md"
    existing_note.write_text(
        "---\nid: alice-smith\n---\n\n# Alice Smith\n\n"
        "## Summary\n\nOld summary.\n\n"
        "## Analysis\n\n*2015-11-03, via [[documents/form-79|Form 79]]:* Prior analysis.\n\n"
        "## Timeline\n\n### 2015\n- **3 Nov 2015** — Old event from prior ingest\n\n"
        "## Notes\n\nJournalist note.\n"
    )
    return vault


def make_extraction(tmp_path: Path, entity_id: str = "alice-smith") -> Path:
    data = {
        "entity_id": entity_id,
        "summary": "Alice Smith is a key figure appearing across 2 documents.",
    }
    path = tmp_path / "entity-refresh.json"
    path.write_text(json.dumps(data))
    return path


# ── Summary replacement ───────────────────────────────────────────────────────

def test_summary_replaced(tmp_path):
    vault = make_vault(tmp_path)
    run(make_extraction(tmp_path), vault)

    content = (vault / "entities" / "person" / "alice-smith.md").read_text()
    assert "Old summary." not in content
    assert "Alice Smith is a key figure appearing across 2 documents." in content


# ── The timeline is not a session's to change (D461) ──────────────────────────

def test_the_recorded_timeline_is_left_alone(tmp_path):
    vault = make_vault(tmp_path)
    reg = vault / ".watchdog/registry/entities.json"
    before = json.loads(reg.read_text())["alice-smith"]["timeline_events"]
    run(make_extraction(tmp_path), vault)
    assert json.loads(reg.read_text())["alice-smith"]["timeline_events"] == before


def test_an_empty_summary_changes_nothing(tmp_path):
    vault = make_vault(tmp_path)
    before = (vault / ".watchdog/registry/entities.json").read_text()
    with pytest.raises(ValueError, match="empty"):
        apply(vault, "alice-smith", "  ")
    assert (vault / ".watchdog/registry/entities.json").read_text() == before


def test_the_earlier_analysis_keeps_its_citations(tmp_path):
    vault = make_vault(tmp_path)
    reg = vault / ".watchdog/registry/entities.json"
    data = json.loads(reg.read_text())
    data["alice-smith"]["synthesis"] = {"summary": "Old [f:1111].", "analysis": "Why it matters [f:2222].",
                                        "fact_refs": {"f:1111": "fact:a", "f:2222": "fact:b"}}
    reg.write_text(json.dumps(data))
    run(make_extraction(tmp_path), vault)
    after = json.loads(reg.read_text())["alice-smith"]["synthesis"]
    assert after["analysis"] == "Why it matters [f:2222]." and after["fact_refs"]["f:2222"] == "fact:b"


def test_session_summary_is_stored_with_who_wrote_it(tmp_path):
    vault = make_vault(tmp_path)
    run(make_extraction(tmp_path), vault)

    content = (vault / "entities" / "person" / "alice-smith.md").read_text()
    assert "\n## Summary\n" in content and "Written in a Claude session" not in content
    entry = json.loads((vault / ".watchdog/registry/entities.json").read_text())["alice-smith"]
    assert entry["synthesis"]["by"] == "session"


# ── Error cases ───────────────────────────────────────────────────────────────

def test_unknown_entity_id_is_refused(tmp_path):
    vault = make_vault(tmp_path)
    extraction = make_extraction(tmp_path, entity_id="nobody-here")
    with pytest.raises(ValueError, match="nobody-here"):
        run(extraction, vault)


# ── Session-input hardening ───────────────────────────────────────────────────

def test_summary_wikilinks_defanged(tmp_path):
    """The summary is model-written from document text; it must not forge a vault link."""
    vault = make_vault(tmp_path)
    path = make_extraction(tmp_path)
    data = json.loads(path.read_text())
    data["summary"] = "See [[morgue/secret|this]] for details."
    path.write_text(json.dumps(data))
    run(path, vault)

    content = (vault / "entities" / "person" / "alice-smith.md").read_text()
    assert "[[morgue/secret" not in content
    assert "[ [morgue/secret|this] ]" in content
