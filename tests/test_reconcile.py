"""Tests for the post-ingest reconciliation pass (#381/D118) — the finalizer stage that does
entity resolution + contradiction detection, the two jobs stateless extraction can no longer do.

The heavy fixture (`make_vault`, a realistic four-entity registry with notes and documents) is
borrowed from the merge-entities tests, since `reconcile.apply_merges` drives the very same
`merge_entities.run` surgery those tests already exercise. What is tested here is the layer on top:
blocking candidate pairs, building the bundle, and translating a model's answer into those
deterministic writes safely.
"""

import asyncio
import json
from pathlib import Path

import pytest

from watchdog import model_client
from watchdog.pipeline import identity, orchestrate, reconcile, schemas

from tests.test_merge_entities import make_vault


# ── _overlap / _tokens: the blocking signal ───────────────────────────────────

def test_overlap_strict_subset_scores_highest():
    """The abbreviation/partial-name case is the strongest signal short of an exact match."""
    assert reconcile._overlap("Laurentian University", "Laurentian University of Sudbury") == 1.0
    assert reconcile._overlap("Chief Justice Morawetz", "Chief Justice G.B. Morawetz") == 1.0


def test_overlap_identical_token_sets_score_highest():
    """`normalize_entity_name` is order- and stopword-sensitive, so write_vault's exact-match pass
    never folds an inverted person name ("Tom Cardoso" / "Cardoso, Tom" — very common in court and
    registry documents) or a stopword variant ("The Acme Group" / "Acme Group"). Those are exactly
    the shapes this pass exists to catch, so blocking must send them to the model rather than
    scoring them 0 and letting them fall through both tiers."""
    assert reconcile._overlap("Tom Cardoso", "Cardoso, Tom") == 1.0
    assert reconcile._overlap("The Acme Group", "Acme Group") == 1.0


def test_candidate_pairs_sends_identical_token_set_names():
    reg = _reg("Tom Cardoso", "Person", "Cardoso, Tom", "Person")
    pairs = reconcile._ranked_pairs(reg, {"a", "b"})
    assert len(pairs) == 1
    assert {pairs[0]["a"]["id"], pairs[0]["b"]["id"]} == {"a", "b"}


def test_overlap_partial_token_overlap_is_jaccard():
    # {acme, holdings} vs {acme, holdings, international} → 2/3
    assert reconcile._overlap("Acme Holdings", "Acme Holdings International") == 1.0  # strict subset
    # non-subset overlap falls to Jaccard: {acme, holdings} vs {acme, ventures} = 1/3
    assert abs(reconcile._overlap("Acme Holdings", "Acme Ventures") - 1 / 3) < 1e-9


def test_overlap_stopwords_carry_no_signal():
    """Structural words are dropped before comparison, so inserting 'of'/'the' changes nothing —
    the score rests only on the content tokens."""
    with_stop = reconcile._overlap("Bank of Nova Scotia", "Bank of Montreal")
    without_stop = reconcile._overlap("Bank Nova Scotia", "Bank Montreal")
    assert with_stop == without_stop


def test_overlap_below_floor_is_not_blocked():
    """Two unrelated 'University of X' names share only 'university' after stopword removal (1/3),
    which is below the send floor — so they never reach the model as a candidate pair."""
    reg = _reg("University of Toronto", "Company", "University of Waterloo", "Company")
    assert reconcile._overlap("University of Toronto", "University of Waterloo") < reconcile._JACCARD_MIN
    assert reconcile._ranked_pairs(reg, {"a", "b"}) == []


# ── _ranked_pairs: the blocking pass ────────────────────────────────────────

def _reg(a_name, a_type, b_name, b_type, a_id="a", b_id="b"):
    return {
        a_id: {"id": a_id, "name": a_name, "type": a_type, "aliases": []},
        b_id: {"id": b_id, "name": b_name, "type": b_type, "aliases": []},
    }


def test_candidate_pairs_blocks_across_types():
    """A person and an organization are never the same real-world thing, whatever their names."""
    reg = _reg("Acme Holdings", "Person", "Acme Holdings International", "Company")
    assert reconcile._ranked_pairs(reg, {"a", "b"}) == []


def test_candidate_pairs_emits_a_plausible_same_type_pair():
    reg = _reg("Laurentian University", "Company", "Laurentian University of Sudbury", "Company")
    pairs = reconcile._ranked_pairs(reg, {"a"})
    assert len(pairs) == 1
    assert {pairs[0]["a"]["id"], pairs[0]["b"]["id"]} == {"a", "b"}


def test_candidate_pairs_requires_a_touched_side():
    """An ingest reconciles the entities it touched against the whole vault — but two entities that
    were *both* untouched this run are not re-litigated on every run."""
    reg = _reg("Laurentian University", "Company", "Laurentian University of Sudbury", "Company")
    assert reconcile._ranked_pairs(reg, set()) == []
    assert len(reconcile._ranked_pairs(reg, {"b"})) == 1


def test_candidate_pairs_ranked_and_capped(monkeypatch):
    """When more pairs qualify than the cap allows, the strongest overlaps survive — a vault where
    a common token blocks thousands of pairs cannot blow the context window."""
    monkeypatch.setattr(reconcile, "_MAX_PAIRS", 1)
    reg = {
        "a": {"id": "a", "name": "Acme Holdings", "type": "Company", "aliases": []},
        "b": {"id": "b", "name": "Acme Holdings International", "type": "Company", "aliases": []},
        "c": {"id": "c", "name": "Acme Ventures", "type": "Company", "aliases": []},
    }
    # `build_bundle` keeps the first `_MAX_PAIRS` of the ranking and carries the rest.
    pairs = reconcile._ranked_pairs(reg, {"a", "b", "c"})[:reconcile._MAX_PAIRS]
    assert len(pairs) == 1
    # a/b is a strict subset (1.0) and must win over a/c's partial Jaccard.
    assert {pairs[0]["a"]["id"], pairs[0]["b"]["id"]} == {"a", "b"}


def _brute_force_pairs(entities_reg, touched):
    """The pre-#696 O(touched·n) walk, kept as the reference the indexed version must match:
    every same-type pair scored by `_pair_score`, with the registry's token weights (D394)."""
    from watchdog.pipeline.entity_type import canonical_type
    types = {eid: canonical_type(e.get("type", "")) for eid, e in entities_reg.items()}
    weights = reconcile._type_weights(entities_reg)
    out = set()
    for t_id in (eid for eid in touched if eid in entities_reg):
        for o_id in entities_reg:
            if o_id == t_id or types[o_id] != types[t_id]:
                continue
            etype = types[t_id]
            score = reconcile._pair_score(entities_reg[t_id], entities_reg[o_id], etype,
                                          lambda tok: weights.get((etype, tok), 1.0))
            if score >= reconcile._JACCARD_MIN:
                out.add((min(t_id, o_id), max(t_id, o_id), score))
    return out


def test_candidate_pairs_index_matches_brute_force(monkeypatch):
    """The inverted-index blocking (#696) must emit exactly the pairs the old full walk did —
    it changes the work, never the answer. Randomized registries mix shared common tokens,
    subsets, word-order variants, aliases, stopwords and types, over several touched sets."""
    import random
    monkeypatch.setattr(reconcile, "_MAX_PAIRS", 10**9)
    rng = random.Random(696)
    vocab = ["acme", "holdings", "inc", "ltd", "canada", "bank", "of", "the", "nova", "scotia",
             "tom", "cardoso", "smith", "group", "trust", "toronto", "capital", "partners",
             "12", "40", "st", "limited"]
    types = ["Person", "Company", "organization", "Location"]
    for _ in range(40):
        reg = {}
        for i in range(rng.randint(2, 40)):
            def name():
                # Sometimes comma-separated, so some names are shaped like street addresses.
                sep = rng.choice([" ", " ", ", "])
                return sep.join(rng.sample(vocab, rng.randint(1, 4)))
            reg[f"e{i:02d}"] = {"id": f"e{i:02d}", "name": name(), "type": rng.choice(types),
                                "aliases": [name() for _ in range(rng.randint(0, 2))]}
        ids = sorted(reg)
        touched = set(rng.sample(ids, rng.randint(0, len(ids))))
        got = {(p["a"]["id"], p["b"]["id"]) for p in reconcile._ranked_pairs(reg, touched)}
        want = {(a, b) for a, b, _ in _brute_force_pairs(reg, touched)}
        assert got == want


def test_candidate_pairs_scales_past_the_quadratic_walk():
    """5,000 entities, all touched, with no shared tokens beyond one common suffix: the old walk
    scored ~12.5M pairs and held them in a `seen` set; the index only probes rare tokens."""
    import time
    reg = {f"e{i}": {"id": f"e{i}", "name": f"name{i} other{i} inc", "type": "Company",
                     "aliases": []} for i in range(5000)}
    started = time.monotonic()
    assert reconcile._ranked_pairs(reg, set(reg)) == []
    assert time.monotonic() - started < 10


# ── _ranked_pairs: localities and common tokens (D394) ──────────────────────

def _places(*rows):
    """A registry of invented records: (id, name, type, aliases)."""
    return {i: {"id": i, "name": n, "type": t, "aliases": list(al)} for i, n, t, al in rows}


def _pair_ids(reg, touched=None):
    return {(p["a"]["id"], p["b"]["id"])
            for p in reconcile._ranked_pairs(reg, set(reg) if touched is None else touched)}


def test_a_locality_inside_an_address_is_not_its_duplicate():
    """A province or a city is wholly contained in every address in it, as a trailing locality,
    which used to score as a strict subset (1.0) and pair the place with every address."""
    reg = _places(("prov", "Northland", "place", []),
                  ("city", "Port Calder", "place", []),
                  ("addr", "12 Example St, Port Calder, Northland T1A 1A1", "place", []))
    assert _pair_ids(reg) == set()


def test_an_address_carrying_its_province_as_an_alias_is_not_the_province():
    """An address whose extraction listed the province among its names still shares nothing that
    identifies an address with the province record."""
    reg = _places(("prov", "Northland", "place", []),
                  ("addr", "12 Example St, Port Calder, Northland", "place", ["Northland"]))
    assert _pair_ids(reg) == set()


def test_two_addresses_sharing_only_street_words_and_locality_are_not_paired():
    reg = _places(("a1", "12 St NW, Port Calder, Northland", "place", []),
                  ("a2", "40 St NW, Port Calder, Northland", "place", []))
    assert _pair_ids(reg) == set()


def test_a_locality_alias_does_not_pair_two_addresses_with_one_house_number():
    """Two addresses with the same house number on different streets share a number, but the only
    names that overlap enough are one's locality alias and the other's full address."""
    reg = _places(("a1", "12 Example St, Port Calder", "place", []),
                  ("a2", "12 Harbour Rd, Port Calder, Northland", "place", ["Port Calder"]))
    assert _pair_ids(reg) == set()


def test_the_same_address_written_two_ways_is_still_a_pair():
    reg = _places(("a1", "12 Example St NW, Port Calder, Northland", "place", []),
                  ("a2", "12 Example Street NW, Port Calder", "place", []),
                  ("prov", "Northland", "place", []))
    assert _pair_ids(reg) == {("a1", "a2")}


def test_a_place_that_is_not_an_address_keeps_the_subset_rule():
    reg = _places(("h", "Calder Harbour", "place", []),
                  ("hw", "Calder Harbour West Basin", "place", []))
    assert _pair_ids(reg) == {("h", "hw")}


def _numbered_companies(n=12):
    """`n` numbered companies in one province, plus the real candidates the tests look for."""
    rows = [(f"n{i:02d}", f"{1000 + i} Northland Ltd.", "organization", []) for i in range(n)]
    return rows


def test_tokens_common_across_a_type_do_not_make_pairs_on_their_own():
    """Numbered companies share only the province and the legal form, which a dozen records hold:
    none of them is a candidate for another."""
    reg = _places(*_numbered_companies())
    assert _pair_ids(reg) == set()


def test_real_candidates_survive_among_common_tokens():
    """A spelling slip, a word-order variant, an alias and a spelled-out legal form are still sent,
    among a dozen records sharing the province and the legal form."""
    reg = _places(*_numbered_companies(),
                  ("f1", "Calder Fisheries Northland Ltd.", "organization", []),
                  ("f2", "Calder Fisheres Northland Ltd.", "organization", []),
                  ("w1", "Harbour Freight Northland Ltd.", "organization", []),
                  ("w2", "Northland Harbour Freight Ltd.", "organization", []),
                  ("l1", "Brightwater Ltd.", "organization", []),
                  ("l2", "Brightwater Limited", "organization", []),
                  ("x1", "Pelican Holdings Ltd.", "organization", ["PHL Northland"]),
                  ("x2", "PHL Northland", "organization", []))
    pairs = _pair_ids(reg)
    assert {("f1", "f2"), ("w1", "w2"), ("l1", "l2"), ("x1", "x2")} <= pairs
    assert not any(a.startswith("n") and b.startswith("n") for a, b in pairs)


def test_identical_names_of_common_words_still_pair():
    """Two records with the very same name are a same-name group whatever their words, and the
    group is found through this pair; common tokens must not hide it."""
    reg = _places(*_numbered_companies(),
                  ("s1", "Northland Ltd.", "organization", []),
                  ("s2", "Northland Limited", "organization", []))
    assert ("s1", "s2") in _pair_ids(reg)


def test_a_small_investigation_discounts_no_token():
    """Below the common floor every token keeps full weight, so a handful of records pair as they
    always did."""
    assert reconcile._token_weight(reconcile._COMMON_MIN, 8) == 1.0
    assert reconcile._token_weight(10, 100) == 1.0
    assert 0 < reconcile._token_weight(30, 100) < 1.0
    assert reconcile._token_weight(100, 100) == 0.0
    reg = _places(("a", "Acme Holdings Ltd.", "organization", []),
                  ("b", "Acme Holding Ltd.", "organization", []),
                  ("c", "Acme Freight Ltd.", "organization", []))
    assert ("a", "b") in _pair_ids(reg)


# ── build_bundle ──────────────────────────────────────────────────────────────

def _stage(vault: Path, sha: str, filename: str, entities: list[dict], *, date="2024-06-01") -> None:
    """Write a minimal staged extraction artifact (`.watchdog/extracted/<sha>.json`) — the
    pre-commit, post-exact-fold shape `build_bundle`/`apply_merges` read — marking `entities` as
    touched-this-run. Each entity dict is already in post-postflight shape (id/name/type/aliases/
    roles/evidence_fragments/timeline_events)."""
    (vault / ".watchdog" / "extracted").mkdir(parents=True, exist_ok=True)
    # Each fragment is a fact on the document tagged to its entity, the shape postflight fans out
    # from (D26); entity notes and the contradiction ledger read the facts (D280).
    key_facts = [{"fact": f["claim"], "page": f.get("page"), "basis": f.get("basis", "stated"),
                  "entities": [e["id"]]}
                 for e in entities for f in e.get("evidence_fragments") or []]
    artifact = {
        "document": {"sha256": sha, "filename": filename, "title": filename, "date_of_document": date,
                     "key_facts": key_facts},
        "entities": entities,
    }
    (vault / ".watchdog" / "extracted" / f"{sha}.json").write_text(json.dumps(artifact))


def _touch(entity_id: str, name: str, entity_type: str, claim: str | None = None) -> dict:
    """A minimal staged entity dict for `_stage` — just enough to register as touched, plus one
    evidence fragment when `claim` is given (so the claim ledger has something to render)."""
    fragments = [{"claim": claim, "page": 1}] if claim else []
    return {"id": entity_id, "name": name, "type": entity_type, "aliases": [], "roles": [],
            "evidence_fragments": fragments, "timeline_events": []}


def test_build_bundle_gates_contradiction_candidates_on_recurrence(tmp_path):
    """Only entities with claims in >= 2 documents can hold a contradiction — one document cannot
    contradict itself. alice-smith already has one committed document (sha-a) and this batch adds
    a second; carol-jones is brand new to this batch and has only the one."""
    vault = make_vault(tmp_path)
    _stage(vault, "sha-c", "doc-c.pdf", [_touch("alice-smith", "Alice Smith", "Person")])
    _stage(vault, "sha-d", "doc-d.pdf", [_touch("carol-jones", "Carol Jones", "Person")])
    bundle = reconcile.build_bundle(vault, ["sha-c", "sha-d"])
    ids = {e["entity_id"] for e in bundle["entities"]}
    assert "alice-smith" in ids          # appears_in sha-a (committed) + sha-c (this batch)
    assert "carol-jones" not in ids      # appears_in only sha-d (this batch)


def test_contradiction_check_reads_stored_facts_not_note_prose(tmp_path):
    """D280: the contradiction check compares this batch's new facts with the entity's stored
    facts — from the committed document's stored extraction, with page and passage — and never
    with a note's Summary or Analysis prose."""
    vault = make_vault(tmp_path)
    (vault / ".watchdog" / "extracted").mkdir(parents=True, exist_ok=True)
    (vault / ".watchdog" / "extracted" / "sha-a.json").write_text(json.dumps({
        "document": {"sha256": "sha-a", "filename": "doc-a.pdf", "passages_version": 1,
                     "key_facts": [{"fact": "Acme Corp reported $10M revenue.", "page": 3,
                                    "entities": ["acme-corp"], "passage_method": "matched",
                                    "passage": "Revenue for the year was $10,000,000.",
                                    "passage_page": 3}]},
        "entities": [{"id": "acme-corp", "name": "Acme Corp", "type": "Company"}]}))
    acme_note = vault / "entities" / "company" / "acme-corp.md"
    acme_note.write_text(acme_note.read_text().replace(
        "## Notes", "## Summary\n\nAcme had about $12M in revenue, the model says.\n\n## Notes"))
    _stage(vault, "sha-c", "doc-c.pdf",
           [_touch("acme-corp", "Acme Corp", "Company", "Acme Corp reported $14M revenue.")])

    bundle = reconcile.build_bundle(vault, ["sha-c"])
    acme = next(e for e in bundle["entities"] if e["entity_id"] == "acme-corp")
    assert acme["roles"]                 # roles digest is carried for role-vs-role conflicts
    assert "summary" not in acme and "claims" not in acme
    assert "$12M" not in json.dumps(acme)                               # never the prose
    assert "Acme Corp reported $14M revenue." in acme["new_facts"]      # this batch
    assert "[[documents/doc-c|doc-c.pdf]]" in acme["new_facts"]
    stored = acme["stored_facts"]
    assert "*[[documents/doc-a|Doc A]]" in stored                       # the committed document's slug
    assert "Acme Corp reported $10M revenue. (p. 3)" in stored
    assert "source passage: “Revenue for the year was $10,000,000.”" in stored
    assert stored.split("\n")[1].startswith("- [f:")


def test_contradiction_check_labels_disputed_facts_and_compares_all_after_a_merge(tmp_path):
    vault = make_vault(tmp_path)
    _stage(vault, "sha-c", "doc-c.pdf",
           [_touch("acme-corp", "Acme Corp", "Company", "Acme Corp is insolvent.")])
    from watchdog.pipeline import verification
    fid = verification.fact_ids("sha-c", [{"fact": "Acme Corp is insolvent.", "page": 1}])[0]
    (vault / ".watchdog" / "registry" / "verification.json").write_text(json.dumps({
        "schema_version": 1, "marks": {fid: {"status": "disputed", "fact": "Acme Corp is insolvent.",
                                             "page": 1}}}))
    acme = next(e for e in reconcile.build_bundle(vault, ["sha-c"])["entities"]
                if e["entity_id"] == "acme-corp")
    assert "insolvent" in acme["new_facts"] and "disputed by the reporter" in acme["new_facts"]
    # A merged survivor's follow-up call compares everything: no fact is "already checked".
    followup = reconcile.build_bundle(vault, ["sha-c"], only={"acme-corp"})["entities"][0]
    assert followup["stored_facts"] == ""


def test_facts_compared_carry_their_dates_and_inferred_marks(tmp_path):
    """The model weighs two facts by when each was so and whether it was read or reasoned to, so
    both must reach it, on this batch's facts and on the stored ones."""
    vault = make_vault(tmp_path)

    def stage(sha, facts):
        _stage(vault, sha, f"{sha}.pdf", [_touch("acme-corp", "Acme Corp", "Company")], date="2024-06-01")
        path = vault / ".watchdog" / "extracted" / f"{sha}.json"
        art = json.loads(path.read_text())
        art["document"]["key_facts"] = [{"entities": ["acme-corp"], **f} for f in facts]
        path.write_text(json.dumps(art))
    stage("sha-a", [{"fact": "Acme was dissolved.", "page": 2, "date": "2021-03-01", "basis": "inferred"}])
    stage("sha-c", [{"fact": "Acme filed a return.", "page": 5, "date": "2021-06-30", "basis": "stated"},
                    {"fact": "Acme had no staff.", "basis": "inferred"}])
    acme = next(e for e in reconcile.build_bundle(vault, ["sha-c"])["entities"]
                if e["entity_id"] == "acme-corp")
    assert "Acme was dissolved. (p. 2) (dated 2021-03-01) *(inferred)*" in acme["stored_facts"]
    lines = acme["new_facts"].splitlines()
    assert any(x.endswith("Acme filed a return. (p. 5) (dated 2021-06-30)") for x in lines)
    assert any(x.endswith("Acme had no staff. *(inferred)*") for x in lines)
    assert "(2024-06-01):*" in acme["new_facts"]        # the document's own date heads its facts


def test_build_bundle_empty_when_nothing_staged(tmp_path):
    vault = make_vault(tmp_path)   # a populated registry, but no staged batch → nothing touched
    bundle = reconcile.build_bundle(vault, [])
    name_groups = bundle.pop("name_groups")
    assert name_groups.result() == {"merges": [], "unsure": [], "carried": [], "rejected": 0}
    assert bundle == {"entities": [], "pairs": [], "pairs_dropped": 0, "pair_verdicts": [],
                      "rule_merges": [], "candidates": [], "profiles": {}, "groups": [],
                      "carry_pairs": [], "carried_in": []}


# ── _rewrite_staged_ids: remap scope beyond entities[].id / role.target_id ────

def test_rewrite_staged_ids_remaps_morgue_entity_id_and_key_facts_entities(tmp_path):
    """#513: `_rewrite_staged_ids` — the staged half of a confirmed cross-document merge — must
    also follow `morgue_entity_id` and `document.key_facts[].entities` through the remap, not just
    `entities[].id`/`role.target_id`, or a document filed under the merged-away id (or a fact
    tagged against it) goes stale once the survivor takes over."""
    vault = make_vault(tmp_path)
    (vault / ".watchdog" / "extracted").mkdir(parents=True, exist_ok=True)
    artifact = {
        "document": {"sha256": "sha-c", "filename": "doc-c.pdf", "title": "Doc C",
                     "key_facts": [{"fact": "Signed the filing.", "page": 1, "basis": "stated",
                                    "entities": ["a-smith-duplicate"]}]},
        "entities": [_touch("a-smith-duplicate", "A Smith Duplicate", "Person")],
        "morgue_entity_id": "a-smith-duplicate",
        "morgue_document_type": "filing",
    }
    (vault / ".watchdog" / "extracted" / "sha-c.json").write_text(json.dumps(artifact))

    name = reconcile._rewrite_staged_ids(vault, ["sha-c"], "a-smith-duplicate", "alice-smith")
    assert name == "A Smith Duplicate"

    staged = json.loads((vault / ".watchdog" / "extracted" / "sha-c.json").read_text())
    assert staged["morgue_entity_id"] == "alice-smith"
    assert staged["document"]["key_facts"][0]["entities"] == ["alice-smith"]
    assert staged["entities"][0]["id"] == "alice-smith"


def test_rewrite_staged_ids_scans_the_timeline_only_for_artifacts_that_named_the_merged_id(tmp_path, monkeypatch):
    """Each remap globs the whole timeline folder; doing it for every document in the batch on
    every merge cost minutes at scale. Only an artifact that carried `merge_id` has events to remap."""
    vault = make_vault(tmp_path)
    ex = vault / ".watchdog" / "extracted"
    ex.mkdir(parents=True, exist_ok=True)
    named = {"document": {"sha256": "sha-c", "key_facts": []},
             "entities": [_touch("a-smith-duplicate", "A Smith Duplicate", "Person")]}
    other = {"document": {"sha256": "sha-d", "key_facts": []},
             "entities": [_touch("bob-jones", "Bob Jones", "Person")]}
    (ex / "sha-c.json").write_text(json.dumps(named))
    (ex / "sha-d.json").write_text(json.dumps(other))
    calls = []
    monkeypatch.setattr(reconcile, "remap_entity_ids", lambda v, m, sha=None: calls.append(sha))
    reconcile._rewrite_staged_ids(vault, ["sha-c", "sha-d"], "a-smith-duplicate", "alice-smith")
    assert calls == ["sha-c"]


# ── apply_merges: driving merge_entities / the staged rewrite safely ──────────
#
# `apply_merges(vault, shas, parsed, bundle, warn)` replaces `_apply_merges` — these tests drive
# it directly with `shas=[]` (no staged batch involved), which exercises exactly the taxonomy
# branch `_apply_merges` used to cover on its own: both sides already committed (existing <->
# existing) → full `merge_entities.run` surgery. The other two taxonomy branches (batch <-> batch,
# batch <-> existing) need a staged artifact to fold, so they are covered further down, driven
# through `finalize` with a reconcile mock.

def _pairs_for(a_id, b_id):
    return [{"index": 0, "a": {"id": a_id}, "b": {"id": b_id}}]


def test_apply_merges_folds_confirmed_duplicate(tmp_path):
    vault = make_vault(tmp_path)
    pairs = _pairs_for("alice-smith", "a-smith-duplicate")
    parsed = {"merges": [{"pair": 0, "same": True, "keep": "a", "reason": "same person"}]}
    out = reconcile.apply_merges(vault, [], parsed, {"pairs": pairs}, warn=lambda m: None)

    assert out["remap"] == {"a-smith-duplicate": "alice-smith"}
    assert out["merged"][0]["keep_id"] == "alice-smith"
    reg = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "a-smith-duplicate" not in reg          # folded away
    assert "sha-b" in reg["alice-smith"]["appears_in"]   # its document carried over


@pytest.mark.parametrize("item,warned", [
    ({"pair": 0, "same": False, "keep": "a", "reason": "Different entities entirely, so no merge"},
     False),
    ({"pair": 0, "keep": "a", "reason": "no verdict given"}, True),
    ({"pair": 0, "same": "true", "keep": "a", "reason": "a string is not a yes"}, True),
    ({"pair": 0, "same": None, "keep": "a", "reason": "x"}, True),
])
def test_apply_merges_only_acts_on_an_explicit_same(tmp_path, item, warned):
    """A rejection written into `merges` (or an item with no verdict) merges nothing, whatever
    its reason says (D387). Only a missing or malformed verdict is warned about: an explicit
    `false` is an ordinary answer."""
    vault = make_vault(tmp_path)
    warnings = []
    out = reconcile.apply_merges(
        vault, [], {"merges": [item]}, {"pairs": _pairs_for("alice-smith", "a-smith-duplicate")},
        warn=warnings.append)
    assert out["merged"] == [] and out["remap"] == {}
    assert len(warnings) == (1 if warned else 0)
    assert all("not merged" in w for w in warnings)
    reg = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "a-smith-duplicate" in reg


def test_apply_merges_mixed_verdicts_merge_only_the_confirmed(tmp_path):
    vault = make_vault(tmp_path)
    pairs = [{"index": 0, "a": {"id": "alice-smith"}, "b": {"id": "a-smith-duplicate"}},
             {"index": 1, "a": {"id": "bob-jones"}, "b": {"id": "alice-smith"}}]
    parsed = {"merges": [{"pair": 0, "same": True, "keep": "a", "reason": "same"},
                         {"pair": 1, "same": False, "keep": "a", "reason": "different"}]}
    out = reconcile.apply_merges(vault, [], parsed, {"pairs": pairs}, warn=lambda m: None)
    assert out["remap"] == {"a-smith-duplicate": "alice-smith"}


def test_reconcile_schema_requires_a_verdict_on_every_merge_item():
    item = schemas.RECONCILE["properties"]["merges"]["items"]
    assert "same" in item["required"] and item["properties"]["same"]["type"] == "boolean"


def test_apply_merges_skips_bad_pair_index_with_warning(tmp_path):
    vault = make_vault(tmp_path)
    warnings = []
    parsed = {"merges": [{"pair": 9, "same": True, "keep": "a"}]}
    out = reconcile.apply_merges(
        vault, [], parsed, {"pairs": _pairs_for("alice-smith", "a-smith-duplicate")},
        warn=warnings.append)
    assert out["merged"] == [] and out["remap"] == {}
    assert warnings and "not in the candidate list" in warnings[0]
    # nothing was merged
    reg = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "a-smith-duplicate" in reg


@pytest.mark.parametrize("bad", ["bob-jones", "alice-smith", "c", "A", "", None, 0])
def test_apply_merges_rejects_a_keep_that_is_not_a_side(tmp_path, bad):
    """Only "a" or "b" names the survivor; an id (even a right one) or anything else is logged and
    skipped, and nothing is merged (D335)."""
    vault = make_vault(tmp_path)
    warnings = []
    parsed = {"merges": [{"pair": 0, "same": True, "keep": bad}]}
    out = reconcile.apply_merges(
        vault, [], parsed, {"pairs": _pairs_for("alice-smith", "a-smith-duplicate")},
        warn=warnings.append)
    assert out["merged"] == [] and out["remap"] == {}
    assert warnings and "neither" in warnings[0]
    reg = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "a-smith-duplicate" in reg


def test_apply_merges_ids_come_from_the_pair_not_the_model(tmp_path):
    """The model answers a side; the survivor and the folded id are both read from the stored
    pair, so a stray spelling in the answer's other fields cannot change either (D335)."""
    vault = make_vault(tmp_path)
    pairs = _pairs_for("a-smith-duplicate", "alice-smith")
    parsed = {"merges": [{"pair": 0, "same": True, "keep": "b", "keep_id": "alice-smithh", "reason": "same"}]}
    out = reconcile.apply_merges(vault, [], parsed, {"pairs": pairs}, warn=lambda m: None)
    assert out["remap"] == {"a-smith-duplicate": "alice-smith"}
    assert out["merged"][0]["keep_id"] == "alice-smith"
    assert out["merged"][0]["merge_id"] == "a-smith-duplicate"


def test_apply_merges_keeping_side_a(tmp_path):
    vault = make_vault(tmp_path)
    pairs = _pairs_for("a-smith-duplicate", "alice-smith")
    parsed = {"merges": [{"pair": 0, "same": True, "keep": "a", "reason": "same"}]}
    out = reconcile.apply_merges(vault, [], parsed, {"pairs": pairs}, warn=lambda m: None)
    assert out["remap"] == {"alice-smith": "a-smith-duplicate"}


def test_apply_merges_chains_through_prior_merge(tmp_path):
    """A merges into B, then B is named in a later merge — the second must follow B to its
    survivor rather than fail on a now-deleted id."""
    vault = make_vault(tmp_path)
    pairs = [
        {"index": 0, "a": {"id": "a-smith-duplicate"}, "b": {"id": "alice-smith"}},
        {"index": 1, "a": {"id": "alice-smith"}, "b": {"id": "bob-jones"}},
    ]
    parsed = {"merges": [
        {"pair": 0, "same": True, "keep": "b", "reason": "x"},
        {"pair": 1, "same": True, "keep": "a", "reason": "y"},   # bob folds into the survivor
    ]}
    out = reconcile.apply_merges(vault, [], parsed, {"pairs": pairs}, warn=lambda m: None)
    assert len(out["merged"]) == 2
    reg = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "bob-jones" not in reg and "a-smith-duplicate" not in reg


def test_apply_merges_returns_flattened_remap(tmp_path):
    """A chain (a-smith-duplicate -> alice-smith, then alice-smith -> bob-jones) must leave every
    key pointing straight at the *final* survivor — a consumer that follows the map only one step
    (both do) would otherwise resolve a-smith-duplicate to alice-smith, an id that no longer
    exists."""
    vault = make_vault(tmp_path)
    pairs = [
        {"index": 0, "a": {"id": "a-smith-duplicate"}, "b": {"id": "alice-smith"}},
        {"index": 1, "a": {"id": "alice-smith"}, "b": {"id": "bob-jones"}},
    ]
    parsed = {"merges": [
        {"pair": 0, "same": True, "keep": "b", "reason": "same person"},
        {"pair": 1, "same": True, "keep": "b", "reason": "same person again"},
    ]}
    out = reconcile.apply_merges(vault, [], parsed, {"pairs": pairs}, warn=lambda m: None)
    assert out["remap"] == {"a-smith-duplicate": "bob-jones", "alice-smith": "bob-jones"}


def test_apply_merges_carries_contradictions_through_unapplied(tmp_path):
    """`apply_merges` never applies contradictions itself (that needs the committed vault, which
    doesn't exist yet pre-commit) — it just passes the model's raw items through for the caller to
    apply later, post-commit."""
    vault = make_vault(tmp_path)
    parsed = {"merges": [], "contradictions": [{"entity_id": "acme-corp", "label": "x"}]}
    out = reconcile.apply_merges(vault, [], parsed, {"pairs": []}, warn=lambda m: None)
    assert out["contradictions"] == [{"entity_id": "acme-corp", "label": "x"}]


# ── apply_merges taxonomy, driven through finalize (#403 phase 3) ─────────────
#
# The three ways a confirmed merge can resolve, per Tom's normalization rule (the already-
# committed side always survives): both sides new to this batch (1), a new batch entity against an
# already-committed one (2), and both sides already committed (3). Each is driven through the real
# `orchestrate.finalize` — fold, reconcile, commit — with the reconcile model call mocked to
# confirm the one candidate pair, mirroring tests/test_golden_merge.py's approach.

def _stage_touch(vault: Path, sha: str, filename: str, entity_id: str, name: str, entity_type: str,
                 claim: str) -> None:
    _stage(vault, sha, filename, [_touch(entity_id, name, entity_type, claim)])


def _pairs_in(prompt: str) -> list[dict]:
    """The CANDIDATE PAIRS list of a reconcile prompt."""
    head = prompt[prompt.rindex("CANDIDATE PAIRS (possible"):]
    return json.loads(head.split("\n\nSAME-NAME GROUPS (records", 1)[0].split("\n", 1)[1])


def _as_sides(prompt: str, merges: list[dict]) -> list[dict]:
    """Turn a test's `keep_id` intent into the side ("a"/"b") the model answers with."""
    if "CANDIDATE PAIRS (possible" not in prompt:
        return []
    pairs = _pairs_in(prompt)
    return [{"pair": m["pair"], "same": True, "keep": "a" if pairs[m["pair"]]["a"]["id"] == m["keep_id"] else "b",
             "reason": m["reason"]} for m in merges if m["pair"] < len(pairs)]


def _mock_reconcile_confirm(monkeypatch, merges):
    """Post-ingest model mock: reconcile confirms `merges`; every other post-ingest call is an
    empty/canned no-op — mirrors test_golden_merge.py's `_mock_reconcile_merge`."""
    async def fake(*, task, prompt, schema, model=None, backend=None, max_retries=1, effort=None):
        parsed = {
            "reconcile": {"merges": _as_sides(prompt, merges), "contradictions": []},
            "entity-synthesis": {"entity_syntheses": []},
            "timeline-dedup": {"groups": []},
            "briefing": {"headline": "Early days", "account": [{"heading": None, "text": "One filing."}],
                         "not_shown": [], "next_steps": []},
        }.get(task, {})
        return model_client.ModelResult(parsed=parsed, text="", model="m",
                                        backend="claude-agent-sdk", auth_mode="subscription",
                                        cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)


def test_taxonomy_batch_batch_folds_without_surgery(tmp_path, monkeypatch):
    """Branch 1: two brand-new entities coined by two documents in the SAME batch. Neither ever
    had a note, so there is nothing for `merge_entities.run` to operate on — the whole merge is a
    staged id rewrite, and write_vault commits the result as one entity naturally. See also
    tests/test_golden_merge.py, which pins this exact case's full observable vault output."""
    vault = make_vault(tmp_path)
    _stage_touch(vault, "sha-g", "doc-g.pdf", "dee-co", "Dee Co", "Company",
                "Dee Co filed its charter.")
    _stage_touch(vault, "sha-h", "doc-h.pdf", "dee-co-holdings", "Dee Co Holdings", "Company",
                "Dee Co Holdings raised capital.")
    _mock_reconcile_confirm(monkeypatch, [{"pair": 0, "keep_id": "dee-co", "reason": "same company"}])

    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    entities = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "dee-co" in entities and "dee-co-holdings" not in entities
    assert set(entities["dee-co"]["appears_in"]) >= {"sha-g", "sha-h"}
    assert "Dee Co Holdings" in entities["dee-co"]["aliases"]
    # canonical_type("Company") == "organization" — a fresh entity's folder, unlike an entity
    # already on disk (whose note_path was set once and never recomputed).
    assert not (vault / "entities" / "organization" / "dee-co-holdings.md").exists()   # no stub
    assert not (vault / ".watchdog" / "backups").exists()                             # no surgery
    note = (vault / "entities" / "organization" / "dee-co.md").read_text()
    assert "Dee Co filed its charter." in note
    assert "Dee Co Holdings raised capital." in note


def test_taxonomy_batch_existing_survives_on_the_committed_side(tmp_path, monkeypatch):
    """Branch 2: a brand-new batch-only entity turns out to be a token-variant of an already-
    committed one. The committed entity survives even though the mock's `keep_id` names the new
    one — Tom's normalization rule (the already-written entity always survives, its name stays
    primary). No stub/backup for the batch-only id: it was never committed, so there was never
    anything for merge_entities.run to operate on."""
    vault = make_vault(tmp_path)   # acme-corp already committed at entities/company/acme-corp.md
    _stage_touch(vault, "sha-e", "doc-e.pdf", "acme-corp-intl", "Acme Corp International", "Company",
                "Acme Corp International signed a new lease.")
    _mock_reconcile_confirm(
        monkeypatch, [{"pair": 0, "keep_id": "acme-corp-intl", "reason": "same company"}])

    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    entities = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "acme-corp" in entities and "acme-corp-intl" not in entities
    assert entities["acme-corp"]["name"] == "Acme Corp"             # committed name stays primary
    assert "Acme Corp International" in entities["acme-corp"]["aliases"]
    assert "sha-e" in entities["acme-corp"]["appears_in"]
    assert not (vault / ".watchdog" / "backups").exists()           # no surgery — nothing to back up
    note = (vault / "entities" / "company" / "acme-corp.md").read_text()
    assert "Acme Corp International signed a new lease." in note


def test_taxonomy_existing_existing_gets_full_merge_entities_surgery(tmp_path, monkeypatch):
    """Branch 3: both sides of a confirmed merge are already committed (acme-corp touched by a new
    document this batch, acme-corp-canada untouched but named by the candidate pair). The full
    `merge_entities.run` surgery still happens — stub + backup + "Merged from" provenance —
    exactly as before phase 3, since both entities really existed. It is a medium-tier pair
    (similar names), so the model decides it, and the merge is logged (D279)."""
    vault = make_vault(tmp_path)
    reg_path = vault / ".watchdog" / "registry" / "entities.json"
    reg = json.loads(reg_path.read_text())
    reg["acme-corp-canada"] = {
        "id": "acme-corp-canada", "name": "Acme Corp Canada", "type": "Company", "aliases": [],
        "appears_in": ["sha-b"], "note_path": "entities/company/acme-corp-canada", "roles": [],
        "timeline_events": [], "date_first_seen": "2021-05-01", "date_last_updated": "2021-05-01"}
    reg_path.write_text(json.dumps(reg))
    (vault / "entities" / "company" / "acme-corp-canada.md").write_text(
        "---\nid: acme-corp-canada\nname: Acme Corp Canada\ntype: Company\n---\n\n"
        "# Acme Corp Canada\n\n## Analysis\n\n*via [[documents/doc-b|Doc B]]:*\n"
        "- Filed in Ontario. (p. 1)\n\n## Notes\n\n<!-- Journalist annotations — never "
        "overwritten by ingestion. -->\n")
    _stage_touch(vault, "sha-f", "doc-f.pdf", "acme-corp", "Acme Corp", "Company",
                 "Acme Corp signed a new lease.")
    _mock_reconcile_confirm(
        monkeypatch, [{"pair": 0, "keep_id": "acme-corp", "reason": "same company"}])

    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    entities = json.loads(reg_path.read_text())
    assert "acme-corp" in entities and "acme-corp-canada" not in entities
    assert "sha-f" in entities["acme-corp"]["appears_in"]          # this batch's new document
    assert "sha-b" in entities["acme-corp"]["appears_in"]

    stub = vault / "entities" / "company" / "acme-corp-canada.md"
    assert "merged_into: acme-corp" in stub.read_text()
    assert list((vault / ".watchdog" / "backups").glob("*-merge-entities"))   # a real backup snapshot

    note = (vault / "entities" / "company" / "acme-corp.md").read_text()
    assert "Acme Corp signed a new lease." in note

    log = json.loads((vault / ".watchdog" / "registry" / "merges.json").read_text())
    by_merged = {m["merged"]["id"]: m for m in log["merges"]}
    entry = by_merged["acme-corp-canada"]
    assert (entry["decided_by"], entry["tier"], entry["model"]) == ("model", "medium", "haiku")
    assert entry["undo"]["entry"]["appears_in"] == ["sha-b"]
    assert entry["undo"]["backup"].startswith(".watchdog/backups/")


def test_initialled_person_is_a_review_item_not_a_model_question(tmp_path, monkeypatch):
    """"A. Smith" against "Alice Smith" is a low-tier pair (D279): never merged, never put to the
    model, and staged as a "possible same" pair — even when the model would have said yes."""
    vault = make_vault(tmp_path)
    touch = _touch("alice-smith", "Alice Smith", "Person", "Alice Smith signed a new lease.")
    touch["roles"] = [{"relationship": "Director of", "target_id": "acme-corp", "page": 1}]
    _stage(vault, "sha-f", "doc-f.pdf", [touch, _touch("acme-corp", "Acme Corp", "Company")])
    prompts = []

    async def fake(*, task, prompt, schema, **kw):
        prompts.append((task, prompt))
        parsed = {"reconcile": {"merges": [{"pair": 0, "same": True, "keep": "a", "reason": "x"}],
                                "contradictions": []}}.get(task, {})
        return model_client.ModelResult(parsed=parsed, text="", model="m", backend="claude-agent-sdk",
                                        auth_mode="subscription", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)

    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    entities = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    assert "alice-smith" in entities and "a-smith-duplicate" in entities
    assert "sha-f" in entities["alice-smith"]["appears_in"]     # same name + same directorship: high
    assert not any("a-smith-duplicate" in p for t, p in prompts if t == "reconcile")
    log = json.loads((vault / ".watchdog" / "registry" / "merges.json").read_text())
    cand = log["candidates"][identity.pair_id("alice-smith", "a-smith-duplicate")]
    assert (cand["tier"], cand["rule"], cand["status"]) == ("low", "partial-name", "open")


# ── apply_contradictions: driving contradiction.run safely ────────────────────

def test_apply_contradictions_writes_callout_via_the_deterministic_writer(tmp_path):
    vault = make_vault(tmp_path)
    items = [{
        "entity_id": "acme-corp", "label": "Director count",
        "a_value": "one director", "a_doc": "doc-a", "a_page": 2,
        "b_value": "two directors", "b_doc": "doc-b", "b_page": 5,
    }]
    applied = reconcile.apply_contradictions(vault, items, remap={}, warn=lambda m: None)
    assert applied and applied[0]["entity_id"] == "acme-corp"
    note = (vault / "entities" / "company" / "acme-corp.md").read_text()
    assert "[!contradiction] Director count" in note
    assert "documents/doc-a" in note and "documents/doc-b" in note


def test_apply_contradictions_skips_unknown_document_with_warning(tmp_path):
    """The deterministic writer validates both slugs, so a hallucinated document reference is
    dropped with a warning instead of landing a fabricated citation in a note."""
    vault = make_vault(tmp_path)
    warnings = []
    applied = reconcile.apply_contradictions(vault, [{
        "entity_id": "acme-corp", "label": "x",
        "a_value": "v", "a_doc": "doc-a", "b_value": "w", "b_doc": "does-not-exist",
    }], remap={}, warn=warnings.append)
    assert applied == []
    assert warnings and "does-not-exist" in warnings[0]


def test_apply_contradictions_follows_a_merge_remap(tmp_path):
    """A contradiction may name an entity that a merge, moments earlier, folded away — it must be
    filed on the survivor, not dropped."""
    vault = make_vault(tmp_path)
    from watchdog.pipeline import merge_entities
    merge_entities.run(vault, "alice-smith", "a-smith-duplicate")
    applied = reconcile.apply_contradictions(vault, [{
        "entity_id": "a-smith-duplicate", "label": "Role",
        "a_value": "director", "a_doc": "doc-a", "b_value": "officer", "b_doc": "doc-b",
    }], remap={"a-smith-duplicate": "alice-smith"}, warn=lambda m: None)
    assert applied and applied[0]["entity_id"] == "alice-smith"


def test_apply_contradictions_follows_a_chained_remap(tmp_path):
    """A chained batch (a-smith-duplicate -> alice-smith, then alice-smith -> bob-jones) must file
    a contradiction on a-smith-duplicate at the *final* survivor, bob-jones — not at alice-smith,
    an id `apply_merges`'s flattened remap no longer even names as a key's value along the way.
    Merges run first (via `apply_merges`), exactly as `finalize` now does pre-commit; the
    contradiction is applied afterward, against the remap that produced — mirroring `finalize`'s
    real merges-then-contradictions order without the composite `apply()` this used to go through
    (retired in #403 phase 3, since the two now run on opposite sides of the commit pass)."""
    vault = make_vault(tmp_path)
    bundle = {
        "pairs": [
            {"index": 0, "a": {"id": "a-smith-duplicate"}, "b": {"id": "alice-smith"}},
            {"index": 1, "a": {"id": "alice-smith"}, "b": {"id": "bob-jones"}},
        ],
    }
    parsed = {
        "merges": [
            {"pair": 0, "same": True, "keep": "b", "reason": "same person"},
            {"pair": 1, "same": True, "keep": "b", "reason": "same person again"},
        ],
        "contradictions": [{
            "entity_id": "a-smith-duplicate", "label": "Role",
            "a_value": "director", "a_doc": "doc-a", "b_value": "officer", "b_doc": "doc-b",
        }],
    }
    merged = reconcile.apply_merges(vault, [], parsed, bundle, warn=lambda m: None)
    applied = reconcile.apply_contradictions(
        vault, merged["contradictions"], merged["remap"], warn=lambda m: None)
    assert applied[0]["entity_id"] == "bob-jones"
    note = (vault / "entities" / "person" / "bob-jones.md").read_text()
    assert "[!contradiction] Role" in note


def test_apply_merges_then_contradictions_lands_on_the_survivors_note(tmp_path):
    """The same merge-then-contradiction ordering `finalize` relies on (a contradiction the model
    reported against the merged-away id must land on the survivor's note, which now holds both
    documents' claims), driven directly through `apply_merges` + `apply_contradictions`."""
    vault = make_vault(tmp_path)
    bundle = {"pairs": _pairs_for("alice-smith", "a-smith-duplicate")}
    parsed = {
        "merges": [{"pair": 0, "same": True, "keep": "a", "reason": "same"}],
        "contradictions": [{
            "entity_id": "a-smith-duplicate", "label": "Role",
            "a_value": "director", "a_doc": "doc-a", "b_value": "officer", "b_doc": "doc-b",
        }],
    }
    merged = reconcile.apply_merges(vault, [], parsed, bundle, warn=lambda m: None)
    applied = reconcile.apply_contradictions(
        vault, merged["contradictions"], merged["remap"], warn=lambda m: None)
    assert merged["merged"][0]["merge_id"] == "a-smith-duplicate"
    assert applied[0]["entity_id"] == "alice-smith"
    note = (vault / "entities" / "person" / "alice-smith.md").read_text()
    assert "[!contradiction] Role" in note


# ── same-name groups (#755) ───────────────────────────────────────────────────

def _group_of(n: int, name: str = "Harbour Board", etype: str = "organization"):
    """`n` records of one generic name, each from its own document with one fact, as
    `_name_groups` reads them: (same_key, working registry, profile function, profiles)."""
    working, profiles = {}, {}
    for i in range(n):
        eid = f"hb-{i:02d}"
        working[eid] = {"id": eid, "name": name, "type": etype, "appears_in": [f"sha-{i:02d}"]}
        p = identity.Profile(eid, name, etype)
        p.documents = [f"sha-{i:02d}"]
        p.facts = [{"id": f"fact:{i}", "fact": f"{name} met on day {i}.", "page": 1,
                    "sha": f"sha-{i:02d}", "title": f"Doc {i}", "date": None, "mark": None}]
        profiles[eid] = p
    same_key = {reconcile._group_key(working["hb-00"]): set(working)}
    return same_key, working, profiles


def _groups(n: int, **kw):
    same_key, working, profiles = _group_of(n, **kw)
    rules, cands = [], []
    groups = reconcile._name_groups(same_key, working, profiles.__getitem__, frozenset(), rules, cands)
    return reconcile.NameGroups(groups, working, profiles), rules, cands


def _judge_all(ng, answer, warn=lambda m: None) -> int:
    """Drive every round with `answer(slice item) -> group answer`; returns the calls made (one
    slice per call, the most a round can need)."""
    calls = 0
    while items := ng.next_items():
        calls += len(items)
        ng.absorb([answer(item) for item in items], warn)
    return calls


def test_identical_names_go_to_the_model_as_one_group_not_pairs(tmp_path):
    same_key, working, profiles = _group_of(3)
    for eid in working:
        working[eid]["aliases"] = []
    ng, rules, cands = _groups(3)
    items = ng.next_items()
    assert [len(i["members"]) for i in items] == [1 * 3] and not rules and not cands
    member = items[0]["members"][0]
    assert {"member", "id", "names", "facts", "roles", "documents"} <= set(member)
    assert "summary" not in member
    assert member["facts"][0]["fact"].startswith("Harbour Board met on day")


def test_a_ninety_record_group_is_judged_in_a_bounded_number_of_calls():
    """91 records of one name: round one cuts four slices of at most `_GROUP_MEMBERS`; a model
    that finds every slice one thing leaves four survivors, which round two compares in one
    call. Five calls, not 4,095 pairs."""
    ng, _, _ = _groups(91)
    calls = _judge_all(ng, lambda item: {"group": item["index"], "unsure": [], "same": [
        {"members": [m["member"] for m in item["members"]], "keep": 0, "reason": "same body"}]})
    assert calls == 5
    out = ng.result()
    assert len(out["merges"]) == 90 and out["carried"] == []
    keeps = {k for k, _, _, _ in out["merges"]}
    merged = {m for _, m, _, _ in out["merges"]}
    assert len(merged) == 90 and not (merged & {next(iter(keeps - merged))})
    assert all(v["rule"] == "generic-name" for _, _, v, _ in out["merges"])


def test_a_group_whose_slices_merge_nothing_is_carried_not_dropped():
    ng, _, _ = _groups(91)
    calls = _judge_all(ng, lambda item: {"group": item["index"], "same": [], "unsure": []})
    assert calls == 4                                   # no second round: nothing shrank
    out = ng.result()
    assert out["merges"] == [] and len(out["carried"]) == 91


def test_a_malformed_partition_is_rejected_whole_and_its_records_carried():
    ng, _, _ = _groups(4)
    warnings = []
    item = ng.next_items()[0]
    # Member 1 in two sets: not a partition.
    ng.absorb([{"group": item["index"], "unsure": [], "same": [
        {"members": [0, 1], "keep": 0, "reason": "x"}, {"members": [1, 2], "keep": 2, "reason": "y"}]}],
        warnings.append)
    assert ng.next_items() == []
    out = ng.result()
    assert out["merges"] == [] and out["rejected"] == 1 and len(out["carried"]) == 4
    assert any("not a valid partition" in w for w in warnings)


def test_bad_member_numbers_and_keeps_outside_the_set_are_rejected():
    for bad in ({"members": [0, 9], "keep": 0}, {"members": [0, 1], "keep": 2},
                {"members": [0, True], "keep": 0}, {"members": [0], "keep": 0}):
        ng, _, _ = _groups(3)
        item = ng.next_items()[0]
        ng.absorb([{"group": item["index"], "same": [{**bad, "reason": "x"}], "unsure": []}],
                  lambda m: None)
        assert ng.result()["merges"] == [], bad


def test_a_set_joining_a_dismissed_pair_is_skipped_and_the_rest_applied():
    same_key, working, profiles = _group_of(3)
    groups = reconcile._name_groups(same_key, working, profiles.__getitem__,
                                    frozenset({identity.pair_id("hb-00", "hb-01")}), [], [])
    ng = reconcile.NameGroups(groups, working, profiles)
    item = ng.next_items()[0]
    ids = [m["id"] for m in item["members"]]
    n = {eid: i for i, eid in enumerate(ids)}
    warnings = []
    ng.absorb([{"group": 0, "unsure": [], "same": [
        {"members": [n["hb-00"], n["hb-01"], n["hb-02"]], "keep": n["hb-00"], "reason": "x"}]}],
        warnings.append)
    assert ng.result()["merges"] == [] and any("cannot be the same" in w for w in warnings)


def test_unsure_members_become_possible_same_pairs_between_survivors():
    ng, _, _ = _groups(4)
    item = ng.next_items()[0]
    ids = [m["id"] for m in item["members"]]
    ng.absorb([{"group": 0, "same": [{"members": [0, 1], "keep": 0, "reason": "x"}],
                "unsure": [[1, 2]]}], lambda m: None)
    out = ng.result()
    # Member 1 was merged into member 0, so the unsure pair is between the survivor and member 2;
    # member 3 the model left out, sure it is a different body.
    assert [(a, b) for a, b, _ in out["unsure"]] == [(ids[0], ids[2])]


def test_same_short_person_name_is_review_items_paired_with_one_record_not_every_pair():
    """Low tier ("Mr. Pike" in five records) is never merged; each record is paired with the
    most-documented one: four items, not ten."""
    ng, rules, cands = _groups(5, name="Mr. Pike", etype="person")
    assert ng.next_items() == [] and not rules
    assert len(cands) == 4 and len({c["a"] for c in cands}) == 1
    assert all(c["verdict"]["rule"] == "same-partial-name" for c in cands)


def _stage_board(vault: Path, n: int) -> list[str]:
    shas = []
    for i in range(n):
        sha = f"sha-hb{i:02d}"
        claim = (f"The Harbour Board approved berth {i} at the port." if i < 6
                 else f"The Harbour Board of a school district met on day {i}.")
        _stage(vault, sha, f"board-{i:02d}.pdf",
               [_touch("harbour-board", "Harbour Board", "Organization", claim)])
        shas.append(sha)
    return shas


def _mock_group_answers(monkeypatch, calls: list):
    """Reconcile merges the members whose facts mention the port into one, and leaves the others
    apart — a model's canned answer to every same-name group slice."""
    async def fake(*, task, prompt, schema, **kw):
        parsed = {}
        if task == "reconcile":
            head = prompt[prompt.rindex("SAME-NAME GROUPS (records"):]
            groups = json.loads(head.split("\n\nENTITIES (each", 1)[0].split("\n", 1)[1])
            if groups:
                calls.append(prompt)
            answers = []
            for g in groups:
                port = [m["member"] for m in g["members"]
                        if any("port" in f["fact"] for f in m["facts"])]
                same = [{"members": port, "keep": port[0], "reason": "the same port authority"}] \
                    if len(port) > 1 else []
                answers.append({"group": g["index"], "same": same, "unsure": []})
            parsed = {"merges": [], "groups": answers, "contradictions": []}
        return model_client.ModelResult(parsed=parsed, text="", model="m", backend="claude-agent-sdk",
                                        auth_mode="subscription", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)


def test_finalize_merges_part_of_a_large_same_name_group_and_logs_each_merge(tmp_path, monkeypatch, capsys):
    """Ten records of "Harbour Board", at most six to a slice: the port authority's six are
    merged (the round over the two slices' survivors joins what each slice found), the four
    school boards stay apart, and every merge is a logged, undoable model decision."""
    monkeypatch.setattr(reconcile, "_GROUP_MEMBERS", 6)
    vault = make_vault(tmp_path)
    _stage_board(vault, 10)
    calls = []
    _mock_group_answers(monkeypatch, calls)

    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    reg = json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())
    boards = {eid: e for eid, e in reg.items() if e["name"] == "Harbour Board"}
    assert len(boards) == 5                                   # one port authority + four others
    port = next(e for e in boards.values() if len(e["appears_in"]) == 6)
    assert sorted(port["appears_in"]) == [f"sha-hb{i:02d}" for i in range(6)]
    log = json.loads((vault / ".watchdog" / "registry" / "merges.json").read_text())
    model_merges = [m for m in log["merges"] if m["decided_by"] == "model"]
    assert len(model_merges) == 5
    assert all((m["tier"], m["rule"], m["model"]) == ("medium", "generic-name", "haiku")
               for m in model_merges)
    assert all(m["undo"].get("changes") for m in model_merges)
    assert log.get("carry", {}).get("ids", []) == []
    # Round one: two slices (sharing one call here); round two: one call over the survivors.
    assert len(calls) == 2


def test_pairs_past_the_cap_are_carried_reported_and_blocked_again(tmp_path, monkeypatch, capsys):
    """Nothing is dropped unseen: a pair past `_MAX_PAIRS` is named in the run's output and log,
    kept in the merge log's carry, and blocked by the next run even though that run's documents
    never name it."""
    monkeypatch.setattr(reconcile, "_MAX_PAIRS", 1)
    vault = make_vault(tmp_path)
    _stage(vault, "sha-g", "doc-g.pdf", [
        _touch("dee-co", "Dee Co", "Company", "Dee Co filed its charter."),
        _touch("dee-co-holdings", "Dee Co Holdings", "Company", "Dee Co Holdings raised capital."),
        _touch("zed-co-holdings", "Zed Co Holdings", "Company", "Zed Co Holdings opened."),
        _touch("zed-co-holdings-intl", "Zed Co Holdings International", "Company", "It opened.")])
    _mock_reconcile_confirm(monkeypatch, [])
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))

    out = capsys.readouterr().out
    assert "past the 1-pair limit carried to the next run" in out
    log = json.loads((vault / ".watchdog" / "registry" / "merges.json").read_text())
    carried = set(log["carry"]["ids"])
    assert carried
    assert "carried to the next run" in (vault / ".watchdog" / "registry" / "processing.log").read_text()

    _stage(vault, "sha-h", "doc-h.pdf", [_touch("acme-corp", "Acme Corp", "Company", "Acme moved.")])
    bundle = reconcile.build_bundle(vault, ["sha-h"])
    assert set(bundle["carried_in"]) == carried
    blocked = {p["a"]["id"] for p in bundle["pairs"]} | {p["b"]["id"] for p in bundle["pairs"]} \
        | set(bundle["carry_pairs"])
    assert carried <= blocked
    assert all(e["entity_id"] not in carried for e in bundle["entities"])   # pairs only


def test_pair_sides_carry_no_earlier_summary(tmp_path):
    """The record's stored synthesis summary is earlier model prose that a merge can leave stale;
    a pair side is its facts and roles (D399)."""
    vault = make_vault(tmp_path)
    reg_path = vault / ".watchdog" / "registry" / "entities.json"
    reg = json.loads(reg_path.read_text())
    reg["acme-corp-canada"] = {
        "id": "acme-corp-canada", "name": "Acme Corp Canada", "type": "Company", "aliases": [],
        "appears_in": ["sha-b"], "note_path": "entities/company/acme-corp-canada", "roles": [],
        "timeline_events": [], "date_first_seen": "2021-05-01", "date_last_updated": "2021-05-01"}
    for eid in ("acme-corp", "acme-corp-canada"):
        reg[eid]["synthesis"] = {"summary": "An earlier model summary."}
    reg_path.write_text(json.dumps(reg))
    _stage(vault, "sha-f", "doc-f.pdf", [_touch("acme-corp", "Acme Corp", "Company", "Acme signed.")])
    bundle = reconcile.build_bundle(vault, ["sha-f"])
    assert bundle["pairs"], "the fixture should reach the model as a pair"
    for pair in bundle["pairs"]:
        for side in ("a", "b"):
            assert "summary" not in pair[side]
            assert "facts" in pair[side]
