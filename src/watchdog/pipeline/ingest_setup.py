"""Setup step for the Python ingest orchestrator (`pipeline/orchestrate.py`).

Called from `ops/ingest.py` before extraction runs. Handles:
  1. Stale lock detection and re-acquisition
  2. Queue directory scan
  3. Writes .watchdog/processing-state.json (present for the run's duration; a stale one
     signals an interrupted run to resume with processing (`dig`))
"""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from watchdog import defaults
from watchdog.pipeline.json_io import _read_json, _read_json_or
from watchdog.pipeline import locks as _locks
from watchdog.pipeline.locks import acquire_or_take_stale
from watchdog.vault_paths import processing_lock, processing_state
from watchdog.pipeline.section import (
    section_token_threshold as _section_token_threshold,
    est_tokens_from_pages as _est_tokens_from_pages,
)

# The age past which a lock whose holder can't be checked is taken over (D293).
STALE_SECONDS = _locks.STALE_SECONDS


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def busy_message(holder: dict | None) -> str:
    """Why a run can't start while another holds the vault. The lock clears itself when that run
    ends or dies (D293), so there is nothing to do but wait."""
    if holder and holder.get("where") == "elsewhere":
        host = holder.get("host")
        return (f"Documents are being added on another computer{f' ({host})' if host else ''}. "
                "This investigation becomes free when that run ends.")
    return ("Documents are already being added to this investigation. It becomes free when "
            "that run ends.")


def _queue_entry(vault: Path, qf: Path) -> dict | None:
    """One queue descriptor's metadata as `scan_queue` lists it; None if it can't be read."""
    try:
        data = json.loads(qf.read_text(encoding="utf-8"))
    except Exception:
        return None
    return {
        "path": str(qf.relative_to(vault)),
        "sha256": qf.stem,
        "filename": data.get("filename", qf.stem),
        "document_type": data.get("document_type"),
        "page_count": data.get("page_count") or len(data.get("pages", [])),
        "est_tokens": _est_tokens_from_pages(data.get("pages", [])),
    }


def scan_queue(vault: Path) -> list[dict]:
    """Read every queued file's metadata (filename, type, page count, est_tokens) without
    touching the lock — shared by `run` (which then acquires the lock) and `cost_estimate`'s
    estimate (#269), which must stay lock-free and read-only."""
    queue_dir = vault / ".watchdog" / "queue"
    queue_files: list[dict] = []
    if queue_dir.exists():
        for qf in sorted(queue_dir.glob("*.json")):
            entry = _queue_entry(vault, qf)
            if entry is not None:
                queue_files.append(entry)
    return queue_files


# ── documents kept for a retry (D367) ─────────────────────────────────────────────────────────
#
# A queue descriptor is removed once its document is committed. One whose extraction came back
# thin is copied here first, so Retry extraction can send the same text again without reading
# the original a second time. A later commit that is not thin removes the copy.

def kept_dir(vault: Path) -> Path:
    return vault / ".watchdog" / "queue" / "_kept"


def keep_for_retry(vault: Path, sha: str, thin: bool) -> None:
    """At commit: keep a copy of the queue descriptor of a thin extraction, or drop the copy of
    one that is no longer thin. Never fails the commit."""
    queue_file = vault / ".watchdog" / "queue" / f"{sha}.json"
    kept = kept_dir(vault) / f"{sha}.json"
    try:
        if thin and queue_file.exists():
            kept.parent.mkdir(parents=True, exist_ok=True)
            tmp = kept.with_suffix(".json.part")
            tmp.write_bytes(queue_file.read_bytes())
            tmp.replace(kept)
        elif not thin:
            kept.unlink(missing_ok=True)
    except OSError:
        pass


def reextract_queue(vault: Path, shas) -> list[dict]:
    """The queue entries a re-extraction of `shas` would send, read from the queue when the
    descriptor is still there, else from the copy kept for a retry. Read-only, so the app's
    estimate and preflight can call it; a sha with neither is left out."""
    out = []
    for sha in dict.fromkeys(shas or []):
        for qf in (vault / ".watchdog" / "queue" / f"{sha}.json", kept_dir(vault) / f"{sha}.json"):
            if qf.exists():
                entry = _queue_entry(vault, qf)
                if entry is not None:
                    out.append(entry)
                break
    return out


def restore_for_reextract(vault: Path, shas) -> tuple[list[str], list[str]]:
    """Put the kept descriptor of each of `shas` back in the queue where it is not already
    there. Returns `(restored, missing)`: the shas copied back, and those with no descriptor
    anywhere (their text has to be read again from the file). The kept copy stays until a
    commit that is not thin removes it, so a re-extraction that fails can be retried again."""
    queue_dir = vault / ".watchdog" / "queue"
    restored, missing = [], []
    for sha in dict.fromkeys(shas or []):
        target = queue_dir / f"{sha}.json"
        if target.exists():
            continue
        kept = kept_dir(vault) / f"{sha}.json"
        if not kept.exists():
            missing.append(sha)
            continue
        queue_dir.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{sha}.json.part")
        tmp.write_bytes(kept.read_bytes())
        tmp.replace(target)
        restored.append(sha)
    return restored, missing


def limit_queue(vault: Path, queue_files: list[dict], limit: int | None,
                force: bool = False) -> list[dict]:
    """The first `limit` queued documents that still need extracting (`dig`'s `limit`, #696).

    Queue files outlive extraction — they stay until finalize commits them — so the queue mixes
    documents still to read with documents already staged (`.watchdog/extracted/<sha>.json`) or
    committed. Counting those against the limit would make a second processing run limited to 100 re-select
    the first hundred and extract nothing; skipping them makes each call take the *next* N.
    `force` re-extracts staged/committed documents anyway, so nothing is skipped then. `limit`
    None returns `queue_files` unchanged."""
    if limit is None:
        return queue_files
    if force:
        return queue_files[:limit]
    return needs_extraction(vault, queue_files)[:limit]


def needs_extraction(vault: Path, queue_files: list[dict]) -> list[dict]:
    """The queued documents a run would actually send to the model: neither staged
    (`.watchdog/extracted/<sha>.json`), already committed, nor in a pending batch (D447). Queue files outlive extraction, so
    counting the whole queue overstates what a run sends — the public-records gate and the
    pending-batch prompt both need this figure, not `len(queue_files)`."""
    extracted = vault / ".watchdog" / "extracted"
    documents = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    return [q for q in not_in_batch(vault, queue_files)
            if not (extracted / f"{q['sha256']}.json").exists() and q["sha256"] not in documents]


def not_in_batch(vault: Path, queue_files: list[dict]) -> list[dict]:
    """`queue_files` without the documents a pending batch already holds (D447)."""
    from watchdog.pipeline.batch_extract import held_shas
    held = held_shas(vault)
    return [q for q in queue_files if q["sha256"] not in held]


def _real_input_tokens(totals: dict, backend: str | None = None) -> int:
    """Total tokens the model actually processed as input for a run's calls (#470).

    Anthropic reports a cache hit/write as counts *additional* to `input_tokens`, so they must be
    summed in or a sectioned extraction with a growing shared prefix reads as near-zero input.
    Every other provider reports the opposite convention (#617) — the cached count is already a
    breakdown OF `prompt_tokens`, so summing there double-counts. `backend` selects the
    convention; it defaults to the summing form since the run-level `totals` dict this is also
    called with may mix providers, and Anthropic is both the default and the only backend where
    the naive form is badly wrong rather than mildly so. Pass it when the caller has a single
    call's record in hand, as `_model_tokenizer_calibration` does."""
    # Local import for the same circular-import reason `_model_tokenizer_calibration` has one:
    # `model_client.tokenizer_ratio` reaches back into this module.
    from watchdog.model_client import provider_for_backend
    inp = totals.get("input_tokens") or 0
    if backend is not None and provider_for_backend(backend) != "anthropic":
        return inp
    return inp + (totals.get("cache_read_tokens") or 0) + (totals.get("cache_write_tokens") or 0)


def _tokens_calibration(vault: Path, max_runs: int = 3) -> float | None:
    """Empirical correction factor for the naive chars/4 'tokens in' estimate, averaged from this
    vault's own last `max_runs` extraction usage files rather than a fixed global guess (#417):
    the ratio of what `scan_queue` estimated to what extraction really consumed
    (`_real_input_tokens`, #470). Only files carrying `est_input_tokens` are extraction runs (a
    standalone post-processing (`bark`) never sets it), so those are skipped without a separate filter.
    Not backend- or model-tokenizer-aware (#574) — the ratio absorbs whatever tokenizer produced
    the history, so it drifts if the extractor model crosses the Claude tokenizer boundary
    between that history and the upcoming run. Returns None with no history to calibrate from;
    callers fall back to the raw heuristic rather than fabricate a correction."""
    from watchdog.pipeline import orchestrate
    ratios = []
    for uf in reversed(orchestrate.usage_files(vault)):
        try:
            totals = _read_json(uf).get("totals", {})
        except (OSError, json.JSONDecodeError):
            continue
        est, actual = totals.get("est_input_tokens"), _real_input_tokens(totals)
        if est and actual:
            ratios.append(actual / est)
        if len(ratios) >= max_runs:
            break
    return sum(ratios) / len(ratios) if ratios else None


def _model_tokenizer_calibration(vault: Path, model: str | None, backend: str | None,
                                 max_records: int = 20, min_records: int = 3) -> float | None:
    """Empirical, per-model correction factor for `model_client.tokenizer_ratio` (D190) — like
    `_tokens_calibration` above, but scoped to one (model, backend) pair and pooled at the
    individual-call level, since blending different models' tokenizers into one run-level ratio
    would be wrong. Scans usage records most-recent-first, pools `extract`/`extract-section`
    calls (the ratio is a property of the model and the text, not the task), and divides by
    `est_prompt_tokens` — not `est_input_tokens`, a since-fixed bug that read a true 1.09 Claude
    ratio as 1.41 by omitting the rest of the rendered prompt from the estimate (D198). A record
    with no `est_prompt_tokens` is skipped. `claude-agent-sdk` calibrates a few percent high regardless, since
    `est_prompt_tokens` can't see the SDK's own preamble (D198) — left uncorrected on purpose,
    since the ratio is scoped by `(model, backend)` and that backend really does send those extra
    tokens. Returns None below `min_records` matching calls, so a model tried once or twice
    doesn't override the catalog constant; callers fall back to it, same as `_tokens_calibration`
    falls back to the raw heuristic."""
    from watchdog.model_catalog import resolve_model_id
    from watchdog.model_client import DEFAULT_TIER
    from watchdog.pipeline import orchestrate
    model_id = resolve_model_id(model or DEFAULT_TIER)
    estimated: list[float] = []
    actual: list[float] = []
    for uf in reversed(orchestrate.usage_files(vault)):
        try:
            records = _read_json(uf).get("calls", [])
        except (OSError, json.JSONDecodeError):
            continue
        for record in records:
            if len(estimated) >= max_records:
                break
            if record.get("model") != model_id or record.get("backend") != backend:
                continue
            if record.get("task") not in ("extract", "extract-section"):
                continue
            est = record.get("est_prompt_tokens")
            act = _real_input_tokens(record, backend)
            if est and act:
                estimated.append(est)
                actual.append(act)
        if len(estimated) >= max_records:
            break
    if len(estimated) < min_records:
        return None
    return sum(actual) / sum(estimated)


def _output_token_ratio(vault: Path, max_runs: int, finalize_only: bool = False) -> float | None:
    """Backend/model-agnostic output:input token ratio from this vault's own recent usage
    history (#469) — how much a run tends to write for how much it reads, treated as a property
    of this vault's documents rather than of whichever model produced the history. Used to
    project an output-token estimate for a model that has never actually run in this vault, the
    same kind of extrapolation `_tokens_calibration` already makes for input tokens.
    `finalize_only` mirrors `finalize_cost_estimate`'s own task filter, keeping the two
    projections from mixing extraction-heavy and post-ingest-only usage files."""
    from watchdog.pipeline import orchestrate
    ratios = []
    for uf in reversed(orchestrate.usage_files(vault)):
        try:
            data = _read_json(uf)
        except (OSError, json.JSONDecodeError):
            continue
        if finalize_only:
            calls = data.get("calls") or []
            if not calls or any(c.get("task") not in orchestrate.FINALIZE_TASKS for c in calls):
                continue
        totals = data.get("totals", {})
        input_tokens, output_tokens = _real_input_tokens(totals), totals.get("output_tokens") or 0
        if input_tokens > 0 and output_tokens > 0:
            ratios.append(output_tokens / input_tokens)
        if len(ratios) >= max_runs:
            break
    return sum(ratios) / len(ratios) if ratios else None


def planned_prompts(queue_files: list[dict], model: str | None, backend: str | None,
                    vault: Path) -> list[list[float]]:
    """Each queued document's planned extraction calls, as each call's whole prompt in the model's
    real tokens: `section.plan_document`, the function the run itself sections with (D370), from the
    queue file, with the vault's brief and the largest record skill (the skill is chosen only when
    the document is extracted, so a call can be over-counted, never under-counted). A document
    preflight cannot read is left out."""
    from watchdog.pipeline import preflight, section
    registry = preflight.registry_context(vault)
    skill_text = section.largest_skill_text()
    brief_path = vault / "context.md"
    brief = brief_path.read_text(encoding="utf-8") if brief_path.exists() else None
    out = []
    for f in queue_files:
        pf = preflight.run(vault, f.get("sha256") or "", registry)
        if pf.get("error"):
            continue
        plan = section.plan_document(pf, model, backend, vault, skill_text=skill_text, brief=brief)
        out.append([est * plan["ratio"] for est in plan["prompts"]])
    return out


def long_prompt_plan(queue_files: list[dict], model: str | None, backend: str | None,
                     vault: Path | None = None, planned: list[list[float]] | None = None) -> dict:
    """Which of the queue's planned extraction calls (`planned_prompts`) will be billed at
    `model`'s long-prompt card (D366). Planning holds every call under the line, so a call counted
    here is one that a single page too large for the line forces over it.

    Returns ``{"share", "calls", "documents", "threshold"}``: `share` is the fraction of the
    queue's planned prompt tokens in calls over the line, which the estimates price at the upper
    card. All zero for a model that prices flat, an uncatalogued one, a subscription, or no vault
    to read the queue from."""
    from watchdog import model_catalog, model_client
    out = {"share": 0.0, "calls": 0, "documents": 0, "threshold": None}
    if backend in ("claude-agent-sdk", "local") or not queue_files or vault is None:
        return out
    tier = model_catalog.long_context_card(model_client.resolve_model_id(model or model_client.DEFAULT_TIER))
    if tier is None:
        return out
    out["threshold"] = tier[0]
    total = over = 0.0
    for prompts in (planned_prompts(queue_files, model, backend, vault) if planned is None
                    else planned):
        crossed = False
        for prompt in prompts:
            total += prompt
            if prompt > tier[0]:
                over += prompt
                out["calls"] += 1
                crossed = True
        out["documents"] += crossed
    out["share"] = over / total if total else 0.0
    return out


def _catalog_cost_projection(est_tokens: int, output_ratio: float | None,
                             queue_files: list[dict] | None = None,
                             vault: Path | None = None) -> list[dict]:
    """Price `est_tokens` against every model in `model_catalog.yaml` at that model's own list
    price (#469), scaled by `output_ratio` for the output side — unlike `cost_estimate`'s $/token
    ratio (drawn from this vault's history of a model that actually ran), a model with no run
    history here has no $/token of its own, so this prices every input token as a cache miss: a
    deliberate overestimate rather than a guessed hit rate. Every catalog model is included
    regardless of subscription auth — this is list price for comparison, not a real-billing
    projection. Returns `[]` with no usage history to derive `output_ratio` from — no dollar
    figure is invented. Each row's own `tokenizer_ratio` scales `est_tokens` so a new-tokenizer
    model (Sonnet 5.6) prices against its real token count rather than the old-tokenizer
    figure verbatim (#574, D135).

    With `queue_files` (an extraction queue), each model's planned calls that will cross its
    long-prompt line are priced at that card (`long_prompt_plan`, D366), and the row says how many
    calls that is. Post-processing passes no queue: its calls are packed well under the line
    (`chunking.prompt_budget_chars`)."""
    if output_ratio is None:
        return []
    from watchdog.model_catalog import all_models, catalog_tokenizer_ratio, list_price, price_multiplier
    rows = []
    for m in all_models():
        model_tokens = est_tokens * (catalog_tokenizer_ratio(m["id"]) or 1.0)
        model_output = model_tokens * output_ratio
        plan = (long_prompt_plan(queue_files, m["id"], None, vault) if queue_files
                else {"share": 0.0, "calls": 0})
        # Priced at the rate in force right now (D217): a model with a time-of-day schedule costs
        # what it would cost to start the run at this moment, and carries the multiplier so the
        # caller can say so — a row silently 2x its neighbours' rate reads as a catalog error.
        multiplier = price_multiplier(m["id"])
        rows.append({"id": m["id"], "name": m["name"], "provider": m["provider"],
                      "price_multiplier": multiplier, "long_prompt_calls": plan["calls"],
                      "cost": list_price(m["id"], model_tokens, model_output, plan["share"])})
    rows.sort(key=lambda r: r["cost"])
    return rows


def cost_estimate_all_models(vault: Path, est_tokens: int, max_runs: int = 3,
                             queue_files: list[dict] | None = None) -> list[dict]:
    """`cost_estimate`'s queue projection, extended across every catalog model (#469) — a cost
    comparison across providers before committing to one. `est_tokens` should be `cost_estimate`'s
    own already-calibrated figure, so this projection starts from the same 'tokens in' number the
    single-model estimate already shows. `queue_files` lets each model's row price the calls that
    will cross its long-prompt line at that card (D366)."""
    return _catalog_cost_projection(est_tokens, _output_token_ratio(vault, max_runs),
                                    queue_files, vault)


def finalize_cost_estimate_all_models(vault: Path, est_tokens: int, max_runs: int = 3) -> list[dict]:
    """`finalize_cost_estimate`'s staged-corpus projection, extended across every catalog model
    (#469) — same rationale as `cost_estimate_all_models`, scoped to standalone post-processing (`bark`)
    history (`finalize_only=True`) for the same reason `finalize_cost_estimate` itself excludes a
    combined dig+bark run's usage file."""
    return _catalog_cost_projection(est_tokens, _output_token_ratio(vault, max_runs, finalize_only=True))


def _long_prompt_factor(model: str | None, output_ratio: float | None) -> float:
    """How many times dearer a call at `model`'s long-prompt card is than the same call at its
    ordinary card, for a call writing `output_ratio` output tokens per input token (D366): 5 on
    Claude Haiku 5.5 whatever the mix, between 1.5 and 2 on the OpenAI entries. 1.0 for a model
    that prices flat."""
    from watchdog import model_catalog, model_client
    model_id = model_client.resolve_model_id(model or model_client.DEFAULT_TIER)
    if model_catalog.long_context_card(model_id) is None:
        return 1.0
    r = output_ratio if output_ratio is not None else 0.24
    low = model_catalog.list_price(model_id, 1.0, r)
    high = model_catalog.list_price(model_id, 1.0, r, long_share=1.0)
    return high / low if low else 1.0


def cost_estimate(vault: Path, queue_files: list[dict], backend: str | None,
                   max_runs: int = 3, usage_files: list[Path] | None = None,
                   model: str | None = None) -> dict:
    """Pre-flight token/cost estimate for a queue (#269): the queue's calibrated `est_tokens`
    (`scan_queue`, `_tokens_calibration`, #417) times this vault's own $/token history, read
    fresh from the last `max_runs` usage files rather than averaged, so the result is a range —
    extraction output varies with document density, and a single false-precise figure would
    undercut the trust this is meant to build. Subscription auth (``claude-agent-sdk``) never
    gets a dollar figure, only the calibrated token estimate — there's no real billing to
    project. With no usage history yet, only the token estimate is returned.

    ``usage_files``, when given, replaces this vault's own history as the $/token ratio source
    (#478) — for a vault guaranteed to have none yet by design (every benchmark arm is a freshly
    seeded vault, `BENCHMARKING.md`), the caller can supply usage files archived from a prior run
    of the same model/effort/backend combination elsewhere.

    ``model``, the extraction model, makes the figure tier-aware (D366): the queue's calls that
    will cross the model's long-prompt line (`long_prompt_plan`) have their share of the cost
    scaled by `_long_prompt_factor`, and `long_prompt_calls`/`long_prompt_documents` say how many.
    The history ratio is taken as the ordinary card's, since sectioning keeps most calls under the
    line; a history that itself crossed it makes the high end a little high, the safe side."""
    documents = len(queue_files)
    pages = sum(f.get("page_count") or 0 for f in queue_files)
    raw_tokens = sum(f.get("est_tokens") or 0 for f in queue_files)
    calibration = _tokens_calibration(vault, max_runs) if documents else None
    est_tokens = round(raw_tokens * calibration) if calibration else raw_tokens
    result = {"documents": documents, "pages": pages, "est_tokens": est_tokens,
              "cost_low": None, "cost_high": None, "runs_used": 0,
              "subscription": backend == "claude-agent-sdk",
              "long_prompt_calls": 0, "long_prompt_documents": 0}
    if backend == "claude-agent-sdk" or not documents:
        return result
    plan = (long_prompt_plan(queue_files, model, backend, vault) if model is not None
            else {"share": 0.0, "calls": 0, "documents": 0})
    result["long_prompt_calls"] = plan["calls"]
    result["long_prompt_documents"] = plan["documents"]
    scale = 1.0
    if plan["share"]:
        factor = _long_prompt_factor(model, _output_token_ratio(vault, max_runs))
        scale = (1 - plan["share"]) + plan["share"] * factor

    from watchdog.pipeline import orchestrate
    files = orchestrate.usage_files(vault) if usage_files is None else usage_files
    ratios = []
    for uf in files[-max_runs:]:
        try:
            totals = _read_json(uf).get("totals", {})
        except (OSError, json.JSONDecodeError):
            continue
        input_tokens, cost_usd = _real_input_tokens(totals), totals.get("cost_usd")
        if input_tokens > 0 and cost_usd:
            ratios.append(cost_usd / input_tokens)

    if ratios:
        result["cost_low"] = est_tokens * min(ratios) * scale
        result["cost_high"] = est_tokens * max(ratios) * scale
        result["runs_used"] = len(ratios)
    return result


# --- The run estimate: extraction and post-processing priced apart (D403, #820) -----------------

EXTRACT_TASKS = ("extract", "extract-section")

# Output tokens per whole-prompt input token, low and high, used only when this investigation has
# no priced run to measure from. Judgement, bracketing the sample investigation's three runs
# (extraction 0.06 to 0.16, post-processing 0.06 to 0.08); a real model at `high` effort also
# bills its reasoning as output, which is why the high ends sit well above those.
_EXTRACT_OUTPUT_RATIO = (0.10, 0.30)
_POST_OUTPUT_RATIO = (0.05, 0.20)

# Post-processing input tokens per extraction output token for a batch (what reconcile, entity
# synthesis and the briefing read of it), low and high, used when no earlier run here did both
# stages. The sample's two runs into a near-empty registry measured 3.1 and 4.6 once the fixed
# prompts were taken out. A batch added to a large registry also pulls stored facts, which only
# this investigation's own history can show (`_post_per_output`); the sample's two-document run
# into a 14-document registry measured 22.
_POST_PER_OUTPUT_TOKEN = (3.0, 5.0)

# chars/4 of the prompts the small passes send whatever the batch (relationship labels, timeline,
# dates, role targets, fact tags, request sources): about 3,000 on each of the sample's runs.
_SMALL_PASSES_EST = 3_000
# The passages shown to the gap check (D506): up to six statements, five pages of 700 characters each.
_GAP_PAGES_EST = 5_000


def _stage_history(vault: Path, post: bool, max_runs: int,
                   usage_files: list[Path] | None = None) -> list[dict]:
    """This investigation's last `max_runs` priced runs of one stage, newest first, read from the
    usage rows by their `task` (so a run that extracted and post-processed counts for both):
    ``{"rate", "out", "post_per_output"}``. `rate` is dollars per input token the stage's main
    calls really sent: for post-processing, every row in `FINALIZE_TASKS`; for extraction, the
    `extract`/`extract-section` rows, with every other non-post-processing row's cost
    (classification, request dedup) carried in the dollars. `out` is output per input token on
    those rows. `post_per_output` is the run's post-processing input per extraction output token,
    None when the run did only one stage. A run with no cost recorded (a subscription) is skipped."""
    from watchdog.pipeline import orchestrate
    files = orchestrate.usage_files(vault) if usage_files is None else usage_files
    runs: list[dict] = []
    for uf in reversed(files):
        try:
            calls = _read_json(uf).get("calls") or []
        except (OSError, json.JSONDecodeError):
            continue
        cost = {True: 0.0, False: 0.0}
        inp = {True: 0, False: 0}
        out = {True: 0, False: 0}
        for c in calls:
            if not isinstance(c, dict):
                continue
            is_post = c.get("task") in orchestrate.FINALIZE_TASKS
            cost[is_post] += c.get("cost_usd") or 0.0
            if is_post or c.get("task") in EXTRACT_TASKS:
                inp[is_post] += _real_input_tokens(c, c.get("backend"))
                out[is_post] += c.get("output_tokens") or 0
        if inp[post] <= 0 or cost[post] <= 0:
            continue
        runs.append({"rate": cost[post] / inp[post], "out": out[post] / inp[post],
                     "post_per_output": inp[True] / out[False] if inp[True] and out[False] else None})
        if len(runs) >= max_runs:
            break
    return runs


# How many runs in the reporter's other investigations a stage's rate is taken from when this one
# has no priced run of its own (D405). Judgement: more than a vault's own three, since documents
# differ more between investigations than between one investigation's batches.
_OTHER_RUNS = 5


def _other_investigations(model: str | None, backend: str | None, post: bool) -> list[dict]:
    """`_stage_history`'s ``{"rate", "out"}`` for one stage, from the telemetry store rather than
    this investigation (D405): the last `_OTHER_RUNS` priced runs anywhere in which this model, on
    this backend, made the stage's calls. Unlike `_stage_history` the dollars are those calls'
    alone, since another stage's model (the classifier's) is a different choice in each run.
    Empty when telemetry is off, the store is absent, or it holds no such run."""
    from watchdog import model_client, telemetry_db
    from watchdog.pipeline import orchestrate
    if backend in (None, "claude-agent-sdk", "local") or not telemetry_db.enabled():
        return []
    tasks = tuple(sorted(orchestrate.FINALIZE_TASKS)) if post else EXTRACT_TASKS
    model_id = model_client.resolve_model_id(model or model_client.DEFAULT_TIER)
    runs = []
    for row in telemetry_db.stage_runs(model_id, backend, tasks, _OTHER_RUNS):
        inp = _real_input_tokens(row, backend)
        if inp > 0:
            runs.append({"rate": row["cost_usd"] / inp, "out": row["output_tokens"] / inp,
                         "post_per_output": None})
    return runs


def _priced(model: str | None, backend: str | None) -> str | None:
    """The catalogue id to price `model` at list price, or None where there is no bill to project
    (a subscription, a local model) or no price (an uncatalogued id)."""
    from watchdog import model_catalog, model_client
    if backend in ("claude-agent-sdk", "local"):
        return None
    model_id = model_client.resolve_model_id(model or model_client.DEFAULT_TIER)
    return model_id if model_catalog.rate_card(model_id) is not None else None


def _stage_cost(tokens_low: float, tokens_high: float, history: list[dict], model: str | None,
                backend: str | None, output_ratio: tuple[float, float],
                long_share: float = 0.0, long_scale: float = 1.0,
                elsewhere: list[dict] | None = None) -> dict:
    """Dollars for one stage sending `tokens_low` to `tokens_high` real input tokens: at this
    investigation's own rate per input token where `history` has one (its lowest and highest);
    else at the rate the same model cost in the reporter's other investigations (`elsewhere`,
    D405); else at `model`'s list price with every input token a cache miss and output at
    `output_ratio` (so it errs high). ``{"cost_low", "cost_high", "basis", "runs_used"}``, `basis`
    being ``history``, ``other-investigations`` or ``list-price``; no figure on a subscription, a
    local model or an unpriced one."""
    from watchdog import model_catalog
    out = {"cost_low": None, "cost_high": None, "basis": None, "runs_used": 0}
    if backend in ("claude-agent-sdk", "local") or tokens_high <= 0:
        return out
    if history:
        rates = [h["rate"] for h in history]
        out.update(cost_low=tokens_low * min(rates) * long_scale,
                   cost_high=tokens_high * max(rates) * long_scale,
                   basis="history", runs_used=len(rates))
        return out
    if elsewhere:
        rates = [h["rate"] for h in elsewhere]
        out.update(cost_low=tokens_low * min(rates) * long_scale,
                   cost_high=tokens_high * max(rates) * long_scale,
                   basis="other-investigations", runs_used=len(rates))
        return out
    model_id = _priced(model, backend)
    if model_id is None:
        return out
    out.update(cost_low=model_catalog.list_price(model_id, tokens_low, tokens_low * output_ratio[0], long_share),
               cost_high=model_catalog.list_price(model_id, tokens_high, tokens_high * output_ratio[1], long_share),
               basis="list-price")
    return out


def _post_fixed_est() -> int:
    """chars/4 of the instructions post-processing sends whatever the batch: one reconcile, one
    entity-synthesis, one briefing and one gap-check prompt, the pages a gap check reads, and the
    small passes' allowance."""
    from watchdog.pipeline import prompts
    return _SMALL_PASSES_EST + _GAP_PAGES_EST + sum(len(prompts._text(name)) // 4
                                   for name in ("reconcile", "synthesis", "briefing", "gap_check"))


def post_stage_cost(vault: Path, tokens_low: float, tokens_high: float, model: str | None,
                    backend: str | None, max_runs: int = 3,
                    usage_files: list[Path] | None = None) -> dict:
    """Price post-processing input of `tokens_low` to `tokens_high` real tokens: the one pricer
    behind both the Add documents estimate (`run_cost_estimate`) and the stand-alone one
    (`finalize_cost_estimate`), so the same work gets the same rate (#820)."""
    history = _stage_history(vault, True, max_runs, usage_files)
    return _stage_cost(tokens_low, tokens_high, history, model, backend, _POST_OUTPUT_RATIO,
                       elsewhere=None if history else _other_investigations(model, backend, True))


def run_cost_estimate(vault: Path, queue_files: list[dict], backend: str | None,
                      model: str | None = None, post_backend: str | None = None,
                      post_model: str | None = None, max_runs: int = 3) -> dict:
    """The Add documents estimate (D403, #820): extraction and post-processing forecast and priced
    apart, each from the whole prompts it will send rather than from chars/4 of the document text.

    **Extraction** is the sum of the queue's planned calls (`planned_prompts`, the run's own
    sectioning plan with the brief and the largest record skill), in the model's real tokens; a
    queue preflight cannot read falls back to the calibrated document estimate. **Post-processing**
    cannot be planned before the facts exist, so it is projected from the output extraction is
    expected to write: at this investigation's own post-processing-input-per-extraction-output
    ratio where an earlier run did both stages (which carries what its registry adds), else at
    `_POST_PER_OUTPUT_TOKEN` plus the fixed prompts.

    Each line is priced by `_stage_cost`: this investigation's own dollars per input token for
    that stage's rows where it has priced runs, else the stage's model at list price (`basis`
    says which). Returns `cost_estimate`'s keys (`cost_low`/`cost_high` are the total) plus
    ``extraction`` and ``post`` (``{"tokens_low", "tokens_high", "cost_low", "cost_high",
    "basis", "runs_used"}``) and ``basis``. A subscription extraction gets no dollar figure at
    all; a subscription or local post-processing leaves its line unpriced and the total is
    extraction's alone."""
    from watchdog import model_client
    base = cost_estimate(vault, queue_files, "claude-agent-sdk", max_runs, model=model)
    result = {**base, "subscription": backend == "claude-agent-sdk", "basis": None,
              "extraction": None, "post": None, "post_may_be_low": False}
    if not queue_files:
        return result
    planned = planned_prompts(queue_files, model, backend, vault)
    tokens = sum(sum(p) for p in planned) or float(base["est_tokens"])
    plan = long_prompt_plan(queue_files, model, backend, vault, planned)
    result["long_prompt_calls"], result["long_prompt_documents"] = plan["calls"], plan["documents"]

    ex_history = _stage_history(vault, False, max_runs)
    ex_elsewhere = [] if ex_history else _other_investigations(model, backend, False)
    measured_out = ex_history or ex_elsewhere
    out_ratio = (sum(h["out"] for h in measured_out) / len(measured_out) if measured_out
                 else sum(_EXTRACT_OUTPUT_RATIO) / 2)
    scale = 1.0
    if plan["share"]:
        scale = (1 - plan["share"]) + plan["share"] * _long_prompt_factor(model, out_ratio)
    extraction = {"tokens_low": tokens, "tokens_high": tokens,
                  **_stage_cost(tokens, tokens, ex_history, model, backend, _EXTRACT_OUTPUT_RATIO,
                                long_share=plan["share"], long_scale=scale,
                                elsewhere=ex_elsewhere)}
    result["extraction"] = extraction

    # Post-processing: what it will read of the batch, projected from extraction's output.
    output = tokens * out_ratio
    measured = [h["post_per_output"] for h in _stage_history(vault, True, max_runs)
                if h["post_per_output"]]
    if measured:
        post_low, post_high = output * min(measured), output * max(measured)
    else:
        # No earlier run here did both stages, so nothing says what this registry adds: the
        # projection below is a first batch's. Say so when documents are already held.
        result["post_may_be_low"] = bool(_registry_counts(vault)["documents"])
        fixed = _post_fixed_est() * model_client.tokenizer_ratio(post_model, post_backend, vault)
        post_low = fixed + output * _POST_PER_OUTPUT_TOKEN[0]
        post_high = fixed + output * _POST_PER_OUTPUT_TOKEN[1]
    # The first run to write the story so far (D507) sends what no earlier run here did.
    from watchdog.pipeline import story
    if _registry_counts(vault)["documents"] and story.load(vault) is None:
        ratio = model_client.tokenizer_ratio(post_model, post_backend, vault)
        post_low += _GAP_PAGES_EST * ratio
        post_high += (_GAP_PAGES_EST + story.FACT_CHARS // 4) * ratio
    post = {"tokens_low": post_low, "tokens_high": post_high,
            **post_stage_cost(vault, post_low, post_high, post_model, post_backend, max_runs)}
    result["post"] = post

    if result["subscription"] or extraction["cost_low"] is None:
        result["cost_low"] = result["cost_high"] = None
        result["runs_used"] = 0
        return result
    result["cost_low"] = extraction["cost_low"] + (post["cost_low"] or 0.0)
    result["cost_high"] = extraction["cost_high"] + (post["cost_high"] or 0.0)
    result["runs_used"] = extraction["runs_used"]
    bases = {extraction["basis"], post["basis"]} - {None}
    result["basis"] = bases.pop() if len(bases) == 1 else "mixed"
    return result


def _registry_counts(vault: Path) -> dict:
    """How much the investigation holds: registered entities and committed documents."""
    registry = vault / ".watchdog" / "registry"
    return {"entities": len(_read_json_or(registry / "entities.json", {})),
            "documents": len(_read_json_or(registry / "documents.json", {}))}


def estimate_record(vault: Path, est: dict) -> dict | None:
    """What a run keeps of the estimate it was started on (D404), for its usage file and the
    telemetry store: each stage's forecast tokens and dollars and where the price came from, the
    queue's size, and the registry's size at that moment, so a later analysis can set forecast
    against billed cost and see how the gap moves as an investigation grows. None for an estimate
    with no stage lines (an empty queue)."""
    if not est.get("extraction"):
        return None
    def stage(d: dict | None) -> dict | None:
        return d and {k: d.get(k) for k in ("tokens_low", "tokens_high", "cost_low", "cost_high",
                                            "basis", "runs_used")}
    return {"version": 1, "documents": est["documents"], "pages": est["pages"],
            "est_tokens": est["est_tokens"], "subscription": bool(est.get("subscription")),
            "extraction": stage(est["extraction"]), "post": stage(est.get("post")),
            "cost_low": est["cost_low"], "cost_high": est["cost_high"],
            "post_may_be_low": bool(est.get("post_may_be_low")),
            "long_prompt_calls": est.get("long_prompt_calls") or 0,
            "registry": _registry_counts(vault)}


def housekeeping_estimate(vault: Path, shas: list[str]) -> dict:
    """The housekeeping passes' share of the next post-processing (D330): for each chore, the
    prompts it would send for the staged documents `shas`, at chars/4. Returns ``{"items",
    "calls", "est_tokens"}`` summed over the chores: fact tags naming no entity (D333),
    relationship targets named by an unknown id (D332), dates (D330), the requests' likely
    sources (D334) and Review's new items (D492)."""
    from watchdog.pipeline import orchestrate
    from watchdog.pipeline import dates, fact_tags, housekeeping, request_sources, role_targets, worth
    out = {"items": 0, "calls": 0, "est_tokens": 0}
    for chore, items in ((fact_tags.CHORE, fact_tags.pending_items(vault, shas)),
                         (role_targets.CHORE, role_targets.estimate_items(vault, shas)),
                         (dates.CHORE, dates.pending_items(vault, shas)),
                         (request_sources.CHORE, request_sources.estimate_items(vault, shas)),
                         (worth.chore(orchestrate._read_brief(vault)), worth.estimate_items(vault, shas))):
        calls, chars = housekeeping.estimate_chars(chore, items)
        out["items"] += len(items)
        out["calls"] += calls
        out["est_tokens"] += chars // 4
    return out


def finalize_cost_estimate(vault: Path, backend: str | None, max_runs: int = 3,
                           usage_files: list[Path] | None = None,
                           model: str | None = None) -> dict:
    """Pre-flight cost estimate for post-processing on its own: the staged
    `result_<sha>.json`/`notes_<sha>.md` at chars/4, plus the same-name group calls
    `reconcile.group_estimate` forecasts from the registry (#755) and the housekeeping passes,
    turned into `model`'s real tokens and priced by `post_stage_cost`, the pricer the Add
    documents estimate uses (D403): this investigation's own dollars per post-processing input
    token, from any run's post-processing rows, else `model` at list price (`basis`). No dollar
    figure on a subscription or a local model. `usage_files` replaces this vault's history."""
    tmp = vault / ".watchdog" / "tmp"
    results = sorted(tmp.glob("result_*.json"))
    docs = len(results)
    est_tokens = 0
    for p in results:
        try:
            est_tokens += len(p.read_text(encoding="utf-8")) // 4
        except OSError:
            continue
    for p in tmp.glob("notes_*.md"):
        try:
            est_tokens += len(p.read_text(encoding="utf-8")) // 4
        except OSError:
            continue
    # Records sharing one name are compared in group calls of their own (#755), whose size
    # follows the registry, not this batch's results, so they are added on.
    groups = {"groups": 0, "records": 0, "calls": 0, "est_tokens": 0}
    if docs:
        from watchdog.pipeline import orchestrate, reconcile
        pending = orchestrate._pending_commits(vault)
        groups = reconcile.group_estimate(vault, pending)
        est_tokens += groups["est_tokens"]
        chores = housekeeping_estimate(vault, pending)
        est_tokens += chores["est_tokens"]
    else:
        chores = {"items": 0, "calls": 0, "est_tokens": 0}
    result = {"docs": docs, "est_tokens": est_tokens, "same_name_groups": groups,
              "housekeeping": chores,
              "cost_low": None, "cost_high": None, "runs_used": 0, "basis": None}
    if backend == "claude-agent-sdk" or not docs:
        return result
    from watchdog import model_client
    real = est_tokens * model_client.tokenizer_ratio(model, backend, vault)
    result.update(post_stage_cost(vault, real, real, model, backend, max_runs, usage_files))
    return result


# Output tokens per input token assumed for a contradiction re-check (D287) when this vault has no
# post-processing history to measure it from: the low and high ends of the range. A re-check's
# answer is a short list of conflicts, usually empty, so its output is a small share of its input.
_RECHECK_OUTPUT_RATIO = (0.02, 0.10)


def recheck_cost_estimate(vault: Path, est_tokens: int, model: str, backend: str | None,
                          max_runs: int = 3) -> dict:
    """What a contradiction re-check (or a migration step, D336) of `est_tokens` (chars/4 of its prompts) would cost on the
    configured finalizer `model` (D287), at that model's list price: input tokens scaled by the
    model's tokenizer ratio and priced as cache misses (the `_catalog_cost_projection` rule), output
    tokens as a share of input — from this vault's standalone post-processing history at the high
    end when it has some, else `_RECHECK_OUTPUT_RATIO`. `backend` is the effective backend
    (`claude-agent-sdk` for a subscription). No dollar figure on a subscription, a local model, or a
    model the catalogue does not price."""
    from watchdog import model_catalog, model_client
    result = {"est_tokens": est_tokens, "real_tokens": None, "cost_low": None, "cost_high": None,
              "subscription": backend == "claude-agent-sdk", "price_multiplier": 1.0}
    if backend == "local":
        result["real_tokens"] = est_tokens
        return result
    model_id = model_client.resolve_model_id(model)
    real = round(est_tokens * model_client.tokenizer_ratio(model, backend, vault))
    result["real_tokens"] = real
    if result["subscription"]:
        return result
    entry = next((m for m in model_catalog.all_models()
                  if m["id"].lower() == model_id.lower()), None)
    if entry is None:
        return result
    low_ratio, high_ratio = _RECHECK_OUTPUT_RATIO
    measured = _output_token_ratio(vault, max_runs, finalize_only=True)
    if measured is not None:
        high_ratio = max(low_ratio, min(measured, 1.0))
    multiplier = model_catalog.price_multiplier(entry["id"])
    result["price_multiplier"] = multiplier
    result["cost_low"] = real * (entry["input"] + low_ratio * entry["output"]) * multiplier
    result["cost_high"] = real * (entry["input"] + high_ratio * entry["output"]) * multiplier
    return result


def run(vault: Path, extractor_model: str = defaults.EXTRACTOR_MODEL,
        finalizer_model: str = defaults.FINALIZER_MODEL,
        force_lock: bool = False) -> dict:
    """Acquire lock, scan queue, write state file. Returns the state dict.

    A prior run's un-finalized post-ingest inputs are kept, so this run *merges* into that
    batch and both finalize together; a run never discards them.

    ``force_lock=True`` acquires the lock even with an empty queue (#214) — a pending
    batch extraction (claude-batch or openai-batch, #530) still needs mutual exclusion
    (so two concurrent a processing run invocations can't both try to collect the same
    batch) even when there's nothing new to chew.
    """
    lock_file = processing_lock(vault)
    state_file = processing_state(vault)

    queue_files = scan_queue(vault)
    total = len(queue_files)

    def _live_lock_error() -> dict | None:
        """If a run still holds the lock, return the 'already running' error; None when the lock
        is absent or abandoned (its holder died, or it is past the age window; D293)."""
        holder = _locks.held(lock_file, STALE_SECONDS)
        if holder is None:
            return None
        return {"error": busy_message(holder)}

    if total == 0 and not force_lock:
        # Nothing new to ingest. Don't acquire a lock — but if a live ingest holds one, say so
        # rather than silently clearing its processing-state.json.
        err = _live_lock_error()
        if err is not None:
            return err
        _locks.clear_abandoned(lock_file, STALE_SECONDS)   # only reached when absent or abandoned
        state_file.unlink(missing_ok=True)
        return {"total": 0, "lock_acquired": False, "queue_files": []}

    # Atomically acquire the lock *before* any mutation. O_CREAT|O_EXCL means two racing
    # a processing run invocations can't both pass an existence check and both proceed (#257);
    # a lock whose run died is taken over at once, one whose run can't be checked once it is past
    # the age window (D293).
    started_at = _iso_now()
    batch_start = int(time.time())
    if not acquire_or_take_stale(lock_file, _locks.lock_contents("processing"), STALE_SECONDS):
        err = _live_lock_error()
        return err if err is not None else {"error": busy_message(None)}

    state = {
        "lock_acquired": True,
        "started_at": started_at,
        "batch_start": batch_start,
        "total": total,
        "queue_files": queue_files,
        "extractor_model": extractor_model,
        "finalizer_model": finalizer_model,
        # `vault` is wired through so this benefits from #606 Part B's calibrated tokenizer
        # ratio when available. `extractor_model` itself is NOT wired to backend/effort here
        # (#606) — its only real caller (`ops/ingest.py`) never passes
        # extractor_model/backend/effort at all, so this always resolves against the "sonnet"
        # default regardless of what's actually configured, a separate pre-existing gap nothing
        # currently reads back (`state["section_token_threshold"]` has no reader) — out of scope.
        "section_token_threshold": _section_token_threshold(extractor_model, vault=vault),
    }
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state
