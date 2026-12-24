"""`story.estimate` and `jobs.writeStory`: the app's "Write the story so far" (D507).

A run rewrites the story by itself. These are for writing it in between, or for the first time in
an investigation made before there was one. The estimate is a read: it builds the prompt the call
would send and prices it, as the contradiction re-check's does.
"""

from __future__ import annotations

from watchdog.gui.api.contradictions import _auth, _model
from watchdog.gui.rpc import RpcError, method
from watchdog.gui.vaultio import require_vault

KIND = "write-story"


@method("story.estimate")
def estimate(vault: str) -> dict:
    from watchdog.auth import billing_summary, run_providers
    from watchdog.defaults import FINALIZER_MODEL
    from watchdog.gui.engine_setup import engine_ready
    from watchdog.ops import sample
    from watchdog.pipeline import history, ingest_setup, orchestrate, story
    v = require_vault(vault)
    in_sample = sample.is_sample_folder(v)
    if in_sample:      # prepared answers (D307): no model, no key, no cost
        backend, model = None, FINALIZER_MODEL
        auth = {"mode": None, "ok": True, "reason": None}
        info = {"model": "sample", "backend": "sample", "effort": None, "label": "sample", "name": "prepared answers"}
    else:
        backend, model, effort = story.writing_stage()
        auth = _auth(backend, v, "the story so far")
        info = _model(backend, model, effort, auth["mode"])
    est = story.est_tokens(v, orchestrate._read_brief(v), model, backend)
    cost = ingest_setup.recheck_cost_estimate(v, est, model, "claude-api" if in_sample else info["backend"])
    if in_sample:
        cost.update(cost_low=0.0, cost_high=0.0, subscription=False, price_multiplier=1.0)
    return {**cost, "model": info, "auth": auth, "sample": in_sample,
            "billing": [] if in_sample else billing_summary(v, run_providers([backend])),
            "busy": history.run_in_progress(v), "engine_ready": engine_ready()}


@method("jobs.writeStory")
def start(vault: str) -> dict:
    from watchdog.gui import jobs
    from watchdog.ops import sample
    from watchdog.pipeline import history, story
    v = require_vault(vault)
    jobs.require_engine(KIND)
    if history.run_in_progress(v):
        raise RpcError(story.BUSY, code="busy")
    if not sample.is_sample_folder(v):
        from watchdog.auth import KeyChoiceError, check_run_keys
        backend, _model_name, _effort = story.writing_stage()
        auth = _auth(backend, v, "the story so far")
        if not auth["ok"]:
            raise RpcError(auth["reason"] or "No way to reach Claude is set up yet.", code="auth_required")
        try:
            check_run_keys(v, [backend])
        except KeyChoiceError as e:      # the investigation's chosen key isn't here (D290)
            raise RpcError(str(e), code="key_missing") from None
    return jobs.MANAGER.start(v, KIND, {}, "Write the story so far", KIND).to_dict()
