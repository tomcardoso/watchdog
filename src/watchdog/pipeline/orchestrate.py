"""The run orchestrator: extraction (`run`) and post-processing (`finalize`).

Python drives the loop and calls the model (`model_client.acomplete_json`, through `_call_model`)
only for judgement: classification, extraction, and the finishing calls (reconciliation,
housekeeping chores, synthesis, timeline, briefing). Everything mechanical is deterministic code:
`preflight.run`, `postflight.run` (validates and stages an extraction; it never writes the vault)
and `write_vault.run` in the commit pass.

Documents are extracted concurrently, bounded by a semaphore, and touch no committed state. Every
vault write happens in `finalize`'s serial commit pass (`_commit_pending`, I7), after the
exact-name fold (`_batch_exact_fold`) and the pre-commit reconciliation have settled entity ids.
"""

import asyncio
import contextlib
from dataclasses import dataclass, field
import datetime
import hashlib
import json
import re
import signal
import sys
import time
from pathlib import Path

from watchdog import defaults, model_client, progress, skills_catalog, telemetry_db
from watchdog.pipeline import (
    abort, batch_extract, chunking, harvest, merge, placeholders, preflight, postflight, prompts,
    reconcile, requests, schemas, section, sidecar, synthesis_bundle, timeline, verify, watchlist,
)
from watchdog.pipeline.json_io import _read_json, _read_json_or, write_text_atomic
from watchdog.pipeline.write_vault import _doc_slug
from watchdog import config as user_config
from watchdog.vault_paths import processing_log

DEFAULT_CONCURRENCY = defaults.EXTRACT_CONCURRENCY

# Admission control (D185): a new document is held back when it would push the run's recent
# tokens/min over the known budget, instead of only reacting to a 429. `_ADMISSION_SAFETY_MARGIN`
# leaves room for estimate error and calls not yet recorded. `_ADMISSION_MAX_WAIT_S` force-admits a
# document that has waited too long, so a fully reserved run can't stall.
_ADMISSION_SAFETY_MARGIN = 0.85
_ADMISSION_POLL_INTERVAL_S = 0.25
_ADMISSION_MAX_WAIT_S = 300.0

# Every call a standalone post-processing (`bark`) makes has one of these task names;
# `ingest_setup.finalize_cost_estimate` uses this to find finalize-only usage files.
FINALIZE_TASKS = {"reconcile", "entity-synthesis", "timeline-dedup", "timeline-precision", "briefing",
                  "briefing-group", "gap-check", "story",
                  "relationship-labels", "date-resolve", "role-targets",
                  "fact-tags", "request-sources", "review-worth", "review-shortlist"}


@dataclass
class _RunState:
    """State for the one run (`run()` or a standalone `finalize()`) this process is executing —
    one run per process, behind the vault's run lock. Reset by `_begin_usage_run`/`_end_usage_run`
    and by `run()` itself."""
    # The run's progress lines during extraction (#151); None outside it, so `_say`
    # falls back to plain printing.
    board: "progress.Lines | None" = None
    # Per-call token/cost records (A2), one per model call; None outside a run, so helpers tested
    # directly don't need one.
    usage: "list[dict] | None" = None
    # The run's `usage-<ts>.partial.jsonl` (#407): each record is appended as it completes, so a
    # crash still leaves it on disk. None whenever `usage` is.
    usage_partial_path: "Path | None" = None
    # The run's id in the global telemetry store (#611) — the same `<ts>` as the usage file.
    run_id: "str | None" = None
    # Tags for the run's telemetry rows (#611): the benchmark arm, if any, and the model/effort
    # knobs the run was called with.
    benchmark_arm_id: "str | None" = None
    config_snapshot: "dict | None" = None
    # Whether the run writes to the global telemetry store (the `telemetry` configure key).
    telemetry_on: bool = False
    # The label of the key a batch run submits or collects with (#690): batch-collected items are
    # recorded without a ModelResult to carry it.
    batch_key_label: "str | None" = None
    # Admission control's in-flight reservations (#563): sha -> estimated tokens of the next call of
    # a document admitted but not finished. Made by `_admit` as it admits, so a document in the same
    # burst sees the ones before it and never one still waiting (D449). Released in `_guarded`'s
    # `finally`.
    admission_reserved: "dict[str, int]" = field(default_factory=dict)
    # The investigation the run records spend for, and the spend already recorded before this
    # run began, keyed by the reset time it was counted from (D324). None outside a run.
    vault: "Path | None" = None
    spend_baseline: "tuple[str | None, float] | None" = None
    # The estimate this run was started on (D404), kept with its usage; None when it had none.
    estimate: "dict | None" = None
    # Saving each call's reasoning (D368): on for the run when the `save_reasoning` setting is on
    # or a benchmark arm is running; `reasoning_seq` numbers the run's reasoning files.
    save_reasoning: bool = False
    reasoning_seq: int = 0
    # A call slot for each section a sectioned document runs beyond the one slot it already holds
    # (D429): `run()` sets it to take one of the run's `concurrency` slots, and on a subscription
    # one of this computer's shared slots too. None outside a run: those sections then run
    # one at a time.
    section_slot: "object | None" = None
    # Set when a rate limit or an outage stops the run: a document under way finishes the call it
    # is on and stops at its next checkpoint (`_check_spend`, D448).
    halted: bool = False


_run = _RunState()



class SpendingLimitReached(Exception):
    """The investigation's recorded spend has reached its spending limit (D324). Raised at a
    checkpoint before a model call, never mid-call; the run stops the way a rate limit stops it."""


class RunHalted(SpendingLimitReached):
    """A rate limit or an outage stopped the run while this document was under way (D448). Raised
    at the spending limit's checkpoints and handled the same way: the queue file and the finished
    sections' checkpoints stay, and nothing new is sent."""


def _spending_stop() -> str | None:
    """The stop message when this run's investigation has a spending limit and the spend recorded
    since its last reset, this run's calls included, has reached it; None otherwise (no run, no
    limit, or under it). Recorded cost only, never an estimate (D263, D324). The limit is read
    afresh at every check, so raising or resetting it on the Overview applies to a running run."""
    vault = _run.vault
    if vault is None:
        return None
    key_msg = _key_limit_stop()
    if key_msg:
        return key_msg
    from watchdog import spend
    lim = spend.limit(vault)
    if lim["usd"] is None:
        return None
    # Earlier runs' files don't change while this one holds the processing lock, so they are
    # summed once (per reset time); this run's own records are added from memory, not its
    # partial file, which holds the same records.
    if _run.spend_baseline is None or _run.spend_baseline[0] != lim["reset_at"]:
        _run.spend_baseline = (lim["reset_at"],
                               spend.recorded(vault, lim["reset_at"], include_partial=False))
    since = spend._parse_ts(lim["reset_at"])
    spent = _run.spend_baseline[1] + spend.sum_records(_run.usage or [], since)
    if spent >= lim["usd"]:
        return spend.stop_message(spent, lim["usd"])
    return None


def _key_limit_stop() -> str | None:
    """The stop message when a stored key this run has paid with has reached its own limit
    (D347). Keys are known from the run's own records, so the first call on a key is checked by
    the run's start (`ops.ingest`), and every later checkpoint here."""
    from watchdog import key_spend
    seen = {(model_client.provider_for_backend(r.get("backend")), r.get("key_label"))
            for r in (_run.usage or []) if r.get("key_label") and r.get("auth_mode") != "subscription"}
    for provider, label in sorted(seen, key=lambda pl: (pl[0], pl[1] or "")):
        key = key_spend.ref_for_label(provider, label)
        msg = key_spend.stop_message(provider, label, key) if key else None
        if msg:
            return msg
    return None


def _check_spend() -> None:
    """Raise `SpendingLimitReached` at a checkpoint when `_spending_stop` says so, or `RunHalted`
    when the run is already stopping."""
    if _run.halted:
        raise RunHalted("the run is stopping")
    msg = _spending_stop()
    if msg:
        raise SpendingLimitReached(msg)


def _say(msg: str) -> None:
    """Print a progress line, through the run's progress lines when they are open."""
    line = f"  {msg}"
    if _run.board is not None:
        _run.board.note(line)
    else:
        print(line, flush=True)


def _progress_line(sha: str, line: str) -> None:
    """Print a document's current step, as one line of the run's output."""
    if _run.board is not None:
        _run.board.update(sha, f"  {line}")
    else:
        _say(line)


def _settle(sha: str, line: str) -> None:
    """Print a document's final line (OK / ✗)."""
    if _run.board is not None:
        _run.board.finish(sha, line)
    else:
        print(line, flush=True)


def _record_usage(task: str, *, model: str, backend: str, usage: dict | None,
                  cost_usd: float | None, attempts: int = 1, latency_s: float = 0.0,
                  effort: str | None = None, auth_mode: str | None = None,
                  filename: str | None = None, detail: str | None = None,
                  pruned: list[str] | None = None, failed: bool = False,
                  batch_meta: dict | None = None, rate_limit: dict | None = None,
                  est_input_tokens: int | None = None, est_prompt_tokens: int | None = None,
                  vault: Path | None = None, prompt_hash: str | None = None,
                  key_label: str | None = None, stop_reason: str | None = None,
                  reasoning_file: str | None = None, overage: bool = False) -> None:
    """Append one call's usage record to `_run.usage` (and the run's partial file), if a run is active.

    Takes explicit fields rather than a `ModelResult` so batch-collected items can be recorded too.
    Optional fields are set only when the caller has them. `est_input_tokens` is the chars/4
    estimate for the document text; `est_prompt_tokens` covers the whole rendered prompt and is the
    denominator the tokenizer calibration uses. When `vault` is given and telemetry is on, the record
    is also written to the global telemetry store; that write never fails the run."""
    if _run.usage is None:
        return
    u = usage or {}
    record = {
        "task": task, "model": model, "backend": backend,
        "input_tokens": u.get("input_tokens", u.get("prompt_tokens", 0)) or 0,
        "output_tokens": u.get("output_tokens", u.get("completion_tokens", 0)) or 0,
        # Cache-read count, normalised across provider usage shapes: Anthropic reports
        # `cache_read_input_tokens`; OpenAI nests it under `prompt_tokens_details.cached_tokens`;
        # DeepSeek reports `prompt_cache_hit_tokens` (mirrors model_client._cached_input_tokens,
        # which does the same normalisation for cost calculation — this one was missed when the
        # OpenAI-compatible backends were added, so their real cache hits were logged as 0 even
        # though `cost_usd` already billed the discount correctly, issue #495).
        "cache_read_tokens": (u.get("cache_read_input_tokens")
                              or (u.get("prompt_tokens_details") or {}).get("cached_tokens")
                              or u.get("prompt_cache_hit_tokens") or 0),
        # Cache-WRITE count, normalised the same way: Anthropic reports
        # `cache_creation_input_tokens`; OpenAI's GPT-5.6 family and later nest it under
        # `prompt_tokens_details.cache_write_tokens` (earlier families write for free and report
        # nothing). Same lesson as the read count above (#495): read it here through the same
        # helper `_openai_cost` bills from, so the log and the cost can't disagree (#586).
        "cache_write_tokens": (u.get("cache_creation_input_tokens")
                               or model_client.cache_write_tokens(u) or 0),
        "cost_usd": cost_usd, "attempts": attempts, "latency_s": latency_s, "effort": effort,
        "auth_mode": auth_mode, "filename": filename, "detail": detail, "end_ts": time.time(),
    }
    if prompt_hash is not None:
        record["prompt_hash"] = prompt_hash
    if key_label:
        # Which labelled key paid (#690, D290) — its label, never the key — so Usage can show
        # cost per account.
        record["key_label"] = key_label
    if u.get("duration_api_ms") is not None:
        record["api_ms"] = u["duration_api_ms"]
    if u.get("num_turns") is not None:
        record["num_turns"] = u["num_turns"]
    if u.get("key_source") is not None:
        # The credential Claude Code reported using (#872, D406): `none` on a checked
        # subscription call, what shows a run's "Not billed" was confirmed rather than assumed.
        record["key_source"] = u["key_source"]
    if u.get("auth_method") is not None:
        record["auth_method"] = u["auth_method"]   # how Claude Code was signed in (D407)
    reasoning_tokens = (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
    if reasoning_tokens:      # truthy, not `is not None`: OpenAI reports 0 here for chat models
        record["reasoning_tokens"] = reasoning_tokens
    # The call's own stop reason (D368): from the model client for a live call, from the usage
    # dict for a batch-collected item (`batch_extract` puts it there).
    if stop_reason or u.get("stop_reason"):
        record["stop_reason"] = stop_reason or u["stop_reason"]
    if reasoning_file:
        record["reasoning_file"] = reasoning_file
    if pruned:
        record["pruned"] = pruned
    if failed:
        record["failed"] = True
    if overage:
        record["overage"] = True       # extra usage was paying when the call was stopped (#872)
        record["overage_stopped"] = True
        if _run.vault is not None:     # and the subscription waits for the reporter (D408)
            from watchdog import spend
            spend.flag_extra_usage(_run.vault)
    elif u.get("overage"):
        record["overage"] = True       # extra usage paid for it, as the reporter allowed (D410)
    if batch_meta:
        record["batch_id"] = batch_meta.get("batch_id")
        record["batch_submitted_at"] = batch_meta.get("submitted_at")
        record["batch_ended_at"] = batch_meta.get("ended_at")
        record["batch_collected_at"] = batch_meta.get("collected_at")
    if rate_limit:
        record["rate_limit"] = rate_limit
    if est_input_tokens is not None:
        record["est_input_tokens"] = est_input_tokens
    if est_prompt_tokens is not None:
        record["est_prompt_tokens"] = est_prompt_tokens
    _run.usage.append(record)
    # What the key that paid has spent, for its own limit (D347), whatever the telemetry setting.
    from watchdog import key_spend
    key_spend.record(model_client.provider_for_backend(backend), key_label, cost_usd, auth_mode=auth_mode)
    if _run.usage_partial_path is not None:
        # Durable per-call persistence (#407): appended synchronously, so a crash or a hard
        # interrupt between this call and the run's end-of-run `_write_usage` still leaves
        # this record on disk. `_record_usage` has no `await` in it, so no other call can
        # interleave with this write even under concurrent extraction.
        with open(_run.usage_partial_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    if vault is not None and _run.run_id is not None and _run.telemetry_on:
        try:
            telemetry_db.record_call(record, vault=vault, run_id=_run.run_id,
                                     benchmark_arm_id=_run.benchmark_arm_id, prompt_hash=prompt_hash,
                                     config_snapshot=_run.config_snapshot)
        except Exception as e:
            _log(vault, f"WARN telemetry_db write failed for task={task}: {e}")


async def _call_model(*, task, prompt, schema, model=None, backend=None,
                      max_retries=1, effort=None, filename=None, detail=None,
                      vault: Path | None = None, est_input_tokens: int | None = None
                      ) -> "model_client.ModelResult":
    """`model_client.acomplete_json` plus usage recording. Every model call in the orchestrator goes
    through here, so none escapes telemetry.

    `vault` attributes the call in the global telemetry store and logs pruned JSON keys (D124). A
    `ModelError` that still carries usage (a validation failure or truncation, D125) is recorded with
    `failed=True` before re-raising, since it spent real tokens. `prompt_hash` and
    `est_prompt_tokens` are computed here, where the rendered prompt is in scope."""
    prompt_text = prompt if isinstance(prompt, str) else json.dumps(prompt, sort_keys=True)
    prompt_hash = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
    est_prompt_tokens = section.est_tokens(prompt_text)
    # Saving reasoning (D368) is asked for only while it is on: off, the call is made exactly as
    # before, with no new argument.
    capture = _run.save_reasoning and _run.vault is not None and _run.run_id is not None
    extra = {"capture_reasoning": True} if capture else {}

    def save(res, failed: bool = False) -> str | None:
        if not capture:
            return None
        from watchdog.pipeline import reasoning
        _run.reasoning_seq += 1
        return reasoning.write_call(
            _run.vault, _run.run_id, _run.reasoning_seq, task=task,
            model=getattr(res, "model", None), backend=getattr(res, "backend", None),
            effort=effort, filename=filename, detail=detail,
            stop_reason=getattr(res, "stop_reason", None), usage=getattr(res, "usage", None),
            reasoning=getattr(res, "reasoning", None), failed=failed)

    try:
        r = await model_client.acomplete_json(task=task, prompt=prompt, schema=schema, model=model,
                                              backend=backend, max_retries=max_retries, effort=effort,
                                              **extra)
    except model_client.MeteredBillingError as e:
        if e.overage:
            # Stopped after extra usage began paying for it (#872, D406): it may have been
            # charged, so it is recorded, marked, though its tokens were never reported.
            _record_usage(task, model=e.model, backend=e.backend, usage=e.usage, cost_usd=None,
                         effort=effort, auth_mode=e.auth_mode, filename=filename, detail=detail,
                         failed=True, est_input_tokens=est_input_tokens,
                         est_prompt_tokens=est_prompt_tokens, vault=vault, prompt_hash=prompt_hash,
                         key_label=e.key_label, overage=True)
        raise
    except model_client.ModelError as e:
        if e.usage is not None or e.cost_usd is not None:
            _record_usage(task, model=e.model, backend=e.backend, usage=e.usage, cost_usd=e.cost_usd,
                         attempts=e.attempts, effort=effort, auth_mode=e.auth_mode,
                         filename=filename, detail=detail, failed=True,
                         est_input_tokens=est_input_tokens, est_prompt_tokens=est_prompt_tokens,
                         vault=vault, prompt_hash=prompt_hash, key_label=getattr(e, "key_label", None),
                         stop_reason=getattr(e, "stop_reason", None),
                         reasoning_file=save(e, failed=True))
        raise
    _record_usage(task, model=r.model, backend=r.backend, usage=r.usage, cost_usd=r.cost_usd,
                 attempts=r.attempts, latency_s=r.latency_s, effort=effort, auth_mode=r.auth_mode,
                 filename=filename, detail=detail, pruned=r.pruned, rate_limit=r.rate_limit,
                 est_input_tokens=est_input_tokens, est_prompt_tokens=est_prompt_tokens,
                 vault=vault, prompt_hash=prompt_hash, key_label=getattr(r, "key_label", None),
                 stop_reason=getattr(r, "stop_reason", None), reasoning_file=save(r))
    if r.pruned and vault is not None:
        _log(vault, f"WARN {filename or task}: pruned unexpected JSON key(s) from model "
                    f"output: {', '.join(r.pruned)}")
    _warn_if_over_line(vault, model_id=r.model, backend=r.backend, usage=r.usage,
                       attempts=r.attempts, est_prompt_tokens=est_prompt_tokens,
                       filename=filename or task, detail=detail)
    return r


def _warn_if_over_line(vault: Path | None, *, model_id: str, backend: str | None, usage,
                       attempts: int, est_prompt_tokens: int, filename: str,
                       detail: str | None) -> None:
    """After a call, compare the prompt size the provider reported with the model's long-prompt
    line (D370). A call whose estimate put it under the line but which went over anyway is billed
    at the dearer card; this says so in processing.log, with both sizes, so a planning error is
    seen rather than found later in Usage. Nothing is retried. A call planned over the line (a
    single page too large for it, said when it was planned) is not repeated here, and a
    subscription call, billed by Claude Code rather than per token, is skipped."""
    from watchdog import model_catalog
    if vault is None or not usage or backend in ("claude-agent-sdk", "local"):
        return
    tier = model_catalog.long_context_card(model_id)
    if tier is None:
        return
    line = tier[0]
    prompt = model_client.prompt_tokens(model_id, usage) // max(1, attempts or 1)
    if prompt <= line:
        return
    planned = round(est_prompt_tokens * model_client.tokenizer_ratio(model_id, backend, vault))
    if planned > line:
        return
    where = f" [{detail}]" if detail else ""
    _log(vault, f"WARN {filename}{where}: prompt was {prompt:,} tokens, over {model_id}'s "
                f"{line:,}-token long-prompt line, though planned at about {planned:,}; "
                f"billed at the higher rate")


def _recent_token_rate(records: list[dict], window_s: float = 60.0, now: float | None = None) -> int:
    """Total input+output tokens across calls whose `end_ts` (#563) falls within the last
    `window_s` seconds of the most recent record — a rolling-window tokens/min figure for
    "what was actually happening right before this run hit a rate limit", reconstructed the same
    way issue #563's own diagnosis was (from each call's completion time), not estimated from
    `extract_concurrency`. 0 for an empty list."""
    if not records:
        return 0
    # `now` anchors the window to the wall clock, which admission control needs: anchored to the
    # latest record, the rate never decays while every document waits for headroom (nothing
    # finishes to add a newer record), so a stalled burst sat out the full force-admit timeout.
    latest = now if now is not None else max(r["end_ts"] for r in records)
    cutoff = latest - window_s
    return sum(r["input_tokens"] + r["output_tokens"] for r in records if r["end_ts"] >= cutoff)


def _current_token_budget(config_override: int | None) -> int | None:
    """The effective admission ceiling for `_admit` (#563): `config_override`
    (`extract_token_budget`) when the user set one, else the most recent `rate_limit.limit_tokens`
    seen on any call this run, else `None` (nothing known yet — `_admit` becomes a no-op, same as
    before this feature existed). Reads `_run.usage` directly rather than tracking a separate
    module-global, so it resets for free alongside `_begin_usage_run`/`_end_usage_run` with no
    extra reset code to keep in sync.

    Only `claude-api`/`openai`/`deepseek`/`gemini`/`local`/`openrouter` calls ever populate
    `rate_limit` (#592) — `claude-agent-sdk` (Claude subscription auth) detects a rate limit from
    a CLI transcript, not HTTP headers, so auto-discovery never engages on that path and
    `config_override` is its only lever, not a fallback for it (see D185)."""
    if config_override is not None:
        return config_override
    if not _run.usage:
        return None
    for record in reversed(_run.usage):
        rl = record.get("rate_limit")
        if rl and rl.get("limit_tokens") is not None:
            return rl["limit_tokens"]
    return None


def _shared_subscription_slots(extract_backend: str | None) -> bool:
    """True when this run's extraction calls go to a Claude subscription (the Agent SDK on the
    claude.ai login), whose rate limit every investigation's run shares (D421). A backend that
    can't be resolved here shares nothing: the call itself reports why it can't run."""
    try:
        chosen, _provider, _key, auth_mode, _url = model_client._resolve_backend_auth(extract_backend)
    except Exception:  # noqa: BLE001
        return False
    return chosen == "claude-agent-sdk" and auth_mode == "subscription"


async def _admit(sha: str, est_tokens: int, budget, cancelled: asyncio.Event) -> None:
    """Block dispatching `sha` (estimated at `est_tokens`) until the run's recent tokens/min
    (`_recent_token_rate`) plus every *other* currently in-flight document's reservation
    (`_run.admission_reserved`, excluding `sha` itself) plus this document's own estimate would stay
    at or under `budget * _ADMISSION_SAFETY_MARGIN` (#563 admission control). The reservation term
    matters because `run()` fires every queued document's dispatch at once: `_run.usage` alone only
    reflects *completed* calls, and every document's first admission check happens before any of
    them has completed one — checking `_run.usage` alone would let an entire concurrent burst through
    regardless of budget, each one seeing the others as if they didn't exist. `sha`'s own entry is
    made here, in the same step that admits it; the caller (`run()`'s `_guarded`) removes it.

    `budget` is a function, asked again at every check (D449): the provider's limit is only known
    once a call has come back, so a limit read before the first call would never apply.

    Admits at once when `budget()` is `None` (nothing known yet) or when
    `est_tokens` alone already exceeds the margin (nothing to wait for; the reactive
    `RateLimitError` stop is still the backstop for a single oversized document). Also returns
    immediately once `cancelled` is set, so a batch stop elsewhere doesn't leave a waiting
    document stuck.

    Force-admits past `_ADMISSION_MAX_WAIT_S` regardless of the rate: `_recent_token_rate`'s
    window only advances when a new call lands in `_run.usage`, so if every in-flight document were
    ever simultaneously waiting here, nothing would ever produce that new record — an otherwise
    real possibility of stalling forever that this cap forecloses."""
    told = False
    started = time.monotonic()
    while not cancelled.is_set():
        limit = budget()
        ceiling = None if limit is None else limit * _ADMISSION_SAFETY_MARGIN
        if ceiling is None or est_tokens >= ceiling:
            break
        reserved = sum(v for k, v in _run.admission_reserved.items() if k != sha)
        if _recent_token_rate(_run.usage or [], now=time.time()) + reserved + est_tokens <= ceiling:
            break
        if time.monotonic() - started >= _ADMISSION_MAX_WAIT_S:
            _say(f"Proceeding past the token budget after "
                 f"{_ADMISSION_MAX_WAIT_S:.0f}s waiting for headroom.")
            break
        if not told:
            told = True
            _say("Holding new documents — near the token budget, waiting for headroom…")
        await asyncio.sleep(_ADMISSION_POLL_INTERVAL_S)
    _run.admission_reserved[sha] = est_tokens


def _usage_totals(records: list[dict]) -> dict:
    return {
        "input_tokens": sum(r["input_tokens"] for r in records),
        "output_tokens": sum(r["output_tokens"] for r in records),
        "cache_read_tokens": sum(r["cache_read_tokens"] for r in records),
        "cache_write_tokens": sum(r["cache_write_tokens"] for r in records),
        # `reasoning_tokens` (#354) only appears on OpenAI reasoning-model records, so every
        # other backend's records sum with a 0 default.
        "reasoning_tokens": sum(r.get("reasoning_tokens", 0) for r in records),
        "cost_usd": round(sum(r["cost_usd"] or 0.0 for r in records), 6) if records else None,
        "latency_s": round(sum(r.get("latency_s") or 0.0 for r in records), 3),
    }


def usage_files(vault: Path) -> list[Path]:
    """Every persisted `usage-<ts>.json` for this vault (`.watchdog/registry/usage/`), oldest
    first (#319): filenames sort chronologically."""
    usage_dir = vault / ".watchdog" / "registry" / "usage"
    return sorted(usage_dir.glob("usage-*.json"), key=lambda p: p.name) if usage_dir.exists() else []


def _write_usage_file(vault: Path, records: list[dict], ts: str,
                      est_input_tokens: int | None = None, estimate: dict | None = None) -> str:
    """Write `records` to `.watchdog/registry/usage/usage-<ts>.json` for an explicit `ts`,
    shared by `_write_usage` (fresh timestamp, end of run) and `_consolidate_orphaned_usage`
    (the orphaned partial's own timestamp, #407).

    `est_input_tokens` (#417), when given, is added onto `totals` alongside the real
    `input_tokens` `_usage_totals` already computes — the naive chars/4 estimate summed across
    this run's successfully extracted documents (`_compact_result`'s own field), so a later
    the estimate can compare estimate to actual across this vault's own history the same way
    `cost_estimate` already does for dollars. Orphaned-partial recovery has no such per-run total
    to hand in (the individual call records don't carry it) and leaves it out.

    `estimate` (D404) is the estimate the run was started on (`ingest_setup.estimate_record`),
    written as the file's own `estimate` key so it can be set against the calls beside it."""
    usage_dir = vault / ".watchdog" / "registry" / "usage"
    usage_dir.mkdir(parents=True, exist_ok=True)
    relpath = f".watchdog/registry/usage/usage-{ts}.json"
    totals = _usage_totals(records)
    if est_input_tokens is not None:
        totals["est_input_tokens"] = est_input_tokens
    data = {"calls": records, "totals": totals}
    if estimate is not None:
        data["estimate"] = estimate
    (vault / relpath).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return relpath


def _write_usage(vault: Path, records: list[dict], est_input_tokens: int | None = None,
                 estimate: dict | None = None) -> str | None:
    """Persist this run's per-call token/cost telemetry to
    `.watchdog/registry/usage/usage-<ts>.json` (A2, relocated out of the flat Registry dir
    in #319 since this one accumulates a new file every run, unlike the fixed-size registries
    it used to sit alongside). Returns the vault-relative path, or None if the run made no
    model calls (e.g. an all-skipped batch)."""
    if not records:
        return None
    return _write_usage_file(vault, records, _free_usage_ts(vault), est_input_tokens=est_input_tokens,
                             estimate=estimate)


def _free_usage_ts(vault: Path) -> str:
    """Now, to the second, as a usage file's timestamp; if a file for that second already exists
    (two runs ending in the same second), the next second that is free, so one run's record
    never overwrites another's and the files still sort in the order the runs ended."""
    usage_dir = vault / ".watchdog" / "registry" / "usage"
    when = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    while True:
        ts = when.strftime("%Y%m%dT%H%M%SZ")
        if not (usage_dir / f"usage-{ts}.json").exists():
            return ts
        when += datetime.timedelta(seconds=1)


def _consolidate_orphaned_usage(vault: Path) -> None:
    """Fold any `usage-<ts>.partial.jsonl` left behind by a run that never reached its own
    end-of-run `_write_usage` (crash, kill -9, an interrupt during finalize — none of which
    `run()`'s own signal handling covers) into a real `usage-<ts>.json`, keyed by the partial's
    own timestamp so it sorts where that run actually happened (#407). Called once at the start
    of every top-level `run()`/standalone `finalize()`, before that call's own partial is opened,
    so Usage never loses a run's spend just because it didn't finish cleanly."""
    usage_dir = vault / ".watchdog" / "registry" / "usage"
    if not usage_dir.exists():
        return
    for partial in sorted(usage_dir.glob("usage-*.partial.jsonl")):
        ts = partial.name[len("usage-"):-len(".partial.jsonl")]
        records = []
        try:
            for line in partial.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        except (OSError, json.JSONDecodeError):
            records = []
        canonical = usage_dir / f"usage-{ts}.json"
        if records and not canonical.exists():
            _write_usage_file(vault, records, ts)
        partial.unlink(missing_ok=True)


def _begin_usage_run(vault: Path, *, benchmark_arm_id: str | None = None,
                     config_snapshot: dict | None = None,
                     estimate: dict | None = None) -> None:
    """Start this run's usage accumulation (#407): first consolidate any orphaned partial from
    a previous aborted run, then open this run's own `usage-<ts>.partial.jsonl` that
    `_record_usage` appends each call's record to as it completes. Called by every top-level
    entry point — `run()` and a standalone `finalize()` — in place of the bare `_run.usage = []`
    this replaced.

    `benchmark_arm_id`/`config_snapshot` (#611) are stamped onto every `calls` row this run
    writes to the global telemetry store — `run()`/`finalize()` build `config_snapshot` from
    their own parameters and pass a benchmark arm's id through when `run_benchmark.py` is the
    caller, both threaded no further than module-globals here since a single run/finalize call
    is the same one-run-per-process scope `_run.usage` itself already relies on."""
    _consolidate_orphaned_usage(vault)
    # Every key lookup in this run process now honours this investigation's choice of labelled
    # key (#690, D290); a chosen key that's gone fails the call rather than billing the default.
    from watchdog import auth
    auth.use_investigation(vault)
    _run.telemetry_on = telemetry_db.enabled()
    _run.usage = []
    _run.admission_reserved.clear()
    _run.section_slot = None
    _run.halted = False
    _run.vault = Path(vault)
    _run.spend_baseline = None
    _run.estimate = estimate
    usage_dir = vault / ".watchdog" / "registry" / "usage"
    usage_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    _run.usage_partial_path = usage_dir / f"usage-{ts}.partial.jsonl"
    _run.run_id = ts
    _run.benchmark_arm_id = benchmark_arm_id
    _run.config_snapshot = config_snapshot
    # Every benchmark run keeps its reasoning (D368); otherwise the setting decides.
    from watchdog.pipeline import reasoning
    _run.save_reasoning = benchmark_arm_id is not None or reasoning.enabled()
    _run.reasoning_seq = 0


def _end_usage_run(vault: Path, est_input_tokens: int | None = None) -> tuple[str | None, dict | None]:
    """Write this run's canonical `usage-<ts>.json` and remove its now-redundant partial
    (#407) — the counterpart to `_begin_usage_run`, called at every exit point that used to
    call `_write_usage` directly on a standalone/top-level accumulator. Returns the same
    `(usage_path, usage_totals)` pair those call sites assembled by hand.

    `est_input_tokens` (#417) is `run()`'s own sum of this run's successfully extracted
    documents' naive chars/4 estimate — passed through to `_write_usage`/`_write_usage_file` and
    mirrored onto the returned `totals` so both the persisted file and the in-memory summary
    agree. The two `finalize()` exit points never extract anything, so they call this with the
    default `None` and no such field appears."""
    path = _write_usage(vault, _run.usage, est_input_tokens=est_input_tokens, estimate=_run.estimate)
    if path and _run.estimate is not None and _run.telemetry_on:
        try:   # like a call's row, a telemetry write never fails the run it observes
            telemetry_db.record_estimate(_run.estimate, vault=vault, run_id=_run.run_id,
                                         benchmark_arm_id=_run.benchmark_arm_id)
        except Exception as e:  # noqa: BLE001
            _log(vault, f"WARN  telemetry: the run's estimate was not recorded ({e})")
    _run.estimate = None
    telemetry_db.close()
    _run.telemetry_on = False
    totals = _usage_totals(_run.usage) if _run.usage else None
    if totals is not None and est_input_tokens is not None:
        totals["est_input_tokens"] = est_input_tokens
    if _run.usage_partial_path is not None:
        _run.usage_partial_path.unlink(missing_ok=True)
    _run.usage_partial_path = None
    _run.usage = None
    _run.vault = None
    _run.spend_baseline = None
    _run.run_id = None
    _run.benchmark_arm_id = None
    _run.config_snapshot = None
    _run.save_reasoning = False
    _run.reasoning_seq = 0
    return path, totals


def latest_usage(vault: Path) -> dict | None:
    """The most recent ingest run's token/cost totals (F5, #222), or None if none exist yet —
    the Overview surfaces this so a subscription user can see what a dump cost before
    deciding whether to kick off another one."""
    files = usage_files(vault)
    if not files:
        return None
    data = _read_json_or(files[-1], None)
    if data is None:
        return None
    return data.get("totals")


DEFAULT_CLASSIFY_PAGES = defaults.CLASSIFY_PAGES
# The record skill a document falls back to when classification names nothing usable.
_FALLBACK_SKILL = "general-records.md"
# Per-section input budget when falling back to sectioning after a whole-doc extraction
# overruns the output ceiling. Small, so each section's output stays well under the cap;
# section.run caps it at half the document so a splittable doc yields ≥2 sections.
_FALLBACK_SECTION_TOKENS = 15_000
# Safety cap on classifier input: bounds a pathological single huge page; the page
# count (classify_pages) is the primary limiter, so keep this generous.
_CLASSIFY_EXCERPT_CHARS = 24000
# 24-bit RGB ints for Obsidian graph entity-type colour groups.
_GRAPH_PALETTE = [0x4C9A2A, 0xC0392B, 0x2980B9, 0x8E44AD, 0xD35400,
                  0x16A085, 0xF39C12, 0x7F8C8D, 0x2C3E50, 0xC2185B]


def _log(vault: Path, msg: str) -> None:
    log = processing_log(vault)
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def _update_graph_colours(vault: Path) -> None:
    """Give each entity-type folder a distinct colour group in Obsidian's graph view."""
    gpath = vault / ".obsidian" / "graph.json"
    edir = vault / "entities"
    if not gpath.exists() or not edir.exists():
        return
    graph = _read_json_or(gpath, None)
    if graph is None:
        return
    groups = graph.setdefault("colorGroups", [])
    existing = {g.get("query") for g in groups}
    added = False
    for t in sorted(p.name for p in edir.iterdir() if p.is_dir()):
        query = f"path:entities/{t}"
        if query not in existing:
            groups.append({"query": query,
                           "color": {"a": 1, "rgb": _GRAPH_PALETTE[len(groups) % len(_GRAPH_PALETTE)]}})
            existing.add(query)
            added = True
    if added:
        gpath.write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")


def _read_brief(vault: Path) -> str | None:
    p = vault / "context.md"
    return p.read_text(encoding="utf-8") if p.exists() else None


def _pages_text(pages: list[dict]) -> str:
    return harvest.pages_text(pages)


def _candidates_checklist(text: str, *, stored: dict | None = None, vault: Path | None = None,
                          sha: str | None = None, filename: str | None = None) -> str:
    """Tier 0 candidate harvest (#361/D123): deterministic spans (money, figure, percent,
    date, docket) plus local-NER names, rendered as the per-page checklist injected into the
    extraction prompt. `text` carries the same `<!-- PAGE N -->` markers as `_pages_text`
    output (whole-document or one section's), so this works for both extraction paths.

    `stored` is the document's harvest from pre-processing (the queue descriptor's `harvest`,
    D365): the pages `text` covers are read from it, so no local model runs here. A page it lacks,
    or a stored half whose stamp no longer matches this code, is harvested live, as before D365.

    `vault`/`sha`/`filename`, when given, log the result to processing.log and, only when
    GLiNER has to run live (#411: it can run for minutes on a long document), say so in the run's
    output first. The rarer batch-repair/submit paths omit them."""
    def before_live_names():
        if sha is not None:
            _progress_line(sha, f"→  {filename}  harvesting candidates…")
    candidates = harvest.candidates(text, stored, before_live_names=before_live_names)
    if sha is not None and vault is not None:
        n = len(candidates)
        _log(vault, f"HARVEST {filename}: {n} candidate{'s' if n != 1 else ''}")
    return harvest.format_checklist(candidates)


def _sidecar_skill(sidecar_text: str | None, *, filename: str, quiet: bool = False) -> str | None:
    """A per-document record-skill pin from the sidecar's `skill:` field, resolved
    deterministically in Python — never shown to the classifier. Lets one ingest queue mix
    document types without a run-wide skill forcing a single pin across the whole run (D120: benchmarking
    a corpus that spans more than one skill needed this without a second `chew`/`ingest` pass per
    skill). `sidecar_text` is already filtered/allowlisted at chew time (pipeline/sidecar.py,
    D121) — nothing here reads `incoming/` again."""
    value = sidecar.skill_pin(sidecar_text)
    if not value:
        return None
    resolved = skills_catalog.resolve_name(value)
    if not resolved and not quiet:
        _say(f"⚠  {filename}: sidecar pins unknown skill "
             f"'{value}' (a sidecar may name a catalog skill, not a file path) — classifying instead")
    return resolved


def _stamp_document(extraction: dict, *, sha: str, pf: dict, skill_label: str,
                    skill_text: str | None = None, extract_model: str | None = None,
                    extract_effort: str | None = None) -> None:
    """Stamp the deterministic, Python-owned document fields onto the extraction, before
    post-flight consumes it. Identity (sha256/filename/original_path/page_count) and provenance
    (source/obtained) are values the pipeline already holds — the model is no longer asked to
    echo them, so we set the authoritative values here. Stamping the sha in particular removes a
    latent failure mode: write_vault keys the vault write on `document.sha256`, so a model
    mis-transcription of the 64-char hash would desync the write from the queue/registry.

    `record_skill_hash`/`extract_model`/`extract_effort` (#268) are extraction provenance
    alongside `record_skill`: the skill's *content* can change (#68) without its filename
    changing, and per-run usage (D50) records model/effort per call but not per document — so
    without these, a vault can't answer "what produced this extraction" once skills or model
    config move on."""
    from watchdog.pipeline.write_vault import slugify
    doc = extraction.setdefault("document", {})
    doc["record_skill"] = skill_label
    doc["record_skill_hash"] = (
        hashlib.sha256(skill_text.encode("utf-8")).hexdigest()[:12] if skill_text else None)
    doc["extract_model"] = model_client.resolve_model_id(extract_model) if extract_model else None
    doc["extract_effort"] = extract_effort
    doc["sha256"] = sha
    doc["filename"] = pf["filename"]
    doc["original_path"] = pf.get("original_path")
    doc["page_count"] = pf.get("page_count") or len(pf["pages"])
    doc.update(sidecar.provenance(pf.get("sidecar")))
    # The filtered sidecar text itself (D121) — carried onto the document so write_vault can
    # re-materialize a .yml in morgue without ever reading incoming/ again.
    doc["sidecar"] = pf.get("sidecar")
    # File-intrinsic embedded metadata (#369) — captured deterministically at chew time and
    # stamped here, same posture as sha256/filename above: a claim the file makes about itself,
    # never asked of the model.
    doc["file_metadata"] = pf.get("file_metadata") or {}
    # A recording's time map and what transcribed it (D273), carried to the registry so the app
    # can show "Page 3 (10:00-15:00)" and a later model can be compared with this one.
    media = (pf.get("processing") or {}).get("media")
    if isinstance(media, dict):
        doc["media"] = media
    # The language its pages were read in (D383), for the document's details after commit, when
    # the queue descriptor that held it is gone.
    language = (pf.get("processing") or {}).get("language")
    if isinstance(language, dict):
        doc["language"] = language
    # Pages that gave no text, and scanned pages the OCR engine was unsure of (D474), for the
    # document's details. Kept with the extraction only: nothing decides by them.
    for key in ("pages_without_text", "ocr_unsure_pages"):
        if pages := (pf.get("processing") or {}).get(key):
            doc[key] = pages
    doc["near_duplicate_of"] = _near_duplicate_of(pf.get("near_dup"))
    # morgue_document_type is just the slug form of document_type — derive it deterministically
    # rather than asking the model for the same fact twice (it names the morgue folder).
    extraction["morgue_document_type"] = slugify(doc.get("document_type") or "") or "document"
    # morgue_entity_id is used raw as a morgue path segment (write_vault) — slugify the model's
    # value here too, so a value with spaces or an embedded path separator (e.g. "Acme Corp" or
    # "acme/subsidiary") can't produce a broken morgue directory layout or wikilinks. Null when
    # the document has no identifiable primary subject (D393), or the value slugifies to nothing.
    subject = extraction.get("morgue_entity_id")
    extraction["morgue_entity_id"] = (slugify(subject) or None) if isinstance(subject, str) else None


def _near_duplicate_of(near_dup: dict | None) -> str | None:
    """The closest earlier document chew's MinHash matched, as a link to its note — or its
    filename when the match is in this same batch and has no note yet. Detection only: nothing is
    discarded, and Review is where the user decides."""
    from watchdog.pipeline.write_vault import _defang
    matches = (near_dup or {}).get("near_duplicates") or []
    if not matches:
        return None
    best = max(matches, key=lambda m: m.get("similarity", 0.0))
    name = _defang(best.get("filename") or best.get("sha256", "")[:12]).replace("|", "-")
    note = best.get("document_note")
    return f"[[{note}|{name}]]" if note else name


async def _classify(doc_excerpt: str, model: str, backend: str | None = None,
                    filename: str | None = None, sidecar: str | None = None,
                    vault: Path | None = None, effort: str | None = None) -> str:
    r = await _call_model(
        task="classify", model=model, backend=backend, schema=schemas.CLASSIFY,
        prompt=prompts.build_classify_prompt(doc_excerpt, skills_catalog.build_index(), sidecar),
        filename=filename, vault=vault, effort=effort,
    )
    return r.parsed.get("skill") or _FALLBACK_SKILL


def _briefing_facts(doc: dict) -> list[dict]:
    """Project key_facts down to what the briefing needs — the fact text, its date when the fact is
    a datable occurrence (for chronology), and `inferred` when the document does not say it
    outright, so prose written from these never states an inference as a finding (D484). Drops
    page/entities/quote, which are noise for narrative briefing. This is what now supplies the briefing its figures and timeline,
    in place of the scratchpad's hand-retyped 'Key figures'/'Chronological' sections (#150). The
    briefing call itself replaces these with citable lines read from the stored extractions
    (`_briefing_cited_facts`, D283); the digest and a document with no stored extraction use them."""
    out = []
    for f in doc.get("key_facts", []):
        item = {"fact": f["fact"]}
        if f.get("date"):
            item["date"] = f["date"]
        if f.get("basis") == "inferred":
            item["inferred"] = True
        out.append(item)
    return out


def _briefing_cited_facts(vault: Path, results: list, extra: list[dict] = (), index=None) -> tuple[list, dict]:
    """Copies of the batch's result rows whose `key_facts` are the documents' stored facts as
    citable lines (D283): a short ref unique across the batch, the fact, its date and page, and
    any warning or reporter's mark (`inferred`, a figure warning, `verified`, `disputed by the
    reporter`). Returns the rows and the map from each short ref to its D271 id, which is stored
    with the briefing so its citations can be linked. `extra` are facts of earlier documents shown
    in the same prompt (D507), whose refs share the map. A document with no stored extraction keeps
    the row it had, uncitable."""
    from watchdog.pipeline import briefing_input, entity_facts
    index = index or entity_facts.FactIndex(vault)
    per = {r["sha256"]: index.document_facts(r["sha256"]) for r in results if r.get("sha256")}
    refs = entity_facts.short_refs([f for facts in per.values() for f in facts] + list(extra))
    rows = []
    for r in results:
        facts = per.get(r.get("sha256"))
        rows.append({**r, "key_facts": [briefing_input.fact_line(f, refs[f["id"]]) for f in facts]}
                    if facts else r)
    return rows, {ref: fid for fid, ref in refs.items()}


def _briefing_rows(vault: Path, results: list) -> list:
    """The batch's result rows as the briefing reads them (D485): each document's title, type, date,
    stored summary, entities and key facts, without the run's own bookkeeping. The title and summary
    come from the stored extraction, so a batch finished in a later run has them too."""
    from watchdog.pipeline import entity_facts
    index = entity_facts.FactIndex(vault)
    rows = []
    for r in results:
        rec = index.documents.get(r.get("sha256")) or {}
        row = {"title": rec.get("title") or r.get("filename"), "filename": r.get("filename"),
               "document_type": r.get("document_type"), "date": r.get("date")}
        if summary := ((index.document(r["sha256"]) or {}) if r.get("sha256") else {}).get("summary"):
            row["summary"] = summary
        row |= {k: r[k] for k in ("new_entities", "updated_entities") if r.get(k)}
        row["key_facts"] = r.get("key_facts") or []
        rows.append(row)
    return rows


# Most titles of documents already in the investigation the briefing is shown.
_EARLIER_DOCUMENTS_MAX = 150


def _earlier_documents(vault: Path, batch: set, budget: int) -> list[str]:
    """Titles of the documents that were here before this batch, so the briefing never suggests
    getting one the reporter has (D485): those sharing the most entities with the batch first, at
    most `_EARLIER_DOCUMENTS_MAX` and `budget` characters."""
    from watchdog.pipeline import entity_facts
    index = entity_facts.FactIndex(vault)
    shared: dict[str, int] = {}
    for entity in index.entities.values():
        shas = set(entity.get("appears_in") or [])
        if shas & batch:
            for sha in shas - batch:
                shared[sha] = shared.get(sha, 0) + 1
    earlier = sorted((sha for sha in index.documents if sha not in batch),
                     key=lambda sha: -shared.get(sha, 0))
    titles = []
    for sha in earlier[:_EARLIER_DOCUMENTS_MAX]:
        rec = index.documents[sha]
        title = rec.get("title") or rec.get("filename")
        if title:
            kind = rec.get("document_type")
            titles.append(f"{title} ({kind})" if kind else title)
    kept = (chunking.pack(titles, budget) or [[]])[0]
    return kept if chunking.json_size(kept) <= budget else []


def _compact_result(sha: str, filename: str, extraction: dict, near_dup: dict, cost: float | None,
                    written: dict, est_input_tokens: int | None = None) -> dict:
    """The compact per-document result persisted as `result_<sha>.json` and fed to the briefing.

    `written` is `write_vault`'s report of which entity ids were new and which were updated; it is
    `{}` at extraction time and patched in by the commit pass. There are no contradictions here —
    one document can't see a conflict; reconciliation supplies them (D118). `est_input_tokens` is the
    chars/4 estimate for the document's pages, kept beside the real cost."""
    entities = extraction.get("entities", [])
    doc = extraction.get("document", {})
    result = {
        "sha256": sha, "filename": filename, "status": "ok",
        "document_type": doc.get("document_type"),
        "record_skill": doc.get("record_skill"),
        "date": doc.get("date_of_document"),
        "entity_count": len(entities),
        "new_entities": written.get("new_entities", []),
        "updated_entities": written.get("updated_entities", []),
        "key_facts": _briefing_facts(doc),
        "near_dup_similarity": near_dup.get("top_similarity", 0.0),
        "cost_usd": cost,
    }
    if est_input_tokens is not None:
        result["est_input_tokens"] = est_input_tokens
    return result


def _keep_notes(extraction: dict, notes) -> str:
    """Store what the model jotted while reading (leads, open questions) with the document, as
    `document.reading_notes`, and return it. The briefing reads it once from the run's temporary
    files; kept here, it is on the document's page, in Ask Claude's reach and among the things
    Worth your time chooses from (D506)."""
    text = notes.strip() if isinstance(notes, str) else ""
    if text:
        extraction.setdefault("document", {})["reading_notes"] = text
    return text


def _write_postflight(vault: Path, sha: str, extraction: dict) -> tuple[bool, list[str], list[str]]:
    """Returns (ok, errors, warnings). Warnings are collected rather than printed here —
    the caller only knows once the document has actually finished (not discarded for a repair
    retry) whether they're worth surfacing, and where in the run's output they belong
    (tucked under this document's own OK line, not wherever a concurrent document happens to
    be at the moment post-flight ran, #333 follow-up).

    Post-flight only stages the extraction now (#403 phase 1) — it no longer writes to the
    vault, so there is no writer's new/updated entity split to return here. That comes from the
    commit pass at finalize-start instead, which patches it onto the persisted
    `result_<sha>.json` directly (`_commit_pending`)."""
    tmp = vault / ".watchdog" / "tmp" / f"wdg_ex_{sha}.json"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    # A placeholder entity ("Unknown", "Unidentified party") is dropped before it can be
    # staged, and a morgue_entity_id naming one is cleared (D393).
    warnings: list[str] = placeholders.drop(extraction) if isinstance(extraction, dict) else []
    tmp.write_text(json.dumps(extraction, ensure_ascii=False, indent=2), encoding="utf-8")
    outcome = postflight.run(vault, tmp, warn=warnings.append)
    ok = "errors" not in outcome
    return ok, outcome.get("errors", []), warnings


def _append_repair_note(base, errors: list[str]):
    """Append the post-flight repair note to a prompt, whether it's a plain string or a
    content-block list (A1) — the note is inherently volatile (only exists on retry), so it
    never belongs inside the cacheable prefix regardless of representation."""
    note = (f"\n\n{prompts.REPAIR_NOTE_HEADER}\nThe previous extraction was rejected:\n"
            + "\n".join(errors)
            + "\nReturn a corrected JSON object.")
    if isinstance(base, list):
        return base + [{"type": "text", "text": note}]
    return base + note


def _verifier_effort() -> str | None:
    """The reasoning effort the verification pass runs at (#535) — `low` unless a vault has
    pinned `verifier_effort` in config. Read here rather than threaded from the run's options:
    the pass is turned on and off by `verify`, and its effort is an
    advanced knob in the same family as `empty_extraction_min_words` (D153). Low is the default
    for a cost reason, not a quality one — gap-finding against a supplied list is a comparison,
    and output tokens are where the pass's cost actually lives (D172)."""
    effort = user_config.get("verifier_effort", "low")
    return effort if effort in model_client._EFFORT_LEVELS else "low"


async def _verify_facts(vault, sha, base, extraction, *, model, backend, filename, detail,
                        prior_facts=None):
    """One verification call over the document just extracted, then a deterministic merge of
    whatever it returns (#535). Returns the call's cost; `extraction` is mutated in place.

    `base` is the *extraction call's own prompt blocks*, unmodified — see
    `prompts.build_verify_prompt` for why the identical objects rather than a rebuild. The two
    calls are back-to-back on the same model, which is what makes the shared prefix a cache hit
    rather than a second full-price read of the document.

    Failure is never fatal, and the catch is deliberately broad: a verifier that errors, times
    out, or returns nothing usable leaves the extraction exactly as it was. This pass exists to
    add recall to a result that is already complete and about to be staged — letting a *new*
    optional call fail a document that already extracted cleanly would trade the thing being
    measured for the thing that already works. Two things still propagate: a rate limit, which
    is session-wide and has to stop the run as it would from any other call, and cancellation
    (a `BaseException`, so `except Exception` never sees it)."""
    doc = extraction.get("document", {})
    if _run.board is not None:
        _run.board.update(sha, f"  →  {filename}  verifying…")
    prompt = prompts.build_verify_prompt(
        base, key_facts=doc.get("key_facts") or [], entities=extraction.get("entities") or [])
    try:
        r = await _call_model(task="verify", model=model, backend=backend, prompt=prompt,
                              schema=schemas.VERIFY, effort=_verifier_effort(),
                              filename=filename, detail=f"{detail} (verify)", vault=vault)
    except (model_client.RateLimitError, model_client.ProviderAuthError):
        raise
    except Exception as e:
        _log(vault, f"WARN {filename}: verification pass failed, keeping extraction as-is ({e})")
        return 0.0
    stats = verify.merge_candidates(extraction, r.parsed.get("missing_facts") or [], prior_facts)
    if stats["added"] or stats["suppressed"]:
        _log(vault, f"VERIFY {filename} [{detail}]: {stats['added']} fact(s) added, "
                    f"{stats['suppressed']} suppressed as duplicate or unusable")
    return r.cost_usd or 0.0


async def _simple_extract(vault, sha, pf, skill_text, brief, model, skill_label,
                          effort=None, backend=None, verify_pass=False):
    """Whole-document extraction, with one repair attempt if post-flight rejects.

    `verify_pass` (#535) adds the verification call between the model's answer and post-flight,
    so the facts it recovers go through the same validation, quote/figure grounding, and
    entity fan-out as any other fact — there is no second class of fact downstream."""
    text = _pages_text(pf["pages"])
    est_input_tokens = section.est_tokens_from_pages(pf["pages"])
    page_count = pf.get("page_count") or len(pf["pages"])
    filename = pf["filename"]
    # Normally read from pre-processing's stored harvest (D365), but a document without one runs
    # GLiNER live, which can take minutes on a long document — so off the event loop either way.
    candidates = await asyncio.to_thread(
        _candidates_checklist, text, stored=pf.get("harvest"), vault=vault, sha=sha,
        filename=filename)
    # Say "extracting…" again now that harvesting is done and the model call is next.
    if _run.board is not None:
        _run.board.update(sha, f"  →  {filename}  extracting…")
    base = prompts.build_extract_prompt(
        pages_text=text,
        skill_text=skill_text, sidecar=pf.get("sidecar"), brief=brief,
        known_document_types=pf.get("known_document_types", []),
        file_metadata=pf.get("file_metadata", {}), processing=pf.get("processing", {}),
        candidates=candidates, cache_document=verify_pass, model=model,
    )
    cost, errors, extraction, scratchpad = 0.0, [], {}, ""
    for _ in range(2):
        p = base if not errors else _append_repair_note(base, errors)
        detail = f"pages 1–{page_count}" + (" (repair)" if errors else "")
        try:
            try:
                r = await _call_model(task="extract", model=model, backend=backend,
                                      prompt=p, schema=schemas.EXTRACTION, effort=effort,
                                      filename=pf["filename"], detail=detail, vault=vault,
                                      est_input_tokens=est_input_tokens)
            except model_client.ModelError as e:
                # Reasoning starvation isn't fixed by the caller's usual recovery — sectioning
                # bounds a section's own *input*, and starvation isn't input-driven (#558) — so
                # retry once here at the next effort level down before giving up on this attempt.
                # `_lower_effort` returns None (no retry) once there's nowhere lower to go.
                lower = _lower_effort(effort) if e.starved else None
                if lower is None:
                    raise
                r = await _call_model(task="extract", model=model, backend=backend,
                                      prompt=p, schema=schemas.EXTRACTION, effort=lower,
                                      filename=pf["filename"], detail=detail, vault=vault,
                                      est_input_tokens=est_input_tokens)
        except model_client.ModelError as e:
            # No valid JSON after the client's own retries — often output truncated on a
            # dense doc. Report failure so the caller can fall back to sectioning.
            return extraction, scratchpad, cost, False, [f"extraction returned no valid JSON ({e})"], []
        cost += r.cost_usd or 0.0
        extraction = r.parsed
        scratchpad = _keep_notes(extraction, extraction.pop("scratchpad", ""))
        _stamp_document(extraction, sha=sha, pf=pf, skill_label=skill_label,
                        skill_text=skill_text, extract_model=model, extract_effort=effort)
        if verify_pass:
            # Runs on the repair attempt too: the repaired extraction is the one being staged,
            # so it is the one whose gaps matter. The verify prompt is built from `base`
            # regardless, never the repair-noted prompt, so its prefix stays byte-identical to
            # the original extraction call's.
            cost += await _verify_facts(vault, sha, base, extraction, model=model, backend=backend,
                                        filename=pf["filename"], detail=f"pages 1–{page_count}")
        ok, errors, warnings = _write_postflight(vault, sha, extraction)
        if ok:
            return extraction, scratchpad, cost, True, [], warnings
    return extraction, scratchpad, cost, False, errors, []


# Cap on the observations text carried into the next section's prompt (A5) — only the most
# recent section's, not every prior section's concatenated, since observations are
# forward-looking briefing leads (D33), not extraction context the model needs preserved.
_CARRY_OBSERVATIONS_CHARS = 2000


def _carry_text(entities_seen: dict, observations: str) -> str:
    """Build the carry-forward block from the entity ids seen in *any* section so far (deduped,
    one line each — not the running string-concatenation A5 replaced, which re-listed an entity
    once per section it appeared in) plus only the just-produced section's observations."""
    lines = []
    if entities_seen:
        lines.append("Entities so far:")
        lines += [f"- {eid} | {e.get('name')} | {e.get('type')}" for eid, e in entities_seen.items()]
    if observations:
        lines.append("Observations:\n" + observations[-_CARRY_OBSERVATIONS_CHARS:])
    return "\n".join(lines) + "\n" if lines else ""


def _stitch_digest(doc: dict, page_count: int | None) -> str:
    """Deterministic fallback when the digest call fails or returns empty: an orientation line
    from title/type/page_count, then the first few facts as plain sentences. Degraded but
    valid — never worth a retry loop (#279). Inferred facts are left out: nothing here can word
    them as inferences (D484)."""
    head = doc.get("title") or "Untitled document"
    dtype = doc.get("document_type") or ""
    line = f"{head} — {dtype}" if dtype else head
    if page_count:
        line += f", {page_count} pages"
    stated = [f for f in doc.get("key_facts", []) if f.get("basis") != "inferred"]
    facts = [t.rstrip(".") + "." for f in stated[:8]
             if (t := (f.get("fact") or "").strip())]
    return (line + ". " + " ".join(facts)).strip() if facts else line + "."


async def _compose_digest(doc: dict, page_count: int | None, model: str, backend: str | None,
                          filename: str, skill_text: str | None, brief: str | None,
                          sidecar: str | None, vault: Path | None = None) -> tuple[str, float]:
    """One small model call composing the whole-document digest from the merged key_facts
    (#279) — no section call ever sees the whole document, so this runs once after merge, on the
    extractor tier (the same model that read the sections), so both digest paths — inline for a
    whole-doc extraction, post-merge here — use one model. It is handed the same context a
    whole-document extractor gets short of the raw text (filename, domain skill, brief, sidecar),
    with the merged key_facts standing in for the text. Falls back to the deterministic stitch
    on any model failure or an empty response; returns (summary, cost)."""
    prompt = prompts.build_digest_prompt(
        filename=filename, title=doc.get("title", ""), document_type=doc.get("document_type", ""),
        page_count=page_count, skill_text=skill_text, brief=brief, sidecar=sidecar,
        key_facts=_briefing_facts(doc))
    try:
        r = await _call_model(task="digest", model=model, backend=backend,
                              prompt=prompt, schema=schemas.DIGEST,
                              filename=filename, detail="digest", vault=vault)
        summary = (r.parsed.get("summary") or "").strip()
        if summary:
            return summary, r.cost_usd or 0.0
        return _stitch_digest(doc, page_count), r.cost_usd or 0.0
    except model_client.ModelError:
        return _stitch_digest(doc, page_count), 0.0


def _facts_so_far(section_parts: dict[int, list[dict]]) -> list[dict]:
    """Every key fact from the sections already extracted, in section order — the verification
    pass's near-duplicate reference (#589). Built from `section_parts` rather than accumulated
    separately so a run resumed from checkpoints carries the same history as one that isn't."""
    return [f
            for index in sorted(section_parts)
            for parsed in section_parts[index]
            for f in (parsed.get("document") or {}).get("key_facts") or []
            if isinstance(f, dict)]


async def _extract_one_section(vault, sha, pf, skill_text, sec, *, is_first, carry, brief,
                               model, effort, backend, verify_pass=False, prior_facts=None):
    """One section's extract-section call.

    `verify_pass` (#535) verifies each section against its own text, right after that section's
    call — not the merged document at the end. A section's text is the only thing the verifier
    can be given a byte-identical prefix for, and it is also the right unit: the misses this pass
    recovers are page-local, and a whole-document re-read would cost what sectioning exists to
    avoid. The section's cost is folded into the returned result so the checkpoint written by the
    caller records what the section actually cost, and a resumed run replays it without paying
    for verification again."""
    sec_text = (vault / sec["pages_path"]).read_text(encoding="utf-8")
    # Off the event loop — see the comment in `_simple_extract`.
    candidates = await asyncio.to_thread(
        _candidates_checklist, sec_text, stored=pf.get("harvest"), vault=vault, sha=sha,
        filename=pf["filename"])
    # Say "extracting…" again now that harvesting is done and the model call is next.
    if _run.board is not None:
        _run.board.update(sha, f"  →  {pf['filename']}  extracting…")
    base = prompts.build_section_prompt(
        pages_text=sec_text,
        skill_text=skill_text, carry_forward=carry, section_label=sec["label"],
        is_first=is_first, brief=brief,
        known_document_types=pf.get("known_document_types", []),
        file_metadata=pf.get("file_metadata", {}), processing=pf.get("processing", {}),
        candidates=candidates, cache_document=verify_pass, model=model, sidecar=pf.get("sidecar"),
    )
    prompt, detail = base, sec["label"]
    # Marks where the section's model call — the thing that can silently run for minutes —
    # actually begins, so processing.log doesn't read as though the HARVEST line just above it
    # (which finishes in seconds) is what the elapsed time belongs to (#556).
    _log(vault, f"SECTION {pf['filename']} [{detail}]: extracting…")
    r = await _call_model(task="extract-section", model=model, backend=backend,
                          prompt=prompt, schema=schemas.SECTION, effort=effort,
                          filename=pf["filename"], detail=detail, vault=vault,
                          est_input_tokens=section.est_tokens(sec_text))
    if verify_pass:
        r.cost_usd = (r.cost_usd or 0.0) + await _verify_facts(
            vault, sha, base, r.parsed, model=model, backend=backend,
            filename=pf["filename"], detail=sec["label"], prior_facts=prior_facts)
    return r


async def _merge_sectioned(parts, pf, sha, skill_label, skill_text, model, effort, backend, brief,
                           vault):
    """Merge + whole-document digest + stamping — the steps between having every section's raw
    output and being ready for post-flight."""
    extraction = merge.merge_extractions(parts, sha=sha)
    scratchpad = _keep_notes(extraction, "\n".join(p["observations"] for p in parts if p.get("observations")))
    doc = extraction.setdefault("document", {})
    page_count = pf.get("page_count") or len(pf.get("pages", []))
    doc["summary"], digest_cost = await _compose_digest(
        doc, page_count, model, backend, pf["filename"],
        skill_text, brief, pf.get("sidecar"), vault=vault)
    _stamp_document(extraction, sha=sha, pf=pf, skill_label=skill_label,
                    skill_text=skill_text, extract_model=model, extract_effort=effort)
    return extraction, scratchpad, digest_cost


def _section_checkpoint_path(vault: Path, sha: str, index: int) -> Path:
    # Same naming convention section.run() uses for a section's raw text (section_{sha}_{idx}.md)
    # and the one abort.py's cleanup already globs for (#498).
    return vault / ".watchdog" / "tmp" / f"section_ex_{sha}_{index:02d}.json"


def _section_basis(pf: dict, skill_text: str | None, model: str | None, effort: str | None,
                   brief: str | None, verify_pass: bool) -> dict:
    """What a section's extraction depended on besides its pages (D445), kept with its checkpoint:
    the model, the effort asked for, whether it was verified, and hashes of the record skill, the
    brief and the document's sidecar."""
    def digest(text: str | None) -> str | None:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12] if text else None
    return {"model": model_client.resolve_model_id(model) if model else None, "effort": effort,
            "verified": bool(verify_pass), "skill": digest(skill_text), "brief": digest(brief),
            "sidecar": digest(pf.get("sidecar"))}


def _load_section_checkpoints(vault: Path, sha: str, sections: list[dict],
                              basis: dict) -> list[dict]:
    """Replay already-completed sections for this sha from disk (#498), so a retry after a rate
    limit, a Stop, or a failure doesn't re-pay for calls already made. Trusts each section whose
    checkpointed section metadata exactly matches the freshly computed plan at the same index —
    section.run() is deterministic, so an unchanged plan reproduces identical section dicts
    (label, pages_path); a mismatch (a changed budget/model/backend between attempts, or a
    different section count) means the plan moved, and that section is re-extracted rather than
    risk merging content across a different boundary than the one it was extracted from. `basis`
    (`_section_basis`, D445) must match too: a retry on another model, effort, skill or brief asks
    for a different extraction, and the finished document is stamped with the retry's. Later
    sections run side by side (D429), so any of them can be done while another is not; but all of
    them carried the first section's entities, so none is trusted without the first."""
    checkpoints = []
    for sec in sections:
        path = _section_checkpoint_path(vault, sha, sec["index"])
        if not path.exists():
            continue
        try:
            data = _read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("section") != sec or data.get("basis") != basis:
            continue
        checkpoints.append(data)
    if not checkpoints or checkpoints[0]["section"]["index"] != sections[0]["index"]:
        # Every later section was extracted on the first one's entities (D429): without the
        # first, nothing after it can be trusted to match a fresh first section.
        return []
    return checkpoints


def _write_section_checkpoint(vault: Path, sha: str, sec: dict, parsed: dict, cost_usd: float,
                              basis: dict, parts: list[dict] | None = None) -> None:
    """`parts` (#540), when given, holds 2+ results from a single planned section that truncated
    and was re-split in half (see `_extract_sectioned`'s main loop) — checkpointed together under
    this ORIGINAL section's `index`/dict, so there is still exactly one checkpoint per planned
    section and `_load_section_checkpoints`' identity check (and the `len(checkpoints)` indexing
    into `sections` it enables, #498) keeps working. `parsed` is always the first (or only)
    result."""
    record = {"section": sec, "basis": basis, "parsed": parsed, "cost_usd": cost_usd}
    if parts:
        record["parts"] = parts
    path = _section_checkpoint_path(vault, sha, sec["index"])
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")


def _split_section_text(text: str, paginated: bool) -> list[str]:
    """Split one section's own text into two roughly-equal halves for the truncation re-split
    (#540, see `_extract_sectioned`). A multi-page section splits on a page boundary — reusing
    `section.run`'s own `"\\n\\n---\\n\\n"` join separator between per-page chunks, so no page is
    ever cut mid-markdown — falling back to a character midpoint for a single-page or
    non-paginated section (character windows have no page boundary to split on)."""
    if paginated:
        pages = text.split("\n\n---\n\n")
        if len(pages) > 1:
            mid = len(pages) // 2
            return ["\n\n---\n\n".join(pages[:mid]), "\n\n---\n\n".join(pages[mid:])]
    mid = len(text) // 2
    return [text[:mid], text[mid:]]


def _half_label(text: str, parent_label: str, i: int, n: int) -> str:
    """The section label for one half of a re-split section (#540). A paginated half names the
    pages it actually holds, read back off the `<!-- PAGE n -->` markers `section.run` embeds —
    inheriting the parent's "pages 27–40" would overstate each half's range in three places that
    matter: the prompt's own `section_label`, the candidate-harvest flow label, and the `detail`
    field on the usage row, which is what a later cost or truncation investigation reads. Falls
    back to the parent label plus a part number when there are no markers to read (a
    character-split, non-paginated section)."""
    pages = re.findall(r"<!-- PAGE (\d+) -->", text)
    if pages:
        return f"pages {pages[0]}–{pages[-1]}" if pages[0] != pages[-1] else f"page {pages[0]}"
    return f"{parent_label} (part {i}/{n})"


def _ordered_parts(section_parts: dict[int, list[dict]]) -> list[dict]:
    """Per-section results flattened into the reading order `_merge_sectioned` expects. Sections
    are keyed by their planned index (#540), so sorting by it restores document order regardless
    of how many parts each section contributed or which order they were filled in."""
    return [p for idx in sorted(section_parts) for p in section_parts[idx]]


def _resplit_section(vault: Path, sha: str, sec: dict) -> list[dict]:
    """On a truncated `extract-section` call (#540), split just this ONE section's page range in
    half rather than re-sectioning the whole document — the plan (`sections`) never changes, so
    checkpoint identity (#498) is unaffected; only this one section's execution is. Returns two
    synthetic section dicts, each pointing at its own half's text file, for the caller to run
    through `_extract_one_section` exactly as it would a planned section."""
    text = (vault / sec["pages_path"]).read_text(encoding="utf-8")
    halves = _split_section_text(text, sec.get("paginated", False))
    out = []
    for i, half in enumerate(halves, start=1):
        path = vault / ".watchdog" / "tmp" / f"section_{sha}_{sec['index']:02d}_{i}.md"
        path.write_text(half, encoding="utf-8")
        out.append({"index": sec["index"],
                    "label": _half_label(half, sec["label"], i, len(halves)),
                    "paginated": sec.get("paginated", False),
                    "pages_path": str(path.relative_to(vault))})
    return out


def _clear_section_checkpoints(vault: Path, sha: str) -> None:
    tmp = vault / ".watchdog" / "tmp"
    for p in tmp.glob(f"section_ex_{sha}_*.json"):
        p.unlink(missing_ok=True)


def _lower_effort(effort: str | None) -> str | None:
    """The effort level one step below `effort` in `model_client._EFFORT_LEVELS`, or `None` if
    there's nowhere lower to go (#558) — `effort` is already `"low"`, or the call was made with
    no effort at all, which is how a model with no effort knob (e.g. Haiku, DeepSeek) always
    reaches here. Either way the caller should give up rather than retry with the same effort."""
    levels = model_client._EFFORT_LEVELS
    if effort not in levels:
        return None
    idx = levels.index(effort)
    return levels[idx - 1] if idx > 0 else None


def _note_section_entities(entities_seen: dict, parsed: dict) -> str:
    """Fold one section call's entities into `entities_seen` and return the updated carry-forward
    text (#636). Shared by every `_extract_sectioned` path that produces a section result and
    needs the next call's carry — normal success, the starved-effort retry, and each half of a
    re-split section."""
    for e in parsed.get("entities") or []:
        if e.get("id"):
            entities_seen[e["id"]] = {"name": e.get("name"), "type": e.get("type")}
    return _carry_text(entities_seen, parsed.get("observations") or "")


def _record_single_part_section(section_parts: dict[int, list[dict]], section_cost: dict[int, float],
                                vault: Path, sha: str, sec: dict, parsed: dict, cost: float,
                                basis: dict) -> None:
    """Record one section's result as its sole part — set `section_cost`/`section_parts` and write
    the checkpoint (#636). Shared by the normal-success and starved-effort-retry paths, both of
    which replace a section's entry outright with one result. The re-split path keeps its own
    inline version: it accumulates 2+ parts under one section index, which this helper's
    single-`parsed` shape can't express."""
    section_cost[sec["index"]] = cost
    section_parts[sec["index"]] = [parsed]
    _write_section_checkpoint(vault, sha, sec, parsed, cost, basis)


async def _extract_sectioned(vault, sha, pf, skill_text, plan, model, skill_label,
                             effort=None, backend=None, brief=None, verify_pass=False):
    """Extract a sectioned document: the first section alone, then every later one at once, each
    carrying the first section's entities and observations (D429), then merge.

    The first section names the document's subject and its main entities; the later ones run side
    by side on that map instead of one after another on a map grown section by section, so a long
    document takes about two calls' time rather than one per section. Each extra section beyond
    the one this document already holds takes its own call slot (`_run.section_slot`), so the run's
    concurrency, and a subscription's shared slots, still bound the calls in flight.

    Each section is checkpointed as it completes and replayed on a retry with the same plan (D157);
    checkpoints clear when post-flight succeeds. A truncated section is re-split in two (D183);
    a starved one (reasoning used the output budget) is re-run one effort level lower instead."""
    sections = plan["sections"]
    basis = _section_basis(pf, skill_text, model, effort, brief, verify_pass)
    checkpoints = _load_section_checkpoints(vault, sha, sections, basis)
    # Keyed by planned-section index rather than a flat list (#540): a re-split section contributes
    # 2 results instead of 1. Flattened in section order at merge time.
    section_parts: dict[int, list[dict]] = {
        c["section"]["index"]: (c.get("parts") or [c["parsed"]]) for c in checkpoints}
    section_cost: dict[int, float] = {
        c["section"]["index"]: c.get("cost_usd") or 0.0 for c in checkpoints}

    async def run_section(sec: dict, carry: str, prior: list[dict]) -> None:
        # Before each section (D324). A stop here leaves the finished sections' checkpoints on
        # disk and the queue file in place, so the next run replays them and pays only for the rest.
        _check_spend()
        progress.emit("doc", sha=sha, filename=pf["filename"], state="section",
                      detail=f"{sec['index']} of {len(sections)}")
        is_first = sec["index"] == 1
        try:
            r = await _extract_one_section(vault, sha, pf, skill_text, sec,
                                           is_first=is_first, carry=carry, brief=brief,
                                           model=model, effort=effort, backend=backend,
                                           verify_pass=verify_pass, prior_facts=prior)
        except model_client.ModelError as e:
            if not e.truncated:
                raise   # a rate limit, auth failure, or genuine schema failure — not ours to fix
            if e.starved:
                # Reasoning consumed the whole output budget before an answer, not the section's
                # own input — re-splitting would just repeat the same failure on a smaller input
                # (#558), so retry once at the next effort level down instead, which is the
                # actual lever for reasoning volume. `_lower_effort` returns None when there's
                # nowhere lower to go (already `"low"`, or the model has no effort knob at all),
                # in which case this raises exactly as it would with no retry.
                lower = _lower_effort(effort)
                if lower is None:
                    raise
                r = await _extract_one_section(vault, sha, pf, skill_text, sec,
                                               is_first=is_first, carry=carry,
                                               brief=brief, model=model, effort=lower,
                                               backend=backend, verify_pass=verify_pass,
                                               prior_facts=prior)
                _record_single_part_section(section_parts, section_cost, vault, sha, sec,
                                            r.parsed, r.cost_usd or 0.0, basis)
                return
            # Split just this section's page range in half and run both halves, in order, the
            # second carrying the first's entities. Both results are checkpointed together under
            # the ORIGINAL section (`sec`), so the plan never changes and #498's checkpoint
            # identity keeps matching. Bounded to one re-split: a half that also truncates raises
            # here uncaught, failing the document exactly as before #540.
            halves = _resplit_section(vault, sha, sec)
            half_parts: list[dict] = []
            half_cost = 0.0
            half_entities: dict[str, dict] = {}
            half_carry = carry
            for i, half in enumerate(halves):
                hr = await _extract_one_section(
                    vault, sha, pf, skill_text, half,
                    is_first=(is_first and i == 0), carry=half_carry, brief=brief,
                    model=model, effort=effort, backend=backend, verify_pass=verify_pass,
                    prior_facts=prior + _facts_so_far({0: half_parts}))
                half_cost += hr.cost_usd or 0.0
                half_parts.append(hr.parsed)
                if is_first:
                    half_carry = _note_section_entities(half_entities, hr.parsed)
                else:
                    half_carry = carry + _note_section_entities(half_entities, hr.parsed)
            section_cost[sec["index"]] = half_cost
            section_parts[sec["index"]] = half_parts
            _write_section_checkpoint(vault, sha, sec, half_parts[0], half_cost, basis,
                                      parts=half_parts)
            return
        _record_single_part_section(section_parts, section_cost, vault, sha, sec,
                                    r.parsed, r.cost_usd or 0.0, basis)

    first = sections[0]
    if first["index"] not in section_parts:
        await run_section(first, "", [])

    # Every later section carries what the first found: its entities (all its parts', for a
    # re-split first section) and its last part's observations.
    first_parts = section_parts[first["index"]]
    entities_seen: dict[str, dict] = {}
    carry = ""
    for parsed in first_parts:
        carry = _note_section_entities(entities_seen, parsed)
    prior = _facts_so_far({first["index"]: first_parts})

    # Workers, not one task per section: the first works in the slot this document already holds
    # and takes sections until none is left; each other waits for a slot of its own and then does
    # the same. Once the first runs out of sections, a worker still waiting for a slot is
    # cancelled: a document never waits on a slot it no longer needs, so documents holding every
    # slot cannot deadlock each other, each finishing on its own slot if no other comes free.
    pending = [sec for sec in sections[1:] if sec["index"] not in section_parts]
    errors: dict[int, BaseException] = {}
    one_at_a_time = asyncio.Lock()

    async def drain() -> None:
        while pending:
            sec = pending.pop(0)
            try:
                await run_section(sec, carry, prior)
            except Exception as e:   # noqa: BLE001 — kept, and raised once every worker stops
                errors[sec["index"]] = e
                return

    holding: set[int] = set()

    async def extra_worker(n: int) -> None:
        async with (_run.section_slot() if _run.section_slot is not None else one_at_a_time):
            holding.add(n)
            await drain()

    extras = [asyncio.ensure_future(extra_worker(n)) for n in range(1, len(pending))]
    try:
        await drain()
        for n, task in enumerate(extras, start=1):
            if n not in holding:
                task.cancel()
        await asyncio.gather(*extras, return_exceptions=True)
    except BaseException:   # a Stop: no worker outlives the document
        for task in extras:
            task.cancel()
        raise
    # Each finished section is checkpointed for a retry; the first failure, in reading order, is
    # the document's.
    if errors:
        raise errors[min(errors)]

    _check_spend()   # before the digest call: every section is checkpointed by now
    parts = _ordered_parts(section_parts)
    extraction, scratchpad, digest_cost = await _merge_sectioned(
        parts, pf, sha, skill_label, skill_text, model, effort, backend, brief, vault)
    cost = sum(section_cost.values()) + digest_cost
    ok, errors, warnings = _write_postflight(vault, sha, extraction)
    # No section-1 repair retry any more (#505's, removed by D393): it existed only for a missing
    # morgue_entity_id, which is now a valid answer — the document has no identifiable subject.

    if ok:
        _clear_section_checkpoints(vault, sha)

    return extraction, scratchpad, cost, ok, errors, warnings


def _queued_filename(vault: Path, sha: str) -> str | None:
    """Best-effort filename for a sha from its queue descriptor (active or _failed/)."""
    for sub in ("", "_failed"):
        p = vault / ".watchdog" / "queue" / sub / f"{sha}.json"
        if p.exists():
            data = _read_json_or(p, None)
            return data.get("filename") if data is not None else None
    return None


def _fail(vault: Path, sha: str, filename: str, reason: str) -> dict:
    """Log the failure and clean up this doc's artifacts (queue → _failed/) for retry."""
    # Resolve the filename (the catch-all path has only the sha) *before* abort.run moves
    # the queue file, so the ✗ line and log name the file instead of a bare sha.
    name = filename or _queued_filename(vault, sha) or sha[:7]
    _settle(sha, f"  ✗  {name}  {reason}")
    progress.emit("doc", sha=sha, filename=name, state="failed", detail=reason)
    _log(vault, f"FAILED {name}: {reason}")
    # keep_section_checkpoints (#498): an automatic failure should still let a later retry resume
    # from whatever sections already succeeded, rather than re-paying for them from section 1.
    abort.run(vault, sha, keep_section_checkpoints=True)   # removes staging/section temp, moves the queue file to _failed/
    return {"sha256": sha, "filename": filename or name, "status": "failed", "reason": reason}


async def _resolve_skill(vault: Path, pf: dict, pinned_skill: str | None, classify_model: str,
                         classify_pages: int, classify_backend: str | None,
                         classify_effort: str | None = None, *, filename: str,
                         on_classify=None) -> tuple[str, str]:
    """This document's record skill, as `(skill_text, skill_label)`, following D120's precedence:
    the document's own sidecar `skill:` pin, then a run-wide skill (the run's option or `default_skill`), then one
    cheap classify call.

    Shared by the synchronous per-document path (`_extract_document`) and the batch submit path
    (`_submit_batch`) so the precedence can't drift between them — it is the rule that lets one
    queue mix document types, and duplicating it once meant batch mode could only run on a
    homogeneous, run-wide-pinned batch (D144). `on_classify` is called just before the classify
    call so a caller with a live progress row can announce it; callers print the resolved label
    themselves, since the two paths word it differently."""
    doc_pinned_skill = _sidecar_skill(pf.get("sidecar"), filename=filename) or pinned_skill
    if doc_pinned_skill:
        return (Path(doc_pinned_skill).read_text(encoding="utf-8"), Path(doc_pinned_skill).stem)
    if on_classify is not None:
        on_classify()
    # Classify on the first N pages (page-aware, not a mid-page char cut); the char cap is a guard.
    excerpt = _pages_text(pf.get("pages", [])[:max(1, classify_pages)])[:_CLASSIFY_EXCERPT_CHARS]
    skill = await _classify(excerpt, classify_model, classify_backend, filename=filename,
                            sidecar=pf.get("sidecar"), vault=vault, effort=classify_effort)
    text = skills_catalog.read_skill(skill)
    if not text:
        # The classifier answered with a name the catalog doesn't have (a typo, a path, a skill
        # removed since the index was built). Extracting with no domain skill under a bogus label
        # would record a skill that doesn't exist; fall back to the general one instead.
        _log(vault, f"WARN {filename}: classifier chose unknown skill {skill!r} — using general-records")
        skill = _FALLBACK_SKILL
        text = skills_catalog.read_skill(skill)
    return (text, skill.removesuffix(".md"))


def _log_planned_over_line(vault: Path, filename: str, plan: dict) -> None:
    """Say in processing.log when a planned call cannot stay under the model's long-prompt line
    (D370): only a single page too large for it on its own does that, since pages are not cut."""
    line = plan.get("line")
    if not line:
        return
    labels = [s["label"] for s in plan.get("sections") or []] or ["whole document"]
    for label, est in zip(labels, plan.get("prompts") or []):
        if est > line:
            _log(vault, f"WARN {filename} [{label}]: planned prompt of about {est:,} est tokens is "
                        f"more than fits under the long-prompt line ({line:,} est tokens); a "
                        f"single page is not split, so this call will be billed at the higher rate")


async def _extract_document(vault: Path, sha: str, brief: str | None,
                            extract_model: str, classify_model: str,
                            classify_pages: int = DEFAULT_CLASSIFY_PAGES,
                            pinned_skill: str | None = None,
                            extract_effort: str | None = None,
                            extract_backend: str | None = None,
                            classify_backend: str | None = None,
                            classify_effort: str | None = None,
                            force: bool = False, verify_pass: bool = False,
                            pf: dict | None = None) -> dict:
    # `pf`: `run()` passes the document's pre-flight in, read with the registry it parsed once for
    # the whole queue. `None` (every other call site) reads it fresh.
    if pf is None:
        pf = preflight.run(vault, sha)
    if pf.get("error"):
        return _fail(vault, sha, "", pf["error"])
    if force and (pf.get("already_extracted") or pf.get("already_staged")):
        # `force` (#424): bypass both "already done" checks and pay for a fresh classify/extract
        # call even though a cached artifact (or a committed vault note) already exists — the
        # whole point of `force` is to regenerate under a different model/effort/skill.
        _say(f"↻  {pf.get('filename')}  re-extracting — note will be replaced")
    elif pf.get("already_extracted"):
        _say(f"–  {pf.get('filename')}  already extracted — skipping")
        (vault / ".watchdog" / "queue" / f"{sha}.json").unlink(missing_ok=True)
        return {"sha256": sha, "filename": pf.get("filename"), "status": "skipped"}
    elif pf.get("already_staged"):
        # Extracted in a prior run but not yet committed (#403 phase 1) — no reason to spend a
        # classify/extract call again. The queue file must survive: the eventual commit pass
        # still needs it (write_vault._page_markdown, the corpus index). Its
        # result_<sha>.json is still on disk from that prior run, so it still feeds finalize.
        _say(f"–  {pf.get('filename')}  already extracted — pending commit")
        return {"sha256": sha, "filename": pf.get("filename"), "status": "skipped"}

    filename = pf["filename"]
    pages = pf.get("pages", [])
    page_count = pf.get("page_count") or len(pages)
    # Log the moment extraction begins (#317 follow-up). Documents extract concurrently, so a
    # START line per document makes the staggered starts visible — the later OK/FAILED line
    # marks completion, and the gap between them is that document's own extraction time (the
    # log is otherwise completion-ordered, which reads misleadingly like sequential work).
    _log(vault, f"START {filename}")
    progress.emit("doc", sha=sha, filename=filename, state="started", detail=None)

    # The prior-entity digest telemetry (#216) that used to print here is gone with the digest
    # itself (#381/D118): extraction no longer carries any vault context, so there is no longer a
    # per-document number to watch. What it measured — a per-page tax that grew with the vault —
    # is now paid once per ingest by the reconciliation call instead.

    def _step(line: str) -> None:
        _progress_line(sha, line)

    # A sidecar's own `skill:` pin is more specific than a run-wide skill, so it wins —
    # this is what lets one ingest queue mix skills without a second pass (D120). The precedence
    # itself lives in `_resolve_skill`, shared with the batch path (D144).
    classified = not (_sidecar_skill(pf.get("sidecar"), filename=filename) or pinned_skill)
    skill_text, skill_label = await _resolve_skill(
        vault, pf, pinned_skill, classify_model, classify_pages, classify_backend, classify_effort,
        filename=filename,
        on_classify=lambda: _step(
            f"→  {filename}  classifying ({page_count} page{'s' if page_count != 1 else ''})…"))
    progress.emit("doc", sha=sha, filename=filename, state="classified", detail=skill_label)
    if classified:
        _step(f"·  {filename}  classified · {skill_label}")

    # The spending limit is checked again between classifying and extracting (D324): another
    # document's calls may have reached it while this one was being classified.
    _check_spend()
    plan = section.run(vault, sha, model=extract_model, backend=extract_backend, pf=pf,
                       skill_text=skill_text, brief=brief)
    _log_planned_over_line(vault, filename, plan)
    progress.emit("doc", sha=sha, filename=filename, state="extracting", detail=None)
    if plan.get("sectioned"):
        n_sections = len(plan.get("sections", []))
        _step(f"→  {filename}  extracting · {n_sections} sections…")
        extraction, scratchpad, cost, ok, errors, warnings = await _extract_sectioned(
            vault, sha, pf, skill_text, plan, extract_model, skill_label, extract_effort,
            extract_backend, brief, verify_pass=verify_pass)
    else:
        _step(f"→  {filename}  extracting…")
        extraction, scratchpad, cost, ok, errors, warnings = await _simple_extract(
            vault, sha, pf, skill_text, brief, extract_model, skill_label, extract_effort,
            extract_backend, verify_pass=verify_pass)
        # Whole-document extraction can overrun the model's output ceiling on entity-dense docs and
        # get authoritatively rejected as truncated (#343) — pagination handles DeepSeek, the one
        # backend that can continue (D441), and openai/gemini are sized to fit up front, but a dense doc can still
        # exceed the estimate. Fall back to the sectioned path, which bounds per-call output, before
        # giving up. Covers single-page docs too (force-sectioning splits their text into character
        # windows); the ≥2-section guard skips a doc that can't be split (nothing to re-try).
        if not ok:
            fb = section.run(vault, sha, force_budget=_FALLBACK_SECTION_TOKENS,
                             model=extract_model, backend=extract_backend)
            if fb.get("sectioned") and len(fb.get("sections", [])) > 1:
                n_sections = len(fb.get("sections", []))
                _step(f"↻  {filename}  whole-doc extraction rejected — "
                      f"re-extracting in {n_sections} sections…")
                whole_cost = cost
                extraction, scratchpad, cost, ok, errors, warnings = await _extract_sectioned(
                    vault, sha, pf, skill_text, fb, extract_model, skill_label, extract_effort,
                    extract_backend, brief, verify_pass=verify_pass)
                cost += whole_cost   # account for the failed whole-doc attempt

    if not ok:
        return _fail(vault, sha, filename, "post-flight rejected: " + "; ".join(errors[:3]))
    return _finish_extraction(vault, sha, filename, extraction, scratchpad, cost, pf, warnings,
                              skill_label=skill_label)



def _finish_extraction(vault: Path, sha: str, filename: str, extraction: dict, scratchpad: str,
                       cost: float, pf: dict, warnings: list[str] | None = None,
                       skill_label: str | None = None) -> dict:
    """Shared tail once an extraction has passed post-flight, for both the live and batch paths: print
    the completion line (with `skill_label`, page and entity counts) and post-flight's warnings under
    it, log, and persist `result_<sha>.json`.

    The queue file is not removed here: nothing has been written to the vault yet, and the commit
    pass still reads it. The entity new/updated split is likewise filled in by the commit pass."""
    if scratchpad:
        (vault / ".watchdog" / "tmp" / f"notes_{sha}.md").write_text(scratchpad, encoding="utf-8")
    for stale in (vault / ".watchdog" / "tmp").glob(f"section_{sha}_*.md"):
        stale.unlink(missing_ok=True)
    # Belt-and-braces (#498): _extract_sectioned already clears its own checkpoints once
    # post-flight succeeds, but a document can also reach here via a different successful path
    # on a later retry (e.g. whole-document extraction succeeding where a prior sectioned attempt
    # had left partial checkpoints behind) — this guarantees none linger regardless of which path
    # this particular success came through.
    _clear_section_checkpoints(vault, sha)
    n_entities = len(extraction.get("entities", []))
    page_count = pf.get("page_count") or len(pf.get("pages", []))
    type_bit = f" · {skill_label}" if skill_label else ""
    _settle(sha, f"  OK  {filename}  "
            f"{page_count}p · {n_entities} entit{'ies' if n_entities != 1 else 'y'}{type_bit}  "
            f"documents/{_doc_slug(filename)}")
    _log(vault, f"OK {filename}: {page_count}p, {n_entities} entities{type_bit}")
    n_facts = len((extraction.get("document") or {}).get("key_facts") or [])
    progress.emit("doc", sha=sha, filename=filename, state="done", detail=f"{n_facts} facts")
    for msg in (warnings or []):
        _say(f"   ⚠  {msg}")
        _log(vault, f"WARN {filename}: {msg}")
    result = _compact_result(sha, filename, extraction, pf.get("near_dup", {}), round(cost, 6), {},
                             est_input_tokens=section.est_tokens_from_pages(pf.get("pages", [])))
    # Persist the compact result so post-processing (`bark`) can run post-ingest from disk alone.
    (vault / ".watchdog" / "tmp" / f"result_{sha}.json").write_text(
        json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


# ── claude-batch: submit-many/poll/collect bulk extraction (#214) ────────────────────────────
#
# A fundamentally different flow from the concurrent per-document loop above: the Message
# Batches API is submit-many/poll/collect over minutes-to-24h, not one-await-per-document.
# `_run_batch` (called by `run`, not `_extract_document`) resumes a pending batch if one exists,
# otherwise splits the queue into sectioned documents (extracted synchronously via claude-api —
# a section's carry-forward depends on the previous section's result, so it can't be an
# independent batch request) and whole documents (submitted as one batch). Each document
# resolves its own skill before submission (D144), so a batch may mix document types.

async def _finish_batch_item(vault: Path, sha: str, item: dict | None, skill_text: str,
                             skill_label: str, brief: str | None, api_key: str,
                             model: str | None = None, effort: str | None = None,
                             force: bool = False, batch_meta: dict | None = None,
                             backend: str = "claude-batch",
                             est_prompt_tokens: int | None = None) -> dict:
    """Turn one collected batch result into a staged document. `item` is `batch_extract.collect`'s entry
    for the sha, or None if the batch returned nothing for it.

    A result that fails schema validation gets one synchronous repair call on the batch provider's
    live backend (`claude-api` or `openai`), with the batch's model and effort. `model`/`effort` also
    attribute the item's usage and stamp its provenance; a valid batch result never goes through
    `_call_model`, so this is the only place its spend is recorded. `force` bypasses the
    "already done" checks. `batch_meta` carries the batch's lifecycle timestamps into the usage
    record, and `est_prompt_tokens` (stored at submit time, since the prompt is gone by now) keeps
    batch-only vaults able to calibrate their tokenizer ratio."""
    pf = preflight.run(vault, sha)
    if pf.get("error"):
        return _fail(vault, sha, "", pf["error"])
    if force and (pf.get("already_extracted") or pf.get("already_staged")):
        _say(f"↻  {pf.get('filename')}  re-extracting — note will be replaced")
    elif pf.get("already_extracted"):     # a retried collection pass after a partial rate limit
        filename = pf.get("filename")
        _say(f"–  {filename}  already extracted — skipping")
        (vault / ".watchdog" / "queue" / f"{sha}.json").unlink(missing_ok=True)
        return {"sha256": sha, "filename": filename, "status": "skipped"}
    elif pf.get("already_staged"):        # extracted already (#403 phase 1) — nothing left to do
        filename = pf.get("filename")
        _say(f"–  {filename}  already extracted — pending commit")
        return {"sha256": sha, "filename": filename, "status": "skipped"}

    filename = pf["filename"]
    page_count = pf.get("page_count") or len(pf.get("pages", []))
    if item is None:
        return _fail(vault, sha, filename, "batch result missing for this document")

    extraction, cost = item["parsed"], item.get("cost_usd") or 0.0
    # `pf["pages"]` is already in hand from the preflight run above (#606 Part B) — the same
    # naive chars/4 estimate `_finish_extraction`'s synchronous path records for the same task.
    est_input_tokens = section.est_tokens_from_pages(pf.get("pages", []))
    if item.get("usage") is not None:
        # Every batch backend requires api-key auth (D52, #530) — never subscription — so this
        # is the one _record_usage call site where auth_mode is a known constant, not a live
        # result field.
        _record_usage("extract", model=model, backend=backend, usage=item["usage"],
                      cost_usd=item.get("cost_usd"), effort=effort, auth_mode="api-key",
                      filename=filename, detail=f"pages 1–{page_count}", batch_meta=batch_meta,
                      est_input_tokens=est_input_tokens, est_prompt_tokens=est_prompt_tokens,
                      vault=vault, key_label=_run.batch_key_label)
    if not item["ok"]:
        text = _pages_text(pf["pages"])
        # Off the event loop — see the comment in `_simple_extract`.
        candidates = await asyncio.to_thread(_candidates_checklist, text, stored=pf.get("harvest"))
        is_anthropic = model_client.provider_for_backend(backend) == "anthropic"
        repair_backend = "claude-api" if is_anthropic else "openai"
        # The batch's own model and effort — a repair on a different model would also stamp the
        # wrong `extract_model` onto the document's provenance below.
        repair_model = model
        prompt = prompts.build_extract_prompt(
            pages_text=text,
            skill_text=skill_text, sidecar=pf.get("sidecar"), brief=brief,
            known_document_types=pf.get("known_document_types", []),
            file_metadata=pf.get("file_metadata", {}), processing=pf.get("processing", {}),
            candidates=candidates, model=repair_model)
        if item.get("error"):
            prompt = _append_repair_note(prompt, [item["error"]])
        try:
            r = await _call_model(task="extract", model=repair_model, backend=repair_backend,
                                  prompt=prompt, schema=schemas.EXTRACTION, effort=effort,
                                  filename=filename, detail=f"pages 1–{page_count} (repair)",
                                  vault=vault, est_input_tokens=est_input_tokens)
        except model_client.ModelError as e:
            return _fail(vault, sha, filename, f"batch result invalid and repair failed: {e}")
        extraction = r.parsed
        cost += r.cost_usd or 0.0

    scratchpad = _keep_notes(extraction, extraction.pop("scratchpad", "")) if isinstance(extraction, dict) else ""
    _stamp_document(extraction, sha=sha, pf=pf, skill_label=skill_label,
                    skill_text=skill_text, extract_model=model, extract_effort=effort)
    ok, errors, warnings = _write_postflight(vault, sha, extraction)
    if not ok:
        return _fail(vault, sha, filename, "post-flight rejected: " + "; ".join(errors[:3]))
    return _finish_extraction(vault, sha, filename, extraction, scratchpad, cost, pf, warnings,
                              skill_label=skill_label)



def _batch_skill(state: dict, sha: str, pinned_skill: str | None) -> tuple[str, str]:
    """The skill a batched document was submitted under, as `(skill_text, skill_label)`.

    Read from the state's per-sha `skills` map (D144), else the run's own skill pin."""
    label = (state.get("skills") or {}).get(sha)
    resolved = skills_catalog.resolve(label) if label else None
    if resolved:
        return Path(resolved).read_text(encoding="utf-8"), Path(resolved).stem
    # An unresolvable label — a user-local skill removed while the batch was in flight — falls
    # back to this run's own pin rather than failing a batch that has already been paid for.
    if pinned_skill:
        return Path(pinned_skill).read_text(encoding="utf-8"), Path(pinned_skill).stem
    raise model_client.ModelError(
        f"batch state names no usable skill for {sha[:7]} (label: {label or 'none'}) — "
        f"cannot rebuild its extraction prompt")


_BATCH_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _fmt_span(start_iso: str | None, end_iso: str | None) -> str | None:
    """Human duration between two batch-lifecycle timestamps (`_BATCH_TS_FMT` strings), or None
    if either is missing (`ended_at` is None until a batch finishes)."""
    if not start_iso or not end_iso:
        return None
    secs = int((datetime.datetime.strptime(end_iso, _BATCH_TS_FMT)
               - datetime.datetime.strptime(start_iso, _BATCH_TS_FMT)).total_seconds())
    m, s = divmod(max(secs, 0), 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else (f"{m}m{s:02d}s" if m else f"{s}s")


def _batch_log_line(state: dict, st: dict, collected_at: str) -> str:
    """One-line `processing.log` summary of a collected batch's full lifecycle: submitted (this
    run's own clock, persisted in batch state at submit time) -> ended (Anthropic's own record
    of when processing finished) -> collected (right now) — the middle and last of those
    routinely differ by hours under D52's submit-and-exit design, since collection happens in
    a later, unrelated invocation that only reacts once it notices `ended`. Also carries
    Anthropic's own request-count breakdown (succeeded/errored/etc.), so a partially-failed
    batch is visible here even though `_finish_batch_item` reports each failure separately too."""
    submitted, ended = state.get("submitted_at"), st.get("ended_at")
    counts = st.get("request_counts") or {}
    count_bits = ", ".join(f"{v} {k}" for k, v in counts.items() if v)
    processed, idle = _fmt_span(submitted, ended), _fmt_span(ended, collected_at)
    bits = [
        f"BATCH {state['batch_id']}",
        f"submitted {submitted or '?'}",
        f"ended {ended or '?'}" + (f" (processed {processed})" if processed else ""),
        f"collected {collected_at}" + (f" (idle {idle})" if idle else ""),
    ]
    if count_bits:
        bits.append(count_bits)
    return " · ".join(bits)


async def _resume_batch(vault: Path, state: dict, pinned_skill: str | None, brief: str | None,
                        api_key: str, force: bool = False) -> dict:
    """Check a pending batch's status; collect and write it if `ended`, otherwise report
    progress and return without touching the vault.

    `state["backend"]` names which provider's batch this is (#530)."""
    backend = state["backend"]
    st = await batch_extract.status(state["batch_id"], api_key, backend=backend)
    if st["processing_status"] != "ended":
        counts = st.get("request_counts", {})
        done = sum(v for k, v in counts.items() if k != "processing")
        _say(f"A batch extraction is still processing "
             f"({done}/{len(state['shas'])} finished so far) — "
             + "add documents again later to check.")
        return {"results": [], "batch_pending": True}

    _say(f"→  batch {state['batch_id']} finished — collecting {len(state['shas'])} "
         f"document{'s' if len(state['shas']) != 1 else ''}…")
    collected = await batch_extract.collect(state["batch_id"], api_key, state["model"], backend=backend)
    collected_at = datetime.datetime.now(datetime.timezone.utc).strftime(_BATCH_TS_FMT)
    batch_meta = {"batch_id": state["batch_id"], "submitted_at": state.get("submitted_at"),
                 "ended_at": st.get("ended_at"), "collected_at": collected_at}

    results = []
    try:
        for sha in state["shas"]:
            skill_text, skill_label = _batch_skill(state, sha, pinned_skill)
            results.append(await _finish_batch_item(vault, sha, collected.get(sha), skill_text,
                                                     skill_label, brief, api_key,
                                                     model=state["model"], effort=state.get("effort"),
                                                     force=force, batch_meta=batch_meta,
                                                     backend=backend,
                                                     est_prompt_tokens=(state.get("est_prompt_tokens")
                                                                        or {}).get(sha)))
    except model_client.RateLimitError as e:
        # A repair-retry call (claude-api) hit a rate limit partway through collection. Leave
        # the batch state in place — already-written documents are safe (preflight's
        # already_extracted check skips them on the next pass) — so a later run finishes.
        _say(f"Rate limit reached during batch collection — {e} "
             f"{len(results)}/{len(state['shas'])} written; "
             + "add documents again to finish once it resets.")
        return {"results": results, "batch_pending": True}
    except model_client.ProviderAuthError as e:
        # A repair-retry call was refused (bad key, no credit). Same as a rate limit for the
        # vault — written documents are safe, the batch state stays for a later run — but the run
        # reports it as an auth stop, which re-running won't fix until the key or balance is.
        _say(f"The provider refused this run during batch collection — "
             f"{e} {len(results)}/{len(state['shas'])} written. "
             + "Fix the key or balance in Settings, then add documents again.")
        return {"results": results, "batch_pending": True, "auth_error": str(e)}

    _log(vault, _batch_log_line(state, st, collected_at))
    batch_extract.clear_state(vault)
    return {"results": results, "batch_pending": False}


async def _collect_pending_batch(vault: Path, state: dict, pinned_skill: str | None,
                                 brief: str | None, force: bool = False) -> dict:
    """Settle the investigation's pending batch, whatever extraction model is chosen now (D447):
    checked and collected with the key of the provider that holds it, not the current model's.

    A batch that can't be checked (no key for its provider, a network error, a key from another
    account) stays pending, so its documents are held back rather than sent and paid for twice.
    Returns `_resume_batch`'s answer; `expired` is set when the batch is past the time providers
    keep results, and its documents are then free to be extracted again."""
    from watchdog import auth
    backend = state["backend"]
    provider = model_client.provider_for_backend(backend)
    n = len(state["shas"])
    held = (f"Its {n} document{'s stay' if n != 1 else ' stays'} held back, so nothing is paid for "
            f"twice.")
    try:
        api_key = auth.get_api_key(provider)
        if not api_key:
            raise model_client.ModelError(
                f"it needs an API key for {auth.PROVIDERS[provider]['label']}; add one in Settings")
        _run.batch_key_label = auth.label_for_key(provider, api_key)
        return await _resume_batch(vault, state, pinned_skill, brief, api_key, force=force)
    except Exception as e:
        if batch_extract.results_expired(state):
            _say(f"The pending batch can no longer be collected: {e} Providers keep a batch's "
                 f"results for about a month. Its {n} document{'s' if n != 1 else ''} will be "
                 f"extracted again.")
            _log(vault, f"BATCH {state['batch_id']} given up: results no longer kept")
            batch_extract.clear_state(vault)
            return {"results": [], "batch_pending": False, "expired": True}
        was = state.get("key_label")
        key = f" It was submitted with the key \"{was}\"." if was else ""
        _say(f"The pending batch could not be checked: {e}{key} {held}")
        return {"results": [], "batch_pending": True}


async def _submit_batch(vault: Path, shas: list[str], brief: str | None, extract_model: str,
                        pinned_skill: str | None, extract_effort: str | None, concurrency: int,
                        classify_model: str, classify_pages: int, classify_backend: str | None,
                        api_key: str, force: bool = False, backend: str = "claude-batch",
                        classify_effort: str | None = None) -> dict:
    """Split the queue into sectioned (→ synchronous single-call backend, via the normal
    `_extract_document`) and whole-document (→ one batch submission) shas, run the former, then
    submit the latter and return — submit-and-exit, not blocking-poll (a batch can take up to
    24h; a *later* processing (`dig`) invocation collects it, see `_resume_batch`).

    Each document resolves its **own** skill through `_resolve_skill` (D144), so a batch may mix
    document types: the skill lives inside each request's own prompt blocks, which the Batches
    API treats as independent, so one submission carries them all. The per-sha skill is persisted
    in the batch state because collection happens in a *later* process, which has no other way to
    rebuild the right skill for a repair retry."""
    results: list[dict] = []
    batch_docs: list[dict] = []
    skills: dict[str, str] = {}          # sha -> skill label, persisted with the batch state
    # The spending limit (D324), before anything is classified, and again before the submission.
    # A batch is one request: once submitted, its whole cost lands when it is collected.
    msg = _spending_stop()
    if msg:
        _say(msg)
        return {"results": [], "batch_pending": False, "spending_limit": msg}
    sectioned_shas: list[str] = []
    whole_docs: list[tuple[str, dict]] = []
    for sha in shas:
        pf = preflight.run(vault, sha)
        if pf.get("error"):
            results.append(_fail(vault, sha, "", pf["error"]))
            continue
        if force and (pf.get("already_extracted") or pf.get("already_staged")):
            _say(f"↻  {pf.get('filename')}  re-extracting — note will be replaced")
        elif pf.get("already_extracted"):
            _say(f"–  {pf.get('filename')}  already extracted — skipping")
            (vault / ".watchdog" / "queue" / f"{sha}.json").unlink(missing_ok=True)
            results.append({"sha256": sha, "filename": pf.get("filename"), "status": "skipped"})
            continue
        elif pf.get("already_staged"):    # extracted already (#403 phase 1) — don't resubmit
            _say(f"–  {pf.get('filename')}  already extracted — pending commit")
            results.append({"sha256": sha, "filename": pf.get("filename"), "status": "skipped"})
            continue
        if section.run(vault, sha, model=extract_model, pf=pf, brief=brief).get("sectioned"):
            sectioned_shas.append(sha)
        else:
            whole_docs.append((sha, pf))

    # Resolve every whole-document skill up front, concurrently. Batch mode exists for large
    # drops, and an unpinned batch classifies per document (D144) — awaiting those one at a time
    # inside the loop above would serialize hundreds of round-trips before anything is submitted.
    # A pinned or sidecar-pinned document short-circuits without a call, so a homogeneous batch
    # still makes none of these.
    sem = asyncio.Semaphore(max(1, concurrency))

    async def _skill_for(pf: dict):
        async with sem:
            return await _resolve_skill(vault, pf, pinned_skill, classify_model, classify_pages,
                                        classify_backend, classify_effort, filename=pf["filename"])

    resolved = await asyncio.gather(*[_skill_for(pf) for _, pf in whole_docs])

    for (sha, pf), (skill_text, skill_label) in zip(whole_docs, resolved):
        text = _pages_text(pf["pages"])
        # Off the event loop — see the comment in `_simple_extract`.
        candidates = await asyncio.to_thread(_candidates_checklist, text, stored=pf.get("harvest"))
        prompt = prompts.build_extract_prompt(
            pages_text=text,
            skill_text=skill_text, sidecar=pf.get("sidecar"), brief=brief,
            known_document_types=pf.get("known_document_types", []), cache_ttl="1h",
            file_metadata=pf.get("file_metadata", {}), processing=pf.get("processing", {}),
            candidates=candidates, model=extract_model)
        batch_docs.append({"sha": sha, "prompt": prompt, "skill_label": skill_label})
        skills[sha] = skill_label

    if sectioned_shas:
        # A section's carry-forward depends on the previous section's result, so sectioned
        # extraction can't be an independent batch request on either provider — it always falls
        # back to that same provider's single-call backend (#530).
        sectioned_backend = ("claude-api" if model_client.provider_for_backend(backend) == "anthropic"
                             else "openai")
        _say(f"→  {len(sectioned_shas)} large document"
             f"{'s' if len(sectioned_shas) != 1 else ''} need sectioning — not batchable, "
             f"extracting via {sectioned_backend}")
        sem = asyncio.Semaphore(max(1, concurrency))

        @contextlib.asynccontextmanager
        async def _extra_section_slot():   # as in the direct path (D429)
            async with sem:
                yield
        _run.section_slot = _extra_section_slot

        async def _sectioned(sha: str) -> dict:
            async with sem:
                try:
                    _check_spend()
                    return await _extract_document(vault, sha, brief, extract_model, classify_model,
                                                   classify_pages, pinned_skill, extract_effort,
                                                   extract_backend=sectioned_backend,
                                                   classify_backend=classify_backend,
                                                   classify_effort=classify_effort, force=force)
                except SpendingLimitReached:      # queue file and section checkpoints stay
                    return {"sha256": sha, "filename": "", "status": "cancelled"}
        results.extend(await asyncio.gather(*[_sectioned(s) for s in sectioned_shas]))

    msg = _spending_stop()
    if msg:
        _say(msg)
        return {"results": results, "batch_pending": False, "spending_limit": msg}
    if not batch_docs:
        return {"results": results, "batch_pending": False}

    # Adjacent same-skill requests share the cached instructions+skill prefix (the `cache_control`
    # breakpoint sits on the skill block), so sorting by skill keeps a mixed batch's cache hit
    # rate close to a homogeneous one's. Correctness doesn't depend on it — only cost does.
    batch_docs.sort(key=lambda d: d["skill_label"])
    distinct = sorted({d["skill_label"] for d in batch_docs})
    labels = ", ".join(distinct) if len(distinct) <= 3 else f"{len(distinct)} skills"
    _say(f"→  submitting {len(batch_docs)} document"
         f"{'s' if len(batch_docs) != 1 else ''} as one batch ({labels})…")
    batch_id = await batch_extract.submit(vault, batch_docs, model=extract_model,
                                          effort=extract_effort, skills=skills,
                                          api_key=api_key, backend=backend)
    _say(f"Batch submitted  {batch_id} — this can take up "
         f"to a few hours (max 24h); "
         + "add documents again later to collect it.")
    return {"results": results, "batch_pending": True}


async def _run_batch(vault: Path, shas: list[str], brief: str | None, extract_model: str,
                     pinned_skill: str | None, extract_effort: str | None, concurrency: int,
                     classify_model: str, classify_pages: int,
                     classify_backend: str | None, backend: str = "claude-batch",
                     force: bool = False, classify_effort: str | None = None) -> dict:
    """Entry point for `run` when `extract_backend` is a batch-mode backend
    (`model_client.BATCH_BACKENDS`). Defense-in-depth guard beyond the operation's own check — a
    programmatic caller that skips the operation's validation still gets a clear error rather than a
    confusing downstream failure.

    A pinned skill is **not** required (D144): each document resolves its own skill before the
    batch is built, so a mixed-type drop batches fine. `pinned_skill` is still honoured as the
    run-wide default when a document has no sidecar pin of its own.

    Auth resolution branches by provider (#530): a Claude batch needs the subscription/api-key
    mode explicitly checked (the Batches API isn't available on subscription, D52) — every other
    provider in this codebase has no subscription mode at all, so it just needs its own stored
    key, the same resolution `_resolve_backend_auth` uses for a live call."""
    from watchdog import auth
    # One batch per investigation: a pending one is settled first, on its own provider's key,
    # whichever batch model is chosen now (D447).
    state = batch_extract.read_state(vault)
    if state is not None:
        out = await _collect_pending_batch(vault, state, pinned_skill, brief, force=force)
        if not out.get("expired"):
            return out
    provider = model_client.provider_for_backend(backend)
    # `run()` has already scoped key lookups to this investigation (`_begin_usage_run`), so its
    # choice of labelled key applies here too (D290).
    try:
        if provider == "anthropic":
            api_key = auth.resolve_auth().get("key")
        else:
            api_key = auth.get_api_key(provider)
    except auth.KeyChoiceError as e:   # the investigation's chosen key is gone (D290)
        raise model_client.ModelError(str(e)) from None
    _run.batch_key_label = auth.label_for_key(provider, api_key)
    if provider == "anthropic":
        if not api_key:
            raise model_client.ModelError(
                "claude-batch requires api-key auth mode — "
                + "switch to it in Settings")
    else:
        if not api_key:
            raise model_client.ModelError(
                f"the {backend} backend needs an API key — "
                + "add one in Settings")

    return await _submit_batch(vault, shas, brief, extract_model, pinned_skill, extract_effort,
                               concurrency, classify_model, classify_pages, classify_backend,
                               api_key, force=force, backend=backend, classify_effort=classify_effort)


def _nudge_skill_pin(results: list) -> None:
    """If every successfully-extracted document in a run classified to the same record skill,
    tell the reporter they could have skipped classification by choosing the skill (A4) — a batch of one
    filing type is the common case this tool targets, and the flag already exists but nothing
    surfaces that a run *was* homogeneous."""
    ok_skills = [r.get("record_skill") for r in results if r.get("status") == "ok"]
    distinct = {s for s in ok_skills if s}
    if len(ok_skills) > 1 and len(distinct) == 1:
        skill = next(iter(distinct))
        _say(f"All {len(ok_skills)} documents classified as {skill}. Next time, choosing that "
             "record skill in Add documents skips classification.")


def _lines(items: list) -> str:
    return "\n".join(f"- {x}" for x in items) if items else "_None._"


def _load_entity_names(vault: Path) -> dict:
    """id -> display name from the registry manifest, so the briefing's input names entities by
    name and never by id (#342). Tolerates a missing or unparseable manifest (returns {}, so
    callers just pass ids through)."""
    manifest_file = vault / ".watchdog" / "registry" / "manifest.json"
    if not manifest_file.exists():
        return {}
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {eid: entry.get("name", eid) for eid, entry in manifest.items() if isinstance(entry, dict)}


def _with_entity_names(results: list, names: dict) -> list:
    """Copies of briefing result rows with `new_entities`/`updated_entities` given as display
    names rather than registry ids, so the briefing model is never shown an id to echo."""
    out = []
    for r in results:
        r = dict(r)
        for key in ("new_entities", "updated_entities"):
            if key in r:
                r[key] = [names.get(x, x) for x in r[key]]
        out.append(r)
    return out


def _fts_add_note_safe(vault: Path, note_path: str, kind: str, title: str, text: str) -> None:
    """Best-effort full-text index update (#109) — never fails the ingest run over it."""
    try:
        from watchdog.pipeline.fulltext import add_note
        add_note(vault, note_path, kind, title, text)
    except Exception as e:
        print(f"  Warning: full-text index update failed for {note_path}: {e}", file=sys.stderr)


# Timeline-dedup calls in flight at once (#696); each colliding date is its own call and file.
_TIMELINE_DEDUP_CONCURRENCY = 5

# The calls of one post-processing step sent at once when they don't depend on each other (D438):
# synthesis's chunks, one reconcile round's slices and the merged entities' contradiction check.
# Lower on a Claude subscription, whose rate limit every investigation's run shares (D421).
_POST_CALL_CONCURRENCY = 5


def _post_call_limit(backend: str | None) -> int:
    """How many of one post-processing step's independent calls go out at once on `backend`."""
    if _shared_subscription_slots(backend):
        return max(1, min(_POST_CALL_CONCURRENCY, defaults.SUBSCRIPTION_CONCURRENCY))
    return _POST_CALL_CONCURRENCY


async def _side_by_side(items: list, call, limit: int) -> list:
    """`await call(i, item)` for every item, at most `limit` at once, answers in item order (D438).
    Once one raises, items not yet started are not started (their answer is None); those under way
    finish, since a call already sent is paid for either way. Then the first exception, in item
    order, is raised."""
    gate = asyncio.Semaphore(max(1, limit))
    failed = asyncio.Event()

    async def _one(i: int, item):
        async with gate:
            if failed.is_set():
                return None
            try:
                return await call(i, item)
            except Exception:
                failed.set()
                raise

    got = await asyncio.gather(*(_one(i, item) for i, item in enumerate(items)),
                               return_exceptions=True)
    for g in got:
        if isinstance(g, BaseException):
            raise g
    return got

# Most items one timeline-dedup, timeline-precision or request-dedup call is shown. A larger set is
# split into calls of this size, sorted first so near-identical wording tends to share a call;
# duplicates that land in different calls stay separate, which is the safe direction for a pass
# that may only ever merge.
_DEDUP_MAX_ITEMS = 200


def _chunked(items: list, size: int | None = None) -> list[list[int]]:
    """Index windows of at most `size` (default `_DEDUP_MAX_ITEMS`) over `items`, in order."""
    size = size or _DEDUP_MAX_ITEMS
    return [list(range(i, min(i + size, len(items)))) for i in range(0, len(items), size)]


def _offset_groups(groups, window: list[int]) -> list[dict]:
    """Translate a dedup call's keep/duplicates indices, local to `window`, into indices into the
    full list. An out-of-range local index is dropped."""
    out = []
    for g in groups if isinstance(groups, list) else []:
        if not isinstance(g, dict) or not _valid_index(g.get("keep"), len(window)):
            continue
        dups = g.get("duplicates") if isinstance(g.get("duplicates"), list) else []
        out.append({"keep": window[g["keep"]],
                    "duplicates": [window[d] for d in dups if _valid_index(d, len(window))]})
    return out

# Commit passes of at most this many documents persist the registries after every document, as
# they always did; larger ones persist every 50 (`write_vault.RegistryBatch`, D239).
_PER_DOCUMENT_FLUSH_MAX = 50

# Most entities one synthesis call rewrites (#696). The output — a summary and analysis per entity —
# grows with this, so it is bounded by count as well as by input size.
_SYNTHESIS_MAX_ENTITIES = 25

# Key facts kept per document at each briefing condensation step (#696); None keeps them all.
_BRIEFING_FACT_LEVELS = (None, 5, 3, 2, 1, 0)


def _fit_briefing_alerts(neardup_alerts: list, contradiction_flags: list, budget: int
                         ) -> tuple[list, list, int]:
    """The alert lists ride in the briefing prompt and grow with the batch, so they come out of
    its budget first, held to a quarter of it between them. A list cut short ends with a count of
    what was left out, so the model knows it sees only part of it; the log entry and the entity
    notes still carry every one. Returns the two lists and the budget left for the rest."""
    size = chunking.json_size
    dups, flags = neardup_alerts, contradiction_flags
    if size(dups) + size(flags) > budget // 4:
        def _cut(items: list) -> list:
            kept = (chunking.pack(items, budget // 8) or [[]])[0]
            if size(kept) > budget // 8:        # one item alone too big: pack keeps it whole
                kept = []
            if len(kept) < len(items):
                kept = kept + [{"more_not_shown": len(items) - len(kept)}]
            return kept
        dups, flags = _cut(dups), _cut(flags)
    return dups, flags, budget - size(dups) - size(flags)


def _fit_briefing_inputs(results: list, scratchpads: list, budget: int
                         ) -> tuple[list, list, dict | None]:
    """Shrink the briefing's input until it fits one call of `budget` characters (#696).

    A batch too large for one call is first read in groups (`_read_in_groups`, D507); this is for
    what is left when a group could not be read, or when the rows alone are too many. The input
    then degrades in steps, stopping at the
    first that fits: every document's key facts, then five per document, taken from across it (D507),
    three, two, one, then none; past that, the per-document rows are replaced by a tally by document type and date range
    plus as many rows as still fit. Scratchpads take whatever room the results leave, whole and in
    order. Nothing here is lost from the vault — every fact is still in its document and entity
    notes — only from the briefing's view of the batch.

    Returns ``(results, scratchpads, condensed)``, where `condensed` is None when nothing had to
    give, else a description the prompt passes to the model so it summarizes rather than lists."""
    from watchdog.pipeline.briefing_input import spread
    size = chunking.json_size
    pads_size = sum(len(p) for p in scratchpads)
    if size(results) + pads_size <= budget:
        return results, scratchpads, None

    fitted, level = None, ""
    for cap in _BRIEFING_FACT_LEVELS[1:]:
        trimmed = [{**r, "key_facts": spread(r.get("key_facts", []), cap)} for r in results]
        if cap == 0:
            trimmed = [{k: v for k, v in r.items() if k not in ("key_facts", "new_entities",
                                                                "updated_entities")}
                       | {"new_entity_count": len(r.get("new_entities") or [])} for r in trimmed]
        if size(trimmed) <= budget * 0.75:
            fitted = trimmed
            level = (f"{cap} key fact{'s' if cap != 1 else ''} per document" if cap
                     else "no key facts, one row per document")
            break
    if fitted is None:
        by_type: dict[str, int] = {}
        for r in results:
            t = r.get("document_type") or "unknown"
            by_type[t] = by_type.get(t, 0) + 1
        dates = sorted(d for d in (r.get("date") for r in results) if d)
        rows = [{"title": r.get("title") or r.get("filename"), "document_type": r.get("document_type"),
                 "date": r.get("date")} for r in results]
        sample = chunking.pack(rows, int(budget * 0.5))[0] if rows else []
        fitted = [{"batch_summary": {"documents": len(results), "by_document_type": by_type,
                                     "date_range": [dates[0], dates[-1]] if dates else None,
                                     "rows_shown": len(sample)}},
                  *sample]
        level = f"tally by document type plus {len(sample)} of {len(results)} rows"

    room = budget - size(fitted)
    pads: list[str] = []
    for pad in scratchpads:
        if len(pad) > room:
            break
        pads.append(pad)
        room -= len(pad)
    if len(pads) < len(scratchpads):
        level += f"; {len(pads)} of {len(scratchpads)} scratchpads"
    return fitted, pads, {"level": level, "documents": len(results)}


# Most documents a briefing lists with their summaries; the Documents screen has the rest.
_BRIEFING_DOCUMENTS_MAX = 100


def _briefing_documents(index, results: list) -> str:
    """The briefing's last section (D485): each document as a folded callout, its title linked to
    its note, opening on the summary already stored for it. Written by code, so a briefing's own
    account never has to list what came in."""
    from watchdog.pipeline.write_vault import _defang, _defang_links
    items = []
    for r in results[:_BRIEFING_DOCUMENTS_MAX]:
        sha = r.get("sha256")
        rec = index.documents.get(sha) or {}
        title = _defang(rec.get("title") or r.get("filename") or "Untitled document").replace("|", "-")
        note = rec.get("document_note")
        head = f"[[{note}|{title}]]" if note else title
        head += "".join(f" · {_defang(str(x))}" for x in (r.get("document_type"), r.get("date")) if x)
        summary = _defang_links(((index.document(sha) or {}) if sha else {}).get("summary") or "").strip()
        lines = [f"[!summary]- {head}", "", *(summary or "No summary was written.").splitlines()]
        items.append("\n".join(f"> {line}".rstrip() for line in lines))
    if len(results) > len(items):
        items.append(f"And {len(results) - len(items)} more, under Documents.")
    return "## Documents added\n\n" + "\n\n".join(items) + "\n" if items else ""


def _briefing_coverage(index, documents: int, partial: int, hard_to_read: list[str]) -> str:
    """One line on what this briefing may have missed, or "" (D507)."""
    from watchdog.pipeline.write_vault import _defang
    said = []
    if partial:
        said.append("This briefing was written from a shortened view of "
                    + (f"{partial} of the {documents} documents" if partial < documents else "the documents")
                    + ", because there was too much to read at once")
    if hard_to_read:
        links = []
        for sha in hard_to_read[:3]:
            rec = index.documents.get(sha) or {}
            title = _defang(rec.get("title") or rec.get("filename") or "").replace("|", "-")
            links.append(f"[[{rec['document_note']}|{title}]]" if rec.get("document_note") else title)
        more = f" and {len(hard_to_read) - 3} more" if len(hard_to_read) > 3 else ""
        said.append("Watchdog may have missed things in " + ", ".join(x for x in links if x) + more
                    + ": some pages were hard to read, or few facts were found")
    return "".join(f"{s}. " for s in said).strip()


def _briefing_review_lines(neardup_alerts: list, n_new_requests: int) -> list[str]:
    """One line per kind of thing this batch left to look at, counted by code (D485). Where
    documents disagree is not here: most of that is noise, and what is not is under Worth your
    time, added once Review's items have been judged (`_add_worth_to_briefing`, D492)."""
    def names(items: list) -> str:
        seen = list(dict.fromkeys(str(x) for x in items if x))
        return ", ".join(seen[:3]) + (f" and {len(seen) - 3} more" if len(seen) > 3 else "")

    lines = []
    if n := len(neardup_alerts):
        lines.append(f"{n} possible duplicate{'s' if n != 1 else ''} of an earlier document: "
                     + names([a.get("filename") for a in neardup_alerts]))
    if n_new_requests:
        lines.append(f"{n_new_requests} document{'s' if n_new_requests != 1 else ''} mentioned that "
                     "you could ask for: see [[requests|requests.md]]")
    return lines


def _write_briefing(vault: Path, b: dict, results: list, neardup_alerts: list,
                    contradiction_flags: list, n_new_requests: int = 0,
                    fact_refs: dict | None = None, found: list[str] = (), partial: int = 0,
                    hard_to_read: list[str] = ()) -> str:
    """Write the briefing's page, its sidecar and the run's `log.md` entry from the model's answer
    `b` (`schemas.BRIEFING`). The model writes the headline, the account, what the new documents
    change, what they leave out and at most three next steps; the lines about Review and the
    documents' summaries are added here, as are `found` (answers the gap check turned up) and a
    line at the top when `partial` documents were not read in full or some were `hard_to_read`."""
    from watchdog.pipeline import citations, entity_facts, support
    from watchdog.pipeline.write_vault import _defang, _frontmatter
    # Citations (D283): each `[f:3a9c]` the model wrote becomes a link to the fact's line in its
    # document note, through the map of the short refs the prompt showed. One the map does not
    # hold, or whose fact is gone, is left out and counted; uncited sentences stay as written.
    index = entity_facts.FactIndex(vault)
    cite_stats = citations.new_stats()

    # Each fact is looked up once: `FactIndex.fact` searches the whole investigation.
    refs = fact_refs or {}
    cited = support.renderer(refs, index.facts_by_id(refs.values()), index.entities, cite_stats)

    def items(key: str) -> list[str]:
        return [x for x in map(cited, b.get(key) or []) if x]

    # The headline names the briefing in lists and in the page's heading, so it is plain text.
    headline = _defang(citations.SHORT_RUN_RE.sub("", b.get("headline") or "")).lstrip("# ").rstrip(". ")
    if not headline:
        headline = f"{len(results)} document{'s' if len(results) != 1 else ''} added"

    now = datetime.datetime.now()
    slug = now.strftime("%Y-%m-%d-%H-%M")
    base, n = slug, 1
    while (vault / "briefings" / f"{slug}.md").exists():
        # Two finalizes inside one minute: keep the earlier briefing rather than overwrite it.
        n += 1
        slug = f"{base}-{n}"
    n_new = len({e for r in results for e in r.get("new_entities") or []})

    parts = []
    if note := _briefing_coverage(index, len(results), partial, hard_to_read):
        parts.append(f"*{note}*\n")
    lead = len(parts)
    for part in b.get("account") or []:
        text = cited(part.get("text"))
        heading = _defang(citations.SHORT_RUN_RE.sub("", part.get("heading") or "")).strip("# ")
        if text:
            parts.append(f"## {heading}\n\n{text}\n" if heading else f"{text}\n")
    if changes := items("changes")[:5]:
        # Straight after the opening: with an investigation under way, it is what the reader wants.
        parts.insert(lead + 1, f"## What this changes\n\n{_lines(changes)}\n")
    if stories := items("story_ideas")[:2]:
        parts.append(f"## Could be a story\n\n{_lines(stories)}\n")
    if not_shown := items("not_shown"):
        parts.append(f"## Looked for and not found\n\n{_lines(not_shown)}\n")
    if found:
        parts.append(f"## Answered elsewhere in the documents\n\n{_lines(list(found))}\n")
    if next_steps := items("next_steps")[:3]:
        parts.append("## What to do next\n\n"
                     + "\n".join(f"{i}. {x}" for i, x in enumerate(next_steps, 1)) + "\n")
    # Its length as a reader counts it, without the citations.
    words = len(re.sub(r" \(\[\[[^)]*\]\]\)", "", " ".join([headline, *parts])).split())
    if review := _briefing_review_lines(neardup_alerts, n_new_requests):
        parts.append(f"## Also in Review\n\n{_lines(review)}\n")
    if documents := _briefing_documents(index, results):
        parts.append(documents)
    body = _frontmatter({"title": headline, "date": now.isoformat(timespec="seconds"),
                         "files_ingested": len(results), "new_entities": n_new}) \
        + f"\n# {headline}\n\n" + "\n".join(parts)
    (vault / "briefings").mkdir(exist_ok=True)
    (vault / "briefings" / f"{slug}.md").write_text(body, encoding="utf-8")
    # The short-ref map and what the citations resolved to, kept with the briefing (D283).
    from watchdog.pipeline.write_vault import _write_json_atomic
    (vault / ".watchdog" / "briefings").mkdir(parents=True, exist_ok=True)
    _write_json_atomic(vault / ".watchdog" / "briefings" / f"{slug}.json",
                       {"version": 1, "briefing": f"briefings/{slug}.md",
                        # What the Overview and a session's primer show for this briefing.
                        "status": headline, "words": words,
                        # What it leaves open, for the next briefing to answer (D507).
                        "open": [citations.strip_short(x) for x in b.get("not_shown") or [] if isinstance(x, str)][:5],
                        "fact_refs": dict(sorted((fact_refs or {}).items())),
                        "citations": cite_stats})
    _fts_add_note_safe(vault, f"briefings/{slug}", "briefing", headline, body)

    entry = (f"\n## {now.strftime('%Y-%m-%d %H:%M')} — Ingest\n\n"
             f"- **Files:** {len(results)} processed\n- **New entities:** {n_new}\n"
             f"- **Briefing:** [[briefings/{slug}|{headline.replace('|', '-')}]]\n")
    if contradiction_flags:
        entry += f"- **Contradictions flagged:** {len(contradiction_flags)}\n"
    if _run.usage:   # (F5, #222) — _post_ingest's own calls (synthesis/timeline-dedup/briefing)
        totals = _usage_totals(_run.usage)   # are already recorded by the time this runs
        cost = f" · ~${totals['cost_usd']:.4f}" if totals.get("cost_usd") else ""
        entry += (f"- **Usage:** {totals['input_tokens']:,} in / "
                 f"{totals['output_tokens']:,} out tokens{cost}\n")
    log_path = vault / "log.md"
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(entry)
    _fts_add_note_safe(vault, "log", "log", "Run log", log_path.read_text(encoding="utf-8"))
    return f"briefings/{slug}.md"


def _add_worth_to_briefing(vault: Path, briefing: str, items: list[dict]) -> None:
    """Name in the briefing the items its batch put on Review's list (D492), ahead of the lines on
    the rest of Review. The pass that chooses them runs after the briefing is written."""
    from watchdog.pipeline.write_vault import _defang, _defang_links
    p = vault / briefing
    body = p.read_text(encoding="utf-8")
    text = ("## Worth your time\n\n" + _lines([f"**{_defang(it['title'])}**: {_defang_links(it['why'])}" for it in items])
            + "\n\n")
    at = next((i for i in (body.find(f"\n{h}\n") for h in ("## Also in Review", "## Documents added")) if i >= 0), None)
    body = f"{body.rstrip()}\n\n{text}" if at is None else f"{body[:at + 1]}{text}{body[at + 1:]}"
    p.write_text(body, encoding="utf-8")


def _valid_index(i, n: int) -> bool:
    return isinstance(i, int) and not isinstance(i, bool) and 0 <= i < n


def _select_kept(events: list[dict], groups) -> list[dict]:
    """Map the timeline-dedup model's `groups` back to the original event objects (deduped, in
    original order). Each surviving event carries the union of its own and its dropped duplicates'
    `entity_ids` (#237) — so entity attribution survives a cross-document collapse regardless of
    which restatement the model kept. An index the model never placed in any group is preserved
    as-is; falls back to all events when the output is unusable — dedup must never lose events. The
    originals carry the authoritative page/basis/source_sha256."""
    if not isinstance(groups, list):
        return events
    n = len(events)
    survivors: dict[int, list[int]] = {}   # keep index -> its duplicate indices
    for g in groups:
        if not isinstance(g, dict):
            continue
        ki = g.get("keep")
        if not _valid_index(ki, n) or ki in survivors:
            continue
        dups = g.get("duplicates")
        # Two events are the same only when both ends of their dates match (D330): a range and a
        # single date filed under the same start, or two ranges ending apart, are never folded.
        end = timeline.event_end(events[ki])
        survivors[ki] = [di for di in dups if _valid_index(di, n) and di != ki
                         and timeline.event_end(events[di]) == end] if isinstance(dups, list) else []
    dropped = {di for dups in survivors.values() for di in dups}

    kept: list[dict] = []
    for i, ev in enumerate(events):
        if i in survivors:
            merged = dict(ev)
            entity_ids = list(merged.get("entity_ids", []))
            for di in survivors[i]:
                for eid in events[di].get("entity_ids", []):
                    if eid not in entity_ids:
                        entity_ids.append(eid)
            if "entity_ids" in merged or entity_ids:
                merged["entity_ids"] = entity_ids
            kept.append(merged)
        elif i not in dropped:
            kept.append(ev)   # model never placed it — keep rather than lose it
    return kept or events


def _apply_request_dedup(vault: Path, open_: list[dict], groups) -> int:
    """Map the request-dedup model's `groups` (indices into `open_`, keep/duplicates like
    TIMELINE_DEDUP) onto rids and fold each group's duplicates into its `keep` via
    `requests.merge_duplicates` — same index-validation discipline as `_select_kept`: an index
    the model gets wrong (out of range, self-referential, already folded away by an earlier
    group in this same pass) is dropped rather than guessed at. Returns the total folded."""
    if not isinstance(groups, list):
        return 0
    n = len(open_)
    folded = 0
    for g in groups:
        if not isinstance(g, dict):
            continue
        ki = g.get("keep")
        if not _valid_index(ki, n):
            continue
        dups = g.get("duplicates")
        if not isinstance(dups, list):
            continue
        dup_rids = [open_[di]["rid"] for di in dups if _valid_index(di, n) and di != ki]
        if dup_rids:
            folded += requests.merge_duplicates(vault, open_[ki]["rid"], dup_rids)
    return folded


async def _relationship_labels(vault: Path, batch_shas: list[str], model: str,
                               backend: str | None, effort: str | None) -> int:
    """Group the wordings of each pair this batch touched (D291). Returns the number of new
    groups. A failed call leaves its pairs unevaluated, so the next run that touches them asks
    again; the notes and graph show every wording apart meanwhile."""
    from watchdog.pipeline import entity_notes, relationships
    if not batch_shas:
        return 0
    view = relationships.View(vault)
    items = view.pending(batch_shas)
    if not items:
        return 0
    _say(f"→  comparing relationship wordings for {len(items)} "
         f"pair{'s' if len(items) != 1 else ''}…")
    answers: dict[int, dict] = {}
    model_id = None
    for window in relationships.chunks(items):
        try:
            r = await _call_model(
                task="relationship-labels", model=model, backend=backend,
                schema=schemas.RELATIONSHIP_LABELS, effort=effort, vault=vault,
                prompt=prompts.build_relationship_labels_prompt([items[i] for i in window],
                                                                view.entities))
        except model_client.CALL_FAILURES as e:
            _log(vault, f"WARN relationship labels: {len(window)} pair(s) not compared — {e}")
            if isinstance(e, (model_client.RateLimitError, model_client.ProviderAuthError)):
                break
            continue
        model_id = r.model
        for i in window:
            answers[i] = {}
        for p in r.parsed.get("pairs") or []:
            n = p.get("pair") if isinstance(p, dict) else None
            if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= len(window):
                answers[window[n - 1]] = p
    if not answers:
        return 0
    try:
        res = relationships.apply(vault, items, answers, model=model_id, run=_run.run_id)
    except OSError as e:
        _log(vault, f"WARN relationship labels not saved: {e}")
        return 0
    if res["dropped"]:
        _log(vault, f"WARN relationship labels: {res['dropped']} proposed group(s) failed the checks "
                    "and were kept apart")
    if res["entities"]:
        entity_notes.refresh(vault, res["entities"])
    if res["grouped"]:
        n = len(res["grouped"])
        _say(f"   grouped the wordings of {n} relationship{'s' if n != 1 else ''}")
    return len(res["grouped"])


async def _date_pass(vault: Path, shas: list[str], finalizer_overrides: dict | None,
                     post_model: str, post_backend: str | None, post_effort: str | None) -> dict:
    """The date chore (D330), the first housekeeping pass (`housekeeping.run_chore`): the staged
    facts whose printed date code could not settle (`dates.sanitize`) go to the model with their
    fact and their document's date, and code checks every answer before writing it into the
    staged extraction. Runs on the timeline stage's model, after reconciliation and before the
    commit. No call when nothing is pending, and none at the spending limit; a failed call leaves
    its dates as code read them (the year of an ambiguous one, else off the timeline) and never
    holds up the commit."""
    from watchdog.pipeline import dates, housekeeping
    items = dates.pending_items(vault, shas)
    if not items:
        return {"resolved": 0, "undated": 0}
    fo = finalizer_overrides or {}
    model = fo.get("timeline_model", post_model)
    backend = fo.get("timeline_backend", post_backend)
    warn = lambda m: (_say(f"   ⚠  {m}"), _log(vault, f"WARN {m}"))  # noqa: E731
    msg = _spending_stop()
    if msg:
        warn(f"dates: {len(items)} not settled — {msg}")
        return {"resolved": 0, "undated": len(items), "spending_limit": msg}
    progress.emit("stage", stage="dates", done=None, total=None)
    _say(f"→  reading {len(items)} date{'s' if len(items) != 1 else ''} code could not settle…")

    async def call(*, task, schema, prompt, detail):
        return await _call_model(task=task, model=model, backend=backend, schema=schema,
                                 prompt=prompt, effort=post_effort, detail=detail, vault=vault)

    res = await housekeeping.run_chore(
        dates.CHORE, items, call=call, stop=_spending_stop, failures=model_client.CALL_FAILURES,
        halting=(model_client.RateLimitError, model_client.ProviderAuthError))
    try:
        applied = dates.apply(vault, items, res)
    except OSError as e:
        warn(f"dates not saved — {e}")
        return {"resolved": 0, "undated": len(items)}
    left = applied["undated"] + len(res.unanswered)
    if applied["resolved"]:
        _say(f"   placed {applied['resolved']} date{'s' if applied['resolved'] != 1 else ''} on the "
             "timeline, marked as inferred")
    if res.rejected:
        _log(vault, f"WARN dates: {res.rejected} answer(s) failed the checks and were not used")
    if res.error or res.stopped:
        warn(f"dates: {len(res.unanswered)} not settled this run — {res.stopped or res.error}")
    if left:
        _log(vault, f"WARN dates: {left} fact(s) kept without a full date (left off the timeline, or "
                    "placed at the year only)")
    return {**applied, "rejected": res.rejected, "unanswered": len(res.unanswered)}


async def _run_chore(vault: Path, chore, items: list, *, model: str, backend: str | None,
                     effort: str | None, what: str, stage: str):
    """One housekeeping chore (`housekeeping.run_chore`) on `model`, with the spending limit checked
    before its first call too (D324). Returns the `ChoreResult`, or None when the limit stopped it
    before any call — every item then stays as code left it. `what` names the items in messages."""
    from watchdog.pipeline import housekeeping
    msg = _spending_stop()
    if msg:
        _say(f"   ⚠  {what}: {len(items)} not settled — {msg}")
        _log(vault, f"WARN {what}: {len(items)} not settled — {msg}")
        return None
    progress.emit("stage", stage=stage, done=None, total=None)

    async def call(*, task, schema, prompt, detail):
        return await _call_model(task=task, model=model, backend=backend, schema=schema,
                                 prompt=prompt, effort=effort, detail=detail, vault=vault)

    res = await housekeeping.run_chore(
        chore, items, call=call, stop=_spending_stop, failures=model_client.CALL_FAILURES,
        halting=(model_client.RateLimitError, model_client.ProviderAuthError))
    if res.rejected:
        _log(vault, f"WARN {what}: {res.rejected} answer(s) failed the checks and were not used")
    if res.error or res.stopped:
        _say(f"   ⚠  {what}: {len(res.unanswered)} not settled this run — {res.stopped or res.error}")
        _log(vault, f"WARN {what}: {len(res.unanswered)} not settled this run — "
                    f"{res.stopped or res.error}")
    return res


async def _fact_tag_pass(vault: Path, shas: list[str], finalizer_overrides: dict | None,
                         post_model: str, post_backend: str | None, post_effort: str | None) -> dict:
    """Fact tags that name no entity of their document (D333), first in finalize, before the
    exact-name fold: post-flight already pointed near misses at the id meant (#757); the rest go to
    the model (`fact_tags.CHORE`, on the reconciliation model) with the document's entities, and
    code checks every answer. Logs the batch's dangling-tag rate every run, before and after.
    No call when nothing dangles, or at the spending limit; a failure leaves the tags dropped as
    before and never holds up the commit."""
    from watchdog.pipeline import fact_tags
    if not shas:
        return {"tags": 0, "dangling": 0}
    try:
        before = fact_tags.stats(vault, shas)
        items = fact_tags.pending_items(vault, shas)
    except OSError as e:
        _log(vault, f"WARN fact tags not checked — {e}")
        return {"tags": 0, "dangling": 0}
    out = {**before, "retagged": 0, "facts": 0, "unmatched": 0}
    if items:
        fo = finalizer_overrides or {}
        n = len(items)
        _say(f"→  matching {n} fact tag{'s' if n != 1 else ''} that name no entity of their document…")
        res = await _run_chore(vault, fact_tags.CHORE, items,
                               model=fo.get("reconciliation_model", post_model),
                               backend=fo.get("reconciliation_backend", post_backend),
                               effort=post_effort, what="fact tags", stage="fact-tags")
        if res is not None:
            try:
                out.update(fact_tags.apply(vault, items, res))
            except OSError as e:
                _log(vault, f"WARN fact tags not saved — {e}")
            out["rejected"], out["unanswered"] = res.rejected, len(res.unanswered)
        if out["facts"]:
            f = out["facts"]
            _say(f"   filed {f} more fact{'s' if f != 1 else ''} under the entity the document meant, "
                 "marked as inferred")
    if before["tags"]:
        after = fact_tags.stats(vault, shas)["dangling"]
        rate = 100 * before["dangling"] / before["tags"]
        _log(vault, f"FACT TAGS {before['dangling']} of {before['tags']} ({rate:.1f}%) named no entity "
                    f"of their document; {out['retagged']} matched by the model, {after} dropped")
        out["dropped"] = after
    return out


async def _request_source_pass(vault: Path, out: dict, model: str, backend: str | None,
                               effort: str | None) -> None:
    """Group the open requests' likely sources across wordings (D334, `request_sources.CHORE`, on
    the request-dedup model), recording a source → group mapping beside the ledger. No call when
    every open source was put to the model before; a failed call leaves its sources ungrouped and
    unevaluated, for the next post-processing."""
    from watchdog.pipeline import request_sources
    try:
        items = request_sources.items(requests.open_requests(vault), request_sources.load(vault))
    except OSError as e:
        _log(vault, f"WARN request sources not grouped — {e}")
        return
    if not items:
        return
    n = sum(1 for it in items if it["new"])
    _say(f"→  grouping {n} new likely source{'s' if n != 1 else ''} of document requests…")
    res = await _run_chore(vault, request_sources.CHORE, items, model=model, backend=backend,
                           effort=effort, what="request sources", stage="request-sources")
    if res is None:
        return
    try:
        applied = request_sources.apply(vault, items, res, model=res.model or model, run=_run.run_id)
    except OSError as e:
        _log(vault, f"WARN request sources not saved — {e}")
        return
    if applied["dropped"]:
        _log(vault, f"WARN request sources: {applied['dropped']} proposed group(s) joined sources "
                    "you showed apart and were not used")
    if applied["grouped"]:
        g = len(applied["grouped"])
        out["request_source_groups"] = g
        _say(f"   grouped the likely sources of document requests into {g} "
             f"place{'s' if g != 1 else ''} named in several ways")


async def _worth_pass(vault: Path, out: dict, brief: str | None, model: str, backend: str | None,
                      effort: str | None) -> None:
    """Put each new open contradiction, inferred link, document request and document's reading notes
    in its place (D492, D506,
    `worth.chore`, on the request-dedup model): worth the reporter's time, set aside with a reason,
    or left where it is. When that proposes more than a short list holds, a second call chooses
    which join (`worth.shortlist_chore`); if it fails, all of them do. No call when nothing is new;
    a failed call leaves its items unjudged for the next post-processing."""
    from watchdog.pipeline import worth
    try:
        found = worth.candidates(vault)
        data = worth.load(vault)
    except OSError as e:
        _log(vault, f"WARN Review not sorted — {e}")
        return
    if worth.too_new(data):
        return
    items = worth.pending(found, data)
    titles = [e["title"] for e in worth.on_list(found, data) if e.get("title")]
    judged: dict[str, dict] = {}
    used = None
    if items:
        n = len(items)
        _say(f"→  sorting {n} new item{'s' if n != 1 else ''} in Review…")
        res = await _run_chore(vault, worth.chore(brief, titles), items, model=model, backend=backend,
                               effort=effort, what="Review items", stage="review-worth")
        if res is not None:
            used = res.model
            judged = {items[i]["rid"]: v for i, v in res.settled.items()}
            proposed = [rid for rid, v in judged.items() if v["place"] == worth.WORTH]
            if worth.needs_shortlist(len(proposed), len(titles)):
                chosen = await _run_chore(vault, worth.shortlist_chore(brief, titles),
                                          [judged[rid] for rid in proposed], model=model, backend=backend,
                                          effort=effort, what="Review's list", stage="review-worth")
                for i, keep in (chosen.settled if chosen is not None else {}).items():
                    if not keep:
                        judged[proposed[i]] = {"place": worth.OTHER, "title": "", "why": "", "held": []}
    before = {rid for rid, v in data["items"].items() if isinstance(v, dict) and v.get("place") == worth.WORTH}
    try:
        n = worth.record(vault, found, judged, model=used or model, run=_run.run_id)
        new = [v for rid, v in judged.items() if v["place"] == worth.WORTH and rid not in before]
        out["worth"] = {"new": len(new), "set_aside": sum(n[p] for p in worth.SET_ASIDE)}
        if new and out.get("briefing"):
            _add_worth_to_briefing(vault, out["briefing"], new)
    except OSError as e:
        _log(vault, f"WARN Review not sorted — {e}")
        return
    if new:
        _say(f"   {len(new)} worth your time, {out['worth']['set_aside']} set aside")


async def _role_target_pass(vault: Path, shas: list[str], finalizer_overrides: dict | None,
                            post_model: str, post_backend: str | None, post_effort: str | None) -> dict:
    """Relationship targets named by an id no entity has (D332), on the staged extractions after
    reconciliation and before the commit: code's exact matches first, silently, then the model
    for the rest (`role_targets.CHORE`, on the reconciliation model, which judges identity
    elsewhere). Code checks every answer. No call when nothing is left, or at the spending limit;
    a failure leaves the targets as leads and never holds up the commit."""
    from watchdog.pipeline import role_targets
    out = {"exact": 0, "matched": 0, "unmatched": 0}
    if not shas:
        return out
    try:
        batch = role_targets.Batch(vault, shas)
        out["exact"] = role_targets.resolve_exact(batch)
        items = role_targets.pending_items(batch)
    except OSError as e:
        _log(vault, f"WARN relationship targets not checked — {e}")
        return out
    if not items:
        return out
    fo = finalizer_overrides or {}
    n = len(items)
    _say(f"→  matching {n} relationship target{'s' if n != 1 else ''} named by an unknown id…")
    res = await _run_chore(vault, role_targets.CHORE, items,
                           model=fo.get("reconciliation_model", post_model),
                           backend=fo.get("reconciliation_backend", post_backend),
                           effort=post_effort, what="relationship targets", stage="role-targets")
    if res is None:
        return {**out, "unanswered": n}
    try:
        applied = role_targets.apply(batch, items, res)
    except OSError as e:
        _log(vault, f"WARN relationship targets not saved — {e}")
        return out
    if applied["matched"]:
        m = applied["matched"]
        _say(f"   matched {m} relationship target{'s' if m != 1 else ''} to an existing entity, "
             "marked as inferred")
    return {**out, **applied, "rejected": res.rejected, "unanswered": len(res.unanswered)}


def _stage_stop(vault: Path, out: dict) -> bool:
    """Whether post-processing stops before its next model stage at the spending limit (D324).
    Once stopped it stays stopped. Sets `out["error"]`, so the batch's inputs are kept and the
    next post-processing redoes what was skipped, as after a rate limit."""
    if out.get("spending_limit"):
        return True
    msg = _spending_stop()
    if not msg:
        return False
    out["spending_limit"] = msg
    out["error"] = msg
    _say(msg)
    _log(vault, f"SPENDING LIMIT {msg}")
    return True


async def _read_in_groups(vault: Path, rows: list, results: list, pads: dict[str, str], index, brief: str | None,
                          model: str, backend: str | None, effort: str | None, budget: int
                          ) -> tuple[list, list, list[int]]:
    """Read a batch too large for one briefing call a group at a time (D507): related documents
    together, each with all its facts, one call a group, side by side. Returns the notes each
    group's call wrote (``[{"documents", "notes"}]``), the rows the briefing is then given (a
    document whose group was read has no facts of its own, its notes stand for them), and the
    positions of the documents not read in full. A group whose call fails keeps its facts, for
    `_fit_briefing_inputs` to thin. With one group there is nothing to divide: its thinned row
    goes to the briefing itself."""
    from watchdog.pipeline import briefing_input
    shas = [r.get("sha256") or "" for r in results]
    full = [{**row, **({"reading_notes": pads[sha]} if pads.get(sha) else {})} for row, sha in zip(rows, shas)]
    fitted = [briefing_input.fit_row(row, budget) for row in full]
    thinned = [i for i, (_row, cut) in enumerate(fitted) if cut]
    groups = briefing_input.reading_groups([row for row, _cut in fitted], shas, index, budget)
    if len(groups) < 2:
        return [], [row for row, _cut in fitted], thinned
    _say(f"   large batch — reading {len(rows)} documents in {len(groups)} groups…")
    names = _load_entity_names(vault)
    finished = 0

    async def _read(i: int, group: list[int]) -> list[str]:
        nonlocal finished
        try:
            r = await _call_model(
                task="briefing-group", model=model, backend=backend, schema=schemas.BRIEFING_GROUP,
                prompt=prompts.build_briefing_group_prompt(
                    brief, _with_entity_names([fitted[k][0] for k in group], names)),
                effort=effort, detail=f"group {i + 1} of {len(groups)}", vault=vault)
        except (model_client.RateLimitError, model_client.ProviderAuthError):
            raise
        except model_client.ModelError as e:
            _log(vault, f"WARN briefing: group {i + 1} of {len(groups)} not read — {e}")
            return []
        finally:
            finished += 1
            progress.emit("stage", stage="briefing", done=finished, total=len(groups) + 1)
        return [n.strip() for n in r.parsed.get("notes") or [] if isinstance(n, str) and n.strip()]

    got = await _side_by_side(groups, _read, _post_call_limit(backend))
    notes, out, part = [], list(rows), set(thinned)
    for group, said in zip(groups, got):
        if said:
            notes.append({"documents": [rows[k]["title"] for k in group], "notes": said})
            for k in group:
                out[k] = {x: v for x, v in rows[k].items() if x not in ("key_facts", "new_entities", "updated_entities")}
        else:
            part.update(group)
    return notes, out, sorted(part)


async def _check_gaps(vault: Path, b: dict, index, model: str, backend: str | None, effort: str | None,
                      keys: tuple[str, ...] = ("not_shown", "next_steps")) -> list[str]:
    """Look in the full text for what a briefing, or the story so far, says is missing, before
    saying so (D507). `keys` are the lists of `b` it is in. The
    model writes gaps from extracted facts, which leave some of a document out. Each one, and each
    next step, is searched for across every document; one call says which the pages found there do
    answer. Those are taken out of `b` and returned as lines giving the answer with its page. A
    failed search or call leaves the briefing as written."""
    from watchdog.pipeline import briefing_input
    items = [{"key": key, "text": x} for key in keys
             for x in b.get(key) or [] if isinstance(x, str) and x.strip()]
    if not items:
        return []
    try:
        for it in items:
            it["passages"] = await asyncio.to_thread(briefing_input.gap_passages, vault, it["text"], index)
        items = [it for it in items if it["passages"]]
        if not items:
            return []
        r = await _call_model(task="gap-check", model=model, backend=backend, schema=schemas.GAP_CHECK,
                              prompt=prompts.build_gap_check_prompt(briefing_input.gap_prompt_items(items, index)),
                              effort=effort, vault=vault)
    except model_client.CALL_FAILURES as e:
        _log(vault, f"WARN briefing: gaps not checked against the full text — {e}")
        return []
    except Exception as e:        # a damaged index must not cost the briefing already written
        _log(vault, f"WARN briefing: gaps not checked against the full text — {type(e).__name__}: {e}")
        return []
    settled, lines = briefing_input.gap_answers(items, r.parsed.get("answers"), index)
    for key in keys:
        answered = {items[i]["text"] for i in settled if items[i]["key"] == key}
        if answered:
            b[key] = [x for x in b.get(key) or [] if x not in answered]
    return lines


async def _briefing_stage(vault: Path, out: dict, ok: list, brief: str | None, model: str,
                          backend: str | None, effort: str | None) -> None:
    """Write the run's briefing: what the new documents show and, from what was already recorded
    about the same people and companies, what they change (D507)."""
    from watchdog.pipeline import briefing_input, entity_facts, hidden
    progress.emit("stage", stage="briefing", done=None, total=None)
    _say("→  writing briefing…")
    shas = [r["sha256"] for r in ok]
    batch = set(shas)
    tmp = vault / ".watchdog" / "tmp"
    pads = {sha: p.read_text(encoding="utf-8") for sha in sorted(batch)
            if (p := tmp / f"notes_{sha}.md").exists()}
    # A non-zero similarity is only ever recorded for a match at or above chew's own
    # `dup_threshold`, so every one is an alert — re-applying a fixed 0.85 here silently
    # dropped the matches a lowered threshold was configured to catch.
    neardup_alerts = [{"filename": r["filename"], "similarity": r["near_dup_similarity"]}
                      for r in ok if r.get("near_dup_similarity", 0) > 0]
    # Counted, never shown to the model (D111): requests this run's documents added.
    n_new_requests = sum(1 for r in requests.open_requests(vault)
                         if any(s.get("sha256") in batch for s in r.get("sources") or []))
    index = entity_facts.FactIndex(vault)
    known = briefing_input.known_before(index, batch, hidden.hidden_ids(vault))
    # Contradictions come from the reconciliation pass (#381/D118), the only stage that can see one.
    behind = briefing_input.conflict_facts(index, out["contradictions"])
    earlier_facts = [f for e in known for f in e["facts"]]
    extra = list({f["id"]: f for f in [*earlier_facts, *behind.values()]}.values())
    cited, fact_refs = _briefing_cited_facts(vault, ok, extra, index)
    ref = {fid: r for r, fid in fact_refs.items()}
    known = [{"about": e["name"], "type": e["type"], "earlier_documents": e["documents"],
              "facts": [briefing_input.fact_line(f, ref[f["id"]], source=True) for f in e["facts"]]} for e in known]
    flags = briefing_input.conflict_flags(out["contradictions"], behind, ref)
    before = briefing_input.earlier_briefings(vault)
    # The summaries and titles go with every condensation step but the last (#696).
    rows = [{**row, "key_facts": c.get("key_facts") or []}
            for row, c in zip(_briefing_rows(vault, ok), cited)]

    whole = chunking.prompt_budget_chars(model, backend, vault)
    brief_dups, brief_flags, budget = _fit_briefing_alerts(neardup_alerts, flags, whole)
    earlier = _earlier_documents(vault, batch, budget // 8)
    if chunking.json_size(known) > budget // 4:
        known = (chunking.pack(known, budget // 4) or [[]])[0]
    budget -= chunking.json_size(earlier) + chunking.json_size(known) + chunking.json_size(before)
    notes: list = []
    part: list[int] = []
    try:
        brief_pads = list(pads.values())
        if chunking.json_size(rows) + sum(len(p) for p in brief_pads) > budget:
            notes, rows, part = await _read_in_groups(vault, rows, ok, pads, index, brief, model, backend, effort, budget)
            brief_pads = []
        rows, brief_pads, condensed = _fit_briefing_inputs(rows, brief_pads, budget - chunking.json_size(notes))
        if condensed:
            _say(f"   large batch — briefing input condensed ({condensed['level']})")
        r = await _call_model(
            task="briefing", model=model, backend=backend, schema=schemas.BRIEFING,
            prompt=prompts.build_briefing_prompt(
                brief=brief, results=_with_entity_names(rows, _load_entity_names(vault)),
                scratchpads=brief_pads, neardup_alerts=brief_dups, contradiction_flags=brief_flags,
                earlier_documents=earlier, documents=len(ok), condensed=condensed,
                known=known, earlier_briefings=before, group_notes=notes),
            effort=effort, vault=vault)
        found = await _check_gaps(vault, r.parsed, index, model, backend, effort)
        out["briefing"] = _write_briefing(
            vault, r.parsed, ok, neardup_alerts, out["contradictions"], n_new_requests, fact_refs=fact_refs,
            found=found, partial=len(ok) if condensed else len(part),
            hard_to_read=briefing_input.read_with_gaps(vault, shas))
    except (model_client.RateLimitError, model_client.ProviderAuthError) as e:
        out["briefing_error"] = str(e)
        if isinstance(e, model_client.ProviderAuthError):
            out["auth_error"] = str(e)
        _say(f"briefing skipped — {e}")
    except model_client.ModelError as e:
        # Everything else (per-doc facts, entity notes, timeline) is already on disk; only the
        # briefing is lost, and the batch stays pending so post-processing (`bark`) retries it. A
        # truncation is deterministic — the same input hits the same output cap (#296) — so it
        # gets the real remedy; reading in groups makes that the backstop, not the expected
        # outcome of a large batch.
        out["briefing_error"] = str(e)
        if e.truncated:
            _say("briefing not written — the model's output limit was "
                 "exceeded (this batch is too large to summarize in one pass). Finalize it in "
                 "smaller batches; everything else was written.")
        else:
            _say(f"briefing not written — {e}")


async def _post_ingest(vault: Path, results: list, brief: str | None, post_model: str,
                       post_effort: str | None = None, post_backend: str | None = None,
                       rec_result: dict | None = None, skip_briefing: bool = False,
                       finalizer_overrides: dict | None = None) -> dict:
    """`finalizer_overrides` carries a `<call>_model`/`<call>_backend` pair per model call, set
    from the writing or housekeeping setting the call belongs to (`ops.ingest.FINALIZER_GROUPS`,
    D339); each falls back to `post_model`/`post_backend` when absent from the dict (see
    `_reconcile_pre_commit`, which resolves reconciliation's own pair the same way)."""
    fo = finalizer_overrides or {}
    synthesis_model = fo.get("synthesis_model", post_model)
    synthesis_backend = fo.get("synthesis_backend", post_backend)
    timeline_model = fo.get("timeline_model", post_model)
    timeline_backend = fo.get("timeline_backend", post_backend)
    briefing_model = fo.get("briefing_model", post_model)
    briefing_backend = fo.get("briefing_backend", post_backend)
    request_dedup_model = fo.get("request_dedup_model", post_model)
    request_dedup_backend = fo.get("request_dedup_backend", post_backend)
    out: dict = {"synthesized": 0, "timeline_collisions": 0, "briefing": None,
                 "merged": [], "contradictions": []}
    print()
    _say("Post-processing")

    # 0. Contradictions — the post-commit half of reconciliation (D118, D128). Merges were applied
    # before the commit; contradictions wait until now because `contradiction.run` validates document
    # slugs against the committed registry. `rec_result` carries the merge remap, since a contradiction
    # may name an entity that was just folded away.
    rec_result = rec_result or {}
    out["merged"] = rec_result.get("merged", [])
    progress.emit("stage", stage="contradictions", done=None, total=None)
    contradiction_items = rec_result.get("contradictions") or []
    if contradiction_items:
        applied_contradictions = reconcile.apply_contradictions(
            vault, contradiction_items, rec_result.get("remap") or {},
            warn=lambda m: (_say(f"   ⚠  {m}"),
                            _log(vault, f"WARN {m}")))
        out["contradictions"] = applied_contradictions
        for c in applied_contradictions:
            _say(f"   ⚠  {c['label']} — "
                 f"{c['entity_name']}  {c['note_path']}")
            _log(vault, f"CONTRADICTION {c['entity_id']}: {c['label']}")

    batch_shas = [r["sha256"] for r in results if r.get("status") == "ok"]

    # 0b. Relationship labels (D291): for each pair of entities this batch stated a relationship
    # on that now holds two or more wordings not yet compared, the model proposes which name the
    # same relationship; code checks and records each group, and the notes show the canonical
    # label. Most runs make one call, many make none.
    progress.emit("stage", stage="relationships", done=None, total=None)
    out["relationship_groups"] = 0 if _stage_stop(vault, out) else await _relationship_labels(
        vault, batch_shas, fo.get("relationship_model", post_model),
        fo.get("relationship_backend", post_backend), post_effort)

    # 1. Entity synthesis for multi-mention entities (Python builds + applies; model reconciles).
    bundle = synthesis_bundle.build_bundle(vault, batch_shas)
    progress.emit("stage", stage="synthesis", done=0, total=len(bundle.get("entities") or []))
    if bundle.get("entities") and not _stage_stop(vault, out):
        n_ents = len(bundle["entities"])
        # Split across size-bounded calls (#696): one call per run outgrew the context window —
        # and the output cap, since every entity gets its own rewritten summary — on a large
        # batch. Entities are synthesized independently, so the split loses nothing. An entity
        # too large for a call on its own still gets one to itself; if that call fails, only it
        # keeps its carried-forward prose.
        budget = chunking.prompt_budget_chars(synthesis_model, synthesis_backend, vault)
        chunks = chunking.pack(bundle["entities"], budget, max_items=_SYNTHESIS_MAX_ENTITIES)
        part = f" across {len(chunks)} calls" if len(chunks) > 1 else ""
        _say(f"→  synthesizing {n_ents} multi-mention "
             f"entit{'ies' if n_ents != 1 else 'y'}{part}…")
        failed = 0
        answered = False
        finished = 0
        halted = False      # a rate limit or sign-in failure: chunks not yet sent are skipped

        # Chunks hold different entities and nothing is saved until all have answered, so they
        # go out side by side (D438). Each catches its own failure: one chunk's error leaves only
        # its entities with their carried-forward prose.
        async def _synthesize(i: int, chunk: list) -> list[dict]:
            nonlocal failed, answered, finished, halted
            try:
                if halted or (i and _stage_stop(vault, out)):
                    failed += len(chunk)
                    return []
                n = i + 1
                try:
                    r = await _call_model(
                        task="entity-synthesis", model=synthesis_model, backend=synthesis_backend,
                        schema=schemas.SYNTHESIS,
                        prompt=prompts.build_synthesis_prompt({"entities": chunk}), effort=post_effort,
                        detail=f"call {n} of {len(chunks)}" if len(chunks) > 1 else None, vault=vault)
                except model_client.CALL_FAILURES as e:
                    # Synthesis is enrichment: leave the structured claims already in the notes
                    # rather than crashing. The staged artifacts persist, so a later finalize redoes it.
                    out["error"] = str(e)
                    if isinstance(e, model_client.ProviderAuthError):
                        out["auth_error"] = str(e)
                    failed += len(chunk)
                    _say(f"synthesis skipped for {len(chunk)} "
                         f"entit{'ies' if len(chunk) != 1 else 'y'} — {e}")
                    if isinstance(e, (model_client.RateLimitError, model_client.ProviderAuthError)):
                        halted = True   # every later chunk would hit the same limit
                    return []
                answered = True
                return [{**item, "model": r.model} for item in r.parsed.get("entity_syntheses") or []
                        if isinstance(item, dict)]
            finally:
                finished += len(chunk)
                if len(chunks) > 1:
                    progress.emit("stage", stage="synthesis", done=finished, total=n_ents)

        answers = await _side_by_side(chunks, _synthesize, _post_call_limit(synthesis_backend))
        syntheses: list[dict] = [item for found in answers for item in found or []]
        if answered:
            res_path = vault / ".watchdog" / "tmp" / "synthesis-result.json"
            res_path.write_text(json.dumps({"entity_syntheses": syntheses}, ensure_ascii=False),
                                encoding="utf-8")
            try:
                out["synthesized"] = len(synthesis_bundle.apply_bundle(
                    res_path, vault, meta=bundle.get("meta")).get("applied", []))
            except OSError as e:
                # The registry lock timed out (Windows). Recording the error keeps this run's
                # post-ingest inputs, so the next post-processing (`bark`) redoes the synthesis.
                out["error"] = f"couldn't write entity syntheses: {e}"
                _say(f"synthesis not saved — {e}")
        if failed:
            _log(vault, f"WARN synthesis: {failed} of {n_ents} entities not synthesized this run")

    # 2. Timeline: promote pending, model-dedup any real collisions, rebuild timeline.md.
    progress.emit("stage", stage="timeline", done=None, total=None)
    _say("→  rebuilding timeline…")
    # At the spending limit the model's de-duplication is skipped and the colliding dates are
    # left as they are, the way a failed dedup call leaves them, for the next run (D324).
    cols = [] if _stage_stop(vault, out) else timeline.collisions(vault)
    out["timeline_collisions"] = len(cols)
    if cols:
        _say(f"   de-duplicating {len(cols)} date{'s' if len(cols) != 1 else ''} "
             f"shared across documents…")
    # Each colliding date is independent — its own canonical file, its own call — so they run
    # concurrently (#696): a large batch can share thousands of dates, and in sequence that was
    # hours of single calls.
    gate = asyncio.Semaphore(_TIMELINE_DEDUP_CONCURRENCY)

    async def _dedup(col: dict) -> None:
        canonical = vault / col["canonical"]
        raw_paths = [vault / r for r in col["raw"]]
        events: list[dict] = []
        for p in [canonical, *raw_paths]:
            for line in timeline._read_ndjson_lines(p):
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        if not events:
            return
        if len(events) > _DEDUP_MAX_ITEMS:
            events.sort(key=lambda e: (e.get("event") or "").casefold())
        groups: list[dict] = []
        try:
            for window in _chunked(events):
                async with gate:
                    r = await _call_model(
                        task="timeline-dedup", model=timeline_model, backend=timeline_backend,
                        schema=schemas.TIMELINE_DEDUP,
                        prompt=prompts.build_timeline_dedup_prompt(
                            col["date"], [events[i] for i in window]),
                        effort=post_effort, detail=col["date"], vault=vault)
                groups += _offset_groups(r.parsed.get("groups"), window)
            kept = _select_kept(events, groups)
        except model_client.CALL_FAILURES:
            # Dedup failed (e.g. rate limit): leave the canonical AND its raws untouched so the
            # next ingest retries this collision cleanly. Writing the canonical+raw union back
            # here would bake in duplicate rows that compound on every later run (#250).
            return
        write_text_atomic(canonical, "\n".join(json.dumps(e, ensure_ascii=False) for e in kept) + "\n")
        # The raws are now merged into the canonical — consume them so they aren't re-collided.
        for rp in raw_paths:
            rp.unlink(missing_ok=True)

    await asyncio.gather(*(_dedup(col) for col in cols))

    # 2b. Cross-precision reconciliation (#239, D63): date-keyed buckets never compare a
    # month-precision event against the specific day it restates. For each month holding both, one
    # focused model call folds coarse restatements into their day, unioning entity attribution.
    # Gated on a month carrying both precisions, so most ingests make zero extra calls.
    # A month with more events than one call should see is compared window by window; each
    # month is its own files, so months run concurrently like the dedup above.
    async def _precision(grp: dict) -> None:
        matches: list[dict] = []
        try:
            for cw in _chunked(grp["coarse"]):
                for pw in _chunked(grp["precise"]):
                    async with gate:
                        r = await _call_model(
                            task="timeline-precision", model=timeline_model, backend=timeline_backend,
                            schema=schemas.TIMELINE_PRECISION_MATCH, effort=post_effort,
                            prompt=prompts.build_timeline_precision_prompt(
                                grp["month"], [grp["coarse"][i] for i in cw],
                                [grp["precise"][j] for j in pw]),
                            detail=grp["month"], vault=vault)
                    for m in r.parsed.get("matches") or []:
                        if (isinstance(m, dict) and _valid_index(m.get("coarse"), len(cw))
                                and _valid_index(m.get("precise"), len(pw))):
                            matches.append({"coarse": cw[m["coarse"]], "precise": pw[m["precise"]]})
        except model_client.CALL_FAILURES:
            return   # leave the month untouched rather than risk a bad fold
        timeline.apply_precision_matches(vault, grp, matches)

    if not out.get("spending_limit"):
        await asyncio.gather(*(_precision(grp) for grp in timeline.month_precision_groups(vault)))
    n_dates, n_events = timeline.rebuild_timeline(vault, quiet=True)
    _say(f"   timeline.md · {n_dates} date{'s' if n_dates != 1 else ''}, "
         f"{n_events} event{'s' if n_events != 1 else ''}")

    # 3. Briefing + log.md (model writes prose; Python writes the files).
    ok = [r for r in results if r.get("status") == "ok"]
    ok_shas = {r["sha256"] for r in ok}   # this run's committed documents (also used by 5b below)
    if skip_briefing:
        # #410: an intentional skip, not a failure — leave `briefing`/`briefing_error` alone so
        # this doesn't trip the "post-processing didn't finish" path (that's for a briefing that
        # was attempted and failed). log.md's per-run entry is written by `_write_briefing`, so
        # it doesn't update this run either — only the briefing model call
        # itself is skipped; synthesis and the timeline above already ran.
        out["briefing_skipped"] = True
        _say("→  briefing skipped")
    elif _stage_stop(vault, out):
        pass   # no briefing this run; `error` keeps the batch pending for the next one
    else:
        await _briefing_stage(vault, out, ok, brief, briefing_model, briefing_backend, post_effort)

    # 4. Watch-word scan (deterministic, no model; #165). Scans this run's documents against
    # the vault-root watchlist.md and writes briefings/alerts-<date>.md. No-op if the list is empty.
    hits = watchlist.scan(vault, results)
    alerts = watchlist.write_alerts(vault, hits)
    if alerts:
        relpath, n_terms, n_docs = alerts
        out["watchlist_alerts"] = relpath
        _say(f"⚠  {len(hits)} watch-word match"
             f"{'es' if len(hits) != 1 else ''} ({n_terms} term"
             f"{'s' if n_terms != 1 else ''} in {n_docs} document"
             f"{'s' if n_docs != 1 else ''}) — {relpath}")

    # 5a. What this batch added to Review (D327): the open items, recorded with the briefing
    # once its alerts are in, so the Overview can say what the batch added. Never fails
    # the run: without the record, the Overview just says nothing about the batch.
    if out.get("briefing"):
        from watchdog import triage
        try:
            triage.record_batch(vault, out["briefing"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            _say(f"   could not record what this batch added to Review — {e}")

    # 5b. Document-request dedup (#416, D159). Exact-string matching at record time only
    # converges identical wording — a citation of the same real document phrased differently
    # stays a separate open entry. Skipped unless this run actually recorded a new request, so
    # most ingests make zero extra calls (same discipline as 2b's timeline-precision gate); when
    # it does run, the model sees every currently-open request (not just this run's), so an
    # older near-duplicate gets a chance to fold too.
    open_ = requests.open_requests(vault)
    added_new_requests = any(
        s.get("sha256") in ok_shas for r in open_ for s in r.get("sources") or [])
    if added_new_requests and len(open_) > 1 and not _stage_stop(vault, out):
        if len(open_) > _DEDUP_MAX_ITEMS:
            open_ = sorted(open_, key=lambda r: ((r.get("type") or "").casefold(),
                                                 (r.get("what") or "").casefold()))
        groups = []
        try:
            for window in _chunked(open_):
                # A window holding none of this run's requests was already compared last time.
                if not any(s.get("sha256") in ok_shas
                           for i in window for s in open_[i].get("sources") or []):
                    continue
                r = await _call_model(
                    task="request-dedup", model=request_dedup_model, backend=request_dedup_backend,
                    schema=schemas.REQUEST_DEDUP,
                    prompt=prompts.build_request_dedup_prompt([open_[i] for i in window]),
                    effort=post_effort, vault=vault)
                groups += _offset_groups(r.parsed.get("groups"), window)
            n_folded = _apply_request_dedup(vault, open_, groups)
        except model_client.CALL_FAILURES:
            n_folded = 0   # leave requests unmerged; a later run with new activity retries
        if n_folded:
            out["requests_folded"] = n_folded
            _say(f"   consolidated {n_folded} duplicate document request"
                 f"{'s' if n_folded != 1 else ''}")

    # 5c. Where requests can be got, grouped across wordings (D334): only when an open request's
    # source has never been put to the model. Its mapping is for Review; requests.md is unchanged.
    if not out.get("spending_limit"):
        await _request_source_pass(vault, out, request_dedup_model, request_dedup_backend, post_effort)

    # 6. Document requests (deterministic Python from here — #365). Re-render requests.md from
    # the ledger write_vault populated per-document at extraction time and 5b's dedup pass just
    # folded; requests are never re-fed into any *other* model prompt.
    progress.emit("stage", stage="requests", done=None, total=None)
    requests_relpath = requests.write_requests(vault)
    if requests_relpath:
        n = len(requests.review_requests(vault))
        out["requests"] = requests_relpath
        # No ⚠: a routine pointer to a standing list, not something wrong with this run.
        _say(f"{n} open document request"
             f"{'s' if n != 1 else ''} (documents to go and get) — "
             f"{requests_relpath}")

    # 7. What in Review is worth the reporter's time (D492). Last, over everything above.
    if not out.get("spending_limit"):
        await _worth_pass(vault, out, brief, request_dedup_model, request_dedup_backend, post_effort)

    # 8. The story so far (D508): where the whole investigation stands, once there is more to it
    # than this batch. A failure leaves the last one, which says how many documents it is behind.
    if out.get("briefing") and not out.get("spending_limit"):
        await _story_stage(vault, out, brief, set(batch_shas), fo.get("story_model", post_model),
                           fo.get("story_backend", post_backend), post_effort)
    return out


async def _story_stage(vault: Path, out: dict, brief: str | None, batch: set[str], model: str,
                       backend: str | None, effort: str | None) -> None:
    from watchdog.pipeline import story
    documents = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    if not any(sha not in batch for sha in documents):
        return        # a first batch: its briefing is the whole account
    msg = _spending_stop()
    if msg:           # the batch itself is finished, so this does not hold it back
        _say(f"the story so far was not updated — {msg}")
        return
    progress.emit("stage", stage="story", done=None, total=None)
    _say("→  writing the story so far…")
    try:
        out["story"] = await story.write(vault, brief, batch, model, backend, effort)
    except model_client.CALL_FAILURES as e:
        out["story_error"] = str(e)
        _say(f"the story so far was not updated — {e}")
        _log(vault, f"WARN story so far not updated — {e}")


def _load_results(vault: Path) -> list:
    """Load persisted per-doc results (used by a standalone finalize run)."""
    out = []
    for p in sorted((vault / ".watchdog" / "tmp").glob("result_*.json")):
        try:
            out.append(_read_json(p))
        except (OSError, json.JSONDecodeError):
            pass
    return out


# ── Commit pass (#403 phase 1) ───────────────────────────────────────────────────────────────
#
# Extraction stages its output (postflight.run) instead of writing to the vault; this pass
# runs a deterministic exact-name entity fold over every staged-but-uncommitted artifact
# (`_batch_exact_fold`, #403 phase 2), then replays the writer (write_vault.run) over each one in
# the same sorted order, before any post-ingest model call. It runs at the top of `finalize`, so
# it covers all three entry paths that call it: the tail of an ingest run (a processing run,
# or processing (`dig`) + post-processing (`bark`)), a standalone post-processing (`bark`), and a resumed run after a
# rate-limit stop.

def _batch_exact_fold(vault: Path, shas: list[str]) -> None:
    """Fold high-confidence entity matches across the staged batch before anything commits (D127,
    D279).

    Walks `shas` in sorted order over an in-memory copy of the registry, applying the same
    `_reconcile_entity_ids`/`_new_entity`/`_merge_entity` the commit uses, so later documents match
    earlier ones without touching the registry on disk. Each would-be fold is judged by
    `identity.classify` with the documents' evidence: only a high-confidence match folds, and each
    fold is staged as a merge-log entry in the artifact's `identity` block, written to
    `registry/merges.json` when the document commits. A medium or low match is left as two records
    (a same-slug one under a fresh slug) for the reconcile pass to route to the model or to Review.
    Rewrites each staged extraction in place (ids, aliases, role targets, `morgue_entity_id`,
    `key_facts[].entities`, keeping each fact's original tags in `extracted_entities`) so the
    commit replays already-folded entities."""
    from watchdog.pipeline import identity, merge_log
    from watchdog.pipeline.entity_type import canonical_type
    from watchdog.pipeline.write_vault import (
        NameIndex, _merge_entity, _new_entity, _reconcile_entity_ids,
    )

    # Freshly parsed from disk, so this is already an in-memory copy independent of the real
    # registry file — mutating it below (reconcile/merge) can never write through to disk.
    entities_path = vault / ".watchdog" / "registry" / "entities.json"
    pseudo_reg: dict = (
        json.loads(entities_path.read_text(encoding="utf-8")) if entities_path.exists() else {}
    )

    extracted_dir = vault / ".watchdog" / "extracted"
    # Kept current as the fold walks the batch rather than rebuilt per document (#696).
    name_index = NameIndex(pseudo_reg)
    evidence = identity.Evidence(vault, pseudo_reg)
    profiles: dict[str, identity.Profile] = {}     # existing id -> what the vault says about it
    for sha in shas:
        artifact_path = extracted_dir / f"{sha}.json"
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        entities = artifact.get("entities") or []
        evidence.staged = {sha: artifact}

        def judge(entity: dict, existing_id: str, sha=sha, artifact=artifact) -> bool:
            entry = pseudo_reg[existing_id]
            if existing_id not in profiles:
                profiles[existing_id] = evidence.registry_profile(existing_id, entry, exclude={sha})
            ids = {entity["id"], entity.get("extracted_id", entity["id"])}
            incoming = evidence.profile(entity["id"], entity["name"], entity["type"], [sha],
                                        aliases=entity.get("aliases") or (), ids=ids)
            verdict = identity.classify(incoming, profiles[existing_id], evidence.dismissed())
            if not verdict or verdict["tier"] != "high":
                return False
            entry_log = merge_log.merge_entry(
                keep={"id": existing_id, "name": entry["name"], "type": canonical_type(entry["type"])},
                merged={"id": entity.get("extracted_id", entity["id"]), "name": entity["name"],
                        "type": canonical_type(entity["type"])},
                tier="high", decided_by="rule", rule=verdict["rule"], reason=verdict["reason"],
                occurrence=identity.evidence_record(verdict, incoming, sha),
                undo={"version": merge_log.UNDO_VERSION,
                      "extracted_id": entity.get("extracted_id", entity["id"]), "documents": [sha],
                      "changes": [c for c in [merge_log.carried_items(
                          artifact, sha, {entity["id"], entity.get("extracted_id", entity["id"])})] if c]},
                run=_run.run_id)
            stage_identity_log(artifact, entry_log)
            profiles[existing_id].absorb(incoming)
            return True

        remap = _reconcile_entity_ids(entities, pseudo_reg, name_index, judge=judge)
        if remap:
            # Staged at extraction time, so its events still name the pre-fold ids (D243).
            timeline.remap_entity_ids(vault, remap, sha=sha)
            if artifact.get("morgue_entity_id") in remap:
                artifact["morgue_entity_id"] = remap[artifact["morgue_entity_id"]]
            for fact in artifact.get("document", {}).get("key_facts", []):
                tags = fact.get("entities")
                if tags and any(t in remap for t in tags):
                    fact.setdefault("extracted_entities", list(tags))
                    fact["entities"] = [remap.get(t, t) for t in tags]

        for entity in entities:
            eid = entity["id"]
            if eid in pseudo_reg:
                _merge_entity(pseudo_reg[eid], entity, sha)
            else:
                pseudo_reg[eid] = _new_entity(entity, sha)
            name_index.add(eid, pseudo_reg[eid])

        write_text_atomic(artifact_path, json.dumps(artifact, ensure_ascii=False, indent=2))
    evidence.staged = {}


def stage_identity_log(artifact: dict, entry: dict) -> None:
    """Stage a merge-log entry on a staged extraction, written to `registry/merges.json` when the
    document commits (I7). A re-run of the same fold stages nothing new."""
    block = artifact.setdefault("identity", {"version": 1, "log": []})
    log = block.setdefault("log", [])
    sha = ((entry.get("occurrences") or [{}])[0]).get("sha")
    for existing in log:
        if existing.get("id") == entry["id"] and \
                ((existing.get("occurrences") or [{}])[0]).get("sha") == sha:
            existing.update({k: v for k, v in entry.items() if k not in ("first_at", "last_at", "occurrences")})
            return
    log.append(entry)


def _pending_commits(vault: Path) -> list[str]:
    """Every sha with a durable extraction artifact (`.watchdog/extracted/<sha>.json`) that is
    not yet a key in `registry/documents.json` — sorted, so the commit pass that consumes this
    runs in a fixed order regardless of which document happened to extract first.

    A committed document re-extracted since its queue descriptor was put back (`force`, or Retry
    extraction, D367) is pending again: its descriptor is still queued, and its artifact is newer
    than it. The commit removes the descriptor, so it is committed once."""
    extracted_dir = vault / ".watchdog" / "extracted"
    if not extracted_dir.exists():
        return []
    documents_path = vault / ".watchdog" / "registry" / "documents.json"
    committed = set(_read_json_or(documents_path, []))
    queue_dir = vault / ".watchdog" / "queue"

    def re_extracted(p: Path) -> bool:
        try:
            return p.stat().st_mtime >= (queue_dir / p.name).stat().st_mtime
        except OSError:
            return False

    return sorted(p.stem for p in extracted_dir.glob("*.json")
                  if p.stem not in committed or re_extracted(p))


def _commit_extracted(vault: Path, sha: str, batch=None) -> dict | None:
    """Replay `write_vault.run` over one staged extraction. Returns `write_vault`'s
    `{"new_entities", "updated_entities"}`, or None if the artifact is missing or the write failed.

    A failure is caught and logged, leaving the artifact and queue file for the next finalize, so one
    corrupt artifact doesn't block the rest of the batch. The queue file is removed after a
    successful write — with `batch`, only once the batch has flushed this document's registry
    entries."""
    extracted_path = vault / ".watchdog" / "extracted" / f"{sha}.json"
    if not extracted_path.exists():
        return None
    queue_file = vault / ".watchdog" / "queue" / f"{sha}.json"
    neardup_data = _read_json_or(queue_file, {}).get("near_dup", {})
    from watchdog.pipeline.write_vault import run as wv_run
    try:
        written = wv_run(extraction_path=extracted_path, vault_path=vault,
                         neardup_data=neardup_data, quiet=True, batch=batch)
    except SystemExit as e:
        if batch is not None:
            batch.rollback()
        _say(f"⚠  commit failed for {sha[:12]}… — {e}")
        _log(vault, f"WARN commit failed for {sha}: {e}")
        return None
    except Exception as e:
        if batch is not None:
            batch.rollback()
        _say(f"⚠  commit failed for {sha[:12]}… — {e}")
        _log(vault, f"WARN commit failed for {sha}: {e}")
        return None
    # A thin extraction keeps its queue descriptor for Retry extraction (D367); one that is not
    # thin drops any copy an earlier, thin extraction of it left.
    from watchdog.pipeline.ingest_setup import keep_for_retry
    staged_doc = _read_json_or(extracted_path, {}).get("document") or {}
    keep_for_retry(vault, sha, bool(staged_doc.get("thin_extraction")))
    if batch is not None:
        batch.committed(after_flush=lambda: queue_file.unlink(missing_ok=True))
    else:
        queue_file.unlink(missing_ok=True)
    return written


async def _reconcile_pre_commit(vault: Path, shas: list[str], post_model: str,
                                post_effort: str | None, post_backend: str | None,
                                finalizer_overrides: dict | None = None,
                                bundle: dict | None = None) -> dict:
    """Entity-duplicate resolution over the staged batch and the registry, before anything is committed
    (D118, D128). A merge between two of this batch's documents is then a staged id rewrite, with no
    note surgery. `finalizer_overrides` may route this stage to its own model.

    Returns ``{"merged": [...], "remap": {...}, "contradictions": [...], "error": str | None}``.
    Contradictions are returned unapplied: they need the committed documents registry, so
    `_post_ingest` applies them after the commit. On a model or rate-limit error, `error` is set,
    nothing is applied, and `finalize` must not commit — the batch stays pending for a retry.
    `bundle`, when given, replaces `reconcile.build_bundle(vault, shas)`: "Bring this investigation
    up to date" passes every committed same-name group with no batch (D336)."""
    fo = finalizer_overrides or {}
    reconciliation_model = fo.get("reconciliation_model", post_model)
    reconciliation_backend = fo.get("reconciliation_backend", post_backend)
    result: dict = {"merged": [], "remap": {}, "contradictions": [], "error": None}
    rec_bundle = bundle if bundle is not None else reconcile.build_bundle(vault, shas)
    if not (rec_bundle["entities"] or rec_bundle["pairs"] or rec_bundle.get("rule_merges")
            or rec_bundle.get("candidates") or rec_bundle.get("groups")
            or rec_bundle.get("carried_in")):
        return result
    n_pairs, n_ents = len(rec_bundle["pairs"]), len(rec_bundle["entities"])
    n_groups = len(rec_bundle.get("groups") or [])
    # Split into as many size-bounded calls as the bundle needs (#696): one call per run could
    # outgrow the context window on a large batch, and since a failure here defers the whole batch
    # (I7), an oversized bundle used to deadlock it — every post-processing (`bark`) retry sent the same
    # prompt into the same limit. A bundle that fits still goes out as exactly one call.
    budget = chunking.prompt_budget_chars(reconciliation_model, reconciliation_backend, vault)
    # Nothing for the model when every pair was settled by tier and no entity can hold a
    # contradiction — the high merges and "possible same" pairs still apply below (D279).
    needs_model = bool(rec_bundle["entities"] or rec_bundle["pairs"] or n_groups)
    chunks = reconcile.chunk_bundle(rec_bundle, budget) if needs_model else []
    warn = lambda m: (_say(f"   ⚠  {m}"), _log(vault, f"WARN {m}"))  # noqa: E731
    name_groups = rec_bundle.get("name_groups")
    calls = 0

    async def _send(round_chunks: list[dict], label: str) -> list[dict] | None:
        """Every call of one round, side by side (D438): each is a separate slice of the bundle,
        and nothing is applied until all have answered. None (with `result` set) when the batch
        must wait."""

        async def _one(i: int, chunk: dict) -> dict:
            nonlocal calls
            n = i + 1
            # The spending limit between calls (D324): a stop defers the whole batch, as a failure does.
            msg = _spending_stop() if calls else None
            if msg:
                raise SpendingLimitReached(msg)
            calls += 1
            # Sized and reported the same way the old #216 digest telemetry was — visibility, so a
            # future change to the budget comes from real bundle sizes, not a guess.
            rec_prompt = prompts.build_reconcile_prompt(chunk)
            kb = len(rec_prompt) / 1024
            c_pairs, c_ents = len(chunk["pairs"]), len(chunk["entities"])
            c_groups = len(chunk.get("groups") or [])
            part = f" · call {n} of {len(round_chunks)}" if len(round_chunks) > 1 else ""
            what = []
            if c_ents or not c_groups:
                what.append(f"{c_ents} recurring entit{'ies' if c_ents != 1 else 'y'}")
            if c_pairs or not c_groups:
                what.append(f"{c_pairs} possible duplicate{'s' if c_pairs != 1 else ''}")
            if c_groups:
                what.append(f"{c_groups} same-name group{'s' if c_groups != 1 else ''}")
            _say(f"→  {label} · {', '.join(what)} · {kb:.1f} KB{part}…")
            r = await _call_model(
                task="reconcile", model=reconciliation_model, backend=reconciliation_backend,
                schema=schemas.RECONCILE, prompt=rec_prompt, effort=post_effort,
                detail=f"{c_ents} entities · {c_pairs} pairs · {c_groups} groups · {kb:.1f} KB{part}",
                vault=vault)
            return r.parsed

        try:
            return await _side_by_side(round_chunks, _one, _post_call_limit(reconciliation_backend))
        except SpendingLimitReached as e:
            result["error"] = result["spending_limit"] = str(e)
            _say(str(e))
            _log(vault, f"SPENDING LIMIT {e}")
            return None
        except model_client.CALL_FAILURES as e:
            # Any failed chunk defers the whole batch, exactly as the single call did: applying
            # the merges the earlier chunks found would commit half-reconciled state (I7).
            result["error"] = str(e)
            if isinstance(e, model_client.ProviderAuthError):
                result["auth_error"] = str(e)
            _say(f"reconciliation skipped — {e}")
            _log(vault, f"RECONCILE skipped: {e}")
            return None

    answers = await _send(chunks, "reconciling")
    if answers is None:
        return result
    merged_answer = reconcile.merge_chunk_results(chunks, answers)
    if name_groups is not None:
        # A same-name group too large for one call is compared again over each slice's survivors
        # (#755), a bounded number of rounds (`reconcile._GROUP_ROUNDS`).
        name_groups.absorb(merged_answer["groups"], warn)
        while items := name_groups.next_items():
            round_chunks = reconcile.chunk_bundle({"groups": items}, budget)
            round_answers = await _send(round_chunks, "comparing same-name records again")
            if round_answers is None:
                return result
            name_groups.absorb(reconcile.merge_chunk_results(round_chunks, round_answers)["groups"], warn)
    if calls > 1:
        groups_part = f", {n_groups} same-name groups" if n_groups else ""
        _say(f"   {n_ents} entities, {n_pairs} pairs{groups_part} reconciled across {calls} calls")

    applied = reconcile.apply_merges(vault, shas, merged_answer, rec_bundle, warn=warn,
                                     model=reconciliation_model)
    result["merged"] = applied["merged"]
    result["remap"] = applied["remap"]
    result["contradictions"] = applied["contradictions"]

    # A merge decided in this pass joins two claim ledgers the call above saw apart, so the
    # survivors get one more, contradiction-only look at their whole record (D279). Their
    # contradictions from the first call are replaced by this one's. A failure here keeps the
    # first call's: the merges are already applied, so the batch is not deferred.
    survivors = {m["keep_id"] for m in applied["merged"]}
    if survivors:
        followup = reconcile.build_bundle(vault, shas, only=survivors)
        if followup["entities"]:
            try:
                async def _check(_i: int, chunk: dict) -> list:
                    r = await _call_model(
                        task="reconcile", model=reconciliation_model, backend=reconciliation_backend,
                        schema=schemas.RECONCILE, prompt=prompts.build_reconcile_prompt(chunk),
                        effort=post_effort, detail=f"{len(chunk['entities'])} merged entities",
                        vault=vault)
                    return (r.parsed or {}).get("contradictions") or []

                extra = [c for found in await _side_by_side(
                    reconcile.chunk_bundle(followup, budget), _check,
                    _post_call_limit(reconciliation_backend)) for c in found or []]
                merged_away = set(applied["remap"])
                result["contradictions"] = [
                    c for c in result["contradictions"]
                    if applied["remap"].get(c.get("entity_id"), c.get("entity_id")) not in survivors
                    and c.get("entity_id") not in merged_away] + extra
            except model_client.CALL_FAILURES as e:
                _say(f"   ⚠  contradiction check on merged entities "
                     f"skipped — {e}")
                _log(vault, f"WARN reconcile follow-up skipped: {e}")
    for m in applied["merged"]:
        _say(f"   merged {m['merge_name']} → "
             f"{m['keep_name']}  {m['reason']}")
        _log(vault, f"MERGED {m['merge_id']} into {m['keep_id']} "
                    f"({m.get('tier')}, {m.get('decided_by')}): {m['reason']}")
    n_cand = applied.get("candidates") or 0
    result["candidates"] = n_cand
    if n_cand:
        _say(f"   {n_cand} possible same entit{'ies' if n_cand != 1 else 'y'} "
             f"left for you to check in Review (not merged)")
    # Never dropped unseen (#755): what this run could not compare is said, logged and carried.
    carried = applied.get("carried") or {}
    result["carried"] = carried
    if carried.get("pairs") or carried.get("records"):
        parts = []
        if carried.get("pairs"):
            parts.append(f"{carried['pairs']} possible-duplicate pair{'s' if carried['pairs'] != 1 else ''} "
                         f"past the {reconcile._MAX_PAIRS:,}-pair limit")
        if carried.get("records"):
            parts.append(f"{carried['records']} same-name record{'s' if carried['records'] != 1 else ''} "
                         f"that could not all be compared with each other")
        msg = (f"reconcile: {' and '.join(parts)} carried to the next run, which compares "
               f"them again")
        _say(f"   ⚠  {msg}")
        _log(vault, f"WARN {msg}")
    return result


def _commit_pending(vault: Path, shas: list[str] | None = None) -> dict:
    """Commit every staged-but-uncommitted extraction to the vault, in sorted sha order, before
    any post-ingest model call runs. Patches each committed document's persisted
    `result_<sha>.json` with the writer's new/updated entity split, if that file still exists —
    at extraction time `_finish_extraction` could not know it (write_vault hadn't run yet), so
    the briefing prompt would otherwise never see it (#150's `key_facts` still ride along either
    way).

    `shas`, when given (by `finalize`, which has already computed and exact-folded them ahead of
    its own pre-commit reconciliation pass), is used as-is — no redundant re-fold. Standalone
    callers (tests; a bare commit pass with no reconciliation) can omit it and get the old
    self-contained behaviour: compute the pending set and fold it here.

    Returns ``{"committed": n, "written": {sha: {"new_entities", "updated_entities"}, ...}}`` —
    the per-sha split is also returned (not just patched to disk) so `run()` can sync it onto
    its own in-memory `results` list, which is built before this pass ever runs and would
    otherwise keep reporting an empty new/updated split for the life of that call."""
    # The first documents of a new investigation are processed by this version of the pipeline,
    # so an investigation older than the stamp (D336) starts with every migration applied.
    from watchdog.pipeline import migrations
    migrations.stamp_if_new(vault)
    if shas is None:
        shas = _pending_commits(vault)
        if not shas:
            return {"committed": 0, "written": {}}
        _batch_exact_fold(vault, shas)
    elif not shas:
        return {"committed": 0, "written": {}}
    _say(f"→  committing {len(shas)} document{'s' if len(shas) != 1 else ''} "
         f"to the vault…")
    tmp_dir = vault / ".watchdog" / "tmp"
    written_map: dict[str, dict] = {}
    from watchdog.pipeline.write_vault import RegistryBatch
    # One in-memory registry for the whole pass, flushed every few dozen documents (#696) — not
    # re-read and rewritten in full for each one. A small batch still persists after every
    # document, as before: the rewrite cost only matters at scale, and per-document commits keep
    # a crash from undoing any document that had already finished.
    flush_every = 1 if len(shas) <= _PER_DOCUMENT_FLUSH_MAX else 50
    with RegistryBatch(vault, flush_every=flush_every) as batch:
        for n, sha in enumerate(shas, 1):
            progress.emit("stage", stage="commit", done=n - 1, total=len(shas))
            written = _commit_extracted(vault, sha, batch=batch)
            if written:
                written_map[sha] = written
    for sha, written in written_map.items():
        result_path = tmp_dir / f"result_{sha}.json"
        if not result_path.exists():
            continue
        try:
            result = _read_json(result_path)
        except (OSError, json.JSONDecodeError):
            continue
        result["new_entities"] = written.get("new_entities", [])
        result["updated_entities"] = written.get("updated_entities", [])
        result_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return {"committed": len(shas), "written": written_map}


def _clear_post_ingest_inputs(vault: Path) -> None:
    """Remove the per-run post-ingest inputs once they have been finalized cleanly."""
    tmp = vault / ".watchdog" / "tmp"
    for p in list(tmp.glob("result_*.json")) + list(tmp.glob("notes_*.md")):
        p.unlink(missing_ok=True)


def has_pending_finalization(vault: Path) -> bool:
    """True if an extracted-but-not-finalized batch is waiting: per-document results in tmp (e.g. a
    rate-limited run), or a staged extraction not yet committed to the vault. The second matters on
    its own — results can be gone while the staged artifact remains, and a document in that state
    used to be skipped by `dig` ("already extracted") and refused by `bark` ("nothing to finalize")
    indefinitely."""
    return any((vault / ".watchdog" / "tmp").glob("result_*.json")) or bool(_pending_commits(vault))


def _restore_missing_results(vault: Path, shas: list[str]) -> None:
    """Rebuild `result_<sha>.json` from the staged extraction for any pending commit that lacks
    one, so the briefing covers every document this finalize commits rather than only those whose
    per-run result file happened to survive."""
    tmp = vault / ".watchdog" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    for sha in shas:
        result_path = tmp / f"result_{sha}.json"
        if result_path.exists():
            continue
        extraction = _read_json_or(vault / ".watchdog" / "extracted" / f"{sha}.json", None)
        if not isinstance(extraction, dict):
            continue
        queue = _read_json_or(vault / ".watchdog" / "queue" / f"{sha}.json", {})
        filename = (extraction.get("document") or {}).get("filename") or queue.get("filename") or sha[:12]
        result = _compact_result(sha, filename, extraction, queue.get("near_dup") or {}, None, {})
        result_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def pending_finalization(vault: Path) -> dict:
    """Best-effort counts for an extracted-but-not-finalized batch sitting in tmp.

    Entity count uses the same gate as `synthesis_bundle.build_bundle` — registry
    `appears_in >= 2` (D26) — over the entities mentioned in this batch's staged
    extractions (``.watchdog/extracted/<sha>.json``, one per ``result_<sha>.json``)."""
    tmp = vault / ".watchdog" / "tmp"
    results = list(tmp.glob("result_*.json"))
    entities = 0
    try:
        reg_path = vault / ".watchdog" / "registry" / "entities.json"
        registry = _read_json(reg_path) if reg_path.exists() else {}
        extracted_dir = vault / ".watchdog" / "extracted"
        touched: set = set()
        for p in results:
            sha = p.stem[len("result_"):]
            art = extracted_dir / f"{sha}.json"
            if not art.exists():
                continue
            artifact = _read_json(art)
            for e in artifact.get("entities") or []:
                if e.get("id"):
                    touched.add(e["id"])
        entities = sum(1 for eid in touched
                       if len(registry.get(eid, {}).get("appears_in", [])) >= 2)
    except (OSError, json.JSONDecodeError):
        pass
    return {"docs": len(results), "entities": entities}


async def finalize(vault: Path, *, post_model: str = defaults.FINALIZER_MODEL, brief: str | None = None,
                   results: list | None = None, post_effort: str | None = None,
                   post_backend: str | None = None, skip_briefing: bool = False, finalizer_overrides: dict | None = None,
                   benchmark_arm_id: str | None = None) -> dict:
    """Resolve, commit and post-process the pending batch.

    Order: fact tags (D333) → exact-name fold → pre-commit reconciliation → housekeeping
    (relationship targets, D332; dates, D330) →
    commit pass (sorted sha order) →
    post-ingest (contradictions, entity synthesis, timeline, briefing/log). Used at the end of
    a run, by post-processing on its own, and to resume an interrupted finalize. Consumed inputs are
    cleared only on a clean pass. If reconciliation fails, nothing commits and the batch stays
    pending (I7).

    `skip_briefing` skips only the briefing call. `finalizer_overrides` routes
    individual post-ingest stages to other models. `benchmark_arm_id` tags telemetry when finalize
    runs on its own."""
    # One version of the vault's history per run (D286), recorded after the commit and
    # post-processing, with the documents the run added as its cause.
    from watchdog.pipeline import history
    shas = _pending_commits(vault)
    with history.recording(vault, _history_cause(vault, shas)):
        return await _finalize(vault, post_model=post_model, brief=brief, results=results,
                               post_effort=post_effort, post_backend=post_backend,
                               skip_briefing=skip_briefing,
                               finalizer_overrides=finalizer_overrides,
                               benchmark_arm_id=benchmark_arm_id)


_HISTORY_NAMES_MAX = 200


def _history_cause(vault: Path, shas: list[str]) -> dict:
    """The history cause of a run: the file names of the documents it commits."""
    names = []
    for sha in shas[:_HISTORY_NAMES_MAX]:
        art = _read_json_or(vault / ".watchdog" / "extracted" / f"{sha}.json", None)
        doc = (art or {}).get("document") if isinstance(art, dict) else None
        names.append((doc or {}).get("filename") or _queued_filename(vault, sha) or sha[:12])
    return {"kind": "run", "documents": names, "document_count": len(shas)}


# Post-processing's progress stages, in the order `_finalize` and `_post_ingest` emit them. The
# app is told this list before the first one starts (a `plan` progress event), so it can count
# steps: a stage that has nothing to do emits nothing and is simply passed. Keep it in step with
# the code below; tests/test_progress.py checks every emitted stage against it.
POST_STAGES = ("fact-tags", "fold", "reconcile", "role-targets", "dates", "commit",
               "contradictions", "relationships", "synthesis", "timeline",
               "briefing", "request-sources", "requests", "review-worth", "story")


async def _finalize(vault: Path, *, post_model: str, brief: str | None, results: list | None,
                    post_effort: str | None, post_backend: str | None,
                    skip_briefing: bool,
                    finalizer_overrides: dict | None, benchmark_arm_id: str | None) -> dict:
    standalone_usage = _run.usage is None   # not nested inside `run` — this call owns the usage file
    if standalone_usage:
        config_snapshot = {"post_model": post_model, "post_effort": post_effort,
                           "finalizer_overrides": finalizer_overrides}
        _begin_usage_run(vault, benchmark_arm_id=benchmark_arm_id, config_snapshot=config_snapshot)

    shas = _pending_commits(vault)
    _restore_missing_results(vault, shas)
    progress.emit("plan", stages=[s for s in POST_STAGES if not (skip_briefing and s in ("briefing", "story"))])
    rec_result: dict = {"merged": [], "remap": {}, "contradictions": [], "error": None}
    # The spending limit before the first finishing stage (D324). Reconciliation must come before
    # the commit (I7), so a stop here commits nothing and the whole batch stays pending.
    msg = _spending_stop()
    if msg:
        _say(msg)
        _log(vault, f"SPENDING LIMIT {msg}")
        rec_result["error"] = rec_result["spending_limit"] = msg
    elif shas:
        # Fact tags that name no entity of their document (D333), before the fold, so a re-tagged
        # fact counts as identity evidence and reaches reconciliation like any other.
        await _fact_tag_pass(vault, shas, finalizer_overrides, post_model, post_backend, post_effort)
        progress.emit("stage", stage="fold", done=0, total=len(shas))
        _batch_exact_fold(vault, shas)
        progress.emit("stage", stage="reconcile", done=None, total=None)
        rec_result = await _reconcile_pre_commit(vault, shas, post_model, post_effort, post_backend,
                                                 finalizer_overrides=finalizer_overrides)

    if rec_result.get("error"):
        # Reconciliation runs before the commit pass (#403 phase 3), so its failure means nothing
        # in this batch was written — the staged artifacts are all still pending. `commit_skipped`
        # lets the caller say that accurately, rather than the post-commit "documents are saved"
        # message that fits a synthesis/briefing failure.
        out = {"synthesized": 0, "timeline_collisions": 0, "briefing": None,
               "merged": [], "contradictions": [], "error": rec_result["error"],
               "committed_writes": {}, "commit_skipped": True}
        if rec_result.get("auth_error"):
            out["auth_error"] = rec_result["auth_error"]
        if rec_result.get("spending_limit"):
            out["spending_limit"] = rec_result["spending_limit"]
        if standalone_usage:
            out["usage_path"], out["usage"] = _end_usage_run(vault)
        return out

    # Relationship targets named by an unknown id (D332) and dates code could not settle (D330),
    # on the staged extractions so the commit writes them.
    await _role_target_pass(vault, shas, finalizer_overrides, post_model, post_backend, post_effort)
    await _date_pass(vault, shas, finalizer_overrides, post_model, post_backend, post_effort)
    commit_summary = _commit_pending(vault, shas)
    progress.emit("stage", stage="commit", done=len(shas), total=len(shas))
    if brief is None:
        brief = _read_brief(vault)
    if results is None:
        results = _load_results(vault)
    out = await _post_ingest(vault, results, brief, post_model, post_effort, post_backend, rec_result,
                             skip_briefing=skip_briefing, finalizer_overrides=finalizer_overrides)
    # Surfaced so `run()` can sync the writer's new/updated split onto its own in-memory
    # `summary["results"]`, built before this pass ever runs (see `_commit_pending`'s docstring).
    out["committed_writes"] = commit_summary["written"]
    if not out.get("error") and not out.get("briefing_error"):
        _clear_post_ingest_inputs(vault)
    if standalone_usage:
        out["usage_path"], out["usage"] = _end_usage_run(vault)
    progress.emit("stage", stage="done", done=None, total=None, path=out.get("briefing"))
    return out


async def run(vault: Path, *, concurrency: int = DEFAULT_CONCURRENCY,
              extract_model: str = defaults.EXTRACTOR_MODEL,
              post_model: str = defaults.FINALIZER_MODEL,
              classify_model: str = defaults.CLASSIFIER_MODEL,
              classify_pages: int = DEFAULT_CLASSIFY_PAGES,
              pinned_skill: str | None = None,
              extract_effort: str | None = None, post_effort: str | None = None,
              extract_backend: str | None = None, post_backend: str | None = None,
              classify_backend: str | None = None, classify_effort: str | None = None,
              wait: bool = False,
              skip_finalize: bool = False, force: bool = False,
              skip_briefing: bool = False, finalizer_overrides: dict | None = None,
              verify: bool = False,
              extract_token_budget: int | None = None,
              benchmark_arm_id: str | None = None,
              only_shas: list[str] | None = None,
              withhold_brief: bool = False,
              estimate: dict | None = None,
              feed=None) -> dict:
    """Extract every queued document (at most `concurrency` at a time), then finalize.

    Per-stage `*_model`, `*_effort` and `*_backend` choose each stage's model; a non-Claude backend
    takes the provider's own model id. `pinned_skill` skips classification. `only_shas` limits the
    run to those queued documents (a run's limit, or Retry extraction).

    - `skip_finalize`: stop after extraction, leaving the batch pending for post-processing.
    - `force`: re-extract even when an extraction is cached.
    - `skip_briefing`, `finalizer_overrides`: passed to `finalize`.
    - `estimate`: the estimate the run was started on, kept with its usage (D404).
    - `verify`: add the verification pass (not available on batch backends).
    - `extract_token_budget`: tokens/minute ceiling for admission control; `None` uses the
      provider's reported limit.
    - `benchmark_arm_id`: tags this run's telemetry rows.
    - `withhold_brief`: extract without `context.md` (D278) — a benchmark arm setting that measures
      what the brief changes. Extraction only: finalize still reads the brief itself.
    - `feed`: a `reading_feed.QueueFeed` while pre-processing still reads the batch (D431): the
      documents it queues join this run as they arrive, and the run waits for reading to end
      before it finalizes. Not with a batch backend."""
    queue_dir = vault / ".watchdog" / "queue"
    shas = [f.stem for f in sorted(queue_dir.glob("*.json"))] if queue_dir.exists() else []
    if only_shas is not None:
        keep = set(only_shas)
        shas = [s for s in shas if s in keep]
    if feed is not None:
        if extract_backend in model_client.BATCH_BACKENDS:
            raise ValueError("documents cannot join a batch extraction while they are read")
        shas = feed.accept(shas)
    config_snapshot = {
        "extract_model": extract_model, "extract_effort": extract_effort,
        "extract_backend": extract_backend, "post_model": post_model, "post_effort": post_effort,
        "classify_model": classify_model, "classify_pages": classify_pages,
        "classify_effort": classify_effort,
        "extract_token_budget": extract_token_budget, "verify": verify, "concurrency": concurrency,
        "withhold_brief": withhold_brief,
    }
    progress.emit("stage", stage="dig", done=0, total=len(shas))

    # claude-batch/openai-batch (#214, #530): submit-many/poll/collect, not one-await-per-document,
    # so it's a genuinely different flow — handled entirely by _run_batch (which also covers a
    # resumed pending batch even when `shas` is empty). Both branches converge on `results` /
    # `cancelled_flag` / `rate_limit_msg` / `extra_summary` and rejoin the shared tail below.
    if extract_backend in model_client.BATCH_BACKENDS:
        # Same defense-in-depth posture as `_run_batch`'s own auth guard: the operation already
        # refuses this combination, but a programmatic caller that skips the operation's validation (a
        # benchmark arm pinning both) must not silently get an unverified run labelled as a
        # verified one — the whole point of the arm is that the label is true.
        if verify:
            raise ValueError(f"the verification pass is not supported with {extract_backend}: it "
                             f"re-reads a document immediately after extracting it, and a batch's "
                             f"results arrive hours later in a separate run")
        _begin_usage_run(vault, benchmark_arm_id=benchmark_arm_id, config_snapshot=config_snapshot,
                         estimate=estimate)
        brief = None if withhold_brief else _read_brief(vault)
        batch_out = await _run_batch(vault, shas, brief, extract_model, pinned_skill,
                                     extract_effort, concurrency, classify_model, classify_pages,
                                     classify_backend, backend=extract_backend, force=force,
                                     classify_effort=classify_effort)
        results = batch_out["results"]
        cancelled_flag = False
        rate_limit_msg = None
        rate_limit_resets_at = None
        provider_unavailable = False
        extra_summary = {"batch_pending": batch_out.get("batch_pending", False)}
        if batch_out.get("auth_error"):
            extra_summary["auth_error"] = batch_out["auth_error"]
        if batch_out.get("spending_limit"):   # nothing submitted; finishing waits too (D324)
            extra_summary["spending_limit"] = batch_out["spending_limit"]
            cancelled_flag = True
    else:
        # A batch submitted before the model was changed (D447): collected if it is ready, and
        # its documents held back from this run if it isn't, since they are already paid for.
        pending_batch = batch_extract.read_state(vault)
        if not shas and feed is None and pending_batch is None:
            return {"results": [], "extracted": 0, "skipped": 0, "failed": 0}

        brief = None if withhold_brief else _read_brief(vault)
        _begin_usage_run(vault, benchmark_arm_id=benchmark_arm_id, config_snapshot=config_snapshot,
                         estimate=estimate)
        batch_out: dict = {"results": []}
        in_batch: set[str] = set()
        if pending_batch is not None:
            batch_out = await _collect_pending_batch(vault, pending_batch, pinned_skill, brief,
                                                     force=force)
            if not batch_out.get("expired"):
                in_batch = set(pending_batch["shas"])
                shas = [s for s in shas if s not in in_batch]
            progress.emit("stage", stage="dig", done=0, total=len(shas))
        # One line per document as its state changes, through the extraction phase (#151).
        _run.board = progress.Lines()
        # Admission control (#563): every queued document's pre-flight output is read once, up
        # front — cheap (sync, local JSON only, no model call) — and reused for two things: the
        # per-document token estimate `_admit` gates on (`section.est_tokens_from_pages`, the same
        # heuristic the estimate already uses), and the already-extracted/already-staged skip
        # check, so a resumed run's free "nothing to do" documents are never held up waiting for
        # budget they don't need. A document counts as its next call, not its whole length (D449): a
        # long one is sent a section at a time, and its finished sections are already in the
        # measured rate. `_admit` reads the budget at every check, since the provider's limit
        # is only known once a call has come back.
        # Only the estimate and the skip flags are kept: page text is dropped as each document is
        # sized and read again when it is extracted, so a large queue is never all in memory at
        # once. The registry is parsed once for the whole queue — nothing commits during `run()`
        # (I7), so it cannot change underneath.
        registry_ctx = preflight.registry_context(vault)
        pf_by_sha: dict[str, dict] = {}
        est_by_sha: dict[str, int] = {}

        sizes = section.sizing(extract_model, extract_backend, vault)

        def _size(s: str) -> None:
            pf = preflight.run(vault, s, registry=registry_ctx)
            if not pf.get("error"):
                est = section.est_tokens_from_pages(pf.get("pages", []))
                est_by_sha[s] = est if est <= sizes["threshold"] else min(est, sizes["budget"])
            pf_by_sha[s] = {k: v for k, v in pf.items() if k != "pages"}

        for s in shas:
            _size(s)
        sem = asyncio.Semaphore(max(1, concurrency))
        # On a Claude subscription every investigation's run draws on one account (D136), so a
        # document also takes one of this computer's shared slots while it extracts (D421).
        shared_slots = _shared_subscription_slots(extract_backend)
        said_waiting: list[bool] = []

        def _waiting_for_calls(holders: list[dict]) -> None:
            if said_waiting:
                return
            said_waiting.append(True)
            other = next((h.get("vault") for h in holders
                          if h.get("vault") and h.get("vault") != str(vault)), None)
            progress.emit("waiting", stage="dig", reason="subscription", vault=other)
            where = f" in {Path(other).name}" if other else " in another investigation"
            _say(f"Waiting for the run{where}: runs on a Claude subscription share "
                 f"{max(1, concurrency)} extraction{'s' if concurrency != 1 else ''} at a time.")

        def _call_slot():
            if not shared_slots:
                return contextlib.nullcontext()
            from watchdog import machine_lock
            return machine_lock.ahold(machine_lock.SUBSCRIPTION_CALLS, capacity=max(1, concurrency),
                                      about=vault, on_wait=_waiting_for_calls)
        @contextlib.asynccontextmanager
        async def _extra_section_slot():
            # A sectioned document's later sections beyond its own slot (D429) take a slot like
            # a document does, so the calls in flight never exceed `concurrency`.
            async with sem, _call_slot():
                yield
        _run.section_slot = _extra_section_slot
        cancelled = asyncio.Event()
        stop_reason: dict = {}      # {"rate_limit": "<notice>"} when a limit stopped the batch
        tasks: list = []
        under_way: set = set()      # tasks past every wait, with a document being extracted

        def _request_stop(rate_limit: str | None = None, resets_at: int | None = None,
                          unavailable: bool = False,
                          auth_error: str | None = None, spending_limit: str | None = None) -> None:
            """Stop the batch once: flag it, record why, cancel in-flight work. Idempotent.

            A spending-limit stop (D324) cancels nothing, and a rate limit or an outage (D448)
            only the documents not yet under way: a call already sent is paid for either way, so
            each in-flight document stops at its own next checkpoint instead. A refused key or
            account still cancels everything, since a call left running could be billed in a way
            the reporter did not choose (D406)."""
            if cancelled.is_set():
                return
            cancelled.set()
            if rate_limit:
                stop_reason["rate_limit"] = rate_limit
                stop_reason["resets_at"] = resets_at
                stop_reason["unavailable"] = unavailable
            if auth_error:
                stop_reason["auth_error"] = auth_error
            if spending_limit:
                stop_reason["spending_limit"] = spending_limit
                return
            _run.halted = bool(rate_limit)
            for t in tasks:
                if not (_run.halted and t in under_way):
                    t.cancel()

        def _spending_stopped(sha: str, msg: str, started: bool = False) -> dict:
            if started:   # its row showed it under way; it is back in the queue
                progress.emit("doc", sha=sha, filename=_queued_filename(vault, sha) or "",
                              state="queued",
                              detail="the run is stopping" if _run.halted else "spending limit")
            if not cancelled.is_set():
                print()
                _say(msg)
                progress.emit("message", text=msg)
                _log(vault, f"SPENDING LIMIT {msg}")
                _request_stop(spending_limit=msg)
            return {"sha256": sha, "filename": "", "status": "cancelled"}

        @contextlib.asynccontextmanager
        async def _admitted(sha: str):
            await _admit(sha, est_by_sha.get(sha, 0),
                         lambda: _current_token_budget(extract_token_budget), cancelled)
            yield

        async def _guarded(sha: str) -> dict:
            if cancelled.is_set():                   # never started — leave queue file for resume
                return {"sha256": sha, "filename": "", "status": "cancelled"}
            pf = pf_by_sha.get(sha)
            # A document that's about to be a free skip (already extracted/staged, and not
            # forcing a re-extraction) must never sit in `_admit`'s wait for budget it doesn't
            # need — that check reuses the exact condition `_extract_document` applies to `pf`
            # below, over the same dict, so the two can't disagree.
            skip_eligible = bool(pf) and not force and (pf.get("already_extracted") or pf.get("already_staged"))
            if skip_eligible:
                return await _extract_document(vault, sha, brief, extract_model, classify_model,
                                               classify_pages, pinned_skill, extract_effort,
                                               extract_backend, classify_backend, classify_effort,
                                               force=force, verify_pass=verify, pf=pf)
            try:
                # Admitted once it has one of the run's slots, not when it is queued (D449): by
                # then the calls before it have told the run the provider's limit. This
                # computer's shared slot comes after, so a document waiting for headroom never
                # keeps another investigation's run waiting.
                async with sem, _admitted(sha), _call_slot():
                    if cancelled.is_set():
                        return {"sha256": sha, "filename": "", "status": "cancelled"}
                    under_way.add(asyncio.current_task())
                    # Before the document is sent (D324): recorded spend against the limit.
                    msg = _spending_stop()
                    if msg:
                        return _spending_stopped(sha, msg)
                    try:
                        return await _extract_document(vault, sha, brief, extract_model, classify_model,
                                                       classify_pages, pinned_skill, extract_effort,
                                                       extract_backend, classify_backend, classify_effort,
                                                       force=force, verify_pass=verify,
                                                       pf=preflight.run(vault, sha, registry=registry_ctx))
                    except model_client.RateLimitError as e:  # session-wide — stop, leave queued for resume
                        if not cancelled.is_set():
                            print()
                            # An outage (D444) stops and resumes the run the same way.
                            down = isinstance(e, model_client.ProviderUnavailableError)
                            what = "Provider unavailable" if down else "Rate limit reached"
                            progress.emit("doc", sha=sha, filename=_queued_filename(vault, sha) or "",
                                          state="failed",
                                          detail="provider unavailable" if down else "rate limit")
                            progress.emit("message", text=f"{what}: {e}")
                            _say(f"{what} — {e}")
                            if down:
                                _log(vault, f"PROVIDER UNAVAILABLE {e}")
                            # #563: ground the "lower extract_concurrency" advice below in the actual
                            # numbers instead of leaving it a guess — the tokens/min this run was
                            # sustaining right before the stop, and (when the provider sent them) the
                            # last-seen remaining/limit off the 429 itself.
                            detail_parts = []
                            rate = _recent_token_rate(_run.usage) if _run.usage and not down else 0
                            if rate:
                                detail_parts.append(f"~{rate:,} tokens/min observed")
                            rl = e.rate_limit or {}
                            remaining, limit = rl.get("remaining_tokens"), rl.get("limit_tokens")
                            if remaining is not None and limit is not None:
                                detail_parts.append(f"provider reported {remaining:,}/{limit:,} tokens remaining")
                            elif limit is not None:
                                detail_parts.append(f"provider token limit {limit:,}/min")
                            if detail_parts:
                                _say(f"{'; '.join(detail_parts)} — consider a lower "
                                     f"extract_concurrency.")
                            if wait:
                                _say("Stopping; finished documents are saved. "
                                     "Waiting to resume automatically once it "
                                     f"{'is back' if down else 'resets'}.")
                            else:
                                _say("Stopping; finished documents are saved. Add documents again "
                                     f"once it {'is back' if down else 'resets'} to continue.")
                            _request_stop(rate_limit=str(e), resets_at=e.resets_at, unavailable=down)
                            others = sum(1 for t in under_way if not t.done()) - 1
                            if others > 0:
                                _say(f"{others} other document{'s' if others != 1 else ''} already "
                                     f"under way will finish what was sent first.")
                        else:     # the same limit, met by a call that was already under way
                            progress.emit("doc", sha=sha, filename=_queued_filename(vault, sha) or "",
                                          state="queued", detail="the run is stopping")
                        return {"sha256": sha, "filename": "", "status": "cancelled"}
                    except model_client.ProviderAuthError as e:
                        # A bad key or an empty balance fails every document the same way —
                        # stop and leave them queued rather than quarantine each one.
                        if not cancelled.is_set():
                            print()
                            _say(f"The provider refused this run — {e}")
                            _say("Stopping; finished documents are saved and the rest stay "
                                 "queued. "
                                 + "Fix the key or balance in Settings, then add documents again.")
                            _request_stop(auth_error=str(e))
                        return {"sha256": sha, "filename": "", "status": "cancelled"}
                    except SpendingLimitReached as e:    # between calls — queue file and checkpoints stay
                        return _spending_stopped(sha, str(e), started=True)
                    except asyncio.CancelledError:       # a Stop mid-document — queue file stays
                        return {"sha256": sha, "filename": "", "status": "cancelled"}
                    except Exception as e:               # one bad doc must not sink the batch
                        return _fail(vault, sha, "", f"unexpected error: {e}")
            except asyncio.CancelledError:       # stopped while waiting for a slot or for headroom
                return {"sha256": sha, "filename": "", "status": "cancelled"}
            finally:
                _run.admission_reserved.pop(sha, None)

        # On Stop (SIGINT), cancel in-flight work once and shut down cleanly instead of letting
        # KeyboardInterrupt tear through the event loop with a traceback. Finished documents
        # are already written to the vault; unfinished ones keep their queue file for resume.
        tasks[:] = [asyncio.ensure_future(_guarded(s)) for s in shas]

        def _on_interrupt() -> None:
            if cancelled.is_set():
                # A spending limit, a rate limit or an outage lets in-flight documents run to
                # their next checkpoint; Stop still cancels them.
                if (stop_reason.get("spending_limit") or _run.halted) and not stop_reason.get("interrupted"):
                    stop_reason["interrupted"] = True
                    for t in tasks:
                        t.cancel()
                return
            print()
            _say("Interrupted — finishing current writes, then stopping…")
            _request_stop()

        loop = asyncio.get_running_loop()
        handler_set = False
        try:
            loop.add_signal_handler(signal.SIGINT, _on_interrupt)
            handler_set = True
        except (NotImplementedError, RuntimeError):
            # e.g. non-main thread, or Windows' Proactor event loop, which never supports
            # add_signal_handler. There, every Stop falls through to the worker's plain
            # `except KeyboardInterrupt` instead of this module's graceful
            # finish-current-writes path — see that handler's comment for what differs.
            pass
        try:
            if feed is not None:
                # Documents still being read join as they are queued (D431); a Stop, rate limit
                # or spending limit ends the wait, and reading's own stop is the caller's.
                while not cancelled.is_set():
                    new, finished = feed.poll()
                    new = [s for s in new if s not in in_batch]
                    for s in new:
                        shas.append(s)
                        _size(s)
                        tasks.append(asyncio.ensure_future(_guarded(s)))
                    if new:
                        progress.emit("stage", stage="dig", done=sum(1 for t in tasks if t.done()),
                                      total=len(shas))
                    if finished:
                        break
                    await asyncio.sleep(feed.interval)
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            if handler_set:
                loop.remove_signal_handler(signal.SIGINT)
            # The progress lines stay open past this point, and are closed in the shared tail
            # below, once finalize() has also run.

        results = batch_out["results"] + [t.result() for t in tasks
                                          if t.done() and not t.cancelled()]
        cancelled_flag = cancelled.is_set()
        _run.halted = False      # every document has stopped
        rate_limit_msg = stop_reason.get("rate_limit")
        rate_limit_resets_at = stop_reason.get("resets_at")
        provider_unavailable = bool(stop_reason.get("unavailable"))
        extra_summary = {"auth_error": stop_reason["auth_error"]} if stop_reason.get("auth_error") else {}
        if stop_reason.get("spending_limit"):
            extra_summary["spending_limit"] = stop_reason["spending_limit"]
        if batch_out.get("batch_pending"):
            extra_summary["batch_pending"] = True

    def by_status(s):
        return sum(1 for r in results if r.get("status") == s)

    failed_dir = vault / ".watchdog" / "queue" / "_failed"
    quarantined = len(list(failed_dir.glob("*.json"))) if failed_dir.exists() else 0
    summary = {"results": results, "extracted": by_status("ok"),
               "skipped": by_status("skipped"), "failed": by_status("failed"),
               "cancelled": cancelled_flag,
               "rate_limited": bool(rate_limit_msg),
               "stop_message": rate_limit_msg,
               "provider_unavailable": provider_unavailable,
               "rate_limit_resets_at": rate_limit_resets_at,
               "quarantined": quarantined, **extra_summary}
    if not pinned_skill:
        _nudge_skill_pin(results)
    # Finalize whenever something is waiting to be committed — this run's extractions, or a batch
    # an earlier `dig` staged (a re-run that extracts nothing new used to skip finalize entirely
    # and still report "Ingest complete"). Not while a submitted batch is still in flight with
    # nothing extracted this run: its documents finalize when it is collected. A live run beside a
    # pending batch (D447) finishes what is staged as it always did.
    in_flight = extra_summary.get("batch_pending") and extract_backend in model_client.BATCH_BACKENDS
    waiting = summary["extracted"] or (not in_flight and has_pending_finalization(vault))
    if waiting and not cancelled_flag and skip_finalize:
        # Extract-only (#384): leave the post-ingest inputs on disk untouched — a later
        # post-processing (`bark`) (possibly on a vault copy, possibly with a different
        # finishing model) consumes them. `has_pending_finalization` is already True by
        # this point (`_finish_extraction` persisted `result_*.json` per document).
        summary["finalize_skipped"] = True
    elif waiting and not cancelled_flag:
        try:
            # Finalize over the persisted per-doc results on disk (not just this run's in-memory
            # ones) so a merged batch — a prior pending run, which a new run always keeps — is
            # synthesized and briefed together with this run's documents.
            summary["post_ingest"] = await finalize(vault, post_model=post_model, brief=brief,
                                                    post_effort=post_effort, post_backend=post_backend,
                                                    skip_briefing=skip_briefing,
                                                    finalizer_overrides=finalizer_overrides)
            # `results` was built before finalize's commit pass ran write_vault, so each item's
            # new/updated entity split was still unknown at the time (#403 phase 1) — sync it in
            # now from what the commit pass actually did, so a caller reading `summary["results"]`
            # (not just the briefing, which already reads the patched result_<sha>.json) sees it.
            if summary["post_ingest"].get("spending_limit"):
                summary["spending_limit"] = summary["post_ingest"]["spending_limit"]
            written_map = summary["post_ingest"].get("committed_writes") or {}
            for r in results:
                w = written_map.get(r.get("sha256"))
                if w:
                    r["new_entities"] = w.get("new_entities", [])
                    r["updated_entities"] = w.get("updated_entities", [])
            _update_graph_colours(vault)
        except Exception as e:   # post-ingest is enrichment — never let it crash a saved batch
            summary["post_ingest_error"] = str(e)
            print()
            _say(f"Post-processing incomplete — {e}")
            _say(f"Your {summary['extracted']} extracted document"
                 f"{'s are' if summary['extracted'] != 1 else ' is'} saved.")
    _run.board = None
    state = "rate-limited" if summary["rate_limited"] else ("cancelled" if cancelled_flag else "complete")
    _log(vault, f"INGEST {state} — {summary['extracted']} extracted, "
                f"{summary['skipped']} skipped, {summary['failed']} failed")
    # #417: sum of the naive chars/4 estimate over this run's successfully extracted documents,
    # so this run's usage file records both what was estimated and what extraction actually
    # consumed — the input a later estimate calibrates against. None (not 0) when nothing
    # extracted, so a skipped/all-cached run doesn't masquerade as a zero-token calibration point.
    est_input_tokens = sum(r.get("est_input_tokens") or 0 for r in results
                           if r.get("status") == "ok") or None
    summary["usage_path"], summary["usage"] = _end_usage_run(vault, est_input_tokens=est_input_tokens)
    progress.emit("stage", stage="done", done=summary["extracted"] + summary["skipped"],
                  total=len(shas), path=(summary.get("post_ingest") or {}).get("briefing"))
    return summary
