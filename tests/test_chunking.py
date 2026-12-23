"""Tests for size-bounded finalizer chunking (#696): the shared packer, and reconciliation's split
of one whole-batch call into several that each fit."""

import asyncio
import json

from watchdog import model_client
from watchdog.pipeline import chunking, orchestrate, prompts, reconcile

from tests.test_write_vault import make_vault


# ── pack ──────────────────────────────────────────────────────────────────────

def test_pack_keeps_order_and_respects_budget():
    chunks = chunking.pack(["aaaa", "bb", "cccc", "d"], budget=6, size=len)
    assert chunks == [["aaaa", "bb"], ["cccc", "d"]]


def test_pack_gives_an_oversized_item_its_own_chunk():
    chunks = chunking.pack(["a", "x" * 50, "b"], budget=10, size=len)
    assert chunks == [["a"], ["x" * 50], ["b"]]


def test_pack_caps_items_per_chunk():
    assert chunking.pack([1, 2, 3, 4, 5], budget=10**6, size=lambda _: 1, max_items=2) == \
        [[1, 2], [3, 4], [5]]


def test_pack_empty():
    assert chunking.pack([], budget=10) == []


def test_prompt_budget_scales_with_context_window(monkeypatch):
    monkeypatch.setattr(model_client, "long_context_input_cap", lambda m, b=None: None)
    monkeypatch.setattr(model_client, "tokenizer_ratio", lambda m, b=None, v=None: 1.0)
    monkeypatch.setattr(model_client, "context_window", lambda m, b=None: 200_000)
    small = chunking.prompt_budget_chars("m")
    monkeypatch.setattr(model_client, "context_window", lambda m, b=None: 1_000_000)
    assert chunking.prompt_budget_chars("m") == 5 * small
    assert small == int(200_000 * chunking._DATA_FRACTION * 4)


def test_prompt_budget_clamped_to_long_context_price_boundary(monkeypatch):
    monkeypatch.setattr(model_client, "context_window", lambda m, b=None: 1_000_000)
    monkeypatch.setattr(model_client, "tokenizer_ratio", lambda m, b=None, v=None: 1.0)
    monkeypatch.setattr(model_client, "long_context_input_cap", lambda m, b=None: 100_000)
    assert chunking.prompt_budget_chars("m") == 400_000


# ── reconcile.chunk_bundle / merge_chunk_results ──────────────────────────────

def _pair(i):
    return {"index": i, "a": {"id": f"a{i}", "name": f"A {i}"}, "b": {"id": f"b{i}", "name": f"B {i}"}}


def _entity(i, claims="c"):
    return {"entity_id": f"e{i}", "name": f"E {i}", "new_facts": "n", "stored_facts": claims}


def test_chunk_bundle_that_fits_is_one_identical_chunk():
    bundle = {"pairs": [_pair(0), _pair(1)], "entities": [_entity(0)], "pairs_dropped": 0}
    chunks = reconcile.chunk_bundle(bundle, budget=10**6)
    assert len(chunks) == 1
    assert chunks[0]["pairs"] == bundle["pairs"]
    assert chunks[0]["entities"] == bundle["entities"]
    assert chunks[0]["pair_index"] == [0, 1]


def test_chunk_bundle_renumbers_pairs_per_chunk_and_maps_back():
    pairs = [_pair(i) for i in range(5)]
    budget = 2 * chunking.json_size(pairs[0]) + 5
    chunks = reconcile.chunk_bundle({"pairs": pairs, "entities": []}, budget)
    assert [c["pair_index"] for c in chunks] == [[0, 1], [2, 3], [4]]
    assert [p["index"] for p in chunks[1]["pairs"]] == [0, 1]
    assert chunks[1]["pairs"][0]["a"]["id"] == "a2"
    # A model answering "pair 1" in chunk 2 means bundle pair 3.
    merged = reconcile.merge_chunk_results(chunks, [
        {"merges": [], "contradictions": [{"x": 1}]},
        {"merges": [{"pair": 1, "same": True, "keep": "a", "reason": "r"}], "contradictions": []},
        {"merges": [{"pair": 7, "same": True, "keep": "b", "reason": "r"}], "contradictions": [{"x": 2}]},
    ])
    assert merged["merges"][0]["pair"] == 3
    assert not isinstance(merged["merges"][1]["pair"], int)   # out of its chunk → apply_merges skips
    assert merged["contradictions"] == [{"x": 1}, {"x": 2}]


def test_chunk_bundle_trims_the_oldest_stored_facts_keeping_the_newest():
    claims = "OLD " * 2000 + "NEWEST CLAIM"
    budget = 1000
    chunks = reconcile.chunk_bundle({"pairs": [], "entities": [_entity(0, claims)]}, budget)
    kept = chunks[0]["entities"][0]
    assert chunking.json_size(kept) <= budget
    assert kept["stored_facts"].startswith(reconcile._TRIMMED)
    assert kept["stored_facts"].endswith("NEWEST CLAIM")
    assert kept["new_facts"] == "n"


# ── content-aware sizing (D394) ───────────────────────────────────────────────

_PROSE = ("The council approved the harbour contract after a long debate about its cost, and the "
          "mayor said the decision would be reviewed once the engineers had reported back. ") * 40


def _fact_id(i: int, j: int) -> str:
    return f"fact:1:{(i * 7919 + j) % 16 ** 12:012x}:{(i * 104729 + j) % 16 ** 10:010x}"


def _dense_side(i: int, s: str) -> dict:
    """One side of an invented candidate pair, as dense as a real one: slugs, fact ids, dates,
    street numbers and postal codes."""
    street = f"{100 + i} Example St NW"
    return {"id": f"{s}{i}-{100 + i}-example-st-nw", "type": "place",
            "name": f"{street}, Port Calder, Northland T1A {i % 10}B{i % 7}", "aliases": [street.upper()],
            "facts": [{"id": _fact_id(i, j), "document": f"Registry search {i}-{j}",
                       "date": f"2026-0{1 + j}-1{i % 10}", "page": j + 1,
                       "fact": f"Lists {street} as the registered office from 2019-08-0{1 + j}."}
                      for j in range(3)]}


def _dense_pairs(n: int) -> list[dict]:
    return [{"index": i, "a": _dense_side(i, "a"), "b": _dense_side(i, "b")} for i in range(n)]


def test_content_estimate_stays_near_chars_over_4_on_prose():
    ratio = chunking.content_est_tokens(_PROSE) / (len(_PROSE) / 4)
    assert 1.0 <= ratio <= 1.25


def test_content_estimate_counts_ids_and_figures_heavier():
    """A bundle of ids, fact ids, dates and addresses tokenizes far worse than prose; a live run's
    reconcile calls came back 40–50% over a chars/4 plan."""
    text = json.dumps(_dense_pairs(20), ensure_ascii=False)
    assert chunking.content_est_tokens(text) / (len(text) / 4) >= 1.35


def test_dense_pairs_are_packed_by_content_under_the_line(monkeypatch):
    """Chunks of dense pairs are cut by their content estimate, so each stays inside the model's
    long-prompt cap by that estimate — which a chars/4 packing, filling the budget by length,
    overshoots by about half."""
    monkeypatch.setattr(model_client, "context_window", lambda m, b=None: 1_000_000)
    monkeypatch.setattr(model_client, "tokenizer_ratio", lambda m, b=None, v=None: 1.0)
    monkeypatch.setattr(model_client, "long_context_input_cap", lambda m, b=None: 9_000)
    budget = chunking.prompt_budget_chars("m")
    chunks = reconcile.chunk_bundle({"pairs": _dense_pairs(120), "entities": []}, budget)
    assert len(chunks) > 2
    for chunk in chunks:
        text = json.dumps(chunk["pairs"], ensure_ascii=False)
        assert chunking.content_est_tokens(text) <= 9_000
        assert len(text) / 4 < 0.75 * 9_000


def test_trim_fits_dense_stored_facts_by_content():
    lines = [f"- [{_fact_id(i, 0)}] p. {i % 9 + 1}, 2019-0{i % 9 + 1}-1{i % 10}: "
             f"{100 + i} Example St NW, T1A {i % 10}B{i % 7}" for i in range(400)]
    claims = "\n".join(lines + ["NEWEST CLAIM"])
    budget = 4000
    chunks = reconcile.chunk_bundle({"pairs": [], "entities": [_entity(0, claims)]}, budget)
    kept = chunks[0]["entities"][0]
    assert chunking.json_size(kept) <= budget
    assert kept["stored_facts"].startswith(reconcile._TRIMMED)
    assert kept["stored_facts"].endswith("NEWEST CLAIM")


# ── _reconcile_pre_commit: several calls, one atomic outcome ─────────────────

def _fake_bundle(n_pairs):
    return {"entities": [], "pairs": [_pair(i) for i in range(n_pairs)], "pairs_dropped": 0}


def test_reconcile_pre_commit_splits_and_applies_merges_once(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    bundle = _fake_bundle(4)
    monkeypatch.setattr(orchestrate.reconcile, "build_bundle", lambda vault, shas: bundle)
    monkeypatch.setattr(orchestrate.chunking, "prompt_budget_chars",
                        lambda *a, **k: 2 * chunking.json_size(_pair(0)) + 5)
    applied = []
    monkeypatch.setattr(orchestrate.reconcile, "apply_merges",
                        lambda vault, shas, parsed, b, warn, **kw:
                        applied.append(parsed) or {"merged": [], "remap": {}, "contradictions": []})
    calls = []

    async def fake(*, task, prompt, schema, model=None, backend=None, max_retries=1, effort=None):
        calls.append(prompt)
        return model_client.ModelResult(
            parsed={"merges": [{"pair": 0, "same": True, "keep": "a", "reason": "r"}], "contradictions": []},
            text="", model="m", backend="b", auth_mode="api-key", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)

    result = asyncio.run(orchestrate._reconcile_pre_commit(vault, ["s"], "haiku", None, None))
    assert result["error"] is None
    assert len(calls) == 2
    assert len(applied) == 1
    assert [m["pair"] for m in applied[0]["merges"]] == [0, 2]


def test_reconcile_pre_commit_failed_chunk_applies_nothing(tmp_path, monkeypatch):
    """A failure in any chunk defers the whole batch — merges from earlier chunks are not applied,
    since committing half-reconciled state is what I7 forbids."""
    vault = make_vault(tmp_path)
    monkeypatch.setattr(orchestrate.reconcile, "build_bundle", lambda vault, shas: _fake_bundle(4))
    monkeypatch.setattr(orchestrate.chunking, "prompt_budget_chars",
                        lambda *a, **k: 2 * chunking.json_size(_pair(0)) + 5)
    applied = []
    monkeypatch.setattr(orchestrate.reconcile, "apply_merges",
                        lambda *a, **k: applied.append(1))
    calls = []

    async def fake(*, task, prompt, schema, model=None, backend=None, max_retries=1, effort=None):
        calls.append(1)
        if len(calls) == 2:
            raise model_client.RateLimitError("limit")
        return model_client.ModelResult(parsed={"merges": [], "contradictions": []}, text="",
                                        model="m", backend="b", auth_mode="api-key", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)

    result = asyncio.run(orchestrate._reconcile_pre_commit(vault, ["s"], "haiku", None, None))
    assert result["error"]
    assert applied == []


# ── entity synthesis: several calls, applied together ────────────────────────

def _post_ingest_with(vault, monkeypatch, n_entities, fail_call=None, peak=None):
    (vault / ".watchdog" / "tmp").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(orchestrate.synthesis_bundle, "build_bundle", lambda vault, shas: {
        "entities": [{"entity_id": f"e{i}", "name": f"E{i}"} for i in range(n_entities)]})
    applied = []

    def fake_apply(res_path, vault, meta=None):
        ids = [s["entity_id"] for s in json.loads(res_path.read_text())["entity_syntheses"]]
        applied.append(ids)
        return {"applied": ids}
    monkeypatch.setattr(orchestrate.synthesis_bundle, "apply_bundle", fake_apply)
    monkeypatch.setattr(orchestrate, "_SYNTHESIS_MAX_ENTITIES", 2)
    calls = []

    async def fake(*, task, prompt, schema, model=None, backend=None, max_retries=1, effort=None):
        parsed = {}
        if task == "entity-synthesis":
            calls.append(task)
            if len(calls) == fail_call:
                raise model_client.ModelError("too long")
            if peak is not None:    # [in flight, most at once]
                peak[0] += 1
                peak[1] = max(peak)
                await asyncio.sleep(0.01)
                peak[0] -= 1
            ents = json.loads(prompt.split("Entities:\n", 1)[1])
            parsed = {"entity_syntheses": [{"entity_id": e["entity_id"], "summary": "s"}
                                           for e in ents]}
        return model_client.ModelResult(parsed=parsed, text="", model="m", backend="b",
                                        auth_mode="api-key", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)
    out = asyncio.run(orchestrate._post_ingest(vault, [], None, "haiku", skip_briefing=True))
    return out, calls, applied


def test_synthesis_splits_by_entity_count_and_applies_once(tmp_path, monkeypatch):
    out, calls, applied = _post_ingest_with(make_vault(tmp_path), monkeypatch, 5)
    assert len(calls) == 3
    assert applied == [["e0", "e1", "e2", "e3", "e4"]]
    assert out["synthesized"] == 5


def test_synthesis_failed_chunk_keeps_the_others(tmp_path, monkeypatch):
    """Synthesis is enrichment: one oversized or failed call costs only its own entities."""
    out, calls, applied = _post_ingest_with(make_vault(tmp_path), monkeypatch, 5, fail_call=2)
    assert len(calls) == 3
    assert applied == [["e0", "e1", "e4"]]
    assert out["error"]


# ── side by side (D438) ──────────────────────────────────────────────────────

def test_side_by_side_keeps_order_and_the_limit():
    in_flight, peak = [0], [0]

    async def call(i, item):
        in_flight[0] += 1
        peak[0] = max(peak[0], in_flight[0])
        await asyncio.sleep(0.01 * (5 - i))     # later items answer first
        in_flight[0] -= 1
        return item * 10

    got = asyncio.run(orchestrate._side_by_side([0, 1, 2, 3, 4], call, 3))
    assert got == [0, 10, 20, 30, 40]
    assert peak[0] == 3


def test_side_by_side_starts_nothing_after_a_failure():
    started = []

    async def call(i, item):
        started.append(i)
        if i == 1:
            raise model_client.RateLimitError("limit")
        return i

    try:
        asyncio.run(orchestrate._side_by_side(list(range(5)), call, 2))
    except model_client.RateLimitError:
        pass
    else:
        raise AssertionError("the failure was not raised")
    assert started == [0, 1]


def test_post_calls_are_fewer_on_a_shared_subscription(monkeypatch):
    monkeypatch.setattr(orchestrate, "_shared_subscription_slots", lambda backend: False)
    assert orchestrate._post_call_limit("claude-api") == orchestrate._POST_CALL_CONCURRENCY
    monkeypatch.setattr(orchestrate, "_shared_subscription_slots", lambda backend: True)
    assert orchestrate._post_call_limit("claude-agent-sdk") == orchestrate.defaults.SUBSCRIPTION_CONCURRENCY


def test_reconcile_round_calls_go_out_together_and_apply_in_order(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    monkeypatch.setattr(orchestrate.reconcile, "build_bundle", lambda vault, shas: _fake_bundle(6))
    monkeypatch.setattr(orchestrate.chunking, "prompt_budget_chars",
                        lambda *a, **k: 2 * chunking.json_size(_pair(0)) + 5)
    applied = []
    monkeypatch.setattr(orchestrate.reconcile, "apply_merges",
                        lambda vault, shas, parsed, b, warn, **kw:
                        applied.append(parsed) or {"merged": [], "remap": {}, "contradictions": []})
    in_flight, peak, n = [0], [0], [0]

    async def fake(*, task, prompt, schema, model=None, backend=None, max_retries=1, effort=None):
        in_flight[0] += 1
        peak[0] = max(peak[0], in_flight[0])
        n[0] += 1
        await asyncio.sleep(0.01 * (4 - n[0]))   # the first call sent answers last
        in_flight[0] -= 1
        return model_client.ModelResult(
            parsed={"merges": [{"pair": 0, "same": True, "keep": "a", "reason": "r"}], "contradictions": []},
            text="", model="m", backend="b", auth_mode="api-key", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)

    result = asyncio.run(orchestrate._reconcile_pre_commit(vault, ["s"], "haiku", None, None))
    assert result["error"] is None
    assert peak[0] == 3
    assert [m["pair"] for m in applied[0]["merges"]] == [0, 2, 4]


def test_synthesis_calls_go_out_together(tmp_path, monkeypatch):
    peak = [0, 0]
    out, calls, applied = _post_ingest_with(make_vault(tmp_path), monkeypatch, 5, peak=peak)
    assert len(calls) == 3 and peak[1] == 3
    assert applied == [["e0", "e1", "e2", "e3", "e4"]]


def test_synthesis_rate_limit_sends_no_more_chunks(tmp_path, monkeypatch):
    """One at a time here, so the chunks after the limit are seen to be skipped, as before D438."""
    monkeypatch.setattr(orchestrate, "_POST_CALL_CONCURRENCY", 1)
    vault = make_vault(tmp_path)
    (vault / ".watchdog" / "tmp").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(orchestrate.synthesis_bundle, "build_bundle", lambda vault, shas: {
        "entities": [{"entity_id": f"e{i}", "name": f"E{i}"} for i in range(5)]})
    monkeypatch.setattr(orchestrate, "_SYNTHESIS_MAX_ENTITIES", 2)
    calls = []

    async def fake(*, task, prompt, schema, model=None, backend=None, max_retries=1, effort=None):
        if task == "entity-synthesis":
            calls.append(task)
            raise model_client.RateLimitError("limit")
        return model_client.ModelResult(parsed={}, text="", model="m", backend="b",
                                        auth_mode="api-key", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)
    out = asyncio.run(orchestrate._post_ingest(vault, [], None, "haiku", skip_briefing=True))
    assert calls == ["entity-synthesis"]
    assert out["synthesized"] == 0 and out["error"]


# ── briefing: input condensed to fit one call ────────────────────────────────

def _results(n, facts=10):
    return [{"sha256": f"s{i}", "filename": f"doc{i}.pdf",
             "document_type": "Affidavit" if i % 2 else "Annual Report",
             "date": f"2020-01-{i % 28 + 1:02d}", "entity_count": 3,
             "new_entities": ["x"], "updated_entities": [],
             "key_facts": [{"fact": f"fact {j} of doc {i} " * 3} for j in range(facts)]}
            for i in range(n)]


def test_briefing_inputs_untouched_when_they_fit():
    results, pads = _results(3), ["pad one", "pad two"]
    assert orchestrate._fit_briefing_inputs(results, pads, 10**7) == (results, pads, None)


def test_briefing_inputs_cap_key_facts_first():
    results = _results(20)
    budget = int(chunking.json_size(_results(20, facts=5)) / 0.75) + 10
    fitted, _, condensed = orchestrate._fit_briefing_inputs(results, [], budget)
    assert all(len(r["key_facts"]) == 5 for r in fitted)
    assert "first 5 key facts" in condensed["level"]
    assert chunking.json_size(fitted) <= budget


def test_briefing_inputs_fall_back_to_a_tally_for_a_huge_batch():
    results = _results(5000, facts=2)
    budget = 20_000
    fitted, pads, condensed = orchestrate._fit_briefing_inputs(results, ["p" * 50_000], budget)
    summary = fitted[0]["batch_summary"]
    assert summary["documents"] == 5000
    assert summary["by_document_type"] == {"Annual Report": 2500, "Affidavit": 2500}
    assert chunking.json_size(fitted) <= budget
    assert pads == []
    assert condensed["documents"] == 5000


def test_briefing_alerts_come_out_of_the_budget_and_are_capped():
    """#697 review: near-dup alerts and contradiction flags were sent unmeasured, so a large
    batch could overflow the call even after its results were condensed."""
    flags = [{"entity": f"Entity {i}", "label": "Date of incorporation"} for i in range(2000)]
    dups = [{"filename": f"doc-{i}.pdf", "similarity": 0.97} for i in range(10)]
    budget = 40_000
    fit_dups, fit_flags, left = orchestrate._fit_briefing_alerts(dups, flags, budget)
    used = chunking.json_size(fit_dups) + chunking.json_size(fit_flags)
    assert used <= budget // 4 + 200
    assert left == budget - used
    assert fit_flags[-1] == {"more_not_shown": 2000 - (len(fit_flags) - 1)}
    assert fit_dups == dups                       # a short list is kept whole


def test_briefing_alerts_drop_a_single_oversized_flag_to_a_count():
    flags = [{"entity": "E", "label": "x" * 20_000}] + [{"entity": "F", "label": "y"}]
    _, fit_flags, _ = orchestrate._fit_briefing_alerts([], flags, 40_000)
    assert fit_flags == [{"more_not_shown": 2}]


def test_briefing_alerts_untouched_when_small():
    flags = [{"entity": "Acme", "label": "x"}]
    assert orchestrate._fit_briefing_alerts([], flags, 40_000)[:2] == ([], flags)


def test_briefing_prompt_tells_the_model_its_view_is_partial():
    p = prompts.build_briefing_prompt(brief=None, results=[], scratchpads=[], neardup_alerts=[],
                                      contradiction_flags=[],
                                      condensed={"level": "no key facts", "documents": 4000})
    assert "4000 documents" in p and "partial view" in p
    plain = prompts.build_briefing_prompt(brief=None, results=[], scratchpads=[], neardup_alerts=[],
                                          contradiction_flags=[])
    assert "partial view" not in plain


def test_briefing_length_follows_the_size_of_the_batch():
    def limit(n):
        p = prompts.build_briefing_prompt(brief=None, results=[], scratchpads=[], neardup_alerts=[],
                                          contradiction_flags=[], documents=n)
        return int(p.split("LENGTH: at most ")[1].split()[0])
    assert [limit(n) for n in (1, 2, 5, 63)] == [200, 250, 350, 350]
