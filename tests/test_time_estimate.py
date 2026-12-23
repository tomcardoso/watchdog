"""The time estimate for adding documents (`pipeline/time_estimate.py`, #842)."""

import json

import pytest

from watchdog.pipeline import time_estimate as te


def _call(task, end, latency, filename=None, model="claude-haiku-5-5", backend="anthropic", **extra):
    return {"task": task, "end_ts": end, "latency_s": latency, "filename": filename, "model": model,
            "backend": backend, **extra}


def _run(docs=4, extract_s=200.0, post_s=100.0, model="claude-haiku-5-5", t0=1000.0):
    """Calls for a run that extracted `docs` documents in `extract_s` seconds of wall time, then
    post-processed for `post_s`."""
    calls = [_call("classify", t0 + 5, 5, f"d{i}.pdf", model=model) for i in range(docs)]
    calls += [_call("extract", t0 + extract_s, extract_s - 5, f"d{i}.pdf", model=model) for i in range(docs)]
    if post_s:
        calls += [_call("reconcile", t0 + extract_s + post_s / 2, post_s / 2, model=model),
                  _call("briefing", t0 + extract_s + post_s, post_s / 2, model=model)]
    return calls


def _write_runs(vault, runs):
    d = vault / ".watchdog" / "registry" / "usage"
    d.mkdir(parents=True)
    for i, calls in enumerate(runs):
        (d / f"usage-2026120{i}T000000Z.json").write_text(json.dumps({"calls": calls}))


def test_a_run_s_timing_is_the_wall_span_of_each_stage_per_document():
    t = te.run_timing(_run(docs=4, extract_s=200, post_s=100))
    assert t["docs"] == 4 and t["extract_s"] == pytest.approx(200) and t["post_s"] == pytest.approx(100)
    assert (t["model"], t["backend"]) == ("claude-haiku-5-5", "anthropic")


def test_no_timing_without_extraction_or_for_a_batch_mode_run():
    assert te.run_timing([_call("reconcile", 10, 5)]) is None
    batch = [_call("extract", 100, 50, "a.pdf", batch_id="b-1")]
    assert te.run_timing(batch) is None


def test_the_estimate_scales_this_investigation_s_pace_by_the_batch(tmp_path):
    _write_runs(tmp_path, [_run(docs=4, extract_s=200, post_s=100), _run(docs=10, extract_s=300, post_s=200)])
    est = te.estimate(tmp_path, 8, "claude-haiku-5-5", "anthropic")
    # Extraction: 50 s and 30 s a document; write-up: 25 s and 20 s a document, never below 100 s.
    assert est["extract"] == pytest.approx((240, 400))
    assert est["post"] == pytest.approx((160, 200))
    assert (est["low_s"], est["high_s"]) == pytest.approx((400, 600))
    assert est["runs"] == 2 and est["source"] == "this investigation"
    assert te.describe(est).startswith("Time: about 6 to 10 minutes for extracting and writing up, judging by 2 earlier runs")


def test_another_model_s_runs_do_not_count_and_the_store_is_the_fallback(tmp_path, monkeypatch):
    from watchdog import telemetry_db
    _write_runs(tmp_path, [_run(model="claude-sonnet-5-6")])
    monkeypatch.setattr(telemetry_db, "enabled", lambda: True)
    monkeypatch.setattr(telemetry_db, "recent_run_calls", lambda m, b, n: [_run(docs=2, extract_s=100, post_s=0)])
    est = te.estimate(tmp_path, 2, "claude-haiku-5-5", "anthropic")
    assert est["source"] == "other investigations" and est["post"] is None
    assert "for extracting, judging by 1 earlier run with this model in your other investigations" in te.describe(est)
    monkeypatch.setattr(telemetry_db, "recent_run_calls", lambda m, b, n: [])
    assert te.estimate(tmp_path, 2, "claude-haiku-5-5", "anthropic") is None
    assert te.describe(None).startswith("Time: no estimate yet.")


def test_the_store_is_left_alone_when_telemetry_is_off(tmp_path, monkeypatch):
    from watchdog import telemetry_db
    monkeypatch.setattr(telemetry_db, "enabled", lambda: False)
    monkeypatch.setattr(telemetry_db, "recent_run_calls", lambda *a: pytest.fail("read the store"))
    assert te.estimate(tmp_path, 3, "claude-haiku-5-5", "anthropic") is None


def test_recent_run_calls_reads_whole_runs_of_the_model_newest_first(tmp_path, monkeypatch):
    from watchdog import config, telemetry_db
    monkeypatch.setattr(config, "HOME", tmp_path / ".watchdog")
    vault = tmp_path / "v"
    for run_id, model in (("r1", "claude-haiku-5-5"), ("r2", "claude-sonnet-5-6"), ("r3", "claude-haiku-5-5")):
        for task in ("extract", "reconcile"):
            telemetry_db.record_call({"task": task, "model": model, "backend": "anthropic", "filename": "a.pdf",
                                      "input_tokens": 1, "output_tokens": 1, "cache_read_tokens": 0,
                                      "cache_write_tokens": 0, "latency_s": 2.0, "end_ts": 10.0},
                                     vault=vault, run_id=run_id, benchmark_arm_id=None,
                                     prompt_hash=None, config_snapshot=None)
    runs = telemetry_db.recent_run_calls("claude-haiku-5-5", "anthropic", 5)
    assert [[c["task"] for c in r] for r in runs] == [["extract", "reconcile"]] * 2
    assert telemetry_db.recent_run_calls("claude-haiku-5-5", "openai", 5) == []
    telemetry_db.close()


def test_rounding_is_coarser_for_longer_times():
    assert te._span(30, 50) == "about 1 minute"
    assert te._span(130, 290) == "about 2 to 5 minutes"
    assert te._span(11 * 60, 23 * 60) == "about 10 to 25 minutes"
    assert te._span(50 * 60, 100 * 60) == "about 50 minutes to 2 hours"
