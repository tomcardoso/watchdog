"""Entity identity: merges are never silent, and people are never merged on weak evidence (D279).

The first two tests reproduce the design review's experiment: before D279 the exact-name fold
(`orchestrate._batch_exact_fold`) folded an incoming "J. Smith" into "John Smith" through an alias,
and merged a second, different "John Smith" outright because it shared a slug — in code, with no
model, no human and no record."""

import json

from watchdog.pipeline import orchestrate

from tests.test_orchestrate import _stage_extracted
from tests.test_write_vault import make_vault


def _person(eid, name, aliases=(), roles=()):
    return {"id": eid, "name": name, "type": "Person", "aliases": list(aliases),
            "summary": None, "timeline_events": [], "roles": list(roles)}


def _org(eid, name, aliases=()):
    return {"id": eid, "name": name, "type": "Company", "aliases": list(aliases),
            "summary": None, "timeline_events": [], "roles": []}


def _stage(vault, tmp_path, sha, entities, facts=None):
    """Stage one document naming `entities`; each fact is (text, [entity ids])."""
    facts = facts if facts is not None else [
        (f"{e['name']} is named in {sha}.", [e["id"]]) for e in entities]
    return _stage_extracted(vault, tmp_path / sha, sha, f"{sha}.pdf", overrides={
        "entities": entities,
        "morgue_entity_id": entities[0]["id"],
        "morgue_document_type": "filing",
        "document": {"key_facts": [
            {"fact": text, "page": 1, "basis": "stated", "entities": tags}
            for text, tags in facts]},
    })


def _registry(vault):
    return json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())


def _commit(vault, shas):
    orchestrate._batch_exact_fold(vault, shas)
    orchestrate._commit_pending(vault, shas)


# ── the review's reproduction ────────────────────────────────────────────────────────────────

def test_initials_are_not_folded_into_a_full_name_through_an_alias(tmp_path):
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith", ["J. Smith", "Mr. Smith"])])
    _commit(vault, ["sha-a"])

    _stage(vault, tmp_path, "sha-b", [_person("j-smith", "J. Smith")])
    _commit(vault, ["sha-b"])

    reg = _registry(vault)
    assert "j-smith" in reg, "an initialled name must not be folded into a full name by code"
    assert reg["john-smith"]["appears_in"] == ["sha-a"]


def test_a_second_john_smith_with_the_same_slug_is_not_merged_on_name_alone(tmp_path):
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith")])
    _commit(vault, ["sha-a"])

    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith")])
    _commit(vault, ["sha-b"])

    reg = _registry(vault)
    smiths = [eid for eid, e in reg.items() if e["name"] == "John Smith"]
    assert len(smiths) == 2, "two people who share only a name must stay two entities"
    assert reg["john-smith"]["appears_in"] == ["sha-a"]


# ── the tiers, rule by rule ───────────────────────────────────────────────────────────────────

from watchdog.pipeline import identity, merge_log, merge_entities, resolutions  # noqa: E402
import asyncio  # noqa: E402
from watchdog import model_client  # noqa: E402


def _p(eid, name, etype="person", aliases=(), relations=(), identifiers=None):
    p = identity.Profile(eid, name, etype)
    for a in aliases:
        p.add_surface(a)
    for tid, rel, tname, ttype in relations:
        p.add_relation(tid, rel, tname, ttype)
    p.identifiers = {k: set(v) for k, v in (identifiers or {}).items()}
    return p


def _tier(a, b, dismissed=frozenset()):
    v = identity.classify(a, b, dismissed)
    return (v["tier"], v["rule"]) if v else None


def test_person_same_full_name_alone_is_medium():
    assert _tier(_p("a", "John Smith"), _p("b", "John Smith")) == ("medium", "same-name")


def test_person_same_full_name_in_another_order_or_with_a_title_is_still_the_same_name():
    assert _tier(_p("a", "Smith, John"), _p("b", "Mayor John Smith"))[1] == "same-name"


def test_person_same_full_name_and_shared_employer_is_high():
    acme = ("acme", "director of", "Acme Ltd.", "organization")
    v = identity.classify(_p("a", "John Smith", relations=[acme]),
                          _p("b", "John Smith", relations=[("acme", "Director", "Acme Ltd.", "organization")]))
    assert (v["tier"], v["rule"]) == ("high", "same-name-shared-attribute")
    assert v["evidence"]["shared"][0]["target_id"] == "acme"


def test_person_shared_street_address_is_high_but_a_shared_city_is_not():
    home = ("14-dock", "resides at", "14 Dockside Road", "place")
    city = ("pc", "resident of", "Port Calder", "place")
    assert _tier(_p("a", "John Smith", relations=[home]), _p("b", "John Smith", relations=[home]))[0] == "high"
    assert _tier(_p("a", "John Smith", relations=[city]), _p("b", "John Smith", relations=[city]))[0] == "medium"


def test_person_initials_and_partial_names_are_low():
    assert _tier(_p("a", "J. Smith"), _p("b", "John Smith")) == ("low", "partial-name")
    assert _tier(_p("a", "John Smith"), _p("b", "John A. Smith")) == ("low", "partial-name")
    assert _tier(_p("a", "Justice Okafor"), _p("b", "Justice R.T. Okafor")) == ("low", "partial-name")
    assert _tier(_p("a", "Mr. Pike"), _p("b", "Mr. Pike")) == ("low", "same-partial-name")
    assert _tier(_p("a", "John Smith"), _p("b", "John Smith Jr.")) == ("low", "partial-name")


def test_different_people_are_not_a_pair():
    assert _tier(_p("a", "John Smith"), _p("b", "Jane Smith")) is None
    assert _tier(_p("a", "John Smith Sr."), _p("b", "John Smith Jr.")) is None
    assert _tier(_p("a", "John Smith"), _p("b", "John Smith", etype="organization")) is None


def test_organization_distinctive_name_is_high_generic_name_is_medium():
    org = "organization"
    assert _tier(_p("a", "Northgate Civil Works Ltd.", org), _p("b", "Northgate Civil Works Ltd", org)) == \
        ("high", "distinctive-name")
    assert _tier(_p("a", "Acme Ltd.", org), _p("b", "Acme Ltd.", org))[0] == "high"
    assert _tier(_p("a", "Toronto-Dominion Bank", org), _p("b", "Toronto-Dominion Bank", org))[0] == "high"
    assert _tier(_p("a", "the City", "public-body"), _p("b", "The City", "public-body")) == \
        ("medium", "generic-name")
    # A record that calls itself only "Council" matches the specific one only through a generic
    # word: the model decides.
    assert _tier(_p("a", "Council", "public-body"),
                 _p("b", "Port Calder City Council", "public-body", aliases=["Council"])) == \
        ("medium", "generic-name")
    assert _tier(_p("a", "Port Calder City Council", "public-body", aliases=["Council"]),
                 _p("b", "Port Calder City Council", "public-body")) == ("high", "distinctive-name")


def test_a_generic_alias_alone_is_not_enough_for_a_high_merge():
    a = _p("a", "Council", "public-body")
    b = _p("b", "Westbrook Town Council", "public-body", aliases=["Council"])
    a2 = _p("a2", "Council", "public-body")
    assert _tier(a, a2)[0] == "medium"
    assert identity.classify(a, b)["evidence"]["surface"] in ("Council", "Westbrook Town Council")


def test_same_identifier_is_high_and_a_conflicting_one_is_the_reporters_question():
    org = "organization"
    a = _p("a", "Harbour Point Holdings", org, identifiers={"registration": {"BC1234567"}})
    b = _p("b", "Harbour Point Holdings Inc.", org, identifiers={"registration": {"BC1234567"}})
    c = _p("c", "Harbour Point Holdings Inc.", org, identifiers={"registration": {"BC7654321"}})
    assert _tier(a, b) == ("high", "same-identifier")
    assert _tier(b, c) == ("low", "different-identifier")
    assert _tier(a, _p("d", "Harbour Point Marina", org, identifiers={"registration": {"BC7654321"}})) is None


def test_identifiers_are_harvested_only_from_facts_about_one_entity():
    facts = [{"fact": "Acme Ltd. holds incorporation number BC1234567.", "entities": ["acme"]},
             {"fact": "Acme and Beta share registration no. 999999.", "entities": ["acme", "beta"]},
             {"fact": "Licence number 4471-A was issued to Acme.", "entities": ["acme"]}]
    ids = identity.harvest_identifiers("organization", ["Acme Ltd."], facts)
    assert ids == {"registration": {"BC1234567"}, "licence": {"4471A"}}
    assert identity.harvest_identifiers("person", ["X"], facts) == {"licence": {"4471A"}}
    assert identity.harvest_identifiers("proceeding", ["Court File JR-2022-0481"], []) == \
        {"court-file": {"JR20220481"}}


def test_a_pair_the_reporter_marked_not_the_same_is_never_a_candidate():
    a, b = _p("a", "John Smith"), _p("b", "John Smith")
    assert _tier(a, b, dismissed={identity.pair_id("b", "a")}) is None


# ── through the fold and the commit ───────────────────────────────────────────────────────────

def _log(vault):
    return json.loads((vault / ".watchdog" / "registry" / "merges.json").read_text())


def test_high_merge_is_logged_with_rule_evidence_and_facts(tmp_path):
    vault = make_vault(tmp_path)
    acme = _org("acme-ltd", "Acme Ltd.")
    role = {"relationship": "Director of", "target_id": "acme-ltd", "page": 1}
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith", roles=[role]), acme])
    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith", roles=[role]), dict(acme)])
    _commit(vault, ["sha-a", "sha-b"])

    reg = _registry(vault)
    assert reg["john-smith"]["appears_in"] == ["sha-a", "sha-b"]
    entries = {(m["keep"]["id"], m["rule"]): m for m in _log(vault)["merges"]}
    person = entries[("john-smith", "same-name-shared-attribute")]
    assert (person["tier"], person["decided_by"]) == ("high", "rule")
    occ = person["occurrences"][0]
    assert occ["sha"] == "sha-b" and occ["documents"] == ["sha-b"]
    assert occ["facts"] and occ["facts"][0].startswith("fact:1:")
    assert occ["shared"][0]["target_id"] == "acme-ltd"
    assert ("acme-ltd", "distinctive-name") in entries
    assert "John Smith" in (vault / "merges.md").read_text()


def test_alias_fold_keeps_the_extracted_id_and_original_fact_tags(tmp_path):
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_org("ey", "Ernst & Young LLP", ["EY"])])
    _stage(vault, tmp_path, "sha-b", [_org("ernst-young", "Ernst and Young LLP")])
    orchestrate._batch_exact_fold(vault, ["sha-a", "sha-b"])
    staged = json.loads((vault / ".watchdog" / "extracted" / "sha-b.json").read_text())
    assert staged["entities"][0]["id"] == "ey"
    assert staged["entities"][0]["extracted_id"] == "ernst-young"
    fact = staged["document"]["key_facts"][0]
    assert fact["entities"] == ["ey"] and fact["extracted_entities"] == ["ernst-young"]
    assert staged["identity"]["log"][0]["merged"]["id"] == "ernst-young"


def test_fold_and_commit_are_idempotent_across_reruns(tmp_path):
    """A reconcile failure leaves the batch pending and the next finalize folds it again: the
    second pass must neither re-slug again nor log a merge twice."""
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_org("acme-ltd", "Acme Ltd.")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_org("acme-ltd", "Acme Ltd."), _person("john-smith", "John Smith")])
    _stage(vault, tmp_path, "sha-c", [_person("john-smith", "John Smith")])
    orchestrate._batch_exact_fold(vault, ["sha-b", "sha-c"])
    first = {s: json.loads((vault / ".watchdog" / "extracted" / f"{s}.json").read_text()) for s in ("sha-b", "sha-c")}
    orchestrate._batch_exact_fold(vault, ["sha-b", "sha-c"])
    second = {s: json.loads((vault / ".watchdog" / "extracted" / f"{s}.json").read_text()) for s in ("sha-b", "sha-c")}
    assert first == second
    assert second["sha-c"]["entities"][0]["id"] == "john-smith-2"
    orchestrate._commit_pending(vault, ["sha-b", "sha-c"])
    log = _log(vault)
    acme = [m for m in log["merges"] if m["keep"]["id"] == "acme-ltd"]
    assert len(acme) == 1 and len(acme[0]["occurrences"]) == 1
    # Recording the same commit again adds nothing.
    merge_log.record(vault, second["sha-b"]["identity"]["log"])
    assert _log(vault) == log


def _groups_in(prompt: str) -> list[dict]:
    """The SAME-NAME GROUPS list of a reconcile prompt (#755)."""
    head = prompt[prompt.rindex("SAME-NAME GROUPS (records"):]
    return json.loads(head.split("\n\nENTITIES (each", 1)[0].split("\n", 1)[1])


def _fake_model(monkeypatch, merge_same_name: bool, seen: list):
    """Reconcile answers every same-name group: one thing when `merge_same_name`, otherwise not
    something the facts settle (`unsure`, a "possible same" item for the reporter)."""
    async def fake(*, task, prompt, schema, **kw):
        seen.append((task, prompt))
        parsed = {}
        if task == "reconcile":
            pairs = json.loads(prompt[prompt.rindex("CANDIDATE PAIRS (possible"):]
                               .split("\n\nSAME-NAME GROUPS (records", 1)[0].split("\n", 1)[1])
            merges = [{"pair": p["index"], "same": True, "keep": "a", "reason": "same facts"}
                      for p in pairs if merge_same_name and p.get("same_name")]
            groups = []
            for g in _groups_in(prompt):
                every = [m["member"] for m in g["members"]]
                groups.append({"group": g["index"], "unsure": [] if merge_same_name else [every],
                               "same": [{"members": every, "keep": 0, "reason": "same facts"}]
                               if merge_same_name else []})
            parsed = {"merges": merges, "groups": groups, "contradictions": []}
        return model_client.ModelResult(parsed=parsed, text="", model="m", backend="claude-agent-sdk",
                                        auth_mode="subscription", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)


def test_medium_pair_goes_to_the_model_with_both_sides_facts_and_a_yes_merges(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith")],
           facts=[("John Smith applied for a permit.", ["john-smith"])])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith")],
           facts=[("John Smith spoke against the permit.", ["john-smith"])])
    seen = []
    _fake_model(monkeypatch, True, seen)
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    prompt = next(p for t, p in seen if t == "reconcile")
    assert [len(g["members"]) for g in _groups_in(prompt)] == [2]
    assert "John Smith applied for a permit." in prompt and "John Smith spoke against the permit." in prompt
    reg = _registry(vault)
    assert "john-smith-2" not in reg and reg["john-smith"]["appears_in"] == ["sha-a", "sha-b"]
    m = next(m for m in _log(vault)["merges"] if m["decided_by"] == "model")
    assert (m["tier"], m["rule"], m["model"], m["merged"]["id"]) == ("medium", "same-name", "haiku", "john-smith-2")


def test_medium_pair_the_model_cannot_settle_stays_apart_and_becomes_a_review_item(tmp_path, monkeypatch):
    from watchdog.review import open_items
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith")])
    _fake_model(monkeypatch, False, [])
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    reg = _registry(vault)
    assert {"john-smith", "john-smith-2"} <= set(reg)
    items = open_items(vault, ("merges",))
    assert len(items) == 1
    item = items[0]
    assert item["rid"] == identity.pair_id("john-smith", "john-smith-2")
    assert item["title"] == "John Smith and John Smith — possible same person"
    assert item["pair"]["model_declined"] and item["pair"]["tier"] == "medium"
    assert {item["pair"]["a"]["id"], item["pair"]["b"]["id"]} == {"john-smith", "john-smith-2"}
    assert item["pair"]["a"]["facts"]


def test_not_the_same_stops_every_later_automatic_merge(tmp_path, monkeypatch):
    from watchdog.review import open_items
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith")])
    _fake_model(monkeypatch, False, [])
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))
    rid = identity.pair_id("john-smith", "john-smith-2")
    resolutions.resolve(vault, [rid], label="review")
    assert open_items(vault, ("merges",)) == []

    # A third document names John Smith again; the model would now say yes to anything, but the
    # dismissed pair is never put to it.
    _stage(vault, tmp_path, "sha-c", [_org("acme-ltd", "Acme Ltd."), _person("john-smith-2", "John Smith")])
    seen = []
    _fake_model(monkeypatch, True, seen)
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))
    reg = _registry(vault)
    assert {"john-smith", "john-smith-2"} <= set(reg)


def test_reporter_merge_from_review_is_logged_and_closes_the_item(tmp_path, monkeypatch):
    from watchdog.review import open_items
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_person("j-smith", "J. Smith")])
    _fake_model(monkeypatch, False, [])
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))
    assert len(open_items(vault, ("merges",))) == 1
    monkeypatch.setattr("watchdog.pipeline.verification.reporter_name", lambda: "A. Reporter")

    merge_entities.run(vault, "john-smith", "j-smith")

    assert open_items(vault, ("merges",)) == []
    m = next(m for m in _log(vault)["merges"] if m["decided_by"] == "reporter")
    assert (m["tier"], m["rule"], m["reporter"]) == ("low", "partial-name", "A. Reporter")
    assert m["merged"] == {"id": "j-smith", "name": "J. Smith", "type": "person"}
    assert m["undo"]["entry"]["appears_in"] == ["sha-b"]
    assert m["undo"]["backup"].startswith(".watchdog/backups/")
    assert m["occurrences"][0]["documents"] == ["sha-b"]


def test_merge_log_newer_schema_is_never_rewritten(tmp_path):
    vault = make_vault(tmp_path)
    p = merge_log.path(vault)
    p.write_text(json.dumps({"schema_version": 99, "merges": [], "candidates": {}}))
    assert merge_log.record(vault, [{"kind": "merge", "id": "merge:x", "occurrences": []}]) is False
    assert json.loads(p.read_text())["schema_version"] == 99


# ── the app's Review → Merges ─────────────────────────────────────────────────────────────────

def test_app_lists_the_pair_resolves_it_as_not_the_same_and_shows_the_log(tmp_path, monkeypatch):
    from tests.gui_support import call
    vault = make_vault(tmp_path)
    acme = _org("acme-ltd", "Acme Ltd.")
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith"), acme],
           facts=[("John Smith joined Acme Ltd.", ["john-smith"])])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith"), dict(acme)])
    _fake_model(monkeypatch, False, [])
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    items = call("review.items", vault=str(vault), kinds=["merges"])
    assert items["counts"] == {"merges": 1}
    pair = items["items"][0]["pair"]
    assert pair["a"]["facts"][0]["fact"] == "John Smith joined Acme Ltd."
    assert pair["a"]["note"] == "entities/person/john-smith"

    call("review.resolve", vault=str(vault), rids=[items["items"][0]["rid"]])
    assert call("review.items", vault=str(vault), kinds=["merges"])["counts"] == {"merges": 0}
    handled = call("review.resolved", vault=str(vault))["items"]
    assert handled[0]["kind"] == "merges"

    log = call("review.mergeLog", vault=str(vault))
    assert log["undo_available"] is True and not log["too_new"]
    acme_entry = next(m for m in log["merges"] if m["keep"]["id"] == "acme-ltd")
    assert acme_entry["decided_by"] == "rule" and acme_entry["documents"][0]["sha"] == "sha-b"
    assert acme_entry["keep"]["exists"] is True
    # Each entry says whether it can be split back now, and why not when it cannot (D280).
    assert acme_entry["undo_available"] is (acme_entry["undo_reason"] is None)
    assert acme_entry["undone"] is None
    json.dumps(log)


def test_a_disputed_fact_reaches_the_same_name_comparison_labelled(tmp_path, monkeypatch):
    """I15: the same-name pair the model weighs shows a Disputed fact with the label synthesis and
    the contradiction check use, and never drops it."""
    from watchdog.pipeline import verification
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith")],
           facts=[("John Smith applied for a permit.", ["john-smith"]),
                  ("John Smith lives on Harbour Road.", ["john-smith"])])
    _commit(vault, ["sha-a"])
    facts = verification.document_facts(vault, "sha-a")
    ids = verification.fact_ids("sha-a", facts)
    disputed = next(i for i, f in zip(ids, facts) if "Harbour Road" in f["fact"])
    verification.mark(vault, disputed, "disputed")

    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith")],
           facts=[("John Smith spoke against the permit.", ["john-smith"])])
    seen = []
    _fake_model(monkeypatch, False, seen)
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    prompt = next(p for t, p in seen if t == "reconcile")
    member = next(m for g in _groups_in(prompt) for m in g["members"] if m["id"] == "john-smith")
    by_text = {f["fact"]: f for f in member["facts"]}
    assert by_text["John Smith lives on Harbour Road."]["flags"] == ["disputed by the reporter"]
    assert "flags" not in by_text["John Smith applied for a permit."]


# ── one street address written several ways (D388) ────────────────────────────────────────────

import pytest  # noqa: E402


def _place(eid, name, aliases=()):
    return {"id": eid, "name": name, "type": "Place", "aliases": list(aliases),
            "summary": None, "timeline_events": [], "roles": []}


@pytest.mark.parametrize("a, b", [
    ("1234-56 Ave NW", "1234 56 Avenue Northwest"),
    ("1234 - 56 AVE NW", "1234 56 Ave NW, Port Calder, WS Z9Z 0Z1"),
    ("1234 56 Ave NW Port Calder WS Z9Z OZ1", "1234-56 Avenue NW, Port Calder Z9Z 0Z1"),
    ("Suite 310, 1200 Example Street", "310-1200 Example St."),
    ("1200 Example St #310", "Unit 310 - 1200 Example Street, Port Calder"),
    ("1200, rue Example Ouest, Port Calder Z8Z 2Z2", "1200 rue Example O"),
    ("1200 boul. Ste-Catherine Est", "1200 Boulevard Sainte-Catherine E"),
    ("1200 North Shore Rd", "1200 N Shore Road, Port Calder"),
    ("12 05 Example Ave", "1205 Example Avenue"),
    ("1200 Example Rd, Lindenvale, ZZ 99999-1234", "1200 Example Road Lindenvale ZZ 99999"),
    ("1200 Example Ave, Port Calder", "1200 Example Ave, Port Calder, Westshire"),
])
def test_one_street_address_in_two_formats_is_the_same_address(a, b):
    assert identity.same_address(identity.parse_address(a), identity.parse_address(b))
    assert _tier(_p("a", a, "place"), _p("b", b, "place")) == ("high", "distinctive-name")


@pytest.mark.parametrize("a, b", [
    ("1200 Example Ave NW", "1202 Example Ave NW"),                       # civic number
    ("1234-56 Ave NW", "1234-58 Ave NW"),                                 # street number
    ("Suite 310, 1200 Example St", "Suite 312, 1200 Example St"),         # unit
    ("Suite 310, 1200 Example St", "1200 Example St"),                    # a unit against none
    ("1200 Example St", "1200 Sample St"),                                # street name
    ("1200 Example St", "1200 Example Ave"),                              # street type
    ("1200 Example Ave NW", "1200 Example Ave SW"),                       # direction
    ("1200 Example Ave NW", "1200 Example Ave"),                          # a direction against none
    ("1200 Example Ave, Z9Z 0Z1", "1200 Example Ave, Z9Z 0Z2"),           # postal code
    ("1200 Example Rd, ZZ 99999-1234", "1200 Example Rd, ZZ 99999-9999"),  # ZIP+4
    ("1200 Example Ave, Port Calder", "1200 Example Ave, Lindenvale"),    # town
    ("1200 Park Place Ave", "1200 Park Place"),                           # a type word in the name
])
def test_different_street_addresses_are_never_the_same(a, b):
    assert not identity.same_address(identity.parse_address(a), identity.parse_address(b))
    assert _tier(_p("a", a, "place"), _p("b", b, "place"))[0] != "high"


def test_names_that_are_not_street_addresses_are_not_read_as_one():
    for name in ("Port Calder", "Pier 9", "Lot 5, Block 3", "Example Avenue",
                 "1200 Example Ave NW 310", "Ste-Catherine"):
        assert identity.parse_address(name) is None, name
    # Only a place is compared as an address.
    assert identity.address_key("1200 Example Ave", "organization") is None
    assert _tier(_p("a", "1200 Example Ave Holdings", "organization"),
                 _p("b", "1200 Example Avenue Holdings", "organization"))[0] != "high"


def test_people_at_one_address_held_as_two_place_records_share_it():
    home_a = ("addr-a", "resides at", "1234-56 Ave NW", "place")
    home_b = ("addr-b", "lives at", "1234 56 Avenue Northwest, Port Calder Z9Z 0Z1", "place")
    other_unit = ("addr-c", "lives at", "Suite 3, 1234 56 Avenue NW", "place")
    v = identity.classify(_p("a", "John Smith", relations=[home_a]), _p("b", "John Smith", relations=[home_b]))
    assert (v["tier"], v["rule"]) == ("high", "same-name-shared-attribute")
    assert v["evidence"]["shared"][0]["target_id"] == "addr-a"
    assert _tier(_p("a", "John Smith", relations=[home_a]),
                 _p("b", "John Smith", relations=[other_unit])) == ("medium", "same-name")


def test_the_fold_joins_an_address_written_another_way_but_not_the_house_next_door(tmp_path):
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_place("1234-56-ave-nw", "1234-56 Ave NW")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_place("1234-56-avenue-northwest",
                                             "1234 56 Avenue Northwest, Port Calder WS Z9Z 0Z1")])
    _stage(vault, tmp_path, "sha-c", [_place("1236-56-ave-nw", "1236 56 Ave NW")])
    _commit(vault, ["sha-b", "sha-c"])

    reg = _registry(vault)
    assert reg["1234-56-ave-nw"]["appears_in"] == ["sha-a", "sha-b"]
    assert "1234-56-avenue-northwest" not in reg
    assert reg["1236-56-ave-nw"]["appears_in"] == ["sha-c"]
    entry = next(m for m in _log(vault)["merges"] if m["keep"]["id"] == "1234-56-ave-nw")
    assert (entry["tier"], entry["rule"]) == ("high", "distinctive-name")


# ── registry identifiers under other labels (D388) ────────────────────────────────────────────

@pytest.mark.parametrize("text, value", [
    ("Northgate Holdings Ltd., Company Access Number 7712345678.", "7712345678"),
    ("Corporation Key: 4567890", "4567890"),
    ("Entity ID 1234567", "1234567"),
    ("Company Registration Number BC1234567", "BC1234567"),
    ("Company Identification Number (CIN) 123456789", "123456789"),
    ("Westshire Corporation Number 0012345", "12345"),
    ("Its registration number is 5551234.", "5551234"),
    ("Corporation No. 1234567", "1234567"),
])
def test_registry_numbers_are_read_under_their_registries_own_labels(text, value):
    facts = [{"fact": text, "entities": ["x"]}]
    assert identity.harvest_identifiers("organization", ["X"], facts) == {"registration": {value}}


@pytest.mark.parametrize("text", [
    "The corporation paid $45,000 in 2021.",
    "The corporation number of shares was 4500.",
    "Company phone number 555-555-0199.",
    "Business account number 12345678.",
    "Corporation key 2024 results.",
    "Corporation No. 2019-05-01.",
    "The entity identity 1234 is unknown.",
])
def test_amounts_dates_and_other_numbers_are_not_registry_numbers(text):
    assert identity.harvest_identifiers("organization", ["X"], [{"fact": text, "entities": ["x"]}]) == {}


def test_a_registry_number_in_a_fact_about_two_companies_belongs_to_neither():
    shared = {"fact": "Northgate Holdings, Company Access Number 7712345678, owns Bayfield Ltd.",
              "entities": ["northgate", "bayfield"]}
    own = {"fact": "Company Access Number 7712345678.", "entities": ["northgate"]}
    assert identity.harvest_identifiers("organization", ["Bayfield Ltd."], [shared]) == {}
    assert identity.harvest_identifiers("organization", ["Northgate Holdings"], [shared, own]) == \
        {"registration": {"7712345678"}}


def test_two_records_of_one_company_sharing_a_corporate_access_number_merge():
    org = "organization"
    ids = identity.harvest_identifiers(
        org, ["X"], [{"fact": "Company Access Number 7712345678.", "entities": ["x"]}])
    a = _p("a", "Northgate Holdings Ltd.", org, identifiers=ids)
    b = _p("b", "The Northgate Group Holdings Ltd.", org, identifiers=ids)
    assert _tier(a, b) == ("high", "same-identifier")


# ── a name's kind, as the extractor read it (D401) ───────────────────────────────────────────

def _marked(eid, name, etype, kind, identifiers=None):
    p = _p(eid, name, etype, identifiers=identifiers)
    if kind:
        p.mark_name(name, kind)
    return p


@pytest.mark.parametrize("etype", ["public-body", "organization", "proceeding", "asset"])
def test_a_proper_name_of_generic_words_is_one_thing(etype):
    v = identity.classify(_marked("a", "Government of Northland", etype, "proper"),
                          _marked("b", "Government of Northland", etype, "proper"))
    assert v["tier"] == "high" and v["rule"] == "proper-name"


def test_without_marks_the_word_lists_still_decide():
    v = identity.classify(_marked("a", "Government of Northland", "public-body", None),
                          _marked("b", "Government of Northland", "public-body", None))
    assert v["tier"] == "medium" and v["rule"] == "generic-name"


def test_one_side_unmarked_falls_back_to_the_word_lists():
    v = identity.classify(_marked("a", "Government of Northland", "public-body", "proper"),
                          _marked("b", "Government of Northland", "public-body", None))
    assert v["rule"] == "generic-name"


@pytest.mark.parametrize("kinds", [("stand-in", "stand-in"), ("proper", "stand-in")])
def test_a_stand_in_never_joins_on_its_name(kinds):
    """Even a name the word lists call distinctive stays apart when a document used it in place
    of a name."""
    v = identity.classify(_marked("a", "Northgate Board of Review", "public-body", kinds[0]),
                          _marked("b", "Northgate Board of Review", "public-body", kinds[1]))
    assert v["tier"] == "medium" and v["rule"] == "stand-in-name"


def test_a_proper_name_with_different_identifiers_is_never_joined_by_code():
    a = _marked("a", "General Holdings Corp.", "organization", "proper",
                identifiers={"registration": {"7700000001"}})
    b = _marked("b", "General Holdings Corp.", "organization", "proper",
                identifiers={"registration": {"7700000002"}})
    v = identity.classify(a, b)
    assert (v["tier"], v["rule"]) == ("low", "different-identifier")
    assert "7700000001 and 7700000002" in v["reason"]


def test_a_dismissed_pair_is_never_joined_on_a_proper_name():
    a = _marked("a", "General Holdings Corp.", "organization", "proper")
    b = _marked("b", "General Holdings Corp.", "organization", "proper")
    assert identity.classify(a, b, {identity.pair_id("a", "b")}) is None


def test_a_proper_place_name_joins_but_a_bare_street_or_a_one_word_name_does_not():
    v = identity.classify(_marked("a", "Port of Northland", "place", "proper"),
                          _marked("b", "Port of Northland", "place", "proper"))
    assert v["tier"] == "high" and v["rule"] == "proper-name"
    # One word names towns in more than one province or country.
    v = identity.classify(_marked("a", "Northland", "place", "proper"),
                          _marked("b", "Northland", "place", "proper"))
    assert v["rule"] != "proper-name"
    # The same one word is still a public body's or a company's own name.
    v = identity.classify(_marked("a", "Northland", "organization", "proper"),
                          _marked("b", "Northland", "organization", "proper"))
    assert v["rule"] == "proper-name"
    v = identity.classify(_marked("a", "Main Street", "place", "proper"),
                          _marked("b", "Main Street", "place", "proper"))
    assert v["rule"] != "proper-name"


def test_a_person_s_name_kind_is_ignored():
    a, b = _p("a", "Jane Doe"), _p("b", "Jane Doe")
    a.mark_name("Jane Doe", "proper")
    b.mark_name("Jane Doe", "proper")
    assert identity.classify(a, b)["rule"] == "same-name"


def _body(eid, name, kind=None):
    e = {"id": eid, "name": name, "type": "public-body", "aliases": [], "summary": None,
         "timeline_events": [], "roles": []}
    if kind:
        e["name_kind"] = kind
    return e


def test_the_fold_joins_a_proper_name_across_documents(tmp_path):
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_body("government-of-northland", "Government of Northland", "proper")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_body("government-of-northland", "Government of Northland", "proper")])
    _commit(vault, ["sha-b"])
    reg = _registry(vault)
    assert [k for k in reg if k.startswith("government-of-northland")] == ["government-of-northland"]


def test_the_fold_keeps_unmarked_generic_names_apart(tmp_path):
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_body("government-of-northland", "Government of Northland")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_body("government-of-northland", "Government of Northland")])
    _commit(vault, ["sha-b"])
    reg = _registry(vault)
    assert len([k for k in reg if k.startswith("government-of-northland")]) == 2


# ── spelling, numbers and shared names (D478–D480) ───────────────────────────────────────────

@pytest.mark.parametrize("a, b", [
    ("Hydro-Québec", "Hydro Quebec"), ("Toronto-Dominion Bank", "Toronto Dominion Bank"),
    ("Côté Construction Inc.", "Cote Construction Inc"), ("Wal-Mart Canada", "Walmart Canada"),
    ("Wal-Mart Canada", "Wal Mart Canada"), ("Ørsted Wind Power", "Orsted Wind Power"),
])
def test_accents_and_hyphens_do_not_keep_one_body_as_two(a, b):
    assert _tier(_p("a", a, "organization"), _p("b", b, "organization")) == ("high", "distinctive-name")


def test_marks_that_make_another_letter_are_kept():
    from watchdog.pipeline.entity_norm import normalize_entity_name as key
    assert key("Андрей") != key("Андреи") and key("が") != key("か")


@pytest.mark.parametrize("a, b, relation", [
    ("Marie-Claude Bibeau", "Marie Claude Bibeau", "same-full"),
    ("José García", "Jose Garcia", "same-full"),
    ("John Smith", "John Smith, Q.C.", "same-full"), ("John Smith", "Dr. John Smith Ph.D.", "same-full"),
    ("John Smith", "Smith, John, CPA, CA", "same-full"), ("Jean Roy", "Me Jean Roy", "same-full"),
    ("Jean Roy", "Jean Roy, avocat", "same-full"), ("Amartya Sen", "Amartya Sen", "same-full"),
    ("J.-P. Roy", "Jean-Pierre Roy", "partial"), ("J. Roy", "Jean-Pierre Roy", "partial"),
    ("Jean Roy", "Jean-Pierre Roy", None), ("Amartya Sen", "Amartya Judge", None),
    ("Aaron Judge", "Aaron Pastor", None),
])
def test_how_two_spellings_of_a_person_relate(a, b, relation):
    assert identity.person_relation(a, b) == identity.person_relation(b, a) == relation


def test_a_number_is_compared_as_its_register_means_it():
    def ids(etype, text):
        return identity.harvest_identifiers(etype, [], [{"fact": text, "entities": ["x"]}])
    org = "organization"
    assert ids(org, "Its business number is 98765 4321 RC0001.") == {"business": {"987654321"}}
    assert ids(org, "Business number 987654321") == {"business": {"987654321"}}
    assert ids(org, "Corporation number 1234567-0") == ids(org, "Corporation number 001234567") \
        == {"registration": {"1234567"}}
    assert ids(org, "Vehicle registration number 88221 was seen.") == {}
    assert ids("proceeding", "Court file number CV-21-00661234-0000") == {"court-file": {"CV2100661234"}}
    assert ids("person", "Driver's licence number D1234-5678") == {"licence:driver": {"D12345678"}}
    assert ids("person", "His real estate licence number 4455667") == {"licence:estate": {"4455667"}}


def test_numbers_of_different_kinds_never_keep_one_thing_apart():
    n, org = "Northgate Civil Works Ltd.", "organization"
    assert _tier(_p("a", n, org, identifiers={"registration": {"1234567"}}),
                 _p("b", n, org, identifiers={"business": {"987654321"}})) == ("high", "distinctive-name")
    # A company holds many licences, a person one driver's.
    assert _tier(_p("a", n, org, identifiers={"licence:liquor": {"55012"}}),
                 _p("b", n, org, identifiers={"licence:liquor": {"77310"}}))[0] == "high"
    assert _tier(_p("a", "Jane Doe", identifiers={"licence:driver": {"D1"}}),
                 _p("b", "Jane Doe", identifiers={"licence:estate": {"44"}})) == ("medium", "same-name")
    assert _tier(_p("a", "Jane Doe", identifiers={"licence:driver": {"D1"}}),
                 _p("b", "Jane Doe", identifiers={"licence:driver": {"D2"}})) == ("low", "different-identifier")


def test_one_number_under_two_names_is_the_reporters_question():
    org = "organization"
    a = _p("a", "1234567 Ontario Inc.", org, identifiers={"registration": {"1234567"}})
    b = _p("b", "Dockside Holdings Ltd.", org, identifiers={"registration": {"1234567"}})
    assert _tier(a, b) == ("low", "same-identifier-other-name")


@pytest.mark.parametrize("name, etype", [
    ("Lot 12", "place"), ("Room 200", "place"), ("Building 4", "place"), ("100 Main Street", "place"),
    ("20 5th Avenue", "place"), ("Motion 3", "proceeding"), ("Account 1", "asset"),
    ("Human Resources Department", "organization"), ("Finance Committee", "public-body"),
])
def test_a_name_many_things_share_is_never_joined_by_code_even_marked_proper(name, etype):
    assert identity.classify(_marked("a", name, etype, "proper"),
                             _marked("b", name, etype, "proper"))["tier"] == "medium"


@pytest.mark.parametrize("name", ["Pier 9", "14 Dockside Road", "100 Main Street, Port Calder", "1200 5 Ave NW",
                                  "1234567 Ontario Inc.", "Planning and Procurement Committee"])
def test_a_specific_name_still_is(name):
    assert identity.is_distinctive(name)


def test_a_street_address_in_many_towns_does_not_make_two_people_one():
    a, b = _p("a", "John Smith"), _p("b", "John Smith")
    a.add_relation("addr", "tenant at", "100 Main Street", "place")
    b.add_relation("addr", "owner", "100 Main Street", "place")
    assert _tier(a, b) == ("medium", "same-name")
    a.add_relation("addr2", "tenant at", "14 Dockside Road", "place")
    b.add_relation("addr2", "owner", "14 Dockside Road", "place")
    assert _tier(a, b) == ("high", "same-name-shared-attribute")


def test_a_vice_president_is_not_a_president():
    a, b = _p("a", "John Smith"), _p("b", "John Smith")
    a.add_relation("n", "vice-president of", "Northgate", "organization")
    b.add_relation("n", "president of", "Northgate", "organization")
    assert _tier(a, b) == ("medium", "same-name")


def test_a_renamed_company_reaches_review_through_its_number(tmp_path):
    from watchdog.pipeline import reconcile
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_org("a", "1234567 Ontario Inc.")],
           facts=[("Its corporation number is 1234567.", ["a"])])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_org("b", "Dockside Holdings Ltd.")],
           facts=[("Its corporation number is 1234567.", ["b"])])
    bundle = reconcile.build_bundle(vault, ["sha-b"])
    assert [(c["a"], c["b"], c["verdict"]["rule"]) for c in bundle["candidates"]] == \
        [("a", "b", "same-identifier-other-name")]
    assert not bundle["rule_merges"]


def test_a_third_record_never_joins_two_with_different_numbers(tmp_path):
    from watchdog.pipeline import reconcile
    vault = make_vault(tmp_path)
    n = "Northgate Civil Works Ltd."
    for sha, eid, text in (("sha-a", "a", "Corporation number 1234567."), ("sha-b", "b", "It is a builder."),
                           ("sha-c", "c", "Corporation number 7654321.")):
        _stage(vault, tmp_path, sha, [_org(eid, n)], facts=[(text, [eid])])
    bundle = reconcile.build_bundle(vault, ["sha-a", "sha-b", "sha-c"])
    result = reconcile.apply_merges(vault, ["sha-a", "sha-b", "sha-c"], {}, bundle, lambda m: None)
    assert [(m["keep_id"], m["merge_id"]) for m in result["merged"]] == [("a", "b")]
    assert [c["verdict"]["rule"] for c in bundle["candidates"]] == ["different-identifier"]
