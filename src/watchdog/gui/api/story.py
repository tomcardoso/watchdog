"""What the app writes when the reporter asks: the story so far (`story.estimate`,
`jobs.writeStory`, D507) and one entity's summary (`entity.summaryEstimate`, `jobs.writeSummary`,
D508).

A run writes both by itself where they matter. An estimate is a read: it builds the prompt the call
would send and prices it, as the contradiction re-check's does.
"""

from __future__ import annotations

from pathlib import Path

from watchdog.gui.api.contradictions import _auth, _model
from watchdog.gui.rpc import RpcError, method
from watchdog.gui.vaultio import require_vault

STORY = "the story so far"
SUMMARY = "the summary"


def _estimate(v: Path, what: str, tokens) -> dict:
    """What `tokens(model, backend)` (chars/4) would cost on the finishing step's writing model,
    with everything that could stop the call."""
    from watchdog.auth import billing_summary, run_providers
    from watchdog.defaults import FINALIZER_MODEL
    from watchdog.gui.engine_setup import engine_ready
    from watchdog.ops import sample
    from watchdog.pipeline import history, ingest_setup, on_request
    in_sample = sample.is_sample_folder(v)
    if in_sample:      # prepared answers (D307): no model, no key, no cost
        backend, model = None, FINALIZER_MODEL
        auth = {"mode": None, "ok": True, "reason": None}
        info = {"model": "sample", "backend": "sample", "effort": None, "label": "sample", "name": "prepared answers"}
    else:
        backend, model, effort = on_request.writing_stage()
        auth = _auth(backend, v, what)
        info = _model(backend, model, effort, auth["mode"])
    cost = ingest_setup.recheck_cost_estimate(v, tokens(model, backend), model,
                                              "claude-api" if in_sample else info["backend"])
    if in_sample:
        cost.update(cost_low=0.0, cost_high=0.0, subscription=False, price_multiplier=1.0)
    return {**cost, "model": info, "auth": auth, "sample": in_sample,
            "billing": [] if in_sample else billing_summary(v, run_providers([backend])),
            "busy": history.run_in_progress(v), "engine_ready": engine_ready()}


def _start(v: Path, kind: str, params: dict, title: str, what: str, busy: str) -> dict:
    from watchdog.gui import jobs
    from watchdog.ops import sample
    from watchdog.pipeline import history, on_request
    jobs.require_engine(kind)
    if history.run_in_progress(v):
        raise RpcError(busy, code="busy")
    if not sample.is_sample_folder(v):
        from watchdog.auth import KeyChoiceError, check_run_keys
        backend, _model_name, _effort = on_request.writing_stage()
        auth = _auth(backend, v, what)
        if not auth["ok"]:
            raise RpcError(auth["reason"] or "No way to reach Claude is set up yet.", code="auth_required")
        try:
            check_run_keys(v, [backend])
        except KeyChoiceError as e:      # the investigation's chosen key isn't here (D290)
            raise RpcError(str(e), code="key_missing") from None
    return jobs.MANAGER.start(v, kind, params, title, kind).to_dict()


@method("story.estimate")
def story_estimate(vault: str) -> dict:
    from watchdog.pipeline import orchestrate, story
    v = require_vault(vault)
    return _estimate(v, STORY, lambda model, backend: story.est_tokens(v, orchestrate._read_brief(v), model, backend))


@method("jobs.writeStory")
def write_story(vault: str) -> dict:
    from watchdog.pipeline import story
    return _start(require_vault(vault), "write-story", {}, "Write the story so far", STORY, story.BUSY)


def _entity(v: Path, eid) -> dict:
    from watchdog.pipeline import entity_facts
    entry = entity_facts.FactIndex(v).entities.get(eid) if isinstance(eid, str) else None
    if not isinstance(entry, dict):
        raise RpcError("That entity is no longer in this investigation.", code="not_found")
    return entry


@method("entity.summaryEstimate")
def summary_estimate(vault: str, id: str) -> dict:
    from watchdog.gui import demo_story
    from watchdog.ops import sample
    from watchdog.pipeline import synthesis_bundle
    v = require_vault(vault)
    entry = _entity(v, id)
    if sample.is_sample_folder(v) and id not in demo_story.SYNTHESIS:
        raise RpcError("The sample investigation's answers were prepared in advance, and there is none for "
                       f"{entry.get('name') or id}. In your own investigations you can ask for any summary.",
                       code="sample")
    return _estimate(v, SUMMARY, lambda _model_name, _backend: synthesis_bundle.est_tokens(v, id))


@method("jobs.writeSummary")
def write_summary(vault: str, id: str) -> dict:
    from watchdog.pipeline import synthesis_bundle
    v = require_vault(vault)
    entry = _entity(v, id)
    return _start(v, "write-summary", {"id": id}, f"Summarize {entry.get('name') or id}", SUMMARY,
                  synthesis_bundle.BUSY)
