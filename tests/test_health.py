"""The investigation's integrity check (`watchdog/health.py`, D463) and the look-ups that replace
reading the registry files (D464), on the demo investigation and on a large made-up one."""

import json
import shutil

import pytest

from watchdog import health, session_tools
from watchdog.pipeline import entity_facts
from watchdog.session_tools import SessionTools, ToolError
from tests.demo_support import copy_demo


@pytest.fixture(scope="module")
def demo(demo_build, tmp_path_factory):
    root, _ = demo_build
    return copy_demo(root, tmp_path_factory.mktemp("health-demo") / "copy")[0]


@pytest.fixture
def vault(demo, tmp_path):
    copy = tmp_path / "v"
    shutil.copytree(demo, copy)
    entity_facts.clear_cache()
    return copy


def _edit(vault, name, change):
    path = vault / ".watchdog" / "registry" / name
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def test_a_sound_investigation_is_healthy(vault):
    out = json.loads(SessionTools(vault).check_vault())
    assert out["healthy"] is True and not out["missing_notes"] and not out["dead_links"]
    assert out["checked"]["documents"] == out["checked"]["document_notes"] > 0
    waiting = out["waiting_on_the_reporter"]
    assert waiting["contradictions"] and waiting["possible_duplicates"]


def test_each_kind_of_damage_is_found(vault):
    (vault / "documents" / "council-minutes-2022-02-08.md").unlink()
    (vault / "entities" / "person" / "stray.md").write_text("---\nid: stray\n---\n")
    note = vault / "entities" / "person" / "robert-delacroix.md"
    note.write_text(note.read_text().replace("\ndate_first_seen:", "\nother:"))
    (vault / "queries").mkdir(exist_ok=True)
    (vault / "queries" / "q.md").write_text("[[documents/gone#^f-1|p. 1]] [[robert-delacroix]] [[../../etc/passwd]] "
                                            "[[entities/person/never-profiled|N]] [[context]]")
    _edit(vault, "manifest.json", lambda m: (m.pop("pier-9"), m["leonard-pike"].update(name="Other")))
    _edit(vault, "registry.json", lambda r: r.update(document_count=99))
    (vault / "timeline.md").unlink()
    out = health.check(vault)
    assert [m["note"] for m in out["missing_notes"]] == ["documents/council-minutes-2022-02-08"]
    assert out["orphaned_notes"] == ["entities/person/stray"]
    assert out["missing_fields"] == [{"note": "entities/person/robert-delacroix", "fields": ["date_first_seen"]}]
    from_q = {d["link"] for d in out["dead_links"] if d["in"] == "queries/q"}
    assert from_q == {"documents/gone", "../../etc/passwd"}       # a bare name resolves, as in Obsidian
    problems = {m.get("entity"): m["problem"] for m in out["index_mismatches"]}
    assert problems["pier-9"] == "missing from manifest.json" and "name" in problems["leonard-pike"]
    assert "document_count 99" in problems[None] and out["missing_files"] == ["timeline.md"]
    assert json.loads(SessionTools(vault).check_vault())["healthy"] is False


def test_find_entities_filters_and_gives_the_documents_own_dates(vault):
    tools = SessionTools(vault)
    one = json.loads(tools.find_entities(name="l. pike"))["entities"]             # an alias
    assert [e["id"] for e in one] == ["leonard-pike"]
    assert one[0]["note"] == "entities/person/leonard-pike" and one[0]["first_document"] == "2022-02-08"
    people = json.loads(tools.find_entities(type="person", min_documents=3))["entities"]
    assert people and all(e["type"] == "person" and e["documents"] >= 3 for e in people)
    directors = json.loads(tools.find_entities(relationship="director of", type="person"))["entities"]
    assert "7714882-holdings-ltd" in {r["with_id"] for e in directors for r in e["matching_relationships"]}
    from watchdog.pipeline import hidden
    hidden.run_hide(vault, ["leonard-pike"])
    gone = json.loads(tools.find_entities(name="leonard pike"))
    assert gone["matched"] == 0 and "removed" in gone


def test_a_quiet_gap_is_read_from_document_dates():
    from watchdog.session_lookup import _quiet_gap
    assert _quiet_gap(["2010-05", "2012-01-01", "2019", "2020-02-02"]) == {"from": "2012-01-01", "to": "2019", "years": 7.0}
    assert _quiet_gap(["2019-01-01", "2021-12-01"]) is None and _quiet_gap(["2020"]) is None


def test_find_documents_filters(vault):
    tools = SessionTools(vault)
    out = json.loads(tools.find_documents(entity="Pier 9", document_type="minutes"))
    assert out["matched"] == 2 and [d["date"] for d in out["documents"]] == ["2022-02-08", "2022-04-26"]
    dated = json.loads(tools.find_documents(date_from="2022-05", date_to="2022-05"))["documents"]
    assert dated and all(d["date"].startswith("2022-05") for d in dated)
    assert json.loads(tools.find_documents(without_entities=True))["matched"] == 0


def test_find_documents_by_batch_and_by_when_they_were_added(vault):
    """D507: what a briefing's batch brought in, or what is new since a day, with summaries."""
    from watchdog import session_lookup as lk
    from watchdog.overview import run_briefings
    tools = SessionTools(vault)
    newest, first = run_briefings(vault)
    batches = [lk.briefing_documents(vault, f"briefings/{b.stem}.md") for b in (first, newest)]
    docs = lk.documents(vault)
    assert all(batches) and not batches[0] & batches[1] and batches[0] | batches[1] == set(docs)
    out = json.loads(tools.find_documents(briefing=f"briefings/{newest.stem}"))
    assert out["matched"] == len(batches[1]) and all(d["summary"] and d["added"] for d in out["documents"])
    # Without a list on the page, or with one cut short, the days they were added decide.
    registry = vault / ".watchdog" / "registry" / "documents.json"
    records = json.loads(registry.read_text())
    for sha in batches[0]:                       # the demo adds both batches within one minute
        records[sha]["ingested_at"] = "2020-01-01T12:00:00Z"
    registry.write_text(json.dumps(records))
    first.rename(first.with_name("2020-01-02-12-00.md"))
    text = newest.read_text(encoding="utf-8")
    newest.write_text(text.replace("## Documents added", "## Elsewhere"), encoding="utf-8")
    assert lk.briefing_documents(vault, newest.stem) == batches[1]
    everything = json.loads(tools.find_documents())["documents"]
    assert max(len(d["summary"] or "") for d in everything) <= lk.SUMMARY_CHARS + 1
    day = max(d["added"] for d in everything)
    since = json.loads(tools.find_documents(added_from=day))["documents"]
    assert since and {d["added"] for d in since} == {day}
    with pytest.raises(Exception, match="no briefing"):
        tools.find_documents(briefing="briefings/1999-01-01-00-00")


def test_leads_leave_out_what_review_set_aside(vault):
    from watchdog.pipeline import worth
    tools = SessionTools(vault)
    before = json.loads(tools.leads("contradictions"))
    rid = before["contradictions"][0]["callouts"][0]["rid"]
    path = vault / ".watchdog" / "registry" / worth.STATE_FILE
    state = worth.load(vault)
    state["items"][rid] = {"place": sorted(worth.SET_ASIDE)[0], "title": "x"}
    path.write_text(json.dumps(state))
    after = json.loads(raw := tools.leads("contradictions"))
    assert rid not in raw and "1 contradiction(s) are left out" in after["set_aside"]


@pytest.fixture
def large(vault):
    """The demo with 2,000 more entities, each naming one never profiled, and 500 more documents."""
    def entities(e):
        for n in range(2000):
            e[f"company-{n}"] = {
                "id": f"company-{n}", "name": f"Numbered Company {n} Ltd.", "type": "organization",
                "aliases": [f"Company {n}"], "appears_in": [f"{n % 500:064d}"], "timeline_events": [],
                "note_path": f"entities/organization/company-{n}", "contradictions": [],
                "roles": [{"relationship": "Director", "target_id": f"unknown-{n}", "target_name": f"Unknown Person {n}",
                           "source_sha256": f"{n % 500:064d}", "page": 1, "basis": "inferred"}]}

    def documents(d):
        for n in range(500):
            d[f"{n:064d}"] = {"filename": f"filing-{n}.pdf", "title": f"Annual filing number {n}",
                              "document_type": "Corporate Filing", "document_note": f"documents/filing-{n}",
                              "page_count": 3, "entities_extracted": [f"company-{n}"]}
    _edit(vault, "entities.json", entities)
    _edit(vault, "documents.json", documents)
    entity_facts.clear_cache()
    return vault


def _all(call, key):
    """Every row of a paged look-up, checking that each reply fits."""
    rows, start = [], 0
    while start is not None:
        raw = call(start)
        assert len(raw) <= session_tools.SEARCH_MAX_CHARS
        out = json.loads(raw)
        rows += out[key]
        start = out.get("next_start")
        start = start.get(key) if isinstance(start, dict) else start
    return rows


def test_a_large_investigation_is_read_in_parts_that_fit(large):
    tools = SessionTools(large)
    ents = _all(lambda s: tools.find_entities(start=s, limit=300), "entities")
    assert len({e["id"] for e in ents}) == len(ents) > 2000
    docs = _all(lambda s: tools.find_documents(start=s, limit=300), "documents")
    assert len({d["note"] for d in docs}) == len(docs) == 514
    first = json.loads(raw := tools.leads())
    assert len(raw) <= session_tools.SEARCH_MAX_CHARS and first["counts"]["unprofiled"] >= 2000
    assert set(first["next_start"]) == {"unprofiled", "inferred"} and first["contradictions"]
    leads = _all(lambda s: tools.leads("unprofiled", s), "unprofiled")
    assert len({u["id"] for u in leads}) == first["counts"]["unprofiled"]
    raw = tools.check_vault()
    out = json.loads(raw)
    assert len(raw) <= session_tools.SEARCH_MAX_CHARS and out["missing_notes"]["count"] == 2500


def test_a_look_up_past_the_end_says_so(vault):
    tools = SessionTools(vault)
    for call in (lambda: tools.find_entities(start=9999), lambda: tools.find_documents(start=9999),
                 lambda: tools.leads("isolated", 9999)):
        with pytest.raises((ToolError, ValueError), match="past the last"):
            call()
    with pytest.raises(ToolError, match="`kind`"):
        tools.leads("nonsense")


def test_no_command_tells_a_session_to_read_the_registry_files():
    """D464: they pass Claude Code's limit for one file read at a few hundred entities."""
    from pathlib import Path
    import watchdog
    skills = Path(watchdog.__file__).parent / "skills"
    for f in [*skills.glob("watchdog-*.md"), skills.parent / "templates/vault/CLAUDE.md"]:
        text = f.read_text(encoding="utf-8")
        assert ".watchdog/registry/entities.json" not in text and ".watchdog/registry/manifest.json" not in text, f.name
        assert ".watchdog/registry/documents.json" not in text, f.name


def test_the_app_shows_only_what_is_damaged_in_plain_words(demo_build, tmp_path):
    from tests.demo_support import copy_demo
    vault, _home = copy_demo(demo_build[0], tmp_path / "copy")
    before = {p["kind"] for p in health.for_reporter(vault)["problems"]}
    note = next((vault / "documents").glob("*.md"))
    note.unlink()
    report = health.for_reporter(vault)
    missing = next(p for p in report["problems"] if p["kind"] == "missing_notes")
    assert "missing_notes" not in before and missing["count"] == 1
    assert note.stem in missing["examples"][0] and "Repair" in missing["fix"]
    # The links to that note are the same problem, not something to correct by hand.
    assert {p["kind"] for p in report["problems"]} - before == {"missing_notes"}
    assert report["checked"]["documents"] > 0
