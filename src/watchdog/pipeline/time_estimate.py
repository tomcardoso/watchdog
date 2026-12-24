"""How long extracting and writing up a batch may take, from this computer's earlier runs (#842).

Each processing run's model calls carry when they ended and how long they took, in the
investigation's usage files and in the telemetry store (D50, D405). The wall-clock time a stage
took is the span of its calls (`usage.wall_span`), which already reflects how many ran at once.
Divided by the documents the run extracted, that is a pace per document; the estimate for a new
batch is that pace, lowest and highest over the last few comparable runs, times its documents.

Comparable means the same extractor model on the same backend, since both the model and the
number of documents at once (higher on an API key than on a subscription) set the pace. This
investigation's own runs come first; with none, the reporter's other investigations, through the
telemetry store. With neither there is no estimate: a figure for another model or another
computer would be a guess, and the time is recorded from the next run on.

Post-processing grows with the investigation as well as the batch, so its per-document pace is
the rougher of the two, and its low end is never below the shortest write-up seen, since some of
it (the briefing, the timeline) takes about as long for one document as for ten. Local work
between model calls (folding, committing, writing notes) is not in the calls' span, so both
figures run a little low. Batch-mode extraction (D52) is left out: its time is the provider's.
"""

from __future__ import annotations

import json
from pathlib import Path

from watchdog import usage
from watchdog.pipeline.json_io import _read_json

# How many comparable runs the pace is taken from: enough for a range, recent enough to reflect
# the computer and settings now. Judgement.
MAX_RUNS = 5

_EXTRACT_STAGES = ("classifier", "extractor")
_DOC_TASKS = ("extract", "extract-section")


def run_timing(calls: list[dict]) -> dict | None:
    """One run's ``{"docs", "extract_s", "post_s", "model", "backend"}``: the documents it
    extracted, the wall-clock seconds of classifying and extracting them, and of post-processing
    (None when it did not post-process). None when it extracted nothing, or extracted in batch
    mode, or its calls carry no times."""
    calls = [c for c in calls if isinstance(c, dict)]
    ext = [c for c in calls if usage.STAGE.get(c.get("task")) in _EXTRACT_STAGES]
    docs = {c.get("filename") for c in ext if c.get("task") in _DOC_TASKS and c.get("filename")}
    if not docs or any(c.get("batch_id") for c in ext):
        return None
    extract_s = usage.wall_span(ext)
    if not extract_s or extract_s <= 0:
        return None
    post = [c for c in calls if usage.STAGE.get(c.get("task")) == "finalizer"]
    post_s = usage.wall_span(post) if post else None
    first = next(c for c in ext if c.get("task") in _DOC_TASKS)
    return {"docs": len(docs), "extract_s": extract_s, "post_s": post_s if post_s and post_s > 0 else None,
            "model": first.get("model"), "backend": first.get("backend")}


def _own_runs(vault: Path) -> list[dict]:
    from watchdog.pipeline import orchestrate
    runs = []
    for uf in reversed(orchestrate.usage_files(vault)):
        try:
            t = run_timing(_read_json(uf).get("calls") or [])
        except (OSError, json.JSONDecodeError, AttributeError):
            continue
        if t:
            runs.append(t)
    return runs


def _comparable(runs: list[dict], model: str | None, backend: str | None) -> list[dict]:
    return [r for r in runs if r["model"] == model and (backend is None or r["backend"] == backend)][:MAX_RUNS]


def estimate(vault: Path, docs: int, model: str | None, backend: str | None) -> dict | None:
    """``{"low_s", "high_s", "extract": (low, high), "post": (low, high) | None, "runs",
    "source"}`` for a batch of `docs` documents extracted with `model` on `backend`, or None
    when no comparable run has been timed. `source` is "this investigation" or "other
    investigations"; `post` is None when none of the runs post-processed."""
    if docs <= 0:
        return None
    runs, source = _comparable(_own_runs(vault), model, backend), "this investigation"
    if not runs:
        from watchdog import telemetry_db
        if not telemetry_db.enabled():
            return None
        runs = [t for t in (run_timing(c) for c in telemetry_db.recent_run_calls(model, backend, MAX_RUNS)) if t]
        runs, source = _comparable(runs, model, backend), "other investigations"
    if not runs:
        return None
    ext = [r["extract_s"] / r["docs"] * docs for r in runs]
    posts = [r for r in runs if r["post_s"]]
    post = None
    if posts:
        scaled = [r["post_s"] / r["docs"] * docs for r in posts]
        floor = min(r["post_s"] for r in posts)
        post = (max(min(scaled), floor), max(max(scaled), floor))
    low = min(ext) + (post[0] if post else 0)
    high = max(ext) + (post[1] if post else 0)
    return {"low_s": low, "high_s": high, "extract": (min(ext), max(ext)), "post": post,
            "runs": len(runs), "source": source}


def _minutes(s: float, up: bool) -> int:
    import math
    m = s / 60
    if m < 10:
        return max(1, math.ceil(m) if up else math.floor(m) or 1)
    step = 5 if m < 60 else 30
    return int((math.ceil if up else math.floor)(m / step) * step) or step


def span(low: float, high: float) -> str:
    """A range of seconds in words: "about 5 to 9 minutes"."""
    lo, hi = _minutes(low, False), _minutes(high, True)
    if hi <= lo:
        hi = lo
    def fmt(m: int) -> str:
        if m < 60:
            return f"{m} minute{'s' if m != 1 else ''}"
        h = m / 60
        return f"{h:g} hour{'s' if h != 1 else ''}"
    if lo == hi:
        return f"about {fmt(lo)}"
    if hi < 60:
        return f"about {lo} to {hi} minutes"
    return f"about {fmt(lo)} to {fmt(hi)}"


def describe(est: dict | None) -> str:
    """The estimate as one plain sentence for the Add documents estimate."""
    if not est:
        return ("Time: no estimate yet. Watchdog times each run on this computer and estimates "
                "from the next one with this model.")
    runs = f"{est['runs']} earlier run{'s' if est['runs'] != 1 else ''}"
    where = "in this investigation" if est["source"] == "this investigation" else "in your other investigations"
    what = "extracting and writing up" if est["post"] else "extracting"
    return (f"Time: {span(est['low_s'], est['high_s'])} for {what}, judging by {runs} with this "
            f"model {where} on this computer. Writing up takes longer as the investigation grows.")
