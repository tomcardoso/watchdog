"""The story so far (`pipeline/story.py`, D510)."""
import asyncio
import json

import pytest

from watchdog import model_client
from watchdog.pipeline import citations, entity_facts, on_request, orchestrate, prompts, story, verification
from tests.gui_support import call, call_error, wdg_home  # noqa: F401
from tests.test_briefing_input import NEW, OLD, THIRD, _model, _vault

ANSWER = {"headline": "Acme never repaid a loan.", "summary": "Two companies and a loan.",
          "matters": [{"heading": "## The loan", "text": "It was not repaid."}, {"heading": "Empty", "text": ""}],
          "disputed": [], "missing": ["Whether the bank sued."], "story_ideas": []}


@pytest.fixture
def vault(tmp_path, wdg_home):  # noqa: F811
    return _vault(tmp_path)


def _write(vault, batch=frozenset(), **kw):
    return asyncio.run(story.write(vault, kw.get("brief"), set(batch), "haiku", "claude-api", None))


def test_it_is_written_from_facts_with_its_record_beside_it(vault, monkeypatch):
    index = entity_facts.FactIndex(vault)
    fid = index.document_facts(NEW)[0]["id"]

    def answer(text):
        docs = json.loads(text.split("\nDOCUMENTS:\n", 1)[1])
        ref = next(ln for d in docs for ln in d["facts"] if "never repaid" in ln)[1:].split("]")[0]
        return {**ANSWER, "matters": [{"heading": "## The loan", "text": f"It was not repaid [{ref}]."},
                                      {"heading": "Old news", "text": "An office."}]}
    calls = _model(monkeypatch, {"story": answer})
    assert _write(vault, {NEW}) == "Acme never repaid a loan"
    text = (vault / "story.md").read_text()
    assert f"## The loan\n\nIt was not repaid ([[documents/default-notice#^{citations.block_id(fid)}|p. 1]]).\n" in text
    assert "## Looked for and not found\n\n- Whether the bank sued." in text
    assert "What is disputed" not in text and "Could be a story" not in text
    state = story.load(vault)
    assert state["headings"] == ["The loan", "Old news"] and state["updated"] == ["The loan"]
    assert story.status(vault) == {"title": "Acme never repaid a loan", "at": state["at"], "documents": 3,
                                   "behind": 0, "updated": ["The loan"]}
    assert citations.block_id(fid) in citations.cited_blocks(vault, {})
    assert vault / "story.md" in citations.pages(vault)
    # The next one is told only the headings and open questions, never the prose.
    _write(vault)
    prompt = [t for task, t in calls if task == "story"][-1]
    assert '"headings": ["The loan", "Old news"], "left_open": ["Whether the bank sued."]' in prompt
    assert "Acme never repaid a loan" not in prompt


def test_it_says_how_many_documents_it_is_behind(vault, monkeypatch):
    _model(monkeypatch, {"story": dict(ANSWER)})
    _write(vault)
    reg = vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(reg.read_text())
    docs["d" * 64] = {"title": "Later"}
    reg.write_text(json.dumps(docs))
    assert story.status(vault)["behind"] == 1
    (vault / "story.md").unlink()            # deleted by hand: there is no story
    assert story.status(vault) is None


def test_facts_are_chosen_by_weight_and_shared_among_documents(vault):
    index = entity_facts.FactIndex(vault)
    facts = json.loads((vault / ".watchdog" / "extracted" / f"{OLD}.json").read_text())["document"]["key_facts"]
    verification.mark(vault, verification.fact_ids(OLD, facts)[1], "verified", by="R")
    index = entity_facts.FactIndex(vault)
    all_ = [f["fact"] for f in story.choose_facts(vault, index, None, set())]
    assert len(all_) == 4 and all_.count("Acme Corp has an office on Elm Street.") == 1    # said twice, once here
    assert all_[0] == "Acme Corp has an office on Elm Street."                               # the reporter checked it
    asked = [f["fact"] for f in story.choose_facts(vault, index, "Who serves lunch at noon?", set(), limit=100)]
    assert asked == ["Lunch is served at noon."] or asked == ["Acme Corp has an office on Elm Street."]


def test_one_long_document_does_not_crowd_out_the_rest(vault):
    p = vault / ".watchdog" / "extracted" / f"{OLD}.json"
    art = json.loads(p.read_text())
    art["document"]["key_facts"] = [{"fact": f"Acme Corp did thing number {i} in the long report.", "page": i,
                                     "date": "2020-01-01", "entities": ["acme"]} for i in range(200)]
    p.write_text(json.dumps(art))
    chosen = story.choose_facts(vault, entity_facts.FactIndex(vault), None, set(), limit=3_000)
    assert {f["sha"] for f in chosen} == {OLD, NEW, THIRD}


def test_a_document_with_no_fact_chosen_is_still_listed(vault):
    material, refs, _index = story.gather(vault, None, {NEW}, 500)
    named = [d["title"] for d in material["documents"] + material["others"]]
    assert len(refs) < 4 and len(named) + material["others_unlisted"] == 3
    assert "(and 2 more)" in prompts.build_story_prompt(None, {**material, "others_unlisted": 2})


def _run_stage(vault, batch):
    out = {}
    asyncio.run(orchestrate._story_stage(vault, out, None, set(batch), "haiku", "claude-api", None))
    return out


def test_the_first_batch_has_only_its_briefing(vault, monkeypatch):
    calls = _model(monkeypatch, {"story": dict(ANSWER)})
    assert _run_stage(vault, {OLD, NEW, THIRD}) == {} and calls == []
    assert _run_stage(vault, {NEW}) == {"story": "Acme never repaid a loan"}


@pytest.mark.parametrize("error", [model_client.ModelError("no"), model_client.RateLimitError("limit")])
def test_a_failed_call_leaves_the_last_story_and_the_run_finished(vault, monkeypatch, error):
    _model(monkeypatch, {"story": dict(ANSWER)})
    _write(vault)
    before = (vault / "story.md").read_text()
    _model(monkeypatch, {"story": error})
    out = _run_stage(vault, {NEW})
    assert out == {"story_error": str(error)}          # not `error`, which would hold the batch back
    assert (vault / "story.md").read_text() == before


def test_the_app_prices_it_then_starts_it_as_a_job(vault, monkeypatch):
    from watchdog.gui import jobs
    started = []
    monkeypatch.setattr(jobs.MANAGER, "start", lambda v, op, params, label, kind=None: (
        started.append((op, params)) or type("J", (), {"to_dict": lambda self: {"id": "j"}})()))
    monkeypatch.setattr("watchdog.auth.resolve_auth", lambda *a, **k: {"mode": "none", "reason": "No key."})
    assert call("story.estimate", vault=str(vault))["auth"]["ok"] is False
    assert call_error("jobs.writeStory", vault=str(vault))["code"] == "auth_required"
    monkeypatch.setattr("watchdog.auth.resolve_auth", lambda *a, **k: {"mode": "api-key"})
    est = call("story.estimate", vault=str(vault))
    assert 0 < est["cost_low"] < est["cost_high"] < 0.5
    assert call("jobs.writeStory", vault=str(vault)) == {"id": "j"} and started == [("write-story", {})]


def test_running_it_waits_for_nothing_and_reports_a_busy_investigation(vault, monkeypatch):
    from watchdog.pipeline.locks import acquire_or_take_stale, lock_contents
    from watchdog.vault_paths import processing_lock
    _model(monkeypatch, {"story": dict(ANSWER)})
    out = story.run(vault, model="haiku", backend="claude-api", say=lambda m: None, check_keys=False)
    assert out == {"headline": "Acme never repaid a loan", "error": None, "spending_limit": None}
    assert not processing_lock(vault).exists()
    acquire_or_take_stale(processing_lock(vault), lock_contents("dig"), 600)
    with pytest.raises(on_request.Busy):
        story.run(vault, model="haiku", backend="claude-api", say=lambda m: None, check_keys=False)
