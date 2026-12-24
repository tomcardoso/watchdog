"""`vault.*` handlers against a hand-built rich vault (the pipeline's own renderers) and against a
vault produced end to end by the real ingest."""

import json
import os
import sys

import pytest

from watchdog.pipeline import resolutions
from watchdog.pipeline.write_vault import _extract_notes_section

from tests.gui_support import CALLOUT, SHA1, SHA2, SHA3, call, call_error, register
from tests.test_golden_vault import _run_fixture_ingest
from tests.test_write_vault import make_vault

pytest_plugins = ["tests.gui_support"]   # the rich_vault / wdg_home fixtures


def V(vault):
    return str(vault)


# ── validation ───────────────────────────────────────────────────────────────────

def test_not_a_vault_errors(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    for bad in (str(plain), str(tmp_path / "missing"), "relative/path", "", None):
        err = call_error("vault.summary", vault=bad)
        assert err["code"] == "not_a_vault"


def test_global_config_dir_is_not_a_vault(tmp_path):
    home = tmp_path / ".watchdog"
    home.mkdir()
    (home / "config.json").write_text("{}")
    assert call_error("vault.documents", vault=str(tmp_path))["code"] == "not_a_vault"


# ── summary ──────────────────────────────────────────────────────────────────────

def test_summary_of_rich_vault(rich_vault, wdg_home):
    register(wdg_home, rich_vault)
    s = call("vault.summary", vault=V(rich_vault))
    assert s["name"] == "Rich Case" and s["path"] == V(rich_vault)
    assert s["briefing"] == {"path": "briefings/2026-03-03-08-00.md", "name": "2026-03-03-08-00",
                             "date": "2026-03-03T08:00:00", "title": None}
    assert s["headline"] == "Three reports in; one date conflict."
    assert (s["contradictions"], s["leads"], s["gaps"], s["near_duplicates"], s["alerts"]) == (1, 1, 1, 1, 1)
    assert (s["incoming"], s["awaiting_dig"], s["awaiting_bark"], s["failed"]) == (2, 1, 1, 1)
    assert s["research_urls"] == 2 and s["has_work"] is True and s["pending_finalize"] is True
    assert s["context_unseeded"] is False
    assert isinstance(s["context_missing"], bool)
    assert s["totals"] == {"documents": 4, "entities": 3, "pages": 10, "events": 3}
    assert [d["filename"] for d in s["recent_documents"]][:2] == ["report-one-copy.pdf", "dup-original.pdf"]
    assert [e["id"] for e in s["top_entities"]] == ["acme-corp", "bob-roe", "jane-doe"]
    json.dumps(s)


def test_summary_name_falls_back_to_folder_name(rich_vault, wdg_home):
    assert call("vault.summary", vault=V(rich_vault))["name"] == rich_vault.name


def test_summary_of_new_empty_vault(tmp_path):
    vault = make_vault(tmp_path)
    s = call("vault.summary", vault=V(vault))
    assert s["briefing"] is None and s["headline"] is None
    assert s["totals"] == {"documents": 0, "entities": 0, "pages": 0, "events": 0}
    assert s["recent_documents"] == [] and s["top_entities"] == [] and s["has_work"] is False


def test_methods_tolerate_a_bare_vault_directory(tmp_path):
    """A folder with only `.watchdog/queue` — no registry files, notes, briefings or morgue."""
    vault = tmp_path / "bare"
    (vault / ".watchdog" / "queue").mkdir(parents=True)
    v = V(vault)
    assert call("vault.documents", vault=v) == []
    assert call("vault.entities", vault=v) == []
    assert call("vault.graph", vault=v) == {"nodes": [], "edges": [], "documents": {}}
    assert call("vault.timeline", vault=v) == {"events": []}
    assert call("vault.briefings", vault=v) == []
    assert call("vault.requests", vault=v) == {"open": [], "groups": [], "resolved_count": 0}
    assert call("vault.contextFiles", vault=v) == []
    assert call("vault.readFile", vault=v, path="log.md") == {"text": "", "exists": False}
    p = call("vault.pipeline", vault=v)
    assert p["incoming"] == [] and p["queued"] == [] and p["pending_finalization"] is None
    call("vault.summary", vault=v)


def test_old_vault_without_morgue_path(rich_vault):
    docs_path = rich_vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(docs_path.read_text())
    for rec in docs.values():
        rec.pop("morgue_path", None)
    docs_path.write_text(json.dumps(docs))
    row = call("vault.documents", vault=V(rich_vault))[0]
    assert row["original"] is None and row["fulltext"] is None
    detail = call("vault.document", vault=V(rich_vault), sha=SHA1)
    assert detail["pages"] == []


# ── documents ────────────────────────────────────────────────────────────────────

def test_documents_newest_first_with_links(rich_vault):
    rows = call("vault.documents", vault=V(rich_vault))
    assert [r["filename"] for r in rows] == ["report-one-copy.pdf", "dup-original.pdf",
                                             "report-two.pdf", "report-one.pdf"]
    one = rows[-1]
    assert one["sha"] == SHA1 and one["title"] == "Report One" and one["ext"] == "pdf"
    assert one["note"] == "documents/report-one"
    assert one["original"] == "morgue/acme-corp/annual-report/report-one.pdf"
    assert one["fulltext"] == "morgue/acme-corp/annual-report/report-one.md"
    assert one["date_of_document"] == "2024-01-15" and one["obtained"] == "2026-02-20"
    assert one["source"] == "Registry" and one["summary"] == "Summary of Report One."
    assert one["entity_count"] == 2 and one["page_count"] == 3
    assert rows[0]["near_duplicate_of"] == "Report One"


def test_document_detail(rich_vault):
    d = call("vault.document", vault=V(rich_vault), sha=SHA1)
    assert d["title"] == "Report One" and d["frontmatter"]["file"] == "report-one.pdf"
    assert "## Key facts" in d["body"]
    facts = d["facts"]
    assert facts[0]["fact"] == "Jane Doe was appointed director"
    assert facts[0]["page"] == 2 and facts[0]["basis"] == "stated" and facts[0]["date"] == "2019-03-04"
    assert facts[0]["quote"] == "appointed director in March 2019"
    assert [e["id"] for e in facts[0]["entities"]] == ["jane-doe", "acme-corp"]
    assert facts[0]["figure_note"] is None and facts[0]["added_by"] is None
    assert facts[1]["basis"] == "inferred" and facts[1]["added_by"] == "verify"
    assert "4,500,000" in facts[1]["figure_note"] and "not found in the document" in facts[1]["figure_note"]
    assert "quote not found on cited page" in facts[1]["quote_note"]
    roles = {e["id"]: e for e in d["entities"]}
    assert roles["jane-doe"]["role"] == "director of Acme Corp"
    assert roles["acme-corp"]["role"] is None and roles["jane-doe"]["type"] == "person"
    assert d["pages"] == [{"page": 1, "text": "Page one of Report One."},
                          {"page": 2, "text": "Jane Doe was appointed director in March 2019."}]
    assert d["file_metadata"] == {"author": "Acme Finance"}
    assert d["sidecar"] == {"source": "Registry", "title": "Filing"}
    assert d["metadata"] is None
    assert (d["extract_model"], d["extract_effort"], d["record_skill_hash"]) == (
        "claude-sonnet-5-6", "medium", "abc123def456")
    assert [x["sha"] for x in d["duplicates"]] == [SHA3]


def test_document_language_from_the_registry(rich_vault):
    """D383: the language a document was read in, kept in the registry once committed."""
    assert call("vault.document", vault=V(rich_vault), sha=SHA1)["language"] is None
    docs_path = rich_vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(docs_path.read_text())
    lang = {"code": "fr", "source": "detected", "mixed": False, "pages": {"fr": [1, 2]}, "reread": {"fr": [2]}}
    docs[SHA1]["language"] = lang
    docs_path.write_text(json.dumps(docs))
    assert call("vault.document", vault=V(rich_vault), sha=SHA1)["language"] == lang


def test_document_duplicates_both_ways(rich_vault):
    copy = call("vault.document", vault=V(rich_vault), sha=SHA3)
    assert [x["sha"] for x in copy["duplicates"]] == [SHA1]
    assert copy["duplicates"][0]["note"] == "documents/report-one"
    assert call("vault.document", vault=V(rich_vault), sha=SHA2)["duplicates"] == []


def test_document_facts_fall_back_to_the_note_without_an_extraction(rich_vault):
    d = call("vault.document", vault=V(rich_vault), sha=SHA2)   # no staged extraction for report two
    assert [f["fact"] for f in d["facts"]] == ["Jane Doe was appointed director",
                                               "Revenue was $4,500,000"]
    assert d["facts"][0]["page"] == 2 and d["facts"][1]["basis"] == "inferred"


def test_document_queue_metadata(rich_vault):
    reg = rich_vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(reg.read_text())
    docs[SHA1]["file_metadata"] = {}
    reg.write_text(json.dumps(docs))
    (rich_vault / ".watchdog" / "queue" / f"{SHA1}.json").write_text(
        json.dumps({"metadata": {"ocr_used": True}, "sidecar": "source: x"}))
    detail = call("vault.document", vault=V(rich_vault), sha=SHA1)
    assert detail["metadata"] == {"ocr_used": True}
    assert detail["file_metadata"] == {"author": "Acme Finance"}   # falls back to the extraction


def test_text_positions_are_listed_on_the_document_and_read_a_few_pages_at_a_time(rich_vault):
    """D289: the document says which pages have saved OCR positions; the boxes come lazily."""
    from watchdog.pipeline import text_positions
    assert call("vault.document", vault=V(rich_vault), sha=SHA1)["positions_pages"] == []
    assert call("vault.textPositions", vault=V(rich_vault), sha=SHA1, pages=[1])["boxes"] == {}
    text_positions.write(rich_vault, SHA1, text_positions.block(
        {"2": {"width": 612, "height": 792, "lines": [[72, 90, 400, 104, "Jane Doe was appointed director"]]}},
        "rapidocr"))
    assert call("vault.document", vault=V(rich_vault), sha=SHA1)["positions_pages"] == [2]
    got = call("vault.textPositions", vault=V(rich_vault), sha=SHA1[:8], pages=[1, 2])
    assert got["pages"] == [2] and got["unit"] == "line" and list(got["boxes"]) == ["2"]
    assert got["boxes"]["2"]["lines"][0][4] == "Jane Doe was appointed director"
    assert call("vault.textPositions", vault=V(rich_vault), sha=SHA1)["boxes"] == {}
    assert call_error("vault.textPositions", vault=V(rich_vault), sha=SHA1, pages="2")["code"] == "bad_params"
    assert call_error("vault.textPositions", vault=V(rich_vault), sha="deadbeef")["code"] == "not_found"


def test_document_by_unique_prefix_and_unknown(rich_vault):
    assert call("vault.document", vault=V(rich_vault), sha=SHA1[:8])["sha"] == SHA1
    assert call_error("vault.document", vault=V(rich_vault), sha="deadbeef")["code"] == "not_found"
    assert call_error("vault.document", vault=V(rich_vault), sha="1")["code"] == "not_found"


# ── entities ─────────────────────────────────────────────────────────────────────

def test_entities_sorted_by_doc_count_then_name(rich_vault):
    rows = call("vault.entities", vault=V(rich_vault))
    assert [r["id"] for r in rows] == ["acme-corp", "bob-roe", "jane-doe"]
    jane = rows[2]
    assert jane["aliases"] == ["J. Doe"] and jane["doc_count"] == 2 and jane["role_count"] == 1
    assert jane["contradiction_count"] == 1 and jane["has_summary"] is True
    assert jane["summary"] == "Director of Acme Corp."          # first paragraph only
    assert jane["note"] == "entities/person/jane-doe" and jane["first_seen"] == "2026-03-01"
    assert rows[1]["has_summary"] is False and rows[1]["summary"] is None


def test_entity_detail(rich_vault):
    e = call("vault.entity", vault=V(rich_vault), id="jane-doe")
    assert e["name"] == "Jane Doe" and e["frontmatter"]["id"] == "jane-doe"
    assert e["sections"]["summary"].startswith("Director of Acme Corp.")
    # The note is the one every run writes (D280): the analysis sits under Summary, and the
    # dated facts under Facts, so the note has no Analysis or Timeline heading of its own.
    assert "chairs the board" in e["sections"]["summary"]
    assert e["sections"]["analysis"] is None and e["sections"]["timeline"] is None
    assert "[!contradiction]" in e["sections"]["contradictions"]
    assert "director of" in e["sections"]["relationships"]
    assert e["sections"]["notes"].startswith("<!--")
    assert [d["sha"] for d in e["documents"]] == [SHA2, SHA1]
    assert e["relationships"] == [{
        "role": "director of", "target_id": "acme-corp", "target_name": "Acme Corp",
        "target_type": "organization", "direction": "out", "docs": [SHA1], "group": None,
        "wordings": [{"text": "director of", "sources": [{"sha": SHA1, "page": 2}]}],
        "sources": [{"sha": SHA1, "page": 2, "wording": "director of"}],
        "target_inferred": False, "target_texts": []}]
    c = e["contradictions"][0]
    assert c["summary"] == "Start date of Jane Doe's directorship" and c["resolved"] is False
    assert c["rid"] == resolutions.contradiction_id(CALLOUT) and c["text"] == CALLOUT
    assert e["timeline"][0]["text"] == "Jane Doe appointed director"
    assert e["timeline"][0]["precision"] == "day" and e["timeline"][0]["note"] == "documents/report-one"


def test_entity_relationships_in_and_unprofiled_targets(rich_vault):
    rels = call("vault.entity", vault=V(rich_vault), id="acme-corp")["relationships"]
    by_role = {(r["role"], r["target_id"]): r for r in rels}
    assert by_role[("director of", "jane-doe")]["direction"] == "in"
    ghost = by_role[("subsidiary of", "ghost-ltd")]
    assert ghost["direction"] == "out" and ghost["target_name"] == "Ghost Ltd"
    assert ghost["target_type"] == "organization"


def test_entity_contradiction_resolved_flag(rich_vault):
    rid = resolutions.contradiction_id(CALLOUT)
    resolutions.resolve(rich_vault, [rid], label="review")
    e = call("vault.entity", vault=V(rich_vault), id="jane-doe")
    assert e["contradictions"][0]["resolved"] is True and e["contradiction_count"] == 0


def test_unknown_entity(rich_vault):
    assert call_error("vault.entity", vault=V(rich_vault), id="nobody")["code"] == "not_found"


# ── graph and timeline ───────────────────────────────────────────────────────────

def test_graph_keeps_stated_edges_between_profiled_entities(rich_vault):
    g = call("vault.graph", vault=V(rich_vault))
    assert {n["id"] for n in g["nodes"]} == {"jane-doe", "acme-corp", "bob-roe"}
    # no reverse copy, nothing to unprofiled ghost-ltd
    assert [(e["source"], e["target"], e["role"], e["docs"]) for e in g["edges"]] == [
        ("jane-doe", "acme-corp", "director of", [SHA1])]
    edge = g["edges"][0]
    assert edge["directed"] is True and edge["labels"] == ["director of"]
    assert edge["relationships"] == [{
        "from": "jane-doe", "to": "acme-corp", "label": "director of", "group": None,
        "docs": [SHA1], "basis": "stated", "date_ranges": ["2019–2023"],
        "target_inferred": False, "target_texts": [],
        "wordings": [{"text": "director of", "sources": [{"sha": SHA1, "page": 2}]}]}]
    assert g["documents"][SHA1]["note"] == "documents/report-one"


def _add_roles(vault, eid, *roles):
    path = vault / ".watchdog" / "registry" / "entities.json"
    ents = json.loads(path.read_text())
    ents[eid]["roles"].extend(roles)
    path.write_text(json.dumps(ents))


def test_graph_merges_repeated_edges(rich_vault):
    path = rich_vault / ".watchdog" / "registry" / "entities.json"
    ents = json.loads(path.read_text())
    _add_roles(rich_vault, "jane-doe", {**ents["jane-doe"]["roles"][0], "source_sha256": SHA2})
    edges = call("vault.graph", vault=V(rich_vault))["edges"]
    assert len(edges) == 1 and edges[0]["docs"] == [SHA1, SHA2]
    assert len(edges[0]["relationships"]) == 1


def test_graph_draws_one_edge_per_pair_and_lists_every_distinct_relationship(rich_vault):
    """D291: two wordings that normalize alike are one relationship; a different relationship and
    one stated in the other direction stay listed on the pair's single edge, none dropped."""
    _add_roles(rich_vault, "jane-doe",
               {"relationship": "The Director of", "target_id": "acme-corp", "page": 5,
                "source_sha256": SHA2, "is_reverse": False},
               {"relationship": "shareholder of", "target_id": "acme-corp", "page": 3,
                "source_sha256": SHA2, "is_reverse": False})
    _add_roles(rich_vault, "acme-corp",
               {"relationship": "employer of", "target_id": "jane-doe", "page": 1,
                "source_sha256": SHA2, "is_reverse": False})
    g = call("vault.graph", vault=V(rich_vault))
    edges = [e for e in g["edges"] if {e["source"], e["target"]} == {"jane-doe", "acme-corp"}]
    assert len(edges) == 1
    edge = edges[0]
    assert edge["directed"] is False and edge["docs"] == [SHA1, SHA2]
    rels = {(r["from"], r["label"]): r for r in edge["relationships"]}
    assert set(rels) == {("jane-doe", "director of"), ("jane-doe", "shareholder of"),
                         ("acme-corp", "employer of")}
    assert sorted(w["text"] for w in rels[("jane-doe", "director of")]["wordings"]) == [
        "The Director of", "director of"]
    assert set(edge["labels"]) == {"director of", "shareholder of", "employer of"}
    for label in edge["labels"]:
        assert label in edge["role"]


def test_timeline_sorted_and_committed_only(rich_vault):
    events = call("vault.timeline", vault=V(rich_vault))["events"]
    assert [e["date"] for e in events] == ["2019-03-04", "2021", "2024-01"]
    assert [e["precision"] for e in events] == ["day", "year", "month"]
    first = events[0]
    assert first["sha"] == SHA1 and first["filename"] == "report-one.pdf" and first["page"] == 2
    assert [x["id"] for x in first["entities"]] == ["jane-doe", "acme-corp", "ghost-ltd"]
    assert "Never committed" not in [e["text"] for e in events]


# ── notes ────────────────────────────────────────────────────────────────────────

def test_note_reads_with_or_without_extension(rich_vault):
    a = call("vault.note", vault=V(rich_vault), path="entities/person/jane-doe")
    b = call("vault.note", vault=V(rich_vault), path="entities/person/jane-doe.md")
    assert a == b and a["exists"] is True and a["kind"] == "entity"
    assert a["path"] == "entities/person/jane-doe.md" and a["title"] == "Jane Doe"
    assert a["frontmatter"]["type"] == "person" and a["body"].lstrip().startswith("# Jane Doe")
    kinds = {"documents/report-one": "document", "briefings/2026-03-03-08-00": "briefing",
             "hot": "other", "context": "other"}
    for path, kind in kinds.items():
        assert call("vault.note", vault=V(rich_vault), path=path)["kind"] == kind


def test_note_missing_returns_exists_false(rich_vault):
    n = call("vault.note", vault=V(rich_vault), path="queries/nothing-here")
    assert n == {"path": "queries/nothing-here.md", "exists": False, "frontmatter": {}, "body": "",
                 "title": None, "kind": "query"}


@pytest.mark.parametrize("bad", ["../outside.md", "entities/../../outside", "/etc/passwd",
                                 "C:/Windows/win.ini", "entities/person/../../../x", ".watchdog/registry/documents.json",
                                 ".claude/settings.json", "morgue/acme-corp/annual-report/report-one.pdf", ""])
def test_note_refuses_escapes_hidden_and_non_notes(rich_vault, bad):
    assert call_error("vault.note", vault=V(rich_vault), path=bad)["code"] == "bad_path"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_note_refuses_symlink_out_of_vault(rich_vault, tmp_path):
    outside = tmp_path / "secret.md"
    outside.write_text("# secret\n")
    (rich_vault / "wiki").mkdir(exist_ok=True)
    (rich_vault / "wiki" / "link.md").symlink_to(outside)
    (rich_vault / "wiki" / "dirlink").symlink_to(tmp_path, target_is_directory=True)
    assert call_error("vault.note", vault=V(rich_vault), path="wiki/link")["code"] == "bad_path"
    assert call_error("vault.note", vault=V(rich_vault), path="wiki/dirlink/secret")["code"] == "bad_path"
    assert call_error("vault.readFile", vault=V(rich_vault), path="wiki/link.md")["code"] == "bad_path"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_write_refuses_symlinked_context_file(rich_vault, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("untouched")
    (rich_vault / "context.md").unlink()
    (rich_vault / "context.md").symlink_to(outside)
    assert call_error("vault.writeFile", vault=V(rich_vault), path="context.md", text="x")["code"] == "bad_path"
    assert outside.read_text() == "untouched"


def test_save_notes_replaces_only_the_notes_body(rich_vault):
    path = rich_vault / "entities" / "person" / "jane-doe.md"
    before = path.read_text()
    text = "Called her office.\n\n## A heading typed by the journalist\n\nMore."
    assert call("vault.saveNotes", vault=V(rich_vault), path="entities/person/jane-doe", text=text) == {"ok": True}
    after = path.read_text()
    head = before[:before.index("## Notes")]
    assert after.startswith(head) and after.endswith("## Notes\n\nCalled her office.\n\n"
                                                    "## A heading typed by the journalist\n\nMore.\n")
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]
    # The pipeline preserves the section verbatim when it next rewrites the note.
    from watchdog.pipeline import entity_notes
    entity_notes.rebuild(rich_vault, ids={"jane-doe"}, documents_too=False, index_search=False)
    rebuilt = path.read_text()
    assert "Called her office." in rebuilt and "A heading typed by the journalist" in rebuilt
    note = call("vault.note", vault=V(rich_vault), path="entities/person/jane-doe")
    assert note["frontmatter"]["name"] == "Jane Doe"
    entity = call("vault.entity", vault=V(rich_vault), id="jane-doe")
    assert entity["sections"]["notes"].startswith("Called her office.")
    assert "heading typed by the journalist" in entity["sections"]["notes"]
    assert entity["sections"]["summary"].startswith("Director of Acme Corp.")


def test_save_notes_empty_keeps_the_placeholder(rich_vault):
    path = rich_vault / "documents" / "report-one.md"
    original = path.read_text()
    call("vault.saveNotes", vault=V(rich_vault), path="documents/report-one", text="a thought")
    assert "a thought" in path.read_text() and "Reserved for journalist" not in path.read_text()
    call("vault.saveNotes", vault=V(rich_vault), path="documents/report-one", text="  \n ")
    assert path.read_text() == original      # the default placeholder is back, byte for byte


def test_save_notes_empty_keeps_an_existing_custom_comment(rich_vault):
    path = rich_vault / "documents" / "report-two.md"
    text = path.read_text().replace("<!-- Reserved for journalist annotations — never overwritten by ingestion. -->",
                                    "<!-- my own marker -->")
    path.write_text(text)
    call("vault.saveNotes", vault=V(rich_vault), path="documents/report-two", text="")
    assert "<!-- my own marker -->" in path.read_text()


def test_save_notes_adds_the_section_when_missing(rich_vault):
    path = rich_vault / "entities" / "person" / "bob-roe.md"
    path.write_text(path.read_text().split("## Notes")[0].rstrip() + "\n")
    call("vault.saveNotes", vault=V(rich_vault), path="entities/person/bob-roe", text="hello")
    assert path.read_text().endswith("\n\n## Notes\n\nhello\n")


def test_save_notes_ignores_a_notes_heading_inside_a_code_fence(rich_vault):
    path = rich_vault / "documents" / "report-one.md"
    body = path.read_text().replace("## Summary", "```\n## Notes\nnot a heading\n```\n\n## Summary")
    path.write_text(body)
    call("vault.saveNotes", vault=V(rich_vault), path="documents/report-one", text="real")
    after = path.read_text()
    assert "not a heading" in after and after.endswith("## Notes\n\nreal\n")


@pytest.mark.parametrize("path, code", [
    ("briefings/2026-03-03-08-00", "forbidden"), ("hot", "forbidden"), ("context", "forbidden"),
    ("entities", "forbidden"), ("entities/person/nobody", "not_found"), ("../x", "bad_path"),
    (".watchdog/registry/documents", "bad_path"),
])
def test_save_notes_is_limited_to_notes_and_saved_pages(rich_vault, path, code):
    assert call_error("vault.saveNotes", vault=V(rich_vault), path=path, text="x")["code"] == code
    assert not (rich_vault / "x.md").exists()


QUERY_PAGE = """---
id: who-paid
question: Who paid for the pier?
type: Query
---

## Answer

Acme paid ([[documents/report-one|p. 2]]).

## Notes

<!-- Journalist annotations — never overwritten. -->
"""


@pytest.mark.parametrize("folder", ["queries", "wiki"])
def test_save_notes_on_a_saved_page_changes_only_its_notes(rich_vault, folder):
    from watchdog.pipeline import history
    page = rich_vault / folder / "sub" / "who-paid.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(QUERY_PAGE)
    call("vault.saveNotes", vault=V(rich_vault), path=f"{folder}/sub/who-paid", text="Ask the [[entities/person/jane-doe|director]].")
    after = page.read_text()
    assert after.startswith(QUERY_PAGE.split("## Notes")[0])
    assert after.endswith("## Notes\n\nAsk the [[entities/person/jane-doe|director]].\n")
    rows = history.file_history(rich_vault, f"{folder}/sub/who-paid.md")["versions"]
    assert rows[0]["label"] == "Your notes edited in the app" and rows[0]["current"]
    call("vault.saveNotes", vault=V(rich_vault), path=f"{folder}/sub/who-paid", text="")
    assert page.read_text() == QUERY_PAGE          # the skills' placeholder comes back
    assert call_error("vault.saveNotes", vault=V(rich_vault), path=folder, text="x")["code"] == "forbidden"


def test_save_notes_waits_for_the_commit_pass_and_then_reports_busy(rich_vault, monkeypatch):
    import threading
    from watchdog.gui.api import vault as vault_api
    from watchdog.pipeline.write_vault import _registry_lock
    monkeypatch.setattr(vault_api, "_NOTES_LOCK_WAIT", 0.3)
    reg = rich_vault / ".watchdog" / "registry"
    page = rich_vault / "queries" / "who-paid.md"
    page.parent.mkdir(exist_ok=True)
    page.write_text(QUERY_PAGE)
    held, release = threading.Event(), threading.Event()

    def commit_pass():
        with _registry_lock(reg):
            held.set()
            release.wait(5)

    t = threading.Thread(target=commit_pass)
    t.start()
    held.wait(5)
    try:
        err = call_error("vault.saveNotes", vault=V(rich_vault), path="entities/person/jane-doe", text="x")
        assert err["code"] == "busy"
        # A saved page is not the pipeline's, so it never waits on the commit pass.
        call("vault.saveNotes", vault=V(rich_vault), path="queries/who-paid", text="mine")
    finally:
        release.set()
        t.join()
    call("vault.saveNotes", vault=V(rich_vault), path="entities/person/jane-doe", text="x")
    assert (rich_vault / "entities" / "person" / "jane-doe.md").read_text().endswith("## Notes\n\nx\n")


# ── resolveLink ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("target, expected", [
    ("documents/report-one", {"path": "documents/report-one.md", "kind": "document", "sha": SHA1, "page": None}),
    ("documents/report-one|Report One", {"path": "documents/report-one.md", "kind": "document", "sha": SHA1, "page": None}),
    ("entities/person/jane-doe", {"path": "entities/person/jane-doe.md", "kind": "entity", "sha": None, "page": None}),
    ("morgue/acme-corp/annual-report/report-one.pdf#page=3",
     {"path": "morgue/acme-corp/annual-report/report-one.pdf", "kind": "original", "sha": SHA1, "page": 3}),
    ("morgue/acme-corp/annual-report/report-two.md",
     {"path": "morgue/acme-corp/annual-report/report-two.md", "kind": "fulltext", "sha": SHA2, "page": None}),
    ("briefings/2026-03-03-08-00", {"path": "briefings/2026-03-03-08-00.md", "kind": "briefing", "sha": None, "page": None}),
    ("hot", {"path": "hot.md", "kind": "note", "sha": None, "page": None}),
    ("Jane Doe", {"path": "entities/person/jane-doe.md", "kind": "entity", "sha": None, "page": None}),
    ("J. Doe", {"path": "entities/person/jane-doe.md", "kind": "entity", "sha": None, "page": None}),
    ("Report Two", {"path": "documents/report-two.md", "kind": "document", "sha": SHA2, "page": None}),
    ("nothing/here", {"path": None, "kind": "missing", "sha": None, "page": None}),
    ("../../etc/passwd", {"path": None, "kind": "missing", "sha": None, "page": None}),
    ("/etc/passwd", {"path": None, "kind": "missing", "sha": None, "page": None}),
    (".watchdog/registry/documents.json", {"path": None, "kind": "missing", "sha": None, "page": None}),
    ("", {"path": None, "kind": "missing", "sha": None, "page": None}),
])
def test_resolve_link(rich_vault, target, expected):
    assert call("vault.resolveLink", vault=V(rich_vault), target=target) == expected


# ── pipeline state ───────────────────────────────────────────────────────────────

def test_pipeline_state(rich_vault):
    from watchdog.pipeline.preprocess_batch import record_unreadable
    record_unreadable(rich_vault, "bad.pdf", "Docling conversion failed: encrypted")
    p = call("vault.pipeline", vault=V(rich_vault))
    assert [(f["name"], f["path"], f["sidecar"]) for f in p["incoming"]] == [
        ("new-file.pdf", "incoming/new-file.pdf", True), ("nested.docx", "incoming/sub/nested.docx", False)]
    assert p["incoming"][0]["size"] == 8 and p["incoming"][0]["modified"]
    assert p["chew_failed"] == [{"name": "bad.pdf", "path": "incoming/failed/bad.pdf", "size": 3,
                                 "reason": "Docling conversion failed: encrypted"}]
    assert [(s["name"], s["reason"]) for s in p["skipped"]] == [("dup.pdf", "already ingested"),
                                                                ("empty.pdf", None)]
    assert [(q["filename"], q["staged"], q["page_count"]) for q in p["queued"]] == [
        ("queued-staged.pdf", True, 4), ("queued-new.pdf", False, 4)]
    assert p["failed"] == [{"sha": "c" * 64, "filename": "broken.pdf",
                            "reason": "model returned invalid JSON"}]
    assert p["pending_finalization"] == {"docs": 0, "entities": 0}
    assert p["locks"] == {"chew": None, "ingest": None} and p["research_urls"] == 2
    assert p["batch_pending"] is None


def test_pipeline_locks_and_batch(rich_vault):
    (rich_vault / ".watchdog" / ".preprocessing-lock").write_text("pid: cli\n")
    (rich_vault / ".watchdog" / "registry" / ".processing-lock").write_text("pid: cli\n")
    (rich_vault / ".watchdog" / "batch-pending.json").write_text("{}")
    from watchdog.pipeline import batch_extract
    batch_extract.write_state(rich_vault, {"batch_id": "b1", "shas": [SHA1]})
    p = call("vault.pipeline", vault=V(rich_vault))
    assert p["locks"] == {"chew": {"where": "unknown", "host": None, "started_at": None}, "ingest": {"where": "unknown", "host": None, "started_at": None}}
    assert p["stopped_run"] is None
    assert p["batch_pending"]["batch_id"] == "b1"


def test_pipeline_failure_reason_uses_the_latest_log_line(rich_vault):
    log = rich_vault / ".watchdog" / "registry" / "processing.log"
    log.write_text(log.read_text() + "[2026-03-02T10:01:00Z] FAILED broken.pdf: rate limited\n")
    assert call("vault.pipeline", vault=V(rich_vault))["failed"][0]["reason"] == "rate limited"


# ── briefings, files, requests, context ─────────────────────────────────────────

def test_briefings_newest_first_with_kinds(rich_vault):
    rows = call("vault.briefings", vault=V(rich_vault))
    assert [(b["name"], b["kind"]) for b in rows][1:] == [
        ("2026-03-03-08-00", "briefing"), ("leads-2026-03-03", "leads"),
        ("2026-03-01-10-30", "briefing"), ("research-2026-02-01", "research")]
    assert rows[0]["kind"] == "alerts" and rows[0]["path"].startswith("briefings/alerts-")
    assert rows[1]["title"] == "Briefing — 2026-03-03" and rows[1]["date"] == "2026-03-03T08:00:00"
    assert rows[2]["date"] == "2026-03-03"


def test_research_memo_named_by_title_then_mission(rich_vault):
    brief = rich_vault / "briefings"
    (brief / "research-2026-02-01.md").write_text(
        "---\ntype: ResearchMemo\nmission: Find who owns the numbered company.\n---\n\n# Research memo — 2026-02-01\n")
    (brief / "research-2026-02-02.md").write_text(
        "---\ntype: ResearchMemo\ntitle: Owners of the numbered company\nmission: Find who owns it.\n---\n\n# Owners of the numbered company\n")
    (brief / "research-2026-02-03.md").write_text("# Research memo — 2026-02-03\n")
    titles = {b["name"]: b["title"] for b in call("vault.briefings", vault=V(rich_vault))}
    assert titles["research-2026-02-01"] == "Find who owns the numbered company."
    assert titles["research-2026-02-02"] == "Owners of the numbered company"
    assert titles["research-2026-02-03"] == "Research memo — 2026-02-03"
    # Only memos read the mission.
    assert titles["leads-2026-03-03"] == "Investigative leads — 2026-03-03"


def test_briefing_named_by_its_headline_or_what_its_run_added(rich_vault):
    brief = rich_vault / "briefings"
    (brief / "2026-04-04-09-00.md").write_text("---\ntitle: The court dismissed the claim\nfiles_ingested: 2\n---\n\n# The court dismissed the claim\n")
    (brief / "2026-04-01-09-00.md").write_text("---\nfiles_ingested: 4\nnew_entities: 8\n---\n\n# Briefing — 2026-04-01-09-00\n")
    (brief / "2026-04-02-09-00.md").write_text("---\nfiles_ingested: 1\nnew_entities: 0\n---\n\n# Briefing — 2026-04-02-09-00\n")
    (brief / "2026-04-03-09-00.md").write_text("---\nfiles_ingested: 2\nnew_entities: 1\n---\n\n# Briefing — 2026-04-03-09-00\n")
    titles = {b["name"]: b["title"] for b in call("vault.briefings", vault=V(rich_vault))}
    assert titles["2026-04-01-09-00"] == "4 documents added · 8 new entities"
    assert titles["2026-04-04-09-00"] == "The court dismissed the claim"
    assert titles["2026-04-02-09-00"] == "1 document added"
    assert titles["2026-04-03-09-00"] == "2 documents added · 1 new entity"
    # A briefing without the counts keeps its heading.
    assert titles["2026-03-03-08-00"] == "Briefing — 2026-03-03"


def test_notes_lists_queries_and_wiki_pages_newest_first(rich_vault):
    import os
    (rich_vault / "queries").mkdir(exist_ok=True)
    (rich_vault / "wiki").mkdir(exist_ok=True)
    old = rich_vault / "queries" / "who-signed.md"
    old.write_text("# Who signed the loan?\n\nAnswer.\n")
    os.utime(old, (1_700_000_000, 1_700_000_000))
    (rich_vault / "wiki" / "thread.md").write_text("---\ntitle: The land deal\n---\nBody\n")
    (rich_vault / "wiki" / ".hidden.md").write_text("x")
    rows = call("vault.notes", vault=V(rich_vault))
    assert [(r["path"], r["kind"], r["title"]) for r in rows] == [
        ("wiki/thread.md", "wiki", "The land deal"),
        ("queries/who-signed.md", "query", "Who signed the loan?")]


def test_a_saved_answer_without_a_title_is_named_by_its_question_then_its_file_name(rich_vault):
    """Saved answers written before the query skill asked for a `title` showed their file name."""
    (rich_vault / "queries").mkdir(exist_ok=True)
    (rich_vault / "queries" / "lot-14.md").write_text("---\nquestion: Who owns\n  lot 14?\n---\n## Answer\n")
    (rich_vault / "queries" / "harbour-depot-funding.md").write_text("---\nid: x\n---\n## Answer\n")
    titles = {r["path"]: r["title"] for r in call("vault.notes", vault=V(rich_vault))}
    assert titles["queries/lot-14.md"] == "Who owns lot 14?"
    assert titles["queries/harbour-depot-funding.md"] == "Harbour depot funding"


def test_a_records_request_draft_is_its_own_kind(rich_vault):
    (rich_vault / "queries").mkdir(exist_ok=True)
    (rich_vault / "queries" / "request-city-permits.md").write_text("---\ntitle: Permits\n---\n")
    rows = call("vault.notes", vault=V(rich_vault))
    assert [(r["path"], r["kind"]) for r in rows] == [("queries/request-city-permits.md", "request")]


def test_read_file_allow_list(rich_vault):
    ok = ["context.md", "watchlist.md", "requests.md", "log.md", "timeline.md", "index.md",
          "briefings/leads-2026-03-03.md", "queries/x.md", "wiki/y.md"]
    for path in ok:
        r = call("vault.readFile", vault=V(rich_vault), path=path)
        assert set(r) == {"text", "exists"}
    assert call("vault.readFile", vault=V(rich_vault), path="context.md") == {
        "text": "# Context\n\nAbout Acme.\n", "exists": True}
    assert call("vault.readFile", vault=V(rich_vault), path="index.md")["exists"] is False
    for bad in ("hot.md", "entities/person/jane-doe.md", ".watchdog/registry/documents.json", "../x", "/etc/passwd",
                "briefings/../context.md/../hot2.md", "documents/report-one.md"):
        assert call_error("vault.readFile", vault=V(rich_vault), path=bad)["code"] in ("forbidden", "bad_path")


def test_write_file_only_context_and_watchlist(rich_vault):
    call("vault.writeFile", vault=V(rich_vault), path="context.md", text="New context\n")
    call("vault.writeFile", vault=V(rich_vault), path="watchlist.md", text="Term\n")
    assert (rich_vault / "context.md").read_text() == "New context\n"
    assert (rich_vault / "watchlist.md").read_text() == "Term\n"
    assert not [p for p in rich_vault.iterdir() if p.name.endswith(".tmp")]
    for bad in ("hot.md", "requests.md", "entities/person/jane-doe.md", "../context.md", "briefings/x.md",
                "/tmp/evil"):
        assert call_error("vault.writeFile", vault=V(rich_vault), path=bad, text="x")["code"] in (
            "forbidden", "bad_path")
    assert (rich_vault / "hot.md").read_text().startswith("# Hot cache")


def test_write_file_creates_a_missing_context(rich_vault):
    (rich_vault / "context.md").unlink()
    call("vault.writeFile", vault=V(rich_vault), path="context.md", text="fresh")
    assert call("vault.readFile", vault=V(rich_vault), path="context.md")["text"] == "fresh"


def test_requests(rich_vault):
    r = call("vault.requests", vault=V(rich_vault))
    assert r["resolved_count"] == 1 and len(r["open"]) == 1
    item = r["open"][0]
    assert item["what"] == "The 2019 board minutes" and item["why"] == "Would fix the appointment date"
    assert item["likely_source"] == "Registry" and item["rid"].startswith("request:")
    assert item["cited_in"] == [{"sha": SHA1, "filename": "report-one.pdf", "note": "documents/report-one"}]


def test_add_context_files_copies_without_clobbering(rich_vault, tmp_path):
    """Background files are copied into context/ (D342); the originals stay, a taken name gets a
    number, and a folder is skipped."""
    src = tmp_path / "out"
    src.mkdir()
    (src / "background.txt").write_text("second copy")
    (src / "story.pdf").write_bytes(b"%PDF-1")
    r = call("vault.addContextFiles", vault=V(rich_vault),
             paths=[str(src / "background.txt"), str(src / "story.pdf"), str(src)])
    assert r == {"added": ["background-2.txt", "story.pdf"], "skipped": ["out"]}
    assert (rich_vault / "context" / "background-2.txt").read_text() == "second copy"
    assert (src / "story.pdf").exists()


def test_context_missing_until_the_brief_has_text(rich_vault):
    (rich_vault / "context.md").write_text("  \n")
    assert call("vault.summary", vault=V(rich_vault))["context_missing"] is True
    (rich_vault / "context.md").write_text("# Case — context\n\nI want to understand who owns Acme.\n")
    assert call("vault.summary", vault=V(rich_vault))["context_missing"] is False


def test_the_blank_form_is_not_a_brief(rich_vault):
    text = call("vault.briefForm", vault=V(rich_vault))["text"]
    assert "## Key questions" in text
    (rich_vault / "context.md").write_text(text)
    assert call("vault.summary", vault=V(rich_vault))["context_missing"] is True


def test_context_files_skip_hidden(rich_vault):
    (rich_vault / "context" / "sub").mkdir()
    (rich_vault / "context" / "sub" / "b.pdf").write_bytes(b"1234")
    rows = call("vault.contextFiles", vault=V(rich_vault))
    assert [r["name"] for r in rows] == ["background.txt", "sub/b.pdf"]
    assert rows[1]["size"] == 4 and rows[1]["modified"]


# ── a vault produced by the real ingest ─────────────────────────────────────────

def test_real_pipeline_vault(tmp_path, monkeypatch):
    vault = _run_fixture_ingest(tmp_path, monkeypatch)
    v = V(vault)
    s = call("vault.summary", vault=v)
    assert s["totals"]["documents"] == 2 and s["totals"]["entities"] == 1
    assert s["briefing"]["path"].startswith("briefings/") and s["headline"] == s["briefing"]["title"] == "Early days"
    docs = call("vault.documents", vault=v)
    assert {d["filename"] for d in docs} == {"alpha.pdf", "beta.pdf"}
    alpha = next(d for d in docs if d["filename"] == "alpha.pdf")
    assert alpha["title"] == "Acme Annual Report" and alpha["date_of_document"] == "2024-01-15"
    assert alpha["original"].endswith("alpha.pdf") and alpha["fulltext"].endswith("alpha.md")
    detail = call("vault.document", vault=v, sha=alpha["sha"])
    assert detail["facts"][0]["fact"] == "Filed in 2024" and detail["facts"][0]["page"] == 1
    assert detail["pages"][0]["text"].startswith("Acme Corp filed an annual report")
    assert [e["id"] for e in detail["entities"]] == ["acme-corp"]
    ents = call("vault.entities", vault=v)
    assert ents[0]["id"] == "acme-corp" and ents[0]["doc_count"] == 2
    # Only synthesis writes a summary (the fixture's model returns none); an extraction's own
    # per-entity summary is no longer written into the note (D280).
    assert ents[0]["type"] == "organization" and ents[0]["has_summary"] is False
    ent = call("vault.entity", vault=v, id="acme-corp")
    assert len(ent["documents"]) == 2 and ent["sections"]["notes"].startswith("<!--")
    assert call("vault.graph", vault=v)["nodes"][0]["id"] == "acme-corp"
    assert call("vault.timeline", vault=v) == {"events": []}
    assert len(call("vault.briefings", vault=v)) == 1
    note = call("vault.note", vault=v, path=ent["note"])
    assert note["kind"] == "entity" and note["title"] == "Acme Corp"
    assert call("vault.resolveLink", vault=v, target=alpha["note"])["sha"] == alpha["sha"]
    # Annotating through the app survives the pipeline's own rewrite of the note.
    call("vault.saveNotes", vault=v, path=ent["note"], text="Checked the filing.")
    assert _extract_notes_section(vault / f"{ent['note']}.md").strip().endswith("Checked the filing.")
    assert call("vault.pipeline", vault=v)["queued"] == []
    assert os.path.isdir(vault)


def test_current_state_rpc_is_the_reader_version(rich_vault):
    out = call("vault.currentState", vault=V(rich_vault))
    assert "## The record" in out["text"] and "## Citing" not in out["text"]
    assert "## Citing" in call("vault.sessionPrimer", vault=V(rich_vault))["text"]


# ── D293: locks clear themselves; the app reports holders, never offers to unlock ────────────

def _dead_pid() -> int:
    import subprocess
    import sys
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _lock_text(pid: int, *, machine: str | None = None, host: str | None = None, label="cli") -> str:
    from datetime import datetime, timezone
    from watchdog.pipeline import locks
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (f"pid: {pid}\nhost: {host or locks.hostname()}\nmachine: {machine or locks.machine_id()}\n"
            f"label: {label}\nstarted_at: {now}\n")


@pytest.fixture
def _no_notes():
    from watchdog.gui import runlocks
    runlocks._NOTES.clear()
    yield
    runlocks._NOTES.clear()


def test_pipeline_clears_a_dead_runs_lock_and_says_so_once(rich_vault, _no_notes):
    from watchdog.pipeline import locks
    if locks.machine_id() is None:
        pytest.skip("no machine id on this platform")
    lock = rich_vault / ".watchdog" / "registry" / ".processing-lock"
    lock.write_text(_lock_text(_dead_pid()))
    p = call("vault.pipeline", vault=V(rich_vault))
    assert not lock.exists()
    assert p["locks"] == {"chew": None, "ingest": None}
    assert p["stopped_run"].startswith("A run stopped before it finished.")
    # Still there on the next look, until a new run starts.
    assert call("vault.pipeline", vault=V(rich_vault))["stopped_run"] == p["stopped_run"]
    from watchdog.gui.runlocks import forget_note
    forget_note(rich_vault)
    assert call("vault.pipeline", vault=V(rich_vault))["stopped_run"] is None


def test_a_run_the_reporter_stopped_gets_no_note(rich_vault, _no_notes, monkeypatch):
    from watchdog.gui import jobs
    from watchdog.pipeline import locks
    if locks.machine_id() is None:
        pytest.skip("no machine id on this platform")
    pid = _dead_pid()

    class _Proc:
        def __init__(self, pid):
            self.pid = pid

    job = jobs.Job(rich_vault, "add", {}, "Add documents", "add")
    job.proc, job.cancel_requests, job.state = _Proc(pid), 2, "cancelled"
    monkeypatch.setitem(jobs.MANAGER.jobs, job.id, job)
    (rich_vault / ".watchdog" / ".preprocessing-lock").write_text(_lock_text(pid, label="chew"))
    p = call("vault.pipeline", vault=V(rich_vault))
    assert p["locks"]["chew"] is None and p["stopped_run"] is None


def test_a_live_run_here_and_one_on_another_computer(rich_vault, _no_notes):
    import os
    from watchdog.pipeline import locks
    (rich_vault / ".watchdog" / ".preprocessing-lock").write_text(locks.lock_contents("chew"))
    (rich_vault / ".watchdog" / "registry" / ".processing-lock").write_text(
        _lock_text(os.getpid(), machine="0123456789abcdef", host="newsroom-laptop"))
    p = call("vault.pipeline", vault=V(rich_vault))
    here = "here" if locks.machine_id() else "elsewhere"
    assert p["locks"]["chew"]["where"] == here
    assert p["locks"]["ingest"]["where"] == "elsewhere"
    assert p["locks"]["ingest"]["host"] == "newsroom-laptop"
    assert p["stopped_run"] is None


def test_a_stopped_run_note_survives_a_run_on_another_computer_that_was_already_going(rich_vault, _no_notes):
    from datetime import datetime, timedelta, timezone
    from watchdog.pipeline import locks
    if locks.machine_id() is None:
        pytest.skip("no machine id on this platform")
    (rich_vault / ".watchdog" / "registry" / ".processing-lock").write_text(_lock_text(_dead_pid()))
    earlier = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (rich_vault / ".watchdog" / ".preprocessing-lock").write_text(
        f"pid: 7\nhost: newsroom-laptop\nmachine: 0123456789abcdef\nlabel: chew\nstarted_at: {earlier}\n")
    p = call("vault.pipeline", vault=V(rich_vault))
    assert p["locks"]["chew"]["where"] == "elsewhere"
    assert p["stopped_run"] is not None
    # A run that starts after the note replaces it.
    later = (datetime.now(timezone.utc) + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (rich_vault / ".watchdog" / ".preprocessing-lock").write_text(
        f"pid: 7\nhost: newsroom-laptop\nmachine: 0123456789abcdef\nlabel: chew\nstarted_at: {later}\n")
    assert call("vault.pipeline", vault=V(rich_vault))["stopped_run"] is None


def test_one_question_starts_a_brief_and_never_replaces_one(rich_vault):
    from watchdog import brief
    v = rich_vault
    (v / "context.md").write_text(brief.form("Example"), encoding="utf-8")       # a blank form is no brief
    assert call_error("vault.startBrief", vault=str(v), question="  ")["code"] == "bad_params"
    call("vault.startBrief", vault=str(v), question="Who owns the lot?\n\nAnd since when?")
    assert "Who owns the lot?\n\nAnd since when?" in brief.read(v)
    assert call_error("vault.startBrief", vault=str(v), question="Something else")["code"] == "changed"
    assert "Something else" not in brief.read(v)
