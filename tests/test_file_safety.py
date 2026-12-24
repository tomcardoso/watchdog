"""What must not lose or alter a reporter's material: originals, notes and records (D451 to D454)."""

import json
import os
from pathlib import Path

import pytest

from tests.gui_support import *  # noqa: F401,F403  (wdg_home)
from watchdog.pipeline import (
    entity_facts, entity_notes, history, json_io, merge_entities, merge_log, merge_undo, migrations,
    own_text, repair, requests, timeline, verification, write_vault,
)
from watchdog.pipeline.json_io import RecordsDamaged


def _vault(tmp_path) -> Path:
    v = tmp_path / "vault"
    for d in (".watchdog/registry", ".watchdog/queue", ".watchdog/extracted", "incoming"):
        (v / d).mkdir(parents=True)
    for f in ("entities.json", "documents.json"):
        (v / ".watchdog/registry" / f).write_text("{}\n")
    return v


def _sha(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _fact(text, ents, date=None):
    return {"fact": text, "page": 1, "basis": "stated", "date": date, "entities": ents, "quote": None}


def _ent(eid, name, roles=(), etype="organization", events=()):
    return {"id": eid, "name": name, "type": etype, "aliases": [], "roles": list(roles),
            "timeline_events": list(events)}


def _role(rel, target):
    return {"relationship": rel, "target_id": target, "page": 1, "basis": "stated", "date_range": None}


def _commit(v, name, data, ents, facts=(), subject="acme-corp", dtype="order", requests_=(), place=True,
            text="Body text"):
    from watchdog.pipeline.postflight import explode_key_facts
    sha = _sha(data)
    if place:
        (v / "incoming" / name).write_bytes(data)
    (v / ".watchdog/queue" / f"{sha}.json").write_text(json.dumps(
        {"sha256": sha, "filename": name, "pages": [{"page": 1, "markdown": text}]}))
    art = {"document": {"sha256": sha, "filename": name, "original_path": f"incoming/{name}",
                        "title": name, "document_type": dtype, "page_count": 1, "summary": "S",
                        "key_facts": list(facts)},
           "entities": json.loads(json.dumps(list(ents))), "document_requests": list(requests_),
           "morgue_entity_id": subject, "morgue_document_type": dtype}
    explode_key_facts(art)
    p = v / ".watchdog/extracted" / f"{sha}.json"
    p.write_text(json.dumps(art))
    timeline.stage_timeline_events(v, art)
    write_vault.run(p, v, quiet=True)
    return sha


def _reg(v, name="entities.json"):
    return json.loads((v / ".watchdog/registry" / name).read_text())


def _events(v):
    return sorted(json.loads(line)["event"] for f in (v / ".watchdog/timeline").glob("*.ndjson")
                  for line in f.read_text().split("\n") if line.strip())


ACME = _ent("acme-corp", "Acme Corp")


# ── originals ──────────────────────────────────────────────────────────────────────────────

def test_a_markdown_original_is_kept_byte_for_byte(tmp_path):
    v = _vault(tmp_path)
    data = b"# Memo\r\n\r\n  indented   \r\n"
    sha = _commit(v, "memo.md", data, [ACME], text="# Memo")
    rec = _reg(v, "documents.json")[sha]
    assert (v / rec["morgue_path"]).read_bytes() == data
    assert rec["text_path"] == "morgue/acme-corp/order/memo-text.md"
    assert "PAGE 1" in (v / rec["text_path"]).read_text()
    assert f"[[{rec['text_path']}]]" in (v / f"{rec['document_note']}.md").read_text()


def test_two_documents_never_share_a_text_file(tmp_path):
    v = _vault(tmp_path)
    a = _commit(v, "order.pdf", b"a", [ACME], text="from the pdf")
    b = _commit(v, "order.docx", b"b", [ACME], text="from the docx")
    c = _commit(v, "order.md", b"c", [ACME], text="from the md")
    docs = _reg(v, "documents.json")
    for sha, words in ((a, "from the pdf"), (b, "from the docx"), (c, "from the md")):
        assert words in (v / docs[sha]["text_path"]).read_text()
        assert (v / docs[sha]["morgue_path"]).read_bytes() in (b"a", b"b", b"c")
    paths = [docs[s][k] for s in (a, b, c) for k in ("morgue_path", "text_path")]
    assert len(set(paths)) == 6


def test_a_new_extraction_leaves_the_original_where_it_is(tmp_path):
    v = _vault(tmp_path)
    sha = _commit(v, "order.pdf", b"a", [_ent("alice", "Alice")], subject="alice")
    place = _reg(v, "documents.json")[sha]["morgue_path"]
    _commit(v, "order.pdf", b"a", [ACME], subject="acme-corp", dtype="letter", place=False)
    assert _reg(v, "documents.json")[sha]["morgue_path"] == place
    assert (v / place).read_bytes() == b"a"


def test_an_original_recorded_in_the_wrong_place_is_found_again(tmp_path):
    v = _vault(tmp_path)
    sha = _commit(v, "order.pdf", b"a", [ACME])
    docs = _reg(v, "documents.json")
    real = docs[sha]["morgue_path"]
    docs[sha]["morgue_path"] = "morgue/elsewhere/order/order.pdf"
    (v / ".watchdog/registry/documents.json").write_text(json.dumps(docs))
    ctx = migrations.Context(v, [sha], {}, None, print, print)
    assert migrations._misplaced_estimate(ctx)["items"] == 1
    import asyncio
    asyncio.run(migrations._misplaced_apply(ctx))
    assert _reg(v, "documents.json")[sha]["morgue_path"] == real
    assert migrations._misplaced_estimate(ctx)["items"] == 0


# ── a second extraction replaces the first ─────────────────────────────────────────────────

def test_a_new_extraction_takes_out_what_the_first_one_said(tmp_path):
    v = _vault(tmp_path)
    ghost = _ent("ghost", "Ghost Ltd", [_role("owned", "acme-corp")])
    sha = _commit(v, "a.pdf", b"a", [ACME, ghost],
                  [_fact("Acme was sold.", ["acme-corp"], "2020-01-02"),
                   _fact("Ghost was named.", ["ghost"], "2020-01-02")],
                  requests_=[{"what": "The ledger", "type": "x"}])
    timeline.collisions(v)
    _commit(v, "a.pdf", b"a", [ACME], [_fact("Acme was sold to Bly.", ["acme-corp"], "2020-01-02")],
            place=False)
    ents = _reg(v)
    assert set(ents) == {"acme-corp"} and not ents["acme-corp"]["roles"]
    assert [e["event"] for e in ents["acme-corp"]["timeline_events"]] == ["Acme was sold to Bly."]
    assert not (v / "entities/organization/ghost.md").exists()
    assert _events(v) == ["Acme was sold to Bly."]
    assert not requests.load(v)["requests"]
    assert ents["acme-corp"]["appears_in"] == [sha]


def test_what_another_document_also_says_is_kept(tmp_path):
    v = _vault(tmp_path)
    both = [_ent("acme-corp", "Acme Corp", [_role("owns", "bly")]), _ent("bly", "Bly Inc")]
    sold = _fact("Acme was sold.", ["acme-corp"], "2020-01-02")
    _commit(v, "a.pdf", b"a", both, [sold])
    b = _commit(v, "b.pdf", b"b", both, [dict(sold)])
    # The deduplicated timeline keeps one of the two, the first document's.
    td = v / ".watchdog/timeline"
    timeline.collisions(v)
    for f in td.glob("*_*.ndjson"):
        f.unlink()
    line = json.loads((td / "2020-01-02.ndjson").read_text())
    line["source_sha256"] = _sha(b"a")
    (td / "2020-01-02.ndjson").write_text(json.dumps(line) + "\n")

    _commit(v, "a.pdf", b"a", [_ent("acme-corp", "Acme Corp")], place=False)
    ents = _reg(v)
    assert [(r["target_id"], r["source_sha256"]) for r in ents["acme-corp"]["roles"]] == [("bly", b)]
    assert [(r["target_id"], r["is_reverse"]) for r in ents["bly"]["roles"]] == [("acme-corp", True)]
    assert [e["source_sha256"] for e in ents["acme-corp"]["timeline_events"]] == [b]
    assert ents["bly"]["appears_in"] == [b]
    assert _events(v) == ["Acme was sold."]


def test_an_entity_with_the_reporters_notes_is_never_dropped(tmp_path):
    v = _vault(tmp_path)
    _commit(v, "a.pdf", b"a", [ACME, _ent("ghost", "Ghost Ltd")])
    note = v / "entities/organization/ghost.md"
    note.write_text(note.read_text() + "\nCall them.\n")
    _commit(v, "a.pdf", b"a", [ACME], place=False)
    assert "ghost" in _reg(v) and "Call them." in note.read_text()


# ── merges ─────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def two(tmp_path):
    v = _vault(tmp_path)
    _commit(v, "a.pdf", b"a", [ACME], [_fact("One.", ["acme-corp"])])
    _commit(v, "b.pdf", b"b", [_ent("acme-inc", "Acme Inc")], [_fact("Two.", ["acme-inc"])],
            subject="acme-inc")
    return v


def _nfacts(v, eid):
    entity_facts.clear_cache()
    return len(entity_facts.FactIndex(v).facts_for(eid))


def test_a_merge_carries_every_part_of_the_notes(two):
    note = two / "entities/organization/acme-inc.md"
    note.write_text(note.read_text().replace(
        "## Facts", "Typed up here.\n\n## Facts") + "\nFirst.\n\n## Call with source\n\nSECRET\n")
    merge_entities.run(two, "acme-corp", "acme-inc")
    kept = (two / "entities/organization/acme-corp.md").read_text()
    for words in ("First.", "## Call with source", "SECRET", "Typed up here."):
        assert words in kept.split("## Notes", 1)[1]


def test_a_merge_stopped_before_the_registry_leaves_both_records(two, monkeypatch):
    real = merge_entities._write_json_atomic

    def full(path, data):
        if path.name == "entities.json":
            raise OSError("disk full")
        real(path, data)
    monkeypatch.setattr(merge_entities, "_write_json_atomic", full)
    with pytest.raises(OSError):
        merge_entities.run(two, "acme-corp", "acme-inc")
    monkeypatch.undo()
    assert set(_reg(two)) == {"acme-corp", "acme-inc"} and not merge_log.load(two)["merges"]
    assert "merged_into" not in (two / "entities/organization/acme-inc.md").read_text()
    merge_entities.run(two, "acme-corp", "acme-inc")
    assert _nfacts(two, "acme-corp") == 2


def test_a_merge_stopped_after_the_registry_keeps_its_facts_and_can_be_undone(two, monkeypatch):
    monkeypatch.setattr(merge_entities, "rebuild_timeline", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        merge_entities.run(two, "acme-corp", "acme-inc")
    monkeypatch.undo()
    assert set(_reg(two)) == {"acme-corp"} and _nfacts(two, "acme-corp") == 2
    merge_undo.undo(two, merge_log.load(two)["merges"][0]["id"])
    assert _nfacts(two, "acme-corp") == 1 and _nfacts(two, "acme-inc") == 1


def test_a_merge_made_again_after_an_undo_keeps_its_facts(two):
    merge_entities.run(two, "acme-corp", "acme-inc")
    merge_undo.undo(two, merge_log.load(two)["merges"][0]["id"])
    merge_entities.run(two, "acme-corp", "acme-inc")
    assert _nfacts(two, "acme-corp") == 2
    assert [m.get("undone") for m in merge_log.load(two)["merges"]] == [None]


# ── damaged records ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("left", ["", '{"schema_version": 1, "marks": {"a'])
def test_a_damaged_record_file_is_never_written_over(tmp_path, left):
    v = _vault(tmp_path)
    path = v / ".watchdog/registry/verification.json"
    path.write_text(left)
    with pytest.raises(RecordsDamaged, match="verification.json"):
        verification._save(v, verification.load(v))
    assert path.read_text() == left


def test_repair_puts_back_the_last_good_version_and_keeps_the_damaged_one(tmp_path):
    v = _vault(tmp_path)
    path = v / ".watchdog/registry/resolutions.json"
    json_io.write_records(path, {"schema_version": 1, "resolved": {"a": {}}})
    history.snapshot(v, {"kind": "review"})
    path.write_text('{"cut')
    history.snapshot(v, {"kind": "found"})           # the damaged file is a version too
    bad = v / ".watchdog/registry/hidden.json"
    bad.write_text("")                               # no good version anywhere
    out = repair.repair(v)
    assert json.loads(path.read_text())["resolved"] == {"a": {}}
    assert [r["file"] for r in out["restored"]] == ["resolutions.json"]
    assert (v / out["kept_in"] / "resolutions.json").read_text() == '{"cut'
    assert out["unrepaired"] == ["hidden.json"] and bad.read_text() == ""


def test_an_operation_that_reads_or_pays_stops_before_it_starts(tmp_path):
    from watchdog import ops
    v = _vault(tmp_path)
    (v / ".watchdog/registry/documents.json").write_text("")
    for name in ("chew", "rebuild-notes"):
        with pytest.raises(RecordsDamaged):
            ops.run(name, {}, ops.CollectingReporter(), v)


def test_check_vaults_lists_damaged_records(wdg_home, tmp_path):
    from watchdog import projects
    from watchdog.gui.api.projects import doctor
    v = _vault(tmp_path)
    projects.save({"x": {"name": "X", "path": str(v), "created_at": ""}})
    assert doctor()["issues"] == []
    (v / ".watchdog/registry/merges.json").write_text("nope")
    (issue,) = doctor()["issues"]
    assert issue["kind"] == "damaged_records" and "merges.json" in issue["problem"]


# ── writes that fail partway ───────────────────────────────────────────────────────────────

def test_a_failed_note_write_leaves_the_old_note_whole(two, monkeypatch):
    note = two / "entities/organization/acme-corp.md"
    note.write_text(note.read_text() + "\nMY NOTE\n")
    before = note.read_text()
    ents = _reg(two)
    ents["acme-corp"]["name"] = "Acme Corporation"
    real = os.fsync

    def full(fd):
        raise OSError("disk full")
    monkeypatch.setattr(json_io.os, "fsync", full)
    with pytest.raises(OSError):
        entity_notes.write_entities(two, ["acme-corp"], ents, _reg(two, "documents.json"))
    monkeypatch.setattr(json_io.os, "fsync", real)
    assert note.read_text() == before
    assert not [p for p in note.parent.iterdir() if p.name.endswith(".tmp")]


# ── text typed outside Notes ───────────────────────────────────────────────────────────────

def _notes_of(path):
    return path.read_text().split("\n## Notes", 1)[1]


def test_text_typed_elsewhere_in_a_note_moves_into_notes_once(two):
    with history.recording(two, {"kind": "rebuild"}):
        pass
    for note in (two / "entities/organization/acme-corp.md", two / "documents/a.md"):
        note.write_text(note.read_text().replace("- One.", "- One. CHECK THIS", 1)
                        .replace("# Acme Corp\n", "# Acme Corp\n\nA line of mine\n"))
    entity_notes.rebuild(two, index_search=False)
    entity = two / "entities/organization/acme-corp.md"
    assert "A line of mine" in _notes_of(entity) and "Two" not in _notes_of(entity)
    assert _notes_of(entity).count("^f-") == 0
    assert "CHECK THIS" in _notes_of(two / "documents/a.md")
    before = entity.read_text()
    entity_notes.rebuild(two, index_search=False)
    assert entity.read_text() == before


def test_a_renamed_notes_heading_loses_nothing(two):
    note = two / "entities/organization/acme-corp.md"
    note.write_text(note.read_text() + "\nMine.\n")
    entity_notes.rebuild(two, index_search=False)
    note.write_text(note.read_text().replace("## Notes", "## My thoughts"))
    entity_notes.rebuild(two, index_search=False)
    assert "## My thoughts" in _notes_of(note) and "Mine." in _notes_of(note)


def test_a_page_of_the_reporters_at_a_new_entitys_path_is_kept(tmp_path):
    v = _vault(tmp_path)
    page = v / "entities/organization/acme-corp.md"
    page.parent.mkdir(parents=True)
    page.write_text("---\ntags: [x]\n---\n# My page\n\n## Notes\n\nAll mine.\n")
    _commit(v, "a.pdf", b"a", [ACME], [_fact("One.", ["acme-corp"])])
    assert "# My page" in _notes_of(page) and "All mine." in _notes_of(page)
    assert "## Facts" in page.read_text()


def test_an_older_note_is_compared_with_its_last_recorded_version(two):
    note = two / "entities/organization/acme-corp.md"
    old = "\n".join(x for x in note.read_text().split("\n") if not x.startswith(own_text.CHECK_KEY))
    note.write_text(old)
    with history.recording(two, {"kind": "rebuild"}):
        note.write_text(old + "\n")
    entity_notes.rebuild(two, index_search=False)
    assert "Moved here" not in note.read_text()
    note.write_text(old)
    with history.recording(two, {"kind": "rebuild"}):
        note.write_text(old + "\n")
    note.write_text(old.replace("## Facts", "Mine up here.\n\n## Facts"))
    entity_notes.rebuild(two, index_search=False)
    assert "Mine up here." in _notes_of(note)


def test_a_summary_with_a_notes_heading_does_not_grow_the_note(two):
    p = two / ".watchdog/extracted" / f"{_sha(b'a')}.json"
    art = json.loads(p.read_text())
    art["document"]["summary"] = "Before\n\n## Notes\n\nafter"
    p.write_text(json.dumps(art))
    note = two / "documents/a.md"
    note.write_text(note.read_text() + "\nMine.\n")
    entity_notes.rebuild(two, index_search=False)
    before = note.read_text()
    entity_notes.rebuild(two, index_search=False)
    assert note.read_text() == before and before.count("Mine.") == 1


# ── saves from the app over changes made elsewhere ─────────────────────────────────────────

def test_the_app_never_saves_over_notes_it_has_not_shown(two):
    from watchdog.gui.api import vault as api
    from watchdog.gui.rpc import RpcError
    note, rel = two / "entities/organization/acme-corp.md", "entities/organization/acme-corp.md"
    api.save_notes(str(two), rel, "Mine", bases=[""])
    api.save_notes(str(two), rel, "Mine, longer", bases=["", "Mine"])
    note.write_text(note.read_text().replace("Mine, longer", "From Obsidian"))
    with pytest.raises(RpcError) as e:
        api.save_notes(str(two), rel, "Mine again", bases=["Mine, longer"])
    assert e.value.code == "changed" and e.value.data == {"current": "From Obsidian"}
    assert "From Obsidian" in note.read_text()
    api.save_notes(str(two), rel, "Both", bases=["From Obsidian"])
    assert "Both" in note.read_text()


def test_the_brief_is_not_saved_over_a_newer_one(two):
    from watchdog.gui.api import vault as api
    from watchdog.gui.rpc import RpcError
    api.write_file(str(two), "context.md", "one", base="")
    (two / "context.md").write_text("by Claude")
    with pytest.raises(RpcError) as e:
        api.write_file(str(two), "context.md", "mine", base="one")
    assert e.value.data == {"current": "by Claude"} and (two / "context.md").read_text() == "by Claude"
    api.write_file(str(two), "context.md", "mine", base="by Claude")
    assert (two / "context.md").read_text() == "mine"


# ── moving and renaming ────────────────────────────────────────────────────────────────────

def test_moving_onto_another_investigation_is_refused(wdg_home, tmp_path):
    from watchdog import ops, projects
    a, b = _vault(tmp_path / "a"), _vault(tmp_path / "b")
    projects.save({"a": {"name": "A", "path": str(a), "created_at": ""},
                   "b": {"name": "B", "path": str(b), "created_at": ""}})
    before = projects.load()

    def refused(path, why):
        with pytest.raises(SystemExit, match=why):
            ops.run("projects-move", {"slug": "a", "path": str(path)}, ops.CollectingReporter())
        assert projects.load() == before
    refused(b, "the folder of B")
    refused(a / "incoming", "its own folder")
    refused(tmp_path / "b", "already exists")
    assert a.is_dir() and not (b / "vault").exists()
    a.rename(tmp_path / "gone")
    refused(b, "the folder of B")


def test_a_new_name_with_the_same_slug_keeps_the_folder(wdg_home, tmp_path):
    from watchdog import ops, projects
    v = _vault(tmp_path)
    projects.save({"harbour": {"name": "Harbour", "path": str(v), "created_at": ""}})
    ops.run("projects-rename", {"slug": "harbour", "name": "HARBOUR"}, ops.CollectingReporter())
    assert projects.load()["harbour"]["name"] == "HARBOUR"
    assert Path(projects.load()["harbour"]["path"]) == v and v.is_dir()


def test_an_event_with_an_unusual_line_break_stays_in_the_timeline(tmp_path):
    v = _vault(tmp_path)
    _commit(v, "a.pdf", b"a", [ACME], [_fact("Before\u2028after", ["acme-corp"], "2020-01-02")])
    timeline.rebuild_timeline(v, quiet=True)
    assert "after" in (v / "timeline.md").read_text()


def test_a_file_moved_into_place_waits_for_a_reader_on_windows(monkeypatch):
    """Windows refuses to replace a file another process has open for reading, so two runs that
    looked at one lock at the same moment failed instead of taking turns."""
    from types import SimpleNamespace

    from watchdog.pipeline import json_io
    calls = []

    def busy_twice(tmp, path):
        calls.append((tmp, path))
        if len(calls) < 3:
            raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(json_io, "os", SimpleNamespace(name="nt", replace=busy_twice))
    json_io.replace("a.tmp", "a.json")
    assert calls == [("a.tmp", "a.json")] * 3

    calls.clear()
    monkeypatch.setattr(json_io, "os", SimpleNamespace(name="posix", replace=busy_twice))
    with pytest.raises(PermissionError):    # elsewhere a refusal is a real one
        json_io.replace("a.tmp", "a.json")
    assert len(calls) == 1
