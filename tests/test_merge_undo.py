"""Undo merge (D280): a merge is split back exactly, by what its log entry recorded."""

import json
import shutil

import pytest

from watchdog.pipeline import entity_facts, entity_notes, merge_entities, merge_log, merge_undo
from watchdog.pipeline.identity import pair_id
from tests.demo_support import copy_demo



@pytest.fixture(scope="module")
def demo(demo_build, tmp_path_factory):
    root, stdout = demo_build
    vault, home = copy_demo(root, tmp_path_factory.mktemp("demo-undo") / "copy")
    return vault


@pytest.fixture
def vault(demo, tmp_path):
    copy = tmp_path / "v"
    shutil.copytree(demo, copy)
    entity_facts.clear_cache()
    return copy


def _entities(vault):
    return json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())


def _facts(vault, eid):
    entity_facts.clear_cache()
    return {f["id"] for f in entity_facts.FactIndex(vault).facts_for(eid)}


def _merge(vault, rule):
    return next(m for m in merge_log.load(vault)["merges"] if m.get("rule") == rule)


def test_undo_splits_a_rule_merge_back_exactly(vault):
    m = _merge(vault, "same-identifier")
    keep = m["keep"]["id"]
    before = _facts(vault, keep)
    out = merge_undo.undo(vault, m["id"], by="Test Reporter")
    split = out["split_id"]
    ents = _entities(vault)
    assert split in ents and keep in ents
    kept, moved = _facts(vault, keep), _facts(vault, split)
    assert kept | moved == before and moved and kept
    assert not kept & moved                         # no fact was about both before the merge
    # Each moved fact is one the merged record's documents tagged with the merged id.
    changed = {c["sha"] for c in m["undo"]["changes"]}
    assert set(ents[split]["appears_in"]) <= changed | set((m["undo"].get("entry") or {}).get("appears_in") or [])
    # The log records the undo, the pair is never merged automatically again, and merges.md says so.
    logged = next(x for x in merge_log.load(vault)["merges"] if x["id"] == m["id"])
    assert logged["undone"]["by"] == "Test Reporter" and logged["undone"]["split_id"] == split
    from watchdog.pipeline import resolutions
    assert pair_id(keep, split) in resolutions.resolved_ids(vault)
    assert "**Undone**" in (vault / "merges.md").read_text()
    # Both notes exist and are what a rebuild gives.
    notes = {p: p.read_text() for p in (vault / "entities").rglob("*.md")}
    entity_notes.rebuild(vault, index_search=False)
    assert notes == {p: p.read_text() for p in (vault / "entities").rglob("*.md")}
    # Undoing twice is refused, with the reason.
    with pytest.raises(merge_undo.UndoRefused, match="already been undone"):
        merge_undo.undo(vault, m["id"])


def test_undo_of_a_reporter_merge_restores_the_record_and_leaves_notes_on_the_survivor(vault):
    ents = _entities(vault)
    keep, other = "leonard-pike", "dana-whitcombe"     # two committed people, merged by hand
    facts_keep, facts_other = _facts(vault, keep), _facts(vault, other)
    merge_entities.run(vault, keep, other)
    assert other not in _entities(vault)
    assert _facts(vault, keep) == facts_keep | facts_other           # the log leads old tags here
    note = vault / f"{ents[keep]['note_path']}.md"
    note.write_text(note.read_text().replace(
        "<!-- Journalist annotations — never overwritten by ingestion. -->", "Written after the merge."))

    m = next(x for x in merge_log.load(vault)["merges"] if x["merged"]["id"] == other
             and x["decided_by"] == "reporter")
    out = merge_undo.undo(vault, m["id"])
    assert out["split_id"] == other
    after = _entities(vault)
    assert after[other]["name"] == ents[other]["name"]
    assert set(after[other]["appears_in"]) == set(ents[other]["appears_in"])
    assert _facts(vault, keep) == facts_keep and _facts(vault, other) == facts_other
    assert "Written after the merge." in note.read_text()               # notes stay on the survivor
    # Every relationship, on every record, points where it pointed before the merge.
    def links(reg):
        return {eid: sorted({((r.get("relationship") or "").lower(), r.get("target_id"),
                              bool(r.get("is_reverse"))) for r in e.get("roles") or []})
                for eid, e in reg.items()}
    assert links(after) == links(ents)
    other_note = (vault / f"{after[other]['note_path']}.md").read_text()
    assert "merged_into" not in other_note and "## Facts" in other_note


def test_undo_is_refused_when_it_cannot_be_done_correctly(vault):
    data = merge_log.load(vault)
    inside = dict(data["merges"][0], undo={"version": 2, "available": False, "reason": "Merged inside one document."})
    assert merge_undo.check(vault, inside) == "Merged inside one document."
    gone = dict(data["merges"][0], keep={"id": "no-such-entity"})
    assert "merged into another" in merge_undo.check(vault, gone)
    # A document processed again since the merge: the recorded items no longer match.
    m = _merge(vault, "same-identifier")
    sha = m["undo"]["changes"][0]["sha"]
    path = vault / ".watchdog" / "extracted" / f"{sha}.json"
    art = json.loads(path.read_text())
    for e in art["entities"]:
        e["id"] = "something-else"
    path.write_text(json.dumps(art))
    assert "processed again" in merge_undo.check(vault, m)


def test_every_demo_merge_is_either_undoable_or_refused_with_a_reason(vault):
    ents = _entities(vault)
    reasons = [merge_undo.check(vault, m, ents) for m in merge_log.load(vault)["merges"]]
    assert reasons.count(None) >= 40
    assert all(r is None or r.endswith(".") for r in reasons)


def test_the_operation_reports_a_refusal(vault):
    from watchdog import ops
    with pytest.raises(SystemExit) as e:
        ops.run("undo-merge", {"id": "merge:nope"}, ops.CollectingReporter(), vault)
    assert "not in this investigation's merge log" in str(e.value.code)


def test_the_app_starts_undo_as_a_job_and_refuses_with_the_reason(vault, monkeypatch):
    from tests.gui_support import call, call_error
    from watchdog.gui import jobs
    started = []
    monkeypatch.setattr(jobs.MANAGER, "start", lambda v, op, params, label, kind=None: (
        started.append((op, params)) or type("J", (), {"to_dict": lambda self: {"id": "j"}})()))
    monkeypatch.setattr("watchdog.gui.vaultio.require_granted", lambda p: None)
    log = call("review.mergeLog", vault=str(vault))
    ok = next(m for m in log["merges"] if m["undo_available"])
    refused = next(m for m in log["merges"] if not m["undo_available"])
    assert refused["undo_reason"]
    assert call("jobs.undoMerge", vault=str(vault), id=ok["id"]) == {"id": "j"}
    assert started[0] == ("undo-merge", {"id": ok["id"]})
    assert call_error("jobs.undoMerge", vault=str(vault), id=refused["id"])["code"] == "cannot_undo"


def test_the_entity_page_gets_every_fact_and_the_ai_summary(vault, monkeypatch):
    from tests.gui_support import call
    monkeypatch.setattr("watchdog.gui.vaultio.require_granted", lambda p: None)
    e = call("vault.entity", vault=str(vault), id="leonard-pike")
    assert len(e["facts"]) == len(_facts(vault, "leonard-pike")) >= 10
    first = e["facts"][0]
    assert first["id"].startswith("fact:1:") and first["sha"] and first["title"]
    assert {"passage", "passage_method", "mark", "doc_date"} <= set(first)
    assert any(f["mark"] for f in e["facts"])
    assert e["synthesis"]["by"] == "model" and e["synthesis"]["summary"]
    assert e["sections"]["summary"]                    # the note's AI-written section, for older readers


def _tags(vault):
    """Whose event each raw timeline line is: (document, date, event) -> the entities it names."""
    return {(r["source_sha256"], r["date"], r["event"]): set(r["entity_ids"])
            for p in (vault / ".watchdog" / "timeline").rglob("*.ndjson")
            for r in map(json.loads, p.read_text().splitlines()) if r.get("entity_ids")}


def _dates(entity):
    return sorted((e["date"], e["event"], e.get("page"), e.get("source_sha256"))
                  for e in entity["timeline_events"])


def _merge_by_hand(vault, keep, other):
    merge_entities.run(vault, keep, other)
    return next(m for m in merge_log.load(vault)["merges"]
                if m["merged"]["id"] == other and m["decided_by"] == "reporter")


def test_undo_gives_each_timeline_event_back_to_the_person_it_was_about(vault):
    keep, other = "leonard-pike", "dana-whitcombe"
    tags, ents = _tags(vault), _entities(vault)
    theirs = [k for k, ids in tags.items() if other in ids]
    both = [k for k in theirs if keep in tags[k]]
    assert theirs and ents[other]["timeline_events"] and ents[keep]["timeline_events"]
    m = _merge_by_hand(vault, keep, other)
    merged = _tags(vault)
    assert all(other not in ids for ids in merged.values())
    assert all(keep in merged[k] for k in theirs)
    merge_undo.undo(vault, m["id"])
    assert _tags(vault) == tags                    # the survivor keeps its own, and only its own
    assert all({keep, other} <= tags[k] for k in both)
    after = _entities(vault)
    for eid in (keep, other):
        assert _dates(after[eid]) == _dates(ents[eid])


def test_undo_of_a_rule_merge_moves_its_timeline_events_with_their_facts(vault):
    """A merge made while a batch was added rewrote the documents' own tags; the events follow the
    facts back, and nothing else on the timeline changes."""
    moved_any = False
    for m in [m for m in merge_log.load(vault)["merges"] if merge_undo.check(vault, m) is None]:
        copy_tags = _tags(vault)
        keep = m["keep"]["id"]
        changed = {c["sha"] for c in m["undo"]["changes"]}
        split = merge_undo.undo(vault, m["id"])["split_id"]
        entity_facts.clear_cache()
        facts = {}
        for f in entity_facts.FactIndex(vault).facts_for(split):
            if f.get("date"):
                facts[(f["sha"], f["date"], f["fact"])] = f
        after = _tags(vault)
        assert after.keys() == copy_tags.keys()
        got = {k for k, ids in after.items() if split in ids}
        assert got == {k for k in after if k in facts}
        for k, ids in after.items():
            if k[0] not in changed:
                assert ids == copy_tags[k] or split in ids
            assert ids - {split} == copy_tags[k] - {split} or (k in got and keep in copy_tags[k])
        moved_any |= bool(got)
        if moved_any:
            break
    assert moved_any


def test_a_fact_about_both_records_stays_with_both(tmp_path):
    """Tags recorded before the merge decide: a fact about both people is still about both, one
    about the merged person alone goes to them alone, and other people's tags are left as they are."""
    path = tmp_path / ".watchdog" / "extracted" / "s.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "document": {"key_facts": [{"entities": ["a", "c"]}, {"entities": ["a"]}, {"entities": ["a"]}]},
        "entities": [{"id": "a", "roles": []}, {"id": "c", "roles": [{"target_id": "a"}, {"target_id": "a"}]}]}))
    change = {"sha": "s", "ids": ["b"], "entities": [], "facts": [[0, ["a", "b", "c"]], [1, ["b"]]],
              "roles": [[1, 1]]}
    art = merge_undo._retag(tmp_path, change, "a", "b", "b2")
    assert [f["entities"] for f in art["document"]["key_facts"]] == [["a", "b2", "c"], ["b2"], ["a"]]
    assert [r["target_id"] for r in art["entities"][1]["roles"]] == ["a", "b2"]
    assert json.loads(path.read_text()) == art


def test_undo_refuses_a_merge_log_written_by_a_newer_version(vault):
    m = _merge(vault, "same-identifier")
    data = merge_log.load(vault)
    data["schema_version"] = merge_log.SCHEMA_VERSION + 1
    merge_log.path(vault).write_text(json.dumps(data))
    before = {p: p.read_bytes() for p in vault.rglob("*") if p.is_file()
              and "history" not in p.parts and p.suffix != ".lock"}
    with pytest.raises(merge_undo.UndoRefused, match="newer version of Watchdog"):
        merge_undo.undo(vault, m["id"])
    assert all(p.read_bytes() == b for p, b in before.items())


def test_undo_is_refused_when_what_moved_cannot_be_identified(vault):
    m = _merge(vault, "same-identifier")
    keep = m["keep"]["id"]
    change = next(c for c in m["undo"]["changes"] if c["facts"])
    path = vault / ".watchdog" / "extracted" / f"{change['sha']}.json"
    original = path.read_text()
    assert merge_undo.check(vault, m) is None

    art = json.loads(original)                      # a moved fact no longer names the survivor
    i = change["facts"][0][0]
    art["document"]["key_facts"][i]["entities"] = ["someone-else"]
    path.write_text(json.dumps(art))
    assert "processed again" in merge_undo.check(vault, m)

    art = json.loads(original)                      # nor is it there at all
    art["document"]["key_facts"] = art["document"]["key_facts"][:i]
    path.write_text(json.dumps(art))
    assert "processed again" in merge_undo.check(vault, m)

    art = json.loads(original)                      # a relationship that moved points elsewhere
    art["entities"].append({"id": "x", "name": "X", "roles": [{"target_id": "someone-else"}]})
    path.write_text(json.dumps(art))
    n = len(art["entities"]) - 1
    for j in (0, 1):                                # the wrong target, then a role that is gone
        role = {**m, "undo": {**m["undo"], "changes": [{**change, "roles": [[n, j]]}]}}
        assert "processed again" in merge_undo.check(vault, role)

    path.unlink()
    assert "no longer has its stored extraction" in merge_undo.check(vault, m)
    empty = {**m, "undo": {"changes": []}}
    assert keep and "nothing to split back" in merge_undo.check(vault, empty)


def test_a_split_record_never_takes_an_id_in_use(vault):
    """The merged id is free again after most merges. When another record has it, a merge of two
    saved records is refused, and one made while a batch was added gets an id of its own."""
    keep, other = "leonard-pike", "dana-whitcombe"
    ents = _entities(vault)
    saved = _merge_by_hand(vault, keep, other)
    assert "now used by another record" in merge_undo.check(vault, saved, ents)

    m = _merge(vault, "same-identifier")
    path = vault / ".watchdog" / "registry" / "entities.json"
    reg = _entities(vault)
    taken = m["merged"]["id"]
    if taken not in reg:
        reg[taken] = {**reg["leonard-pike"], "id": taken, "name": "Someone Else", "roles": [],
                      "appears_in": [], "timeline_events": [], "note_path": f"entities/person/{taken}"}
        path.write_text(json.dumps(reg))
    out = merge_undo.undo(vault, m["id"])
    after = _entities(vault)
    assert out["split_id"] not in reg and out["split_id"] in after
    assert after[taken]["name"] == reg[taken]["name"]


def test_undo_marks_both_written_summaries_as_older_than_the_split(vault):
    keep, other = "leonard-pike", "dana-whitcombe"
    path = vault / ".watchdog" / "registry" / "entities.json"
    reg = _entities(vault)
    for eid in (keep, other):
        reg[eid]["synthesis"] = {"summary": f"About {eid}.", "by": "model"}
        reg[eid]["aliases"] = [*reg[eid].get("aliases", []), f"Alias of {eid}"]
    path.write_text(json.dumps(reg))
    m = _merge_by_hand(vault, keep, other)
    merge_undo.undo(vault, m["id"])
    after = _entities(vault)
    assert after[keep]["synthesis"]["stale"] == after[other]["synthesis"]["stale"] == "undo"
    assert after[other]["synthesis"]["summary"] == f"About {other}."
    assert reg[other]["name"] not in after[keep]["aliases"]


def test_undo_updates_the_notes_of_others_and_leaves_a_damaged_timeline_line_alone(vault):
    """Two people held the same relationship from a third record; a merge keeps one of the two.
    Undoing it gives the third record both again, in its note too."""
    keep, other = "leonard-pike", "dana-whitcombe"
    ents = _entities(vault)
    third = next(i for i, e in ents.items() if i not in (keep, other)
                 and any(r["target_id"] == other for r in e.get("roles") or []))
    note = vault / f"{ents[third]['note_path']}.md"
    entity_notes.rebuild(vault, index_search=False)
    before = note.read_text()
    m = _merge_by_hand(vault, keep, other)
    assert note.read_text() != before
    damaged = next(p for p in (vault / ".watchdog" / "timeline").glob("*.ndjson")
                   if keep in p.read_text())
    damaged.write_text(damaged.read_text() + '{"date": "2020-01-01", "event": \n')
    merge_undo.undo(vault, m["id"])
    assert note.read_text().split("---", 2)[2] == before.split("---", 2)[2]
    assert '{"date": "2020-01-01", "event": ' in damaged.read_text().splitlines()
