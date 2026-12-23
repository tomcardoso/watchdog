"""Documents kept as background (#844, D488): Review sets aside what rests on them alone, and
nothing else changes."""

import json
import shutil

import pytest

from watchdog import ops, overview, review
from watchdog.ops import CollectingReporter
from watchdog.pipeline import background, entity_facts, history, leads, merge_log, requests

from tests.demo_support import copy_demo
from tests.gui_support import call


@pytest.fixture(scope="module")
def demo(demo_build, tmp_path_factory):
    root, _ = demo_build
    vault, _home = copy_demo(root, tmp_path_factory.mktemp("demo-background") / "copy")
    return vault


@pytest.fixture
def vault(demo, tmp_path, monkeypatch):
    copy = tmp_path / "v"
    shutil.copytree(demo, copy)
    monkeypatch.setattr("watchdog.config.HOME", tmp_path / "home")
    entity_facts.clear_cache()
    return copy


def _docs(vault):
    return json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())


def _mark(vault, shas, on=True):
    return ops.run("mark-background", {"shas": list(shas), "background": on}, CollectingReporter(), vault)


def test_an_item_is_set_aside_only_when_every_document_is_background():
    bg = frozenset({"a", "b"})
    assert background.rests_on_background(["a", "b"], bg)
    assert not background.rests_on_background(["a", "c"], bg)
    assert not background.rests_on_background([], bg)          # nothing known: never set aside
    assert not background.rests_on_background([None], bg)
    assert not background.rests_on_background(["a"], frozenset())


def test_find_leads_sets_aside_each_kind_by_its_own_documents():
    callout = "> [!contradiction] Date\n> [[documents/one|one.pdf]] says 1\n> [[documents/two|two.pdf]] says 2"
    role = {"target_id": "ghost", "relationship": "directs", "basis": "inferred"}
    reg = {"x": {"name": "X", "roles": [{**role, "source_sha256": "s1"}], "appears_in": ["s1"],
                 "contradictions": [callout]},
           "y": {"name": "Y", "roles": [], "appears_in": ["s1", "s2", "s3"]}}
    notes = {"documents/one": "s1", "documents/two": "s2"}

    def counts(bg, notes=notes):
        found = leads.find_leads(reg, background=frozenset(bg), notes=notes)
        return {k: len(v) for k, v in found.items()}
    assert counts([]) == {"unprofiled": 1, "isolated": 1, "contradictions": 1, "inferred": 1}
    assert counts(["s1"]) == {"unprofiled": 0, "isolated": 1, "contradictions": 1, "inferred": 0}
    assert counts(["s1", "s2"])["contradictions"] == 0
    assert counts(["s1", "s2", "s3"])["isolated"] == 0
    # A cited note the registry doesn't know keeps the contradiction.
    assert counts(["s1", "s2"], {"documents/one": "s1"})["contradictions"] == 1


def test_marking_everything_empties_review_but_for_alerts_and_show_them_lists_it_all(vault):
    before = call("review.items", vault=str(vault))
    asked = call("vault.requests", vault=str(vault))["open"]
    assert before["set_aside"] == 0 and asked
    alerts = [i for i in before["items"] if i["kind"] == "alerts"]
    assert alerts and len(before["items"]) > len(alerts)

    out = _mark(vault, _docs(vault))
    assert len(out["changed"]) == len(_docs(vault))
    after = call("review.items", vault=str(vault))
    assert after["items"] and {i["kind"] for i in after["items"]} == {"alerts"}
    assert after["set_aside"] == len(before["items"]) - len(alerts) + len(asked)
    assert call("vault.requests", vault=str(vault))["open"] == []
    assert not (vault / "requests.md").exists()
    assert all(f["background"] for f in call("verify.facts", vault=str(vault))["facts"])

    s = overview.summary(vault)
    assert [s[k] for k in ("contradictions", "leads", "gaps", "near_duplicates", "possible_same",
                           "requests")] == [0] * 6
    assert s["alerts"] == len(alerts)

    shown = call("review.items", vault=str(vault), include_background=True)
    assert len(shown["items"]) == len(before["items"]) and shown["set_aside"] == after["set_aside"]
    assert len(call("vault.requests", vault=str(vault), include_background=True)["open"]) == len(asked)

    _mark(vault, _docs(vault), on=False)
    assert call("review.items", vault=str(vault))["items"] == before["items"]
    assert (vault / "requests.md").exists()


def test_the_counts_on_the_overview_match_the_queues(vault):
    _mark(vault, list(_docs(vault))[:6])
    s = overview.summary(vault)
    n = lambda *k: len(review.open_items(vault, k))  # noqa: E731
    assert (s["contradictions"], s["leads"], s["gaps"], s["near_duplicates"], s["possible_same"]) == (
        n("contradictions"), n("leads"), n("gaps"), n("duplicates"), n("merges"))
    assert s["requests"] == len(requests.review_requests(vault))


def test_a_pair_stays_while_either_record_is_named_in_another_document(tmp_path):
    reg = tmp_path / ".watchdog" / "registry"
    reg.mkdir(parents=True)
    ents = {"a": {"appears_in": ["s1"]}, "b": {"appears_in": ["s2"]}}
    data = {"candidates": {"same:1": {"id": "same:1", "status": "open", "a": {"id": "a"}, "b": {"id": "b"}}}}
    mark = lambda *s: background.path(tmp_path).write_text(  # noqa: E731
        json.dumps({"schema_version": 1, "documents": {x: {} for x in s}}))
    mark("s1")
    assert len(merge_log.open_candidates(tmp_path, ents, frozenset(), data)) == 1
    mark("s1", "s2")
    assert merge_log.open_candidates(tmp_path, ents, frozenset(), data) == []
    assert len(merge_log.open_candidates(tmp_path, ents, frozenset(), data, include_background=True)) == 1


def test_only_the_list_and_the_requests_page_change(vault):
    def files():
        return {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*")
                if p.is_file() and ".watchdog/history" not in p.as_posix()
                and p.name not in (background.FILE, "requests.md", ".write-lock")}
    before, open_ = files(), requests.open_requests(vault)
    sha = next(iter(_docs(vault)))
    _mark(vault, [sha])
    assert files() == before
    assert requests.open_requests(vault) == open_       # what the request passes send is unchanged
    row = next(r for r in call("vault.documents", vault=str(vault)) if r["sha"] == sha)
    assert row["background"] is True and call("vault.document", vault=str(vault), sha=sha)["background"] is True
    versions = history.file_history(vault, ".watchdog/registry/background.json")["versions"]
    assert versions[0]["label"].startswith("Marked as background: ")
    assert _mark(vault, [sha])["changed"] == []


def test_an_unknown_document_is_refused(vault):
    with pytest.raises(SystemExit, match="no document"):
        _mark(vault, ["f" * 64])
    assert not background.path(vault).exists()
