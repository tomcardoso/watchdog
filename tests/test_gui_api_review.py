"""`review.*` handlers — the same items and resolution store as `watchdog review`."""

import json

from watchdog.review import open_items
from watchdog.pipeline import resolutions

from tests.gui_support import CALLOUT, call, call_error
from tests.test_write_vault import make_vault

pytest_plugins = ["tests.gui_support"]   # the rich_vault / wdg_home fixtures


def V(vault):
    return str(vault)


GHOST = "lead:unprofiled:ghost-ltd"


def test_items_match_the_terminal_review(rich_vault):
    r = call("review.items", vault=V(rich_vault))
    # Without `since`, nothing is new (D327); otherwise the items are the library's.
    assert [i.pop("new") for i in r["items"]] == [False] * len(r["items"])
    assert [i.pop("set_aside") for i in r["items"]] == [None] * len(r["items"])      # nothing sorted yet (D492)
    assert r["items"] == open_items(rich_vault)
    assert r["counts"] == {"contradictions": 1, "leads": 1, "alerts": 1, "duplicates": 1, "merges": 0,
                           "gaps": 1}
    first = r["items"][0]
    assert set(first) == {"kind", "rid", "title", "detail", "note", "entity", "doc_count"}
    assert first["title"] == "Jane Doe — Start date of Jane Doe's directorship"
    assert first["note"] == "entities/person/jane-doe"
    json.dumps(r)


def test_items_can_be_filtered_by_kind(rich_vault):
    r = call("review.items", vault=V(rich_vault), kinds=["alerts", "duplicates"])
    assert {i["kind"] for i in r["items"]} == {"alerts", "duplicates"}
    assert r["counts"] == {"alerts": 1, "duplicates": 1}
    assert call_error("review.items", vault=V(rich_vault), kinds=["gossip"])["code"] == "bad_params"


def test_items_on_an_empty_vault(tmp_path):
    r = call("review.items", vault=V(make_vault(tmp_path)))
    assert r == {"items": [], "counts": {"contradictions": 0, "leads": 0, "alerts": 0, "duplicates": 0, "merges": 0,
                                          "gaps": 0},
                 "set_aside": 0, "start_here": [], "worth": {"judged": False, "items": []}}


def test_resolve_writes_the_store_and_leaves_the_briefing_alone(rich_vault):
    briefing = rich_vault / "briefings" / "2026-03-01-10-30.md"
    assert "- [ ] Check Ghost Ltd" in briefing.read_text()
    assert call("review.resolve", vault=V(rich_vault), rids=[GHOST]) == {"resolved": [GHOST]}
    assert resolutions.load(rich_vault)["resolved"][GHOST]["label"] == "review"
    assert "- [ ] Check Ghost Ltd" in briefing.read_text()          # the registry records it, not the file
    assert GHOST not in {i["rid"] for i in call("review.items", vault=V(rich_vault))["items"]}
    assert call("review.resolve", vault=V(rich_vault), rids=[GHOST]) == {"resolved": []}   # already handled


def test_resolve_several_kinds_at_once(rich_vault):
    items = call("review.items", vault=V(rich_vault))["items"]
    rids = [i["rid"] for i in items]
    assert sorted(call("review.resolve", vault=V(rich_vault), rids=rids)["resolved"]) == sorted(rids)
    assert call("review.items", vault=V(rich_vault))["items"] == []
    assert call("review.items", vault=V(rich_vault))["counts"] == {
        "contradictions": 0, "leads": 0, "alerts": 0, "duplicates": 0, "merges": 0, "gaps": 0}


def test_unresolve_reopens(rich_vault):
    briefing = rich_vault / "briefings" / "2026-03-01-10-30.md"
    call("review.resolve", vault=V(rich_vault), rids=[GHOST])
    assert call("review.unresolve", vault=V(rich_vault), rids=[GHOST, "lead:isolated:nobody"]) == {
        "unresolved": [GHOST]}
    assert "- [ ] Check Ghost Ltd" in briefing.read_text()
    assert GHOST in {i["rid"] for i in call("review.items", vault=V(rich_vault))["items"]}


def test_resolved_lists_what_was_handled_newest_first(rich_vault):
    resolutions.resolve(rich_vault, ["alert:abc:def"], label="checkbox")
    store = resolutions.load(rich_vault)
    store["resolved"]["alert:abc:def"]["at"] = "2030-01-01T00:00:00"
    resolutions.save(rich_vault, store)
    items = call("review.resolved", vault=V(rich_vault))["items"]
    assert items[0] == {"rid": "alert:abc:def", "label": "checkbox", "resolved_at": "2030-01-01T00:00:00",
                        "kind": "alerts"}
    assert {i["kind"] for i in items} == {"alerts", "gaps", "requests"}


def test_a_handled_lead_id_is_filed_by_its_signal(rich_vault):
    """The two extraction-leftover signals are gaps and `inferred` stays a lead (D399); the ids
    are the `lead:` ids they always had."""
    resolutions.resolve(rich_vault, ["lead:unprofiled:a", "lead:isolated:b", "lead:inferred:c"])
    kinds = {i["rid"]: i["kind"] for i in call("review.resolved", vault=V(rich_vault))["items"]
             if i["rid"] in {"lead:unprofiled:a", "lead:isolated:b", "lead:inferred:c"}}
    assert kinds == {"lead:unprofiled:a": "gaps", "lead:isolated:b": "gaps", "lead:inferred:c": "leads"}


def test_the_app_has_no_checkbox_import(rich_vault):
    assert call_error("review.sync", vault=V(rich_vault))["code"] == "unknown_method"


def test_rid_validation(rich_vault):
    for bad in ([], [""], [1], None, {"a": 1}):
        assert call_error("review.resolve", vault=V(rich_vault), rids=bad)["code"] == "bad_params"
    assert call_error("review.unresolve", vault=V(rich_vault), rids=[])["code"] == "bad_params"
    assert call("review.resolve", vault=V(rich_vault), rids=GHOST) == {"resolved": [GHOST]}   # a lone id is fine


def test_leads_is_the_full_sweep(rich_vault):
    r = call("review.leads", vault=V(rich_vault))
    assert [u["id"] for u in r["unprofiled"]] == ["ghost-ltd"] and r["unprofiled"][0]["mentioned_by"] == ["Acme Corp"]
    assert r["contradictions"][0]["callouts"][0]["text"] == CALLOUT
    assert r["inferred"][0]["claims"] == ["subsidiary of → Ghost Ltd"]
    assert r["isolated"] == [] and r["total"] == 3          # bob-roe's lead was resolved in the fixture
    resolutions.unresolve(rich_vault, [resolutions.lead_id("isolated", "bob-roe")])
    assert call("review.leads", vault=V(rich_vault))["isolated"][0]["id"] == "bob-roe"


def test_watchlist(rich_vault):
    r = call("review.watchlist", vault=V(rich_vault))
    assert [(t["term"], t["regex"]) for t in r["terms"]] == [("Ghost Ltd", False), ("/Roe,?\\s+Bob/", True)]
    assert r["terms"][0]["hits"] == 1 and r["terms"][1]["hits"] == 0
    (rich_vault / "watchlist.md").unlink()
    assert call("review.watchlist", vault=V(rich_vault)) == {"terms": []}


def test_watchlist_add_and_remove_keep_comments_and_record_history(rich_vault):
    from watchdog.pipeline import history
    path = rich_vault / "watchlist.md"
    before = path.read_text()
    assert call("review.watchlistAdd", vault=V(rich_vault), term="  Harbour Point  ") == {"added": "Harbour Point"}
    assert path.read_text() == before.rstrip("\n") + "\nHarbour Point\n"
    assert path.read_text().startswith("# Watchlist")
    for bad in ("", "   ", "harbour point", "ghost ltd", "# note", "/(/", "two\nlines"):
        assert call_error("review.watchlistAdd", vault=V(rich_vault), term=bad)["code"] == "bad_params"
    assert call("review.watchlistRemove", vault=V(rich_vault), term="HARBOUR POINT") == {"removed": "HARBOUR POINT"}
    assert path.read_text() == before.rstrip("\n") + "\n"
    assert call_error("review.watchlistRemove", vault=V(rich_vault), term="nobody")["code"] == "not_found"
    assert [t["term"] for t in call("review.watchlist", vault=V(rich_vault))["terms"]] == ["Ghost Ltd", "/Roe,?\\s+Bob/"]
    assert len(history.file_history(rich_vault, "watchlist.md")["versions"]) >= 2


def test_merge_preview(rich_vault):
    r = call("review.mergePreview", vault=V(rich_vault), keep="acme-corp", merge="jane-doe")
    assert r["keep"]["id"] == "acme-corp" and r["merge"]["id"] == "jane-doe"
    assert r["both_have_summary"] is True and r["type_mismatch"] is True
    r = call("review.mergePreview", vault=V(rich_vault), keep="jane-doe", merge="bob-roe")
    assert r["both_have_summary"] is False and r["type_mismatch"] is False
    assert call_error("review.mergePreview", vault=V(rich_vault), keep="jane-doe", merge="jane-doe")["code"] == "bad_params"
    assert call_error("review.mergePreview", vault=V(rich_vault), keep="jane-doe", merge="ghost")["code"] == "not_found"
