import json

import pytest

from watchdog.pipeline.merge import merge_extractions


def test_merge_unions_entities_by_id():
    sections = [
        {"document": {"sha256": "x", "filename": "f",
                      "key_facts": [{"fact": "Incorporated in Ontario", "date": "2020",
                                     "page": 1, "entities": ["acme"]}]},
         "entities": [{"id": "acme", "name": "Acme Corp", "type": "Company",
                       "aliases": ["the Company"], "roles": []}],
         "morgue_entity_id": "acme", "morgue_document_type": "annual-report"},
        {"document": {"key_facts": [{"fact": "Filed its annual report", "date": "2021",
                                     "page": 60, "entities": ["acme"]}]},
         "entities": [
             {"id": "acme", "name": "Acme Corp", "type": "Company", "aliases": [],
              "roles": [{"relationship": "Director of", "target_id": "jane", "page": 61,
                         "date_range": None}]},
             {"id": "jane", "name": "Jane Doe", "type": "Person", "aliases": [], "roles": []}],
         "morgue_entity_id": None, "morgue_document_type": None},
    ]
    merged = merge_extractions(sections)
    ents = {e["id"]: e for e in merged["entities"]}

    assert set(ents) == {"acme", "jane"}
    assert "the Company" in ents["acme"]["aliases"]
    assert len(ents["acme"]["roles"]) == 1
    assert {f["fact"] for f in merged["document"]["key_facts"]} == {
        "Incorporated in Ontario", "Filed its annual report"}
    assert {f["date"] for f in merged["document"]["key_facts"]} == {"2020", "2021"}
    assert merged["document"]["sha256"] == "x"          # document from first non-empty
    assert merged["morgue_entity_id"] == "acme"          # first non-null wins


def test_merge_folds_id_drift_by_normalized_name():
    sections = [
        {"document": {"sha256": "x", "filename": "f"},
         "entities": [{"id": "acme-corp", "name": "Acme Corp", "type": "Company",
                       "aliases": [], "roles": []}]},
        {"document": {},
         "entities": [{"id": "acme-corp-2", "name": "ACME  CORP", "type": "Company",
                       "aliases": ["ACME"],
                       "roles": [{"relationship": "Owns", "target_id": "widget"}]}]},
    ]
    merged = merge_extractions(sections)
    assert len(merged["entities"]) == 1                  # drift folded onto one id
    assert merged["entities"][0]["id"] == "acme-corp"
    assert merged["entities"][0]["roles"][0]["target_id"] == "widget"   # roles carried over


def test_merge_dedups_key_facts():
    section = {
        "document": {"sha256": "x", "key_facts": [
            {"fact": "Same fact", "page": 1, "entities": ["a"]},
            {"fact": "Did a thing", "date": "2020", "entities": ["a"]},
        ]},
        "entities": [{"id": "a", "name": "A", "type": "Person", "aliases": [], "roles": []}],
    }
    merged = merge_extractions([section, json.loads(json.dumps(section))])  # identical twice
    assert len(merged["document"]["key_facts"]) == 2


def test_merge_keeps_distinct_key_facts_with_long_shared_opening():
    """Regression guard: dedup keys on the full fact text today, not a truncated prefix. A
    prefix-based key (what this function used before) would treat these two facts, extracted
    from different sections of the same document, as one and silently drop the second — the
    opening clause is identical, but who the property went to (the material fact) differs
    after the shared part."""
    shared_opening = ("On March 3, 2019, Acme Holdings Ltd. transferred beneficial ownership of "
                       "the Cayman Islands shell company, via an intermediary numbered offshore "
                       "company incorporated for this purpose, to ")
    assert len(shared_opening) > 150   # not tied to any number in the source; just long enough

    sections = [
        {"document": {"sha256": "x", "key_facts": [
            {"fact": shared_opening + "John Smith.", "page": 14, "entities": ["a"]},
        ]}, "entities": [{"id": "a", "name": "A", "type": "Person", "aliases": [], "roles": []}]},
        {"document": {"key_facts": [
            {"fact": shared_opening + "Jane Doe's family trust.", "page": 136, "entities": ["a"]},
        ]}, "entities": [{"id": "a", "name": "A", "type": "Person", "aliases": [], "roles": []}]},
    ]
    facts = merge_extractions(sections)["document"]["key_facts"]
    assert len(facts) == 2
    assert any(f["fact"].endswith("John Smith.") for f in facts)
    assert any(f["fact"].endswith("family trust.") for f in facts)


def test_merge_entity_has_no_fact_or_timeline_fields():
    """The merged entity is graph-only; facts/timeline live on document.key_facts (#140)."""
    merged = merge_extractions([
        {"document": {"sha256": "x"},
         "entities": [{"id": "a", "name": "A", "type": "Person", "aliases": [], "roles": []}]},
    ])
    ent = merged["entities"][0]
    assert "summary" not in ent
    assert "evidence_fragments" not in ent
    assert "timeline_events" not in ent
    assert set(ent) >= {"id", "name", "type", "aliases", "roles"}


def test_merge_document_has_no_summary_when_no_section_emits_one():
    """No section emits document.summary any more (#279) — the digest is composed post-merge.
    A merge of sections that don't supply the field must still produce a clean document dict,
    not a stale/empty summary key."""
    sections = [
        {"document": {"sha256": "x", "filename": "f",
                      "key_facts": [{"fact": "Filed in 2024", "entities": ["a"]}]},
         "entities": [{"id": "a", "name": "A", "type": "Person", "aliases": [], "roles": []}],
         "morgue_entity_id": "a", "morgue_document_type": "annual-report"},
        {"document": {"key_facts": [{"fact": "Revenue grew", "entities": ["a"]}]},
         "entities": [{"id": "a", "name": "A", "type": "Person", "aliases": [], "roles": []}]},
    ]
    merged = merge_extractions(sections)
    assert "summary" not in merged["document"]


def test_merge_unions_key_fact_entity_tags_across_sections():
    """The same fact tagged with different entities in two sections folds, unioning the tags."""
    sections = [
        {"document": {"sha256": "x", "filename": "f",
                      "key_facts": [{"fact": "Shared an address.", "entities": ["a"]}]},
         "entities": [{"id": "a", "name": "A", "type": "Person", "aliases": [], "roles": []}]},
        {"document": {"key_facts": [{"fact": "Shared an address.", "entities": ["b"]}]},
         "entities": [{"id": "b", "name": "B", "type": "Person", "aliases": [], "roles": []}]},
    ]
    facts = merge_extractions(sections)["document"]["key_facts"]
    assert len(facts) == 1
    assert sorted(facts[0]["entities"]) == ["a", "b"]


def test_merge_falls_back_to_most_mentioned_entity_when_morgue_entity_id_missing():
    """#505: section 1 is the only section ever asked for morgue_entity_id — if it comes back
    empty, derive it deterministically instead of leaving the document unfileable."""
    sections = [
        {"document": {"sha256": "x", "key_facts": [
            {"fact": "Acme filed for bankruptcy.", "entities": ["acme"]},
            {"fact": "Acme owed creditors $2M.", "entities": ["acme", "creditor"]},
            {"fact": "The monitor was appointed.", "entities": ["monitor"]},
        ]},
         "entities": [
             {"id": "acme", "name": "Acme Corp", "type": "Company", "aliases": [], "roles": []},
             {"id": "monitor", "name": "Monitor Inc", "type": "Company", "aliases": [], "roles": []},
             {"id": "creditor", "name": "Creditor LLC", "type": "Company", "aliases": [], "roles": []},
         ],
         "morgue_document_type": "bankruptcy-filing"},   # morgue_entity_id left out: a miss
    ]
    merged = merge_extractions(sections)
    assert merged["morgue_entity_id"] == "acme"          # mentioned in 2 of 3 facts


def test_merge_falls_back_to_first_entity_when_no_fact_carries_entity_tags():
    sections = [
        {"document": {"sha256": "x", "key_facts": [{"fact": "Something happened."}]},
         "entities": [
             {"id": "first", "name": "First Co", "type": "Company", "aliases": [], "roles": []},
             {"id": "second", "name": "Second Co", "type": "Company", "aliases": [], "roles": []},
         ],
         "morgue_document_type": "annual-report"},
    ]
    merged = merge_extractions(sections)
    assert merged["morgue_entity_id"] == "first"


def test_merge_respects_section_1_saying_the_document_has_no_subject():
    """D393: section 1 answering null (or empty) is the model saying the document has no
    identifiable primary subject — an answer, not a miss — so the #505 fallback must not pick
    one. A later section's unasked null changes nothing."""
    for answer in (None, ""):
        sections = [
            {"document": {"sha256": "x", "key_facts": [
                {"fact": "Printed by the office copier.", "entities": ["copier-co"]}]},
             "entities": [{"id": "copier-co", "name": "Copier Co", "type": "Company",
                           "aliases": [], "roles": []}],
             "morgue_entity_id": answer, "morgue_document_type": "print-job"},
            {"document": {"key_facts": []}, "morgue_entity_id": None},
        ]
        assert not merge_extractions(sections)["morgue_entity_id"]


def test_merge_leaves_morgue_entity_id_none_when_no_entities_to_fall_back_on():
    sections = [
        {"document": {"sha256": "x", "key_facts": []}, "entities": [],
         "morgue_entity_id": None, "morgue_document_type": "annual-report"},
    ]
    merged = merge_extractions(sections)
    assert merged["morgue_entity_id"] is None


# ── cross-section folds are typed and logged (D280) ───────────────────────────

def _sec(entities, facts):
    return {"document": {"key_facts": facts}, "entities": entities}


def test_cross_section_fold_moves_the_section_facts_and_is_logged():
    sha = "c" * 64
    sections = [
        _sec([{"id": "acme-corp", "name": "Acme Corp", "type": "Company", "aliases": [], "roles": []}],
             [{"fact": "Acme Corp was incorporated.", "page": 1, "entities": ["acme-corp"]}]),
        _sec([{"id": "acme", "name": "ACME CORP", "type": "organization", "aliases": [], "roles": []},
              {"id": "jo", "name": "Jo Bloggs", "type": "Person", "aliases": [],
               "roles": [{"relationship": "Director of", "target_id": "acme"}]}],
             [{"fact": "Acme paid $5.", "page": 9, "entities": ["acme"]}]),
    ]
    merged = merge_extractions(sections, sha=sha)
    facts = {f["fact"]: f for f in merged["document"]["key_facts"]}
    assert facts["Acme paid $5."]["entities"] == ["acme-corp"]
    assert facts["Acme paid $5."]["extracted_entities"] == ["acme"]
    jo = next(e for e in merged["entities"] if e["id"] == "jo")
    assert jo["roles"][0]["target_id"] == "acme-corp" and jo["roles"][0]["extracted_target_id"] == "acme"
    [entry] = merged["identity"]["log"]
    assert (entry["keep"]["id"], entry["merged"]["id"]) == ("acme-corp", "acme")
    assert (entry["tier"], entry["decided_by"], entry["rule"]) == ("high", "rule", "same-document-section")
    occ = entry["occurrences"][0]
    assert occ["documents"] == [sha] and occ["section"] == 2 and len(occ["facts"]) == 1
    assert entry["undo"]["available"] is False


def test_cross_section_fold_needs_the_same_type_and_a_full_person_name():
    sections = [
        _sec([{"id": "pier-9", "name": "Pier 9", "type": "place", "aliases": [], "roles": []},
              {"id": "j-smith", "name": "J. Smith", "type": "person", "aliases": [], "roles": []}], []),
        _sec([{"id": "pier-9-project", "name": "Pier 9", "type": "proceeding", "aliases": [], "roles": []},
              {"id": "j-smith-2", "name": "J. Smith", "type": "person", "aliases": [], "roles": []}], []),
    ]
    merged = merge_extractions(sections, sha="d" * 64)
    assert {e["id"] for e in merged["entities"]} == {"pier-9", "pier-9-project", "j-smith", "j-smith-2"}
    assert "identity" not in merged


def _sections_with_kinds(*names_kinds):
    return [{"document": {"key_facts": [{"fact": f"Fact {i}.", "page": i + 1, "entities": ["board"]}]},
             "entities": [dict({"id": "board", "name": name, "type": "public-body", "aliases": [],
                                "roles": []}, **({"name_kind": kind} if kind else {}))],
             "morgue_entity_id": "board" if i == 0 else None, "morgue_document_type": None}
            for i, (name, kind) in enumerate(names_kinds)]


def test_a_name_kind_survives_a_sectioned_merge():
    merged = merge_extractions(_sections_with_kinds(("Harbour Board", "proper"), ("Harbour Board", None)))
    assert merged["entities"][0]["name_kind"] == "proper"


def test_the_kept_name_brings_its_own_kind():
    merged = merge_extractions(_sections_with_kinds(("Harbour Board", "stand-in"),
                                                    ("Harbour Board of Northland", "proper")))
    ent = merged["entities"][0]
    assert ent["name"] == "Harbour Board of Northland" and ent["name_kind"] == "proper"


@pytest.mark.parametrize("kinds", [("proper", "stand-in"), ("stand-in", "proper")])
def test_sections_disagreeing_on_one_name_keep_stand_in(kinds):
    merged = merge_extractions(_sections_with_kinds(("Harbour Board", kinds[0]), ("Harbour Board", kinds[1])))
    assert merged["entities"][0]["name_kind"] == "stand-in"


def test_same_words_on_different_dates_stay_separate_facts():
    """A payment repeated on three dates is three facts (D470); one repeated by a section overlap,
    or printed two ways, is one."""
    def sec(*rows):
        return {"document": {"key_facts": [
            {"fact": "Acme paid $9,900 to Dockside.", "date": d, "page": p} for d, p in rows]},
            "entities": []}
    merged = merge_extractions([sec(("2021-03-01", 3), ("March 8, 2021", 4)),
                                sec(("2021-03-08", 4), ("2021-03-15", 41), (None, 41))])
    assert [f["date"] for f in merged["document"]["key_facts"]] == [
        "2021-03-01", "March 8, 2021", "2021-03-15"]


def test_an_undated_copy_takes_the_date_of_a_later_one():
    merged = merge_extractions([
        {"document": {"key_facts": [{"fact": "It closed.", "page": 1}]}, "entities": []},
        {"document": {"key_facts": [{"fact": "It closed.", "date": "2021", "page": 1}]}, "entities": []}])
    assert [f.get("date") for f in merged["document"]["key_facts"]] == ["2021"]


def _overlap(first, second):
    return merge_extractions([
        {"document": {"title": "T", "key_facts": first}, "entities": []},
        {"document": {"key_facts": second}, "entities": []}])["document"]["key_facts"]


def test_a_reworded_fact_from_the_shared_page_is_kept_once():
    """Two sections read the page they overlap on, and word its facts differently."""
    facts = _overlap(
        [{"fact": "The holdback on the harbour contract is capped at $420,000.", "page": 12,
          "entities": ["harbour-contract"]}],
        [{"fact": "The holdback on the harbour contract is capped at $420,000, to secure the "
                  "repair costs of the port authority.", "page": 12, "entities": ["port-authority"],
          "date": "2024-03-01"}])
    assert len(facts) == 1
    assert "port authority" in facts[0]["fact"]                       # the fuller wording
    assert facts[0]["entities"] == ["port-authority", "harbour-contract"]
    assert facts[0]["date"] == "2024-03-01"


@pytest.mark.parametrize("change", [
    {"fact": "The harbour contract holdback is capped at $420,000.", "page": 13},     # another page
    {"fact": "The holdback on the harbour contract is capped at $85,000."},          # another figure
])
def test_a_similar_fact_that_differs_is_kept(change):
    fact = {"fact": "The holdback on the harbour contract is capped at $420,000.", "page": 12}
    assert len(_overlap([fact], [{**fact, **change}])) == 2


def test_similar_facts_with_two_dates_or_in_one_section_are_kept():
    a = {"fact": "The port authority paid the contractor for harbour repairs.", "page": 12}
    b = {"fact": "The port authority paid the contractor for the harbour repairs again.", "page": 12}
    assert len(_overlap([{**a, "date": "2024-03-01"}], [{**b, "date": "2024-04-01"}])) == 2
    assert len(_overlap([a, b], [])) == 2
