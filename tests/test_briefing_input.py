"""What the briefing is given and how a large batch is read (`pipeline/briefing_input.py`, D508)."""
import asyncio
import json
import os

import pytest

from watchdog import model_client
from watchdog.pipeline import briefing_input as bi, chunking, entity_facts, fulltext, orchestrate, prompts, verification

OLD, NEW, THIRD = "a" * 64, "b" * 64, "c" * 64


def _vault(tmp_path):
    """Two companies; one document already recorded and two new ones, sharing Acme with it."""
    vault = tmp_path / "vault"
    reg = vault / ".watchdog" / "registry"
    ext = vault / ".watchdog" / "extracted"
    for d in (reg, ext, vault / "briefings"):
        d.mkdir(parents=True)
    docs = {
        OLD: ("Loan agreement", [
            {"fact": "Acme Corp borrowed $2,000,000 from Bolt Bank.", "page": 3, "date": "2020-01-05",
             "entities": ["acme"]},
            {"fact": "Acme Corp has an office on Elm Street.", "page": 1, "entities": ["acme"]},
            {"fact": "Acme Corp has an office on Elm Street.", "page": 7, "entities": ["acme"]}]),
        NEW: ("Default notice", [
            {"fact": "Bolt Bank says Acme Corp never repaid the loan it borrowed.", "page": 1,
             "entities": ["acme"]}]),
        THIRD: ("Menu", [{"fact": "Lunch is served at noon.", "page": 1, "entities": ["cafe"]}]),
    }
    for sha, (title, facts) in docs.items():
        (ext / f"{sha}.json").write_text(json.dumps({"document": {"sha256": sha, "key_facts": facts}, "entities": []}))
    (reg / "documents.json").write_text(json.dumps({
        sha: {"title": title, "filename": f"{title}.pdf", "document_type": "Record",
              "document_note": f"documents/{title.lower().replace(' ', '-')}"} for sha, (title, _f) in docs.items()}))
    (reg / "entities.json").write_text(json.dumps({
        "acme": {"name": "Acme Corp", "type": "organization", "appears_in": [OLD, NEW]},
        "cafe": {"name": "Cafe", "type": "organization", "appears_in": [THIRD]}}))
    return vault


def test_known_before_gives_earlier_facts_closest_to_the_new_ones_first(tmp_path):
    vault = _vault(tmp_path)
    index = entity_facts.FactIndex(vault)
    known = bi.known_before(index, {NEW, THIRD})
    assert [(e["name"], e["documents"]) for e in known] == [("Acme Corp", 1)]
    said = [f["fact"] for f in known[0]["facts"]]
    assert sorted(said) == ["Acme Corp borrowed $2,000,000 from Bolt Bank.",
                            "Acme Corp has an office on Elm Street."]          # said twice, given once
    one = bi.known_before(index, {NEW, THIRD}, limit=200)                      # room for a single fact
    assert [f["fact"] for f in one[0]["facts"]] == ["Acme Corp borrowed $2,000,000 from Bolt Bank."]
    assert bi.known_before(index, {OLD, NEW, THIRD}) == []                     # a first batch
    assert bi.known_before(index, {NEW}, frozenset({"acme"})) == []            # removed by the reporter


def test_a_verified_earlier_fact_is_recalled_ahead_of_an_equal_one(tmp_path):
    vault = _vault(tmp_path)
    facts = json.loads((vault / ".watchdog" / "extracted" / f"{OLD}.json").read_text())["document"]["key_facts"]
    verification.mark(vault, verification.fact_ids(OLD, facts)[1], "verified", by="R")
    # Nothing in common with a new fact about lunch: only the mark tells the two apart.
    p = vault / ".watchdog" / "extracted" / f"{NEW}.json"
    p.write_text(json.dumps({"document": {"sha256": NEW, "key_facts": [
        {"fact": "Lunch is late.", "page": 1, "entities": ["acme"]}]}, "entities": []}))
    known = bi.known_before(entity_facts.FactIndex(vault), {NEW}, limit=200)
    assert known[0]["facts"][0]["fact"] == "Acme Corp has an office on Elm Street."


def test_earlier_briefings_give_their_headline_and_what_they_left_open(tmp_path):
    vault = _vault(tmp_path)
    b = {"headline": "Acme borrowed from Bolt", "account": [{"heading": None, "text": "A loan."}],
         "not_shown": ["Whether the loan was repaid."], "next_steps": []}
    orchestrate._write_briefing(vault, b, [], [], [])
    (vault / "briefings" / "2020-01-01-10-00.md").write_text("# Old\n")        # no sidecar: left out
    got = bi.earlier_briefings(vault)
    assert [(x["headline"], x["left_open"]) for x in got] == [
        ("Acme borrowed from Bolt", ["Whether the loan was repaid."])]


def test_spread_keeps_the_last_pages_facts():
    assert bi.spread(list(range(100)), 5) == [0, 25, 50, 74, 99]
    assert bi.spread([1, 2], 5) == [1, 2]
    assert bi.spread([1, 2, 3], 1) == [1]
    assert bi.spread([1, 2, 3], 0) == []
    row, cut = bi.fit_row({"title": "T", "key_facts": [f"fact {i} " * 10 for i in range(50)]}, 1500)
    assert cut and chunking.json_size(row) <= 1500
    assert row["key_facts"][0].startswith("fact 0 ") and row["key_facts"][-1].startswith("fact 49 ")


def test_reading_groups_put_documents_about_the_same_things_together(tmp_path):
    shas = [f"{i:064d}" for i in range(6)]
    vault = tmp_path / "v"
    reg = vault / ".watchdog" / "registry"
    reg.mkdir(parents=True)
    (reg / "documents.json").write_text(json.dumps({s: {"title": s[-1], "date_of_document": f"2020-01-0{i + 1}"}
                                                    for i, s in enumerate(shas)}))
    # Odd and even documents belong to two lawsuits; the city is in all of them.
    (reg / "entities.json").write_text(json.dumps({
        "city": {"name": "City", "appears_in": shas},
        "suit-a": {"name": "A", "appears_in": shas[0::2]}, "suit-b": {"name": "B", "appears_in": shas[1::2]}}))
    rows = [{"title": s[-1], "key_facts": ["x" * 200]} for s in shas]
    size = chunking.json_size(rows[0])
    groups = bi.reading_groups(rows, shas, entity_facts.FactIndex(vault), size * 3 + 5)
    assert sorted(groups) == [[0, 2, 4], [1, 3, 5]]


def _model(monkeypatch, answers):
    calls = []

    async def fake(*, task, prompt, schema, **kw):
        text = model_client._flatten_prompt(prompt)
        calls.append((task, text))
        got = answers.get(task, {})
        got = got(text) if callable(got) else got
        if isinstance(got, Exception):
            raise got
        return model_client.ModelResult(parsed=got, text="", model="m", backend="claude-api",
                                        auth_mode="api-key", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)
    return calls


def _brief(vault, shas, contradictions=()):
    index = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())
    out = {"contradictions": list(contradictions)}
    asyncio.run(orchestrate._briefing_stage(
        vault, out, [{"sha256": s, "filename": index[s]["filename"], "new_entities": []} for s in shas],
        None, "haiku", "claude-api", None))
    return out


ANSWER = {"headline": "Acme never repaid", "account": [{"heading": None, "text": "A notice."},
                                                        {"heading": "The loan", "text": "More."}],
          "changes": ["The loan was not repaid."], "story_ideas": ["A bank lost money."],
          "not_shown": ["Whether Acme answered the notice."], "next_steps": ["Ask Bolt Bank."]}


def test_a_briefing_is_shown_what_was_known_and_both_sides_of_a_conflict(tmp_path, monkeypatch):
    vault = _vault(tmp_path)
    facts = json.loads((vault / ".watchdog" / "extracted" / f"{OLD}.json").read_text())["document"]["key_facts"]
    from watchdog.pipeline import citations
    block = citations.block_id(verification.fact_ids(OLD, facts)[0])
    calls = _model(monkeypatch, {"briefing": dict(ANSWER)})
    out = _brief(vault, [NEW], [{"entity_name": "Acme Corp", "label": "Loan", "sources": [], "sides": [
        {"says": "borrowed", "title": "Loan agreement", "note": "documents/loan-agreement", "page": 3, "block": block},
        {"says": "never borrowed", "title": "Default notice", "note": "documents/default-notice", "page": 1,
         "block": None}]}])
    prompt = dict(calls)["briefing"]
    known = prompt.split("KNOWN BEFORE:\n", 1)[1].split("\n\nEARLIER BRIEFINGS:", 1)[0]
    line = next(x for x in json.loads(known)[0]["facts"] if "borrowed" in x)
    ref = line[1:line.index("]")]
    assert "Loan agreement" in line                          # which document it came from
    flags = prompt.split("CONTRADICTION FLAGS:\n", 1)[1]
    assert f"[{ref}] borrowed (Loan agreement, p. 3)" in flags
    assert "never borrowed (Default notice, p. 1)" in flags
    text = (vault / out["briefing"]).read_text()
    assert text.index("A notice.") < text.index("## What this changes") < text.index("## The loan") \
        < text.index("## Could be a story") < text.index("## Looked for and not found")
    assert "shortened view" not in text and "hard to read" not in text


def test_a_gap_the_documents_answer_is_answered_not_reported(tmp_path, monkeypatch):
    vault = _vault(tmp_path)
    fulltext.add_document(vault, "Loan agreement.pdf", OLD, [
        {"page": 1, "markdown": "Terms of the loan."},
        {"page": 9, "markdown": "Acme answered the notice on May 3, 2021, and denied owing anything."}])
    calls = _model(monkeypatch, {"briefing": dict(ANSWER), "gap-check": lambda text: {"answers": [
        {"item": 1, "answered": True, "passage": "a", "answer": "Acme answered on May 3, 2021 and denied owing anything."},
        {"item": 2, "answered": True, "passage": "z", "answer": "No such passage."}]}})
    text = (vault / _brief(vault, [NEW])["briefing"]).read_text()
    assert "page 9" in dict(calls)["gap-check"]
    assert "Looked for and not found" not in text
    assert ("## Answered elsewhere in the documents\n\n- Acme answered on May 3, 2021 and denied owing anything "
            "([[documents/loan-agreement|Loan agreement]], p. 9).") in text
    assert "1. Ask Bolt Bank." in text


@pytest.mark.parametrize("answer", [
    {"item": 1, "answered": True, "passage": "a", "answer": "Acme answered on June 9, 2021."},   # not on the page
    {"item": 1, "answered": "yes", "passage": "a", "answer": "Acme answered."},
    {"item": True, "answered": True, "passage": "a", "answer": "Acme answered."},
    {"item": 9, "answered": True, "passage": "a", "answer": "Acme answered."},
    "not an object",
    model_client.ModelError("no"),
    model_client.RateLimitError("limit"),
])
def test_a_gap_check_that_fails_leaves_the_briefing_as_written(tmp_path, monkeypatch, answer):
    vault = _vault(tmp_path)
    fulltext.add_document(vault, "Loan agreement.pdf", OLD, [
        {"page": 9, "markdown": "Acme answered the notice on May 3, 2021."}])
    _model(monkeypatch, {"briefing": dict(ANSWER),
                         "gap-check": answer if isinstance(answer, Exception) else {"answers": [answer]}})
    text = (vault / _brief(vault, [NEW])["briefing"]).read_text()
    assert "## Looked for and not found\n\n- Whether Acme answered the notice." in text
    assert "Answered elsewhere" not in text


def _large(tmp_path, monkeypatch, group):
    vault = _vault(tmp_path)
    ext = vault / ".watchdog" / "extracted"
    for sha in (OLD, NEW, THIRD):
        art = json.loads((ext / f"{sha}.json").read_text())
        art["document"]["key_facts"] = [{"fact": f"{sha[0]} said thing {i} " + "word " * 30, "page": i + 1,
                                         "entities": ["acme"]} for i in range(60)]
        (ext / f"{sha}.json").write_text(json.dumps(art))
    monkeypatch.setattr(orchestrate.chunking, "prompt_budget_chars", lambda *a, **k: 20_000)
    calls = _model(monkeypatch, {"briefing": dict(ANSWER), "briefing-group": group})
    return vault, calls


def test_a_large_batch_is_read_in_groups_with_every_fact(tmp_path, monkeypatch):
    vault, calls = _large(tmp_path, monkeypatch, {"notes": ["A note [f:1234]."]})
    text = (vault / _brief(vault, [OLD, NEW, THIRD])["briefing"]).read_text()
    groups = [t for task, t in calls if task == "briefing-group"]
    final = dict(calls)["briefing"]
    assert len(groups) == 3
    assert all(f"{s[0]} said thing 59 " in "".join(groups) for s in (OLD, NEW, THIRD))
    assert "GROUP NOTES:\n" in final and "A note [f:1234]." in final and "said thing" not in final
    assert all(t in final for t in ("Loan agreement", "Default notice", "Menu"))      # still listed
    assert "shortened view" not in text


def test_a_group_that_fails_is_thinned_and_the_briefing_says_so(tmp_path, monkeypatch):
    vault, calls = _large(tmp_path, monkeypatch, model_client.ModelError("no"))
    text = (vault / _brief(vault, [OLD, NEW, THIRD])["briefing"]).read_text()
    assert "said thing 59 " in dict(calls)["briefing"]                   # spread, not only the first pages
    assert "*This briefing was written from a shortened view of the documents" in text


def test_a_rate_limit_while_reading_groups_stops_the_briefing(tmp_path, monkeypatch):
    vault, _calls = _large(tmp_path, monkeypatch, model_client.RateLimitError("limit"))
    out = _brief(vault, [OLD, NEW, THIRD])
    assert "limit" in out["briefing_error"] and "briefing" not in out


def test_the_briefing_says_which_documents_were_hard_to_read(tmp_path, monkeypatch):
    vault = _vault(tmp_path)
    p = vault / ".watchdog" / "extracted" / f"{NEW}.json"
    art = json.loads(p.read_text())
    art["document"]["ocr_unsure_pages"] = [2]
    p.write_text(json.dumps(art))
    _model(monkeypatch, {"briefing": dict(ANSWER)})
    text = (vault / _brief(vault, [NEW])["briefing"]).read_text()
    assert "may have missed things in [[documents/default-notice|Default notice]]" in text


def test_short_refs_are_the_shortest_that_tell_two_facts_apart():
    facts = [{"id": f"fact:1:{'a' * 12}:{h}"} for h in ("abcd000000", "abcd100000", "abce000000", "ffff000000")]
    refs = entity_facts.short_refs(facts)
    assert [refs[f["id"]] for f in facts] == ["f:abcd0", "f:abcd1", "f:abce", "f:ffff"]
    many = [{"id": f"fact:1:{'a' * 12}:{os.urandom(5).hex()}"} for _ in range(20_000)]
    assert len(set(entity_facts.short_refs(many).values())) == len({f["id"] for f in many})


def test_a_briefing_may_run_longer_when_there_is_something_to_compare():
    assert prompts._briefing_length(1, True) == prompts._briefing_length(1) + 100
