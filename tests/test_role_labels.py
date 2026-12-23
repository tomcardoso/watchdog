"""A party's role in a case or a contract is not a name (D481): it never matches two records, and
merges an earlier version made on one are listed for the reporter. Every name is invented."""

import json

import pytest

from watchdog.pipeline import (entity_facts, identity, merge, merge_doubts, merge_log, merge_undo,
                               orchestrate, reconcile, resolutions)
from watchdog.pipeline.role_labels import is_role_label

from tests.gui_support import call, wdg_home  # noqa: F401  (fixture)
from tests.test_migrations import _ent, _fact
from tests.test_orchestrate import _stage_extracted
from tests.test_write_vault import make_vault

LABEL = "Defendant by Counterclaim"


@pytest.mark.parametrize("name", [
    LABEL, "Plaintiff by Counterclaim", "the proposed Garnishee", "Third Party Defendant",
    "Judgment Creditor", "the Plaintiff", "Garnishee", "Defendant by Counterclaim (Plaintiff)",
    "Plaintiff/Defendant by Counterclaim", "Defendants", "Defendant No. 2", "Cross-Appellant",
    "the Landlord", "the Host", "the Company", "Plaintiff's", "Demanderesse reconventionnelle",
    "la mise en cause", "Tiers saisi", "Intimée"])
def test_a_role_is_recognised(name):
    assert is_role_label(name)


@pytest.mark.parametrize("name", [
    "", "Larkspur Milling Ltd.", "Larkspur Milling Ltd. (Defendant)", "Plaintiff by Counterclaim Tidewater",
    "Third Avenue Holdings", "The Third Way", "Motion", "Contractor Supply Depot", "Creditor Alliance of Calder",
    "Class Action", "Landlord and Tenant Board", "General Manager", "A. B. Principal"])
def test_a_name_is_not_a_role(name):
    assert not is_role_label(name)


def _p(eid, name, *aliases, etype="organization"):
    p = identity.Profile(eid, name, etype)
    for a in aliases:
        p.add_surface(a)
    return p


@pytest.mark.parametrize("label", [LABEL, "the proposed Garnishee", "Judgment Creditor", "the Plaintiff"])
def test_a_shared_role_never_joins_two_records(label):
    verdict = identity.classify(_p("a", "Larkspur Milling Ltd.", label), _p("b", "Tidewater Cartage Inc.", label))
    assert verdict["tier"] != "high" and not verdict["same_name"]
    a, b = _p("a", "Ann Larkspur", label, etype="person"), _p("b", "Bo Tidewater", label, etype="person")
    for p in (a, b):
        p.add_relation("case", "party to", "Larkspur v. Tidewater", "proceeding")
    assert identity.classify(a, b) is None
    # Records known only by the role are a question for the model, even marked as a proper name.
    for etype in ("organization", "person"):
        a, b = _p("a", label, etype=etype), _p("b", label, etype=etype)
        for p in (a, b):
            p.mark_name(label, "proper")
            p.add_relation("case", "party to", "Larkspur v. Tidewater", "proceeding")
        assert identity.classify(a, b)["tier"] == "medium"
    # A real name they share still counts.
    assert identity.classify(_p("a", "Larkspur Milling Ltd.", label),
                             _p("b", "Larkspur Milling Ltd", label))["tier"] == "high"


def test_a_role_does_not_bring_two_records_to_the_model():
    entry = {"name": "Larkspur Milling Ltd.", "aliases": [LABEL, "Larkspur"]}
    assert LABEL not in reconcile._surfaces(entry) and "Larkspur" in reconcile._surfaces(entry)


def _section(*ents):
    return {"document": {"key_facts": []}, "entities": list(ents), "morgue_entity_id": None}


def test_sections_of_one_document_join_on_a_role_only_when_it_says_who():
    def ids(*sections):
        return [e["id"] for e in merge.merge_extractions(list(sections))["entities"]]
    first = _ent("larkspur", "Larkspur Milling Ltd.", "organization", ["the Defendant"])
    second = _ent("tidewater", "Tidewater Cartage Inc.", "organization", ["the Defendant"])
    unnamed = _ent("the-defendant", "The Defendant", "organization")
    assert ids(_section(first), _section(second)) == ["larkspur", "tidewater"]
    assert ids(_section(first), _section(unnamed)) == ["larkspur"]
    assert ids(_section(first), _section(second), _section(unnamed)) == ["larkspur", "tidewater", "the-defendant"]


def _lawsuits(vault, tmp_path, parties, start=0):
    shas = []
    for n, (eid, name, aliases) in enumerate(parties, start):
        sha = f"sha-{n}"
        shas.append(sha)
        _stage_extracted(vault, tmp_path / sha, sha, f"{sha}.pdf", overrides={
            "entities": [_ent(eid, name, "organization", aliases)],
            "morgue_entity_id": eid, "morgue_document_type": "claim",
            "document": {"page_count": 4, "key_facts": [_fact(f"{name} was sued in case {n}.", [eid])]}})
    return shas


def _process(vault, shas):
    """The deterministic half of a run: the fold, code's merges, then the commit."""
    orchestrate._batch_exact_fold(vault, shas)
    bundle = reconcile.build_bundle(vault, shas)
    reconcile.apply_merges(vault, shas, {}, bundle, lambda m: None)
    orchestrate._commit_pending(vault, shas)
    entity_facts.clear_cache()
    return bundle


def _old_rules(m):
    m.setattr(identity, "is_role_label", lambda name: False)
    m.setattr(reconcile, "without_role_labels", lambda names: list(names or []))


PARTIES = [("larkspur", "Larkspur Milling Ltd.", [LABEL]), ("tidewater", "Tidewater Cartage Inc.", [LABEL]),
           ("quillfeather", "Quillfeather Bank", [LABEL])]


def _registry(vault):
    return json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())


def test_lawsuits_with_a_counterclaim_keep_their_parties_apart(tmp_path):
    vault = make_vault(tmp_path)
    bundle = _process(vault, _lawsuits(vault, tmp_path, PARTIES))
    assert not bundle["rule_merges"] and not bundle["pairs"]
    assert {"larkspur", "tidewater", "quillfeather"} <= set(_registry(vault))
    assert merge_doubts.find(vault) == {}


@pytest.fixture
def joined(tmp_path, monkeypatch, wdg_home):  # noqa: F811
    """An investigation where the old rule joined three companies, then a later document naming
    one of them properly followed it."""
    vault = make_vault(tmp_path)
    with monkeypatch.context() as m:
        _old_rules(m)
        _process(vault, _lawsuits(vault, tmp_path, PARTIES))
        _process(vault, _lawsuits(
            vault, tmp_path, [("tidewater-inc", "Tidewater Cartage Inc.", [])], start=3))
    entity_facts.clear_cache()
    assert set(_registry(vault)) & {"larkspur", "tidewater", "quillfeather", "tidewater-inc"} == {"larkspur"}
    return vault


def test_merges_made_on_a_role_are_listed_and_can_all_be_undone(joined):
    doubts = merge_doubts.find(joined)
    log = {m["merged"]["id"]: m for m in merge_log.load(joined)["merges"]}
    assert set(doubts) == {log[i]["id"] for i in ("tidewater", "quillfeather", "tidewater-inc")}
    assert LABEL in doubts[log["tidewater"]["id"]] and "followed" in doubts[log["tidewater-inc"]["id"]]
    # Nothing is changed by looking, and an old merge is listed past the limit.
    rows = call("review.mergeLog", vault=str(joined), limit=1)["merges"]
    assert {r["id"] for r in rows if r["doubt"]} == set(doubts) and all(r["undo_available"] for r in rows)
    for mid in doubts:
        merge_undo.undo(joined, mid, by="Test Reporter")
    reg = _registry(joined)
    assert {"larkspur", "tidewater", "quillfeather"} <= set(reg)
    assert reg["larkspur"]["appears_in"] == ["sha-0"] and reg["quillfeather"]["appears_in"] == ["sha-2"]
    assert merge_doubts.find(joined) == {}


def test_a_merge_the_reporter_keeps_is_not_listed_again(joined):
    log = {m["merged"]["id"]: m["id"] for m in merge_log.load(joined)["merges"]}
    call("review.resolve", vault=str(joined), rids=[log["tidewater"]])
    # The later document that followed it is settled with it.
    assert set(merge_doubts.find(joined)) == {log["quillfeather"]}
    assert call("review.resolved", vault=str(joined))["items"][0]["kind"] == "merges"
    resolutions.unresolve(joined, [log["tidewater"]])
    assert len(merge_doubts.find(joined)) == 3


@pytest.mark.parametrize("alias, doubtful", [("Judgment Creditor", True), ("Annie Larkspur", False)])
def test_two_people_joined_on_a_role_are_listed(tmp_path, monkeypatch, alias, doubtful):
    vault = make_vault(tmp_path)
    with monkeypatch.context() as m:
        _old_rules(m)
        for sha, eid, name in (("sha-0", "ann", "Ann Larkspur"), ("sha-1", "bo", "Bo Tidewater")):
            _stage_extracted(vault, tmp_path / sha, sha, f"{sha}.pdf", overrides={
                "entities": [_ent("calder", "Port Calder Harbour Authority", "public-body"),
                             _ent(eid, name, "person", [alias, "Judgment Creditor"],
                                  [{"relationship": "creditor of", "target_id": "calder"}])],
                "morgue_entity_id": eid, "morgue_document_type": "claim",
                "document": {"page_count": 4, "key_facts": [_fact(f"{name} is owed money.", [eid])]}})
        _process(vault, ["sha-0", "sha-1"])
    entity_facts.clear_cache()
    (entry,) = [m for m in merge_log.load(vault)["merges"] if m["merged"]["id"] == "bo"]
    assert entry["rule"] == "same-name-shared-attribute"
    assert (entry["id"] in merge_doubts.find(vault)) is doubtful
