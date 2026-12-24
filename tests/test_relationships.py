"""Relationship wordings grouped per pair of entities (D291): code normalization, groups
recorded by earlier versions, distinct relationships kept apart, the reporter's split."""

import json

import pytest

from watchdog.pipeline import entity_notes, history, relationships
from watchdog.pipeline.relationships import normalize


@pytest.mark.parametrize("a, b", [
    ("Director of", "director of"),
    ("the director of", "Director of"),
    ("Director, of", "director  of"),
    ("is a partner at", "Partner at"),
    ("Partners at", "partner at"),
    ("Director of Procurement & Real Property at", "Director of Procurement and Real Property at"),
    ("Sister-in-law of", "sister in law of"),
])
def test_normalize_folds_only_trivial_differences(a, b):
    assert normalize(a) == normalize(b)


@pytest.mark.parametrize("a, b", [
    ("counsel to", "counsel for"),
    ("counsel for", "counsel against"),
    ("director of", "former director of"),
    ("director of", "was director of"),
    ("partner at", "senior partner at"),
    ("lender to", "borrower from"),
    ("address of", "addressee of"),
])
def test_normalize_keeps_real_differences(a, b):
    assert normalize(a) != normalize(b)


S1, S2, S3 = "1" * 64, "2" * 64, "3" * 64


def _role(label, target, sha, page=1, reverse=False):
    return {"relationship": label, "target_id": target, "page": page, "basis": "stated",
            "source_sha256": sha, "is_reverse": reverse}


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "v"
    reg = v / ".watchdog" / "registry"
    reg.mkdir(parents=True)
    ents = {
        "ann-vale": {"id": "ann-vale", "name": "Ann Vale", "type": "person",
                     "appears_in": [S1, S2, S3], "note_path": "entities/person/ann-vale",
                     "roles": [_role("Counsel with", "orme-lake", S1, 2),
                               _role("lawyer at", "orme-lake", S2, 4),
                               _role("articling student at", "orme-lake", S3, 1)]},
        "orme-lake": {"id": "orme-lake", "name": "Orme Lake LLP", "type": "organization",
                      "appears_in": [S1, S2, S3], "note_path": "entities/organization/orme-lake",
                      "roles": [_role("Counsel with", "ann-vale", S1, 2, reverse=True)]},
    }
    docs = {s: {"sha256": s, "title": f"Doc {i}", "filename": f"d{i}.pdf",
                "document_note": f"documents/d{i}"} for i, s in enumerate((S1, S2, S3), 1)}
    (reg / "entities.json").write_text(json.dumps(ents))
    (reg / "documents.json").write_text(json.dumps(docs))
    return v


def _group(vault, canonical="lawyer at"):
    """A grouping recorded by an earlier version, before the wording pass was dropped (D509)."""
    relationships.path(vault).write_text(json.dumps({
        "schema_version": 1, "evaluated": {"ann-vale|orme-lake": ["counsel with", "lawyer at"]},
        "groups": [{"id": "rel:a", "from": "ann-vale", "to": "orme-lake", "status": "active",
                    "keys": ["counsel with", "lawyer at"], "canonical": canonical,
                    "wordings": ["Counsel with", "lawyer at"], "decided_by": "model", "model": "m"}]}))
    return "rel:a"


def test_wordings_are_shown_apart_without_a_group(vault):
    rows = relationships.View(vault).for_entity("ann-vale")
    assert len(rows) == 3 and all(r["group"] is None for r in rows)


def test_a_group_an_earlier_version_made_still_shows_one_label(vault):
    gid = _group(vault)
    view = relationships.View(vault)
    rows = view.for_entity("ann-vale")
    assert [(r["label"], r["direction"]) for r in rows] == [
        ("lawyer at", "out"), ("articling student at", "out")]
    lawyer = rows[0]
    assert sorted(w["text"] for w in lawyer["wordings"]) == ["Counsel with", "lawyer at"]
    assert lawyer["docs"] == [S1, S2] and lawyer["group"] == gid
    assert view.canonical("ann-vale", "orme-lake", "Counsel With") == "lawyer at"


def test_the_reporter_can_still_split_a_group(vault):
    gid = _group(vault)
    entry = relationships.split(vault, gid, by="Reporter")
    assert entry["status"] == "split" and entry["split_by"] == "Reporter" and entry["split_at"]
    assert all(r["group"] is None for r in relationships.View(vault).for_entity("ann-vale"))
    with pytest.raises(LookupError):
        relationships.split(vault, gid)
    assert history.label({"kind": "relationship_split"}).startswith("Relationship wordings")


def test_a_newer_log_is_never_written(vault):
    path = relationships.path(vault)
    _group(vault)
    data = {**json.loads(path.read_text()), "schema_version": relationships.SCHEMA_VERSION + 1}
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        relationships.split(vault, "rel:a")
    assert json.loads(path.read_text()) == data
    assert "relationships.json" in history.REGISTRY_FILES


def test_merged_ids_follow_the_merge_log(vault):
    """A group recorded under an id later merged away still applies to the survivor."""
    reg = vault / ".watchdog" / "registry"
    (reg / relationships.LOG_FILE).write_text(json.dumps({
        "schema_version": 1, "evaluated": {},
        "groups": [{"id": "rel:a", "from": "a-vale", "to": "orme-lake", "status": "active",
                    "keys": ["counsel with", "lawyer at"], "canonical": "lawyer at"}]}))
    (reg / "merges.json").write_text(json.dumps({"schema_version": 1, "candidates": {}, "merges": [
        {"keep": {"id": "ann-vale"}, "merged": {"id": "a-vale"}}]}))
    rows = relationships.View(vault).for_entity("ann-vale")
    assert rows[0]["label"] == "lawyer at" and len(rows) == 2


def test_note_lists_one_line_per_counterpart_and_meaning(vault):
    _group(vault)
    entity_notes.rebuild(vault, documents_too=False, index_search=False)
    text = (vault / "entities" / "person" / "ann-vale.md").read_text()
    section = text.split("## Relationships", 1)[1].split("## Notes", 1)[0]
    lines = [ln for ln in section.splitlines() if ln.startswith("- ")]
    assert len(lines) == 2
    assert lines[0].startswith("- lawyer at [[entities/organization/orme-lake|Orme Lake LLP]]")
    assert "[[documents/d1|Doc 1]], p. 2; [[documents/d2|Doc 2]], p. 4" in lines[0]
    assert 'as written: "Counsel with", "lawyer at"' in lines[0]
    assert lines[1].startswith("- articling student at") and "as written" not in lines[1]
    org = (vault / "entities" / "organization" / "orme-lake.md").read_text()
    assert "- [[entities/person/ann-vale|Ann Vale]] — lawyer at" in org
