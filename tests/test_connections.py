"""Connections counted by code for Find connections (D509)."""

import json

import pytest

from watchdog.pipeline import connections
from watchdog.session_tools import SessionTools, ToolError


def _entity(name, etype, *roles):
    return {"name": name, "type": etype, "note_path": f"entities/{etype}/{name}",
            "roles": [{"relationship": rel, "target_id": to, "page": 1, "source_sha256": sha, "is_reverse": False}
                      for rel, to, sha in roles]}


REG = {
    "ada": _entity("Ada Example", "person", ("Director of", "one", "a"), ("President and Director of", "two", "a"),
                   ("Chair of", "board", "b")),
    "ben": _entity("Ben Example", "person", ("Director of Procurement at", "one", "a"), ("Director of", "two", "a")),
    "one": _entity("One Inc.", "organization", ("Located at", "addr", "a"), ("Owner of", "two", "c")),
    "two": _entity("Two Inc.", "organization", ("Registered office at", "addr2", "b")),
    "three": _entity("Three Inc.", "organization", ("Appraised", "addr", "b")),
    "board": _entity("Example Board", "public-body"),
    "addr": _entity("12 Sample Street", "place"),
    "addr2": _entity("12 Sample St., Exampleton", "place"),
}


def test_an_address_written_two_ways_is_shared_once():
    [row] = connections.find(REG)["shared_addresses"]
    assert {t["id"] for t in row["tied_to_it"]} == {"one", "two"}          # an appraiser isn't based there
    assert row["also_written"] == ["12 Sample St., Exampleton"]
    assert row["not_otherwise_linked"] == {"count": 0, "pairs": []}           # One owns Two


def test_an_office_is_not_a_job_title_that_contains_the_word():
    [row] = connections.find(REG)["several_organizations"]
    assert row["id"] == "ada" and row["public_and_private"]
    assert [o["id"] for o in row["organizations"]] == ["board", "one", "two"]


def test_companies_alike_need_two_things_in_common():
    [row] = connections.find(REG)["similar_organizations"]
    assert [o["id"] for o in row["organizations"]] == ["one", "two"]
    assert {s["what"] for s in row["shares"]} == {"address", "person"} and row["linked_directly"]
    alone = {k: v for k, v in REG.items() if k != "ada"}
    assert connections.find(alone)["similar_organizations"] == []


def test_removed_entities_and_background_documents_are_left_out():
    assert connections.find(REG, removed=frozenset({"ada"}))["several_organizations"] == []
    found = connections.find(REG, skip_docs=frozenset({"b"}))
    assert found["shared_addresses"] == []                                  # Two's address came from b


def test_the_tool_counts_pages_and_cites(tmp_path):
    reg = tmp_path / ".watchdog" / "registry"
    reg.mkdir(parents=True)
    (tmp_path / "CLAUDE.md").write_text("x")
    (reg / "entities.json").write_text(json.dumps(REG))
    (reg / "documents.json").write_text(json.dumps({"a": {"title": "Profile", "document_note": "documents/profile"}}))
    tools = SessionTools(tmp_path)
    out = json.loads(tools.connections())
    assert out["counts"] == {"shared_addresses": 1, "several_organizations": 1, "similar_organizations": 1}
    link = out["several_organizations"][0]["organizations"][1]["links"][0]
    assert link == {"relationship": "Director of", "document": "documents/profile", "title": "Profile", "page": 1}
    with pytest.raises(ToolError):
        tools.connections("nonsense")
    with pytest.raises(ToolError):
        tools.connections("shared_addresses", 5)


def test_a_document_leads_to_the_advice_for_its_kind(tmp_path):
    reg = tmp_path / ".watchdog" / "registry"
    reg.mkdir(parents=True)
    (tmp_path / "CLAUDE.md").write_text("x")
    (reg / "documents.json").write_text(json.dumps({
        "a": {"filename": "claim.pdf", "title": "Claim", "record_skill": "court-documents"},
        "b": {"filename": "memo.pdf", "title": "Memo"}}))
    tools = SessionTools(tmp_path)
    out = json.loads(tools.record_advice(document="claim.pdf"))
    assert out["skill"] == "court-documents" and "exhibit" in out["look_for"].lower()
    assert "court-documents" in json.loads(tools.record_advice())["kinds"]
    with pytest.raises(ToolError):
        tools.record_advice(kind="nonsense")
