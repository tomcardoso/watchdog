"""`ingest.*` — what a pipeline run would do, before it starts: the public-records warning's
count, which model runs each stage, whether auth is in place, and the cost estimate.

The values come from the run's own resolvers (`ops.ingest.resolve_plan`, `_auto_approve_verdict`,
`ingest_setup.cost_estimate`, …), so the app can never show a plan that a run would not follow.
Nothing here takes a lock or writes.
"""

from __future__ import annotations

from dataclasses import fields, replace

from watchdog.gui.rpc import RpcError, method
from watchdog.gui.vaultio import require_vault, strip_ansi
from watchdog.ops.ingest import FINALIZER_STAGES, Plan, RunOptions, resolve_plan

# The `RunOptions` fields a form may set (`RunOptions` in gui/src/shared/api.ts).
_OPTION_KEYS = (
    "extractor_model", "classifier_model", "finalizer_model", "finalizer_writing_model",
    "finalizer_housekeeping_model",
    "extractor_effort", "classifier_effort", "finalizer_effort", "concurrency", "classify_pages",
    "skill", "limit", "verify", "force", "wait", "skip_briefing", "reextract",
)


def run_options(options: dict | None) -> RunOptions:
    """The `RunOptions` a form's options object stands for. An unset (or null) option is unset,
    so the setting wins."""
    opts = options or {}
    if not isinstance(opts, dict):
        raise RpcError("options must be an object", code="bad_params")
    known = {f.name for f in fields(RunOptions)}
    values = {k: opts[k] for k in _OPTION_KEYS
              if k in known and opts.get(k) is not None and opts.get(k) != ""}
    if "limit" in values:
        try:
            values["limit"] = int(values["limit"])
        except (TypeError, ValueError):
            raise RpcError("The limit must be a whole number.", code="bad_params")
    values["force"] = bool(values.get("force"))
    if "reextract" in values:
        shas = values["reextract"]
        if not isinstance(shas, list) or not all(isinstance(x, str) and x for x in shas):
            raise RpcError("reextract must be a list of document ids.", code="bad_params")
        values["reextract"] = shas or None
    return RunOptions(**values)


def _queue(vault, opts: RunOptions) -> tuple[list, list]:
    """`(queue_files, to_send)` as a run counts them: the queue after the limit, then what is
    neither staged nor committed (everything, when re-extracting). Retry extraction (D367)
    counts just the documents it names, from their kept text."""
    from watchdog.pipeline.ingest_setup import (limit_queue, needs_extraction, not_in_batch,
                                                reextract_queue, scan_queue)
    if opts.reextract:
        files = reextract_queue(vault, opts.reextract)
        return files, files
    queue_files = limit_queue(vault, not_in_batch(vault, scan_queue(vault)), opts.limit, force=opts.force)
    return queue_files, (queue_files if opts.force else needs_extraction(vault, queue_files))


def _auth(plan: Plan, vault=None) -> dict:
    """Claude auth is only needed when some stage is routed to it (as a run checks). Anything that
    would bill it another way than chosen stops the run here, before it starts (D408)."""
    from watchdog.auth import billing_problem, resolve_auth
    from watchdog.model_client import CLAUDE_BACKENDS
    if not any(b is None or b in CLAUDE_BACKENDS for b in plan.backends):
        return {"mode": None, "ok": True, "reason": None}
    a = resolve_auth()
    mode = a.get("mode")
    if mode == "none":
        return {"mode": mode, "ok": False, "reason": a.get("reason")}
    problem = billing_problem(mode, vault)
    return {"mode": mode, "ok": problem is None, "reason": problem}


def _billing(vault, backends) -> list[dict]:
    """Which labelled key will pay for each provider the run uses, and whether one the
    investigation chose is missing from this computer (#690, D290). Never the key itself."""
    from watchdog.auth import billing_summary, run_providers
    return billing_summary(vault, run_providers(backends))


def _label(backend: str | None, model: str) -> str:
    return f"{backend}:{model}" if backend else model


def _model_rows(plan: Plan, auth_mode: str | None) -> list[dict]:

    def effective(backend):
        # A bare Claude tier is routed by auth mode — say which backend that really is.
        if backend:
            return backend
        return {"subscription": "claude-agent-sdk", "api-key": "claude-api"}.get(auth_mode or "")

    def row(stage, backend, model, effort):
        return {"stage": stage, "backend": effective(backend), "model": model, "effort": effort,
                "label": _label(backend, model)}

    rows = [row("classifier", *plan.classify, plan.classify_effort),
            row("extractor", *plan.extract, plan.extract_effort),
            row("finalizer", *plan.post, plan.post_effort)]
    for stage in FINALIZER_STAGES:
        b = plan.overrides.get(f"{stage}_backend", plan.post[0])
        m = plan.overrides.get(f"{stage}_model", plan.post[1])
        if (b, m) != plan.post:
            rows.append(row(f"finalizer:{stage}", b, m, plan.post_effort))
    return rows


@method("ingest.preflight")
def preflight(vault: str, options: dict | None = None) -> dict:
    from watchdog.vault import count_awaiting_post, count_failed, count_incoming, count_queued
    from watchdog.ops.ingest import (_auto_approve_on, _auto_approve_verdict, _public_records_warning,
                                     local_only_note)
    from watchdog.pipeline import batch_extract, orchestrate

    from watchdog.ops import sample
    v = require_vault(vault)
    if sample.is_sample_folder(v):
        return _sample_preflight(v, run_options(options))
    opts = run_options(options)
    plan = resolve_plan(opts)
    _queue_files, to_send = _queue(v, opts)
    auth = _auth(plan, v)

    enabled = _auto_approve_on(plan.config)
    approve, blocker = False, None
    if enabled and to_send:
        gate = _auto_approve_verdict(auth_mode=auth["mode"], stages=plan.backends, vault=v)
        approve, blocker = bool(gate.get("approve")), gate.get("blocker")

    # Every stage on a model server on this computer: no acknowledgement, one plain line (D306).
    # The run decides again for itself at the gate; this only tells the app what it will do.
    local_only = local_only_note(plan.backends)
    warning = strip_ansi(_public_records_warning(len(to_send), plan.backends)).strip("\n")
    warning = "\n".join(ln[2:] if ln.startswith("  ") else ln for ln in warning.splitlines())
    return {
        "documents_to_send": len(to_send),
        "incoming": count_incoming(v),
        "queued": count_queued(v),
        "staged": count_awaiting_post(v),
        "failed": count_failed(v),
        # Documents a submitted batch holds: a run collects them, and sends none of them (D447).
        "in_batch": len(batch_extract.held_shas(v)),
        "pending_finalization": (orchestrate.pending_finalization(v)
                                 if orchestrate.has_pending_finalization(v) else None),
        "auth": auth,
        "billing": _billing(v, plan.backends),
        "models": _model_rows(plan, auth["mode"]),
        "auto_approve": {"enabled": enabled, "approve": approve, "blocker": blocker},
        "warning_text": warning,
        "ack_required": local_only is None,
        "ack_note": local_only,
        "sample": None,
        "spending_limit": _spending(v),
        "language_questions": _language_questions(v, to_send),
    }


def _language_questions(v, to_send: list) -> list[dict]:
    """Documents about to be sent that are partly in another language (D383), with the names of
    their languages, for the question the app asks before processing."""
    from watchdog.pipeline.language import name
    from watchdog.pipeline.preprocess_batch import language_questions
    out = language_questions(v, [q["sha256"] for q in to_send])
    for q in out:
        q["names"] = {code: name(code) for code in q["pages"]}
    return out


# The Add documents form's model and effort fields, by the `Plan` value each one sets.
_MODEL_FIELDS = {
    "extractor_model": lambda p: p.extract,
    "classifier_model": lambda p: p.classify,
    "finalizer_model": lambda p: p.post,
    **{f"finalizer_{g}_model": (lambda g: lambda p: (p.overrides[f"{g}_backend"],
                                                     p.overrides[f"{g}_model"]))(g)
       for g in FINALIZER_STAGES},
}
_EFFORT_FIELDS = {
    "extractor_effort": lambda p: p.extract_effort,
    "classifier_effort": lambda p: p.classify_effort,
    "finalizer_effort": lambda p: p.post_effort,
}


@method("ingest.configured")
def configured(options: dict | None = None) -> dict:
    """What each model and effort field of the run form stands for when left on "use the
    configured …": the plan resolved from the settings and the form's other fields, without that
    field. An effort default depends on the model it runs on, and the finishing step's writing and
    housekeeping fall back to the finishing step's model, so the answer can move with the others.
    A model is its display name; an effort is its level, or "default" when none is sent (the
    model's own default). A field whose setting cannot be resolved is null; the run reports why."""
    from watchdog import config as config_mod
    from watchdog.model_catalog import display_name, resolve_model_id
    opts = run_options(options)
    cfg = config_mod.load()

    def plan_without(name):
        try:
            return resolve_plan(replace(opts, **{name: None}), cfg)
        except SystemExit:
            return None

    models = {}
    for name, pick in _MODEL_FIELDS.items():
        plan = plan_without(name)
        models[name] = display_name(resolve_model_id(pick(plan)[1])) if plan else None
    efforts = {}
    for name, pick in _EFFORT_FIELDS.items():
        plan = plan_without(name)
        efforts[name] = (pick(plan) or "default") if plan else None
    return {"models": models, "efforts": efforts}


def _spending(v) -> dict | None:
    """The investigation's spending limit and what is left under it (D324), or None without one.
    `warning` is set once it is reached: the run would stop before sending anything."""
    from watchdog import spend
    st = spend.status(v)
    if st["limit_usd"] is None:
        return None
    return {**st, "warning": spend.estimate_warning(st, None)}


def _sample_preflight(v, opts: RunOptions) -> dict:
    """The preflight in the sample investigation (D307): the run answers from prepared answers,
    so no auth, key, model or acknowledgement, and it names any queued file that would be refused."""
    from watchdog.ops import sample
    from watchdog.ops.ingest import _sample_opts
    from watchdog.pipeline import orchestrate
    from watchdog.vault import count_awaiting_post, count_failed, count_incoming, count_queued
    _queue_files, to_send = _queue(v, _sample_opts(opts))
    return {
        "documents_to_send": len(to_send),
        "incoming": count_incoming(v), "queued": count_queued(v), "staged": count_awaiting_post(v),
        "failed": count_failed(v),
        "pending_finalization": (orchestrate.pending_finalization(v)
                                 if orchestrate.has_pending_finalization(v) else None),
        "auth": {"mode": None, "ok": True, "reason": None},
        "billing": [],
        "models": [],
        "auto_approve": {"enabled": False, "approve": False, "blocker": None},
        "warning_text": "",
        "ack_required": False,
        "ack_note": sample.NOTE,
        "sample": {"unprepared": sample.unprepared(v, to_send), "refusal": sample.REFUSAL},
        "spending_limit": None,
        "language_questions": [],
    }


def _all_models_rows(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        rate = r.get("price_multiplier", 1.0)
        note = None
        if rate > 1:
            note = "peak rate — this model is cheaper outside peak hours"
        elif rate < 1:
            note = "off-peak rate — this model costs more during peak hours"
        out.append({"label": r["name"], "provider": r["provider"], "cost_usd": r["cost"], "note": note})
    return out


@method("ingest.estimate")
def estimate(vault: str, stage: str, all_models: bool = False, options: dict | None = None) -> dict:
    from watchdog.auth import resolve_auth
    from watchdog.ops.ingest import (
        _effective_extract_backend, _format_all_models_estimate, _format_cost_estimate,
        _format_finalize_estimate, _quarantine_notice,
    )
    from watchdog.pipeline import ingest_setup, orchestrate
    from watchdog.vault import count_failed

    from watchdog.ops import sample
    if stage not in ("dig", "bark"):
        raise RpcError("stage must be “dig” or “bark”.", code="bad_params")
    v = require_vault(vault)
    if sample.is_sample_folder(v):
        # Prepared answers (D307): nothing to price, whatever model the options name.
        return {"text": "Estimated cost: $0.00. " + sample.NOTE, "estimate": None, "all_models": None}
    opts = run_options(options)
    plan = resolve_plan(opts)

    timing = None
    if stage == "dig":
        backend = plan.extract[0]
        queue_files, _ = _queue(v, opts)
        if not queue_files:
            failed = count_failed(v)
            text = (strip_ansi(_quarantine_notice(failed)).strip() + " Nothing else is queued."
                    if failed else "The queue is empty — nothing to estimate.")
            return {"text": text, "estimate": None, "all_models": None}
        mode = resolve_auth()["mode"] if backend is None else None
        post_mode = resolve_auth()["mode"] if plan.post[0] is None else None
        est = ingest_setup.run_cost_estimate(
            v, queue_files, _effective_extract_backend(backend, mode), model=plan.extract[1],
            post_backend=_effective_extract_backend(plan.post[0], post_mode), post_model=plan.post[1])
        text = strip_ansi(_format_cost_estimate(est)).strip()
        # How long it may take, from this computer's earlier runs with the same model (#842).
        from watchdog import model_client
        from watchdog.pipeline import time_estimate
        timing = time_estimate.estimate(
            v, len(queue_files), model_client.resolve_model_id(plan.extract[1] or model_client.DEFAULT_TIER),
            _effective_extract_backend(backend, mode))
        text += "\n  " + time_estimate.describe(timing)
        if timing:
            timing = {**timing, "span": time_estimate.span(timing["low_s"], timing["high_s"])}

        def rows_fn(vault, est_tokens):
            return ingest_setup.cost_estimate_all_models(vault, est_tokens, queue_files=queue_files)
    else:
        backend = plan.post[0]
        if not orchestrate.has_pending_finalization(v):
            return {"text": "Nothing to finish — run processing first.", "estimate": None,
                    "all_models": None}
        mode = resolve_auth()["mode"] if backend is None else None
        est = ingest_setup.finalize_cost_estimate(v, _effective_extract_backend(backend, mode),
                                                  model=plan.post[1])
        text = strip_ansi(_format_finalize_estimate(est)).strip()
        rows_fn = ingest_setup.finalize_cost_estimate_all_models

    rows = None
    if all_models:
        rows = rows_fn(v, est["est_tokens"])
        text += "\n\n" + strip_ansi(_format_all_models_estimate(rows)).strip()
    # A warning only, never a reason to skip or stop at the public-records pause (D324): the
    # run itself stops on recorded spend, not on this estimate.
    from watchdog import spend
    return {"text": text, "estimate": est, "time": timing if stage == "dig" else None,
            "all_models": _all_models_rows(rows) if rows is not None else None,
            "spending_warning": spend.estimate_warning(spend.status(v), est.get("cost_high"))}
