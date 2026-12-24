"""A summary that says its facts may be about two people or bodies puts the record in Review →
Merges (D496)."""
import json

from watchdog import review
from watchdog.pipeline import resolutions
from watchdog.pipeline.synthesis_bundle import apply_bundle, build_bundle
from watchdog.pipeline.write_vault import run as wv_run

from tests.test_synthesis_bundle import _write_result
from tests.test_write_vault import make_extraction, make_vault


def _synthesized(tmp_path, mixed):
    """A record built from one document, summarized with the given warning."""
    vault = make_vault(tmp_path)
    extraction = make_extraction(tmp_path)
    staged = extraction.read_text(encoding="utf-8")
    wv_run(extraction, vault)
    sha = next(iter(json.loads((vault / ".watchdog/registry/documents.json").read_text())))
    (vault / ".watchdog/extracted").mkdir(exist_ok=True)
    (vault / f".watchdog/extracted/{sha}.json").write_text(staged)
    bundle = build_bundle(vault, [sha], only=["alice-smith"])
    ref = next(iter(bundle["meta"]["alice-smith"]["fact_refs"]), None)
    text = mixed(ref) if callable(mixed) else mixed
    apply_bundle(_write_result(vault, [{"entity_id": "alice-smith", "summary": "A director.", "mixed": text}]),
                 vault, meta=bundle["meta"])
    return vault, ref


def _mixed(vault, **kw):
    return [i for i in review.open_items(vault, ("merges",), **kw) if i["rid"].startswith("mixed:")]


def test_the_record_is_listed_with_the_reason_and_the_facts_it_names(tmp_path):
    vault, ref = _synthesized(tmp_path, lambda r: f"The two birth dates cannot be one person's [{r}].")
    assert ref
    (item,) = _mixed(vault)
    assert item["title"] == "Alice Smith — may be more than one person"
    assert item["detail"][0] == "The two birth dates cannot be one person's."
    assert len(item["detail"]) == 2 and "p. " in item["detail"][1]
    assert item["entity"] == "alice-smith" and "pair" not in item
    assert review.count_open_same_entities(vault) == 1


def test_no_warning_lists_nothing(tmp_path):
    vault, _ = _synthesized(tmp_path, "  ")
    assert _mixed(vault) == []
    entry = json.loads((vault / ".watchdog/registry/entities.json").read_text())["alice-smith"]
    assert "mixed" not in entry["synthesis"]


def test_a_handled_or_out_of_date_warning_is_left_out(tmp_path):
    vault, _ = _synthesized(tmp_path, "Two people.")
    path = vault / ".watchdog/registry/entities.json"
    reg = json.loads(path.read_text())
    reg["alice-smith"]["synthesis"]["stale"] = "undo"      # the merge behind it was undone
    path.write_text(json.dumps(reg))
    assert _mixed(vault) == []
    del reg["alice-smith"]["synthesis"]["stale"]
    path.write_text(json.dumps(reg))
    assert len(_mixed(vault)) == 1
    resolutions.resolve(vault, [resolutions.mixed_id("alice-smith")])
    assert _mixed(vault) == []


def _doc(name, near=None):
    return {"filename": f"{name}.pdf", "title": name, "document_note": f"documents/{name}.md", "near_duplicate_of": near}


def test_near_copies_lead_back_to_the_earliest_document():
    docs = {"a" * 64: _doc("first"), "b" * 64: _doc("second", "[[documents/first|first.pdf]]"),
            "c" * 64: _doc("third", "[[documents/second|second.pdf]]"),
            "d" * 64: _doc("fourth", "first.pdf"),              # matched inside its own batch
            "e" * 64: _doc("fifth", "[[documents/gone|gone.pdf]]")}
    roots = review.copy_roots(docs, {})
    assert roots == {k * 64: "a" * 64 for k in "bcd"}
    # The reporter called the third a different document: it stands alone.
    assert "c" * 64 not in review.copy_roots(docs, {"c" * 12: review.DIFFERENT})


def test_two_documents_that_name_each_other_still_have_one_to_stand_for_both():
    docs = {"a" * 64: _doc("one", "[[documents/two|two.pdf]]"), "b" * 64: _doc("two", "[[documents/one|one.pdf]]")}
    assert review.copy_roots(docs, {}) == {"b" * 64: "a" * 64}
