"""The verification pass's deterministic merge (#535, `pipeline/verify.py`).

Everything a verifier returns is filtered here, in code — these tests are the contract for what
a candidate fact is allowed to assert and what counts as a restatement of a fact the extractor
already had.
"""

import pytest

from watchdog.pipeline import verify


def _extraction(facts, entities=("acme-corp",)):
    return {
        "document": {"key_facts": [dict(f) for f in facts]},
        "entities": [{"id": e, "name": e.replace("-", " ").title(), "type": "organization"}
                     for e in entities],
    }


def _facts(extraction):
    return extraction["document"]["key_facts"]


# ── sanitization ──────────────────────────────────────────────────────────────

def test_added_facts_are_tagged_and_appended_after_the_extractors_own():
    ext = _extraction([{"fact": "Acme filed its annual report in 2024."}])
    stats = verify.merge_candidates(ext, [{"fact": "The report was audited by Ernst & Young.",
                                           "page": 4}])

    assert stats == {"added": 1, "suppressed": 0}
    assert len(_facts(ext)) == 2
    assert _facts(ext)[0].get("added_by") is None      # the extractor's fact is untouched
    assert _facts(ext)[1] == {"fact": "The report was audited by Ernst & Young.",
                              "page": 4, "added_by": "verify"}


def test_entity_tags_are_filtered_to_ids_the_extraction_actually_produced():
    """A verifier that coins its own id must lose the tag, not file the fact under an entity
    that exists nowhere — the id is a path segment and a wikilink target downstream."""
    ext = _extraction([{"fact": "Existing."}], entities=("acme-corp",))
    verify.merge_candidates(ext, [
        {"fact": "Acme's board met in March.", "entities": ["acme-corp", "acme-board"]},
        {"fact": "The trustee was replaced.", "entities": ["some-trustee"]},
    ])

    assert _facts(ext)[1]["entities"] == ["acme-corp"]
    assert "entities" not in _facts(ext)[2]


def test_unusable_candidates_are_dropped_and_counted_as_suppressed():
    ext = _extraction([{"fact": "Existing."}])
    stats = verify.merge_candidates(ext, [
        "a bare string, not a fact object",
        {"fact": ""},
        {"fact": "   "},
        {"page": 3},
        {"fact": "A real one."},
    ])

    assert stats == {"added": 1, "suppressed": 4}
    assert len(_facts(ext)) == 2


@pytest.mark.parametrize("note", [
    "Acme's lease ends in 2026; the extracted facts already cover this.",
    "The loan matures in January, which is captured already, so no addition.",
    "The two dates differ, a discrepancy the first pass noted only in part.",
])
def test_a_note_about_the_check_itself_is_not_a_fact(note):
    ext = _extraction([{"fact": "Acme filed its annual report in 2024."}])

    assert verify.merge_candidates(ext, [{"fact": note}]) == {"added": 0, "suppressed": 1}
    assert len(_facts(ext)) == 1


def test_a_documents_own_first_pass_is_kept():
    ext = _extraction([{"fact": "Acme filed its annual report in 2024."}])
    fact = "The inspector's first pass of the bridge found cracks in two girders."

    assert verify.merge_candidates(ext, [{"fact": fact}])["added"] == 1


def test_page_is_kept_only_when_it_is_a_real_page_number():
    ext = _extraction([{"fact": "Existing."}])
    verify.merge_candidates(ext, [
        {"fact": "Page as a string.", "page": "4"},
        {"fact": "Page zero.", "page": 0},
        {"fact": "Page as a bool.", "page": True},
        {"fact": "Page nulled.", "page": None},
        {"fact": "Page for real.", "page": 12},
    ])

    added = _facts(ext)[1:]
    assert [f.get("page") for f in added] == [None, None, None, None, 12]


def test_only_a_declared_inferred_basis_survives():
    """`stated` is the omit-default, and an unrecognized basis would fail post-flight's
    validation for the whole document — so anything but `inferred` is simply dropped."""
    ext = _extraction([{"fact": "Existing."}])
    verify.merge_candidates(ext, [
        {"fact": "Reasoned to it.", "basis": "inferred"},
        {"fact": "Read off the page.", "basis": "stated"},
        {"fact": "Confident, apparently.", "basis": "high-confidence"},
    ])

    assert [f.get("basis") for f in _facts(ext)[1:]] == ["inferred", None, None]


def test_date_and_quote_locator_are_carried_through_when_non_empty():
    """`quote_locator`, not `quote` (#529/D170) — post-flight expands it against the page text
    after this merge, so a verified fact is resolved by the same path as an extracted one."""
    ext = _extraction([{"fact": "Existing."}])
    verify.merge_candidates(ext, [
        {"fact": "The order was issued.", "date": "2021-02-01",
         "quote_locator": "THIS COURT ORDERS that the"},
        {"fact": "Undated.", "date": "  ", "quote_locator": ""},
    ])

    assert _facts(ext)[1]["date"] == "2021-02-01"
    assert _facts(ext)[1]["quote_locator"] == "THIS COURT ORDERS that the"
    assert "date" not in _facts(ext)[2] and "quote_locator" not in _facts(ext)[2]


# ── restatement suppression ───────────────────────────────────────────────────

def test_identical_and_reworded_restatements_are_suppressed():
    ext = _extraction([{"fact": "The University was insolvent as of February 2021."}])
    stats = verify.merge_candidates(ext, [
        {"fact": "The University was insolvent as of February 2021."},
        {"fact": "As of February 2021 the University was insolvent."},
    ])

    assert stats == {"added": 0, "suppressed": 2}
    assert len(_facts(ext)) == 1


def test_a_sub_clause_of_a_captured_fact_is_suppressed():
    """The generalization case: everything the candidate says is already in a longer fact."""
    ext = _extraction([{"fact": "The Monitor was appointed under the CCAA on 1 February 2021."}])
    stats = verify.merge_candidates(ext, [{"fact": "The Monitor was appointed."}])

    assert stats["added"] == 0


def test_a_genuinely_different_fact_on_the_same_subject_survives():
    ext = _extraction([{"fact": "The Monitor was appointed under the CCAA on 1 February 2021."}])
    stats = verify.merge_candidates(ext, [
        {"fact": "The Monitor may act in its sole and unfettered discretion."}])

    assert stats["added"] == 1


def test_a_candidate_carrying_a_new_figure_survives_heavy_word_overlap():
    """The carve-out that keeps the pass useful: a buried figure attached to a fact already in
    the list is exactly what this pass exists to recover, and word overlap alone would bury it."""
    ext = _extraction([{"fact": "The University reported an operating deficit for fiscal 2019-20."}])
    stats = verify.merge_candidates(ext, [
        {"fact": "The University reported an operating deficit of $5.4 million for fiscal 2019-20."}])

    assert stats["added"] == 1
    assert "$5.4" in _facts(ext)[1]["fact"]


def test_a_figure_already_in_the_matched_fact_does_not_defeat_suppression():
    ext = _extraction([{"fact": "The endowment stood at $52.8 million, up $1 million over 2018-19."}])
    stats = verify.merge_candidates(ext, [
        {"fact": "The endowment stood at $52.8 million, up $1 million over 2018-19."}])

    assert stats == {"added": 0, "suppressed": 1}


def test_the_pass_does_not_add_its_own_duplicate_twice():
    ext = _extraction([{"fact": "Existing."}])
    stats = verify.merge_candidates(ext, [
        {"fact": "The Board approved the budget on 30 April 2020.", "page": 2},
        {"fact": "On 30 April 2020 the Board approved the budget.", "page": 9},
    ])

    assert stats == {"added": 1, "suppressed": 1}


def test_a_restatement_of_an_earlier_sections_fact_is_suppressed():
    """The section-scope defect (#589). The verifier runs per section, so on a sectioned document
    the candidate's match usually sits in a *different* section's fact list — and section ranges
    overlap by a page, which guarantees the same content is offered twice. Without the earlier
    sections' facts the guard cannot see the duplicate at all."""
    ext = _extraction([{"fact": "The Court approved the claims process."}])
    prior = [{"fact": "The University's expenses totalled $260.1 million in 2020-21, including "
                      "restructuring costs of $78.9 million."}]
    # An outright restatement, so this test turns on scope alone and not on where the
    # containment threshold happens to sit.
    candidate = [{"fact": "The University's expenses totalled $260.1 million in 2020-21, "
                          "including restructuring costs of $78.9 million."}]

    assert verify.merge_candidates(_extraction([]), list(candidate))["added"] == 1
    assert verify.merge_candidates(ext, list(candidate), prior) == {"added": 0, "suppressed": 1}


def test_a_partial_reword_below_the_old_threshold_is_now_suppressed():
    """The fitted threshold (#589). At the hand-picked 0.9 a candidate had to be nearly a copy;
    a reworded restatement that reorders clauses and swaps a word or two scored in the 0.6-0.9
    band and survived. This pair sits at containment 0.78 and carries no figure the matched fact
    lacks, so the numeric carve-out does not rescue it either."""
    ext = _extraction([{"fact": "The University's expenses totalled $260.1 million in 2020-21, "
                                "including restructuring costs of $78.9 million."}])
    stats = verify.merge_candidates(ext, [
        {"fact": "Total expenses of $260.1 million in 2020-21 included "
                 "$78.9 million in restructuring costs."}])

    assert stats == {"added": 0, "suppressed": 1}


def test_a_short_candidate_keeps_the_strict_containment_bar():
    """Containment over a short candidate is quantized too coarsely for the fitted 0.6 to mean
    anything, so facts below `_CONTAINMENT_MIN_TOKENS` are held to the old 0.9. Here the two
    facts differ in one content word out of five and score 0.8 — a distinct fact, not a reword."""
    ext = _extraction([{"fact": "The second report was filed with the court."}])
    stats = verify.merge_candidates(ext, [{"fact": "The second order was filed with the court."}])

    assert stats["added"] == 1


def test_prior_section_facts_are_never_added_to_the_ledger():
    """They are a comparison reference only — the section's own extraction still owns its list."""
    ext = _extraction([{"fact": "Existing."}])
    verify.merge_candidates(ext, [{"fact": "A wholly unrelated new matter arose in March."}],
                            [{"fact": "A fact from an earlier section."}])

    assert [f["fact"] for f in _facts(ext)] == [
        "Existing.", "A wholly unrelated new matter arose in March."]


def test_shared_function_words_alone_never_make_two_facts_look_alike():
    """Two sentences about different things share most of their function words. Counting those
    pushes any pair of English sentences toward the suppression threshold, so a real difference
    — a report versus an order — has to be decided on content words only."""
    ext = _extraction([{"fact": "The report was filed with the court on that day."}])
    stats = verify.merge_candidates(ext, [
        {"fact": "The order was filed with the court on that day."}])

    assert stats["added"] == 1


# ── shape ─────────────────────────────────────────────────────────────────────

def test_empty_candidate_list_is_a_no_op():
    ext = _extraction([{"fact": "Existing."}])
    assert verify.merge_candidates(ext, []) == {"added": 0, "suppressed": 0}
    assert verify.merge_candidates(ext, None) == {"added": 0, "suppressed": 0}
    assert len(_facts(ext)) == 1


def test_an_extraction_with_no_facts_yet_still_takes_candidates():
    """A section that legitimately found nothing still gets verified — `key_facts` may be absent
    entirely on a SECTION-shaped dict."""
    ext = {"document": {}, "entities": []}
    stats = verify.merge_candidates(ext, [{"fact": "Something on the page."}])

    assert stats["added"] == 1
    assert ext["document"]["key_facts"][0]["fact"] == "Something on the page."


def test_a_malformed_entities_field_does_not_crash_the_merge():
    ext = {"document": {"key_facts": []}, "entities": ["not-an-object", {"name": "no id"}]}
    stats = verify.merge_candidates(ext, [{"fact": "Fact.", "entities": ["not-an-object"]}])

    assert stats["added"] == 1
    assert "entities" not in ext["document"]["key_facts"][0]
