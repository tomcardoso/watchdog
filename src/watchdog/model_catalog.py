"""Single source of truth for every model Watchdog knows about — ids, pricing, context
windows, and OpenAI reasoning capability — loaded from model_catalog.yaml. No
watchdog-internal imports: both model_client.py and settings.py depend on this without
risking an import cycle.
"""

import importlib.resources
from datetime import datetime, time, timezone

import yaml


def _load() -> dict:
    text = (importlib.resources.files("watchdog") / "model_catalog.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


_CATALOG = _load()
_MODELS = {m["id"]: m for m in _CATALOG["models"]}

# Tier name -> API model id. `tier` in the YAML is either a scalar (one alias) or a list (a model
# with more than one selectable name, e.g. Sonnet 5.6's `[sonnet, sonnet-5.6]`) — normalize both
# shapes to a list of aliases before building the lookup.
def _tier_aliases(entry: dict) -> list[str]:
    tier = entry.get("tier")
    if tier is None:
        return []
    return [tier] if isinstance(tier, str) else list(tier)


_MODEL_IDS = {alias: m["id"] for m in _CATALOG["models"] for alias in _tier_aliases(m)}

def _entry(model_id: str) -> dict | None:
    """The catalog entry for a model id."""
    return _MODELS.get(model_id.lower())

# DeepSeek V4 collapsed thinking/non-thinking into a single model id switched by a request param,
# and Watchdog keeps the choice inside the model token — `deepseek-flash` (non-thinking) vs
# `deepseek-flash-thinking` — so it rides the existing `[backend:]model` grammar with no extra
# provider-specific knob (D88). The marker is Watchdog's own grammar, not a real catalog id, so it
# lives here, with the catalog that has to normalize it away before every lookup; `model_client.py`
# imports both names rather than keeping a second copy that could drift. See that module's
# `_openai_complete_async` for the wire toggle this resolves to.
_DEEPSEEK_THINKING_SUFFIX = "-thinking"


def _split_deepseek_thinking(model_id: str) -> tuple[str, bool]:
    """(bare model id, thinking?) from a DeepSeek model token — strips a `-thinking` marker.
    Non-thinking is the default (bare id), so extraction stays cheap unless thinking is opted in."""
    if model_id.endswith(_DEEPSEEK_THINKING_SUFFIX):
        return model_id[: -len(_DEEPSEEK_THINKING_SUFFIX)], True
    return model_id, False

# Claude pricing, USD/token: (input, output, cache_write_5m, cache_read).
_PRICING = {
    m["id"]: (float(m["input"]), float(m["output"]), float(m["cache_write"]), float(m["cache_read"]))
    for m in _CATALOG["models"] if m["provider"] == "anthropic"
}

# OpenAI-compatible pricing, USD/token: (input, output, cached_input, cache_write). `cache_write`
# is 0.0 for the vast majority — every provider and family that writes to its prompt cache for
# free. Only the GPT-5.6 family and later charge for a write (1.25x uncached input, #586/D195),
# and only those entries declare the field.
_OPENAI_PRICING = {
    m["id"]: (float(m["input"]), float(m["output"]), float(m["cached_input"]),
              float(m.get("cache_write", 0.0)))
    for m in _CATALOG["models"] if m["provider"] != "anthropic"
}


# The long-prompt rate card (D366): model id -> (threshold, card), where `card` has the same shape
# as the model's tuple in `_PRICING`/`_OPENAI_PRICING` and replaces it for the WHOLE request once
# the request's prompt is longer than `threshold` real tokens. Only a model whose vendor prices by
# prompt length declares `long_context` in the YAML. A threshold without a card (or the reverse)
# is a catalog error, caught at import rather than priced wrong.
def _long_context_card(m: dict) -> tuple:
    lc = m["long_context"]
    if m["provider"] == "anthropic":
        return (float(lc["input"]), float(lc["output"]), float(lc["cache_write"]),
                float(lc["cache_read"]))
    return (float(lc["input"]), float(lc["output"]), float(lc["cached_input"]),
            float(lc.get("cache_write", 0.0)))


for _m in _CATALOG["models"]:
    if ("long_context_threshold" in _m) != ("long_context" in _m):
        raise ValueError(f"model_catalog.yaml: {_m['id']} must declare both long_context_threshold "
                         "and long_context, or neither")

_LONG_CONTEXT_PRICING = {
    m["id"]: (int(m["long_context_threshold"]), _long_context_card(m))
    for m in _CATALOG["models"] if "long_context" in m
}


def rate_card(model_id: str, prompt_tokens: int = 0) -> tuple | None:
    """The per-token rates one request to `model_id` is billed at, given its prompt length in real
    tokens (D366): the long-prompt card when the model has one and `prompt_tokens` is over its
    threshold, else the ordinary card. The tuple has `_PRICING`'s shape for a Claude model and
    `_OPENAI_PRICING`'s for everyone else; None for an uncatalogued id.

    "Over" is strict, as both vendors word it: Anthropic's "a request whose prompt is over
    100,000 tokens", OpenAI's "more than 272K input tokens". What counts as the prompt is the
    caller's to work out, because the providers report it differently — see
    `model_client._anthropic_prompt_tokens` and `model_client._openai_cost`."""
    base = _PRICING.get(model_id) or _OPENAI_PRICING.get(model_id)
    if base is None:
        return None
    tier = _LONG_CONTEXT_PRICING.get(model_id)
    if tier is not None and prompt_tokens > tier[0]:
        return tier[1]
    return base


def long_context_card(model_id: str) -> tuple[int, tuple] | None:
    """(threshold, long-prompt card) for a model priced by prompt length, or None (D366)."""
    return _LONG_CONTEXT_PRICING.get(model_id)


def list_price(model_id: str, prompt_tokens: float, output_tokens: float,
               long_share: float = 0.0, at: datetime | None = None) -> float | None:
    """Pre-run price of `prompt_tokens` in and `output_tokens` out on `model_id`, every input token
    a cache miss, at the rate in force now (D217). `long_share` (0 to 1) is the part of both that
    falls in requests over the model's long-prompt line, priced at that card (D366): an aggregate
    token count cannot say which card a request hits, so the estimates work the share out from the
    calls they plan. None for an uncatalogued id."""
    low = rate_card(model_id)
    if low is None:
        return None
    tier = _LONG_CONTEXT_PRICING.get(model_id)
    high = tier[1] if tier else low
    share = min(max(long_share, 0.0), 1.0) if tier else 0.0
    cost = ((1 - share) * (prompt_tokens * low[0] + output_tokens * low[1])
            + share * (prompt_tokens * high[0] + output_tokens * high[1]))
    return cost * price_multiplier(model_id, at)


# (substring/prefix, value) pairs, most-specific-first — see model_catalog.yaml's own comments.
_CONTEXT_WINDOW_FALLBACK = [(row[0], int(row[1])) for row in _CATALOG["context_window_fallback"]]
_MAX_OUTPUT_TOKENS_FALLBACK = [(row[0], int(row[1]))
                               for row in _CATALOG["max_output_tokens_fallback"]]
_REASONING_FALLBACK = [(row[0], bool(row[1])) for row in _CATALOG["reasoning_fallback"]]


def resolve_model_id(model: str) -> str:
    """Tier name (haiku/sonnet) -> API model id, or a raw id returned as-is."""
    return _MODEL_IDS.get(model, model)


def display_name(model_id: str) -> str:
    """Pretty display form of a model id, for display and usage logging — e.g. 'gpt-6-luna' ->
    'GPT-6 Luna'. Falls back to the raw id itself for anything uncatalogued (a local/OpenRouter
    model, or an old id no longer in the catalog) rather than raising or guessing."""
    entry = _entry(model_id)
    return entry["name"] if entry and "name" in entry else model_id


def catalog_context_window(model_id: str) -> int | None:
    """Explicit context window for a known catalog model id, or None if uncatalogued."""
    entry = _entry(model_id)
    return entry.get("context_window") if entry else None


def catalog_max_output_tokens(model_id: str) -> int | None:
    """Explicit single-response output cap for a known catalog model id (#598), or None if
    uncatalogued."""
    entry = _entry(model_id)
    return entry.get("max_output_tokens") if entry else None


def catalog_long_context_threshold(model_id: str) -> int | None:
    """Real-token prompt length above which this model bills the whole request at its long-prompt
    card (#555, D366), or None when it prices flat at every length. See `model_catalog.yaml`'s
    `long_context_threshold` comment."""
    entry = _entry(model_id)
    return entry.get("long_context_threshold") if entry else None


def catalog_section_text_tokens(model_id: str) -> int | None:
    """Most document text, in real tokens, one extraction call should carry on this model, where a
    benchmark found it reads less of a longer one (D495), or None when none has been measured."""
    entry = _entry(model_id)
    return entry.get("section_text_tokens") if entry else None


def fallback_max_output_tokens(model_id: str) -> int | None:
    """Substring-matched single-response output cap for an uncatalogued model (#598), or None (no
    match). Extends the per-family flats the catalog already documents to ids not listed yet — see
    `model_catalog.yaml`'s `max_output_tokens_fallback` comment for which families are deliberately
    left out."""
    mid = model_id.lower()
    for marker, cap in _MAX_OUTPUT_TOKENS_FALLBACK:
        if marker in mid:
            return cap
    return None


def fallback_context_window(model_id: str) -> int | None:
    """Substring-matched context window for an uncatalogued model, or None (no match)."""
    mid = model_id.lower()
    for marker, window in _CONTEXT_WINDOW_FALLBACK:
        if marker in mid:
            return window
    return None


def catalog_is_reasoning(model_id: str) -> bool | None:
    """Explicit reasoning flag for a known catalog model id, or None if uncatalogued."""
    entry = _entry(model_id)
    return bool(entry["reasoning"]) if entry and "reasoning" in entry else None


def fallback_is_reasoning(model_id: str) -> bool:
    """Prefix-matched reasoning-model guess for an uncatalogued model (default: chat)."""
    mid = model_id.lower()
    for prefix, reasoning in _REASONING_FALLBACK:
        if mid.startswith(prefix):
            return reasoning
    return False


def catalog_needs_thinking_param(model_id: str) -> bool:
    """Whether `model_id` ships with Anthropic's extended thinking OFF by default, so
    `model_client.py` must send `thinking` explicitly to turn it on (#635, D206). False (the
    correct default in both directions) for a model that's already on by default, and for every
    uncatalogued or non-Claude id — never consulted there."""
    entry = _entry(model_id)
    return bool(entry.get("thinking", False)) if entry else False


# Claude tiers that ship extended thinking on by default (no `thinking` catalog flag needed —
# see that field's own comment in model_catalog.yaml). Kept private: catalog_has_reasoning is
# the only thing that should need this list.
# Every Claude model catalogued today; Haiku 5.5 was missing until D310, so its extractions got the
# scaffold meant for a model with no channel.
_THINKING_BY_DEFAULT_TIERS = {"haiku-5.5", "sonnet-5.6"}


def catalog_has_reasoning(model_id: str) -> bool:
    """Whether `model_id` has a private reasoning channel it can use before committing to its
    visible answer — an OpenAI reasoning model, a Claude model with `thinking` engaged (explicit
    or on-by-default), or a DeepSeek `-thinking` id (D217: its `reasoning_content` is a private
    channel by any reading; the provider check keeps the marker-stripping honest, since a
    non-DeepSeek id ending in `-thinking` isn't granted a channel by its name alone). Feeds the
    extraction scaffold's branch (#570): a model with a channel gets a compact nudge into it, one
    without gets the explicit step-by-step `document.plan` form instead. False — the conservative
    default — for every other catalogued model and any uncatalogued id."""
    bare, deepseek_thinking = _split_deepseek_thinking(model_id)
    entry = _entry(bare)
    if not entry:
        return False
    if deepseek_thinking:
        # The marker is DeepSeek's grammar alone: on any other provider the id is not a real one.
        return entry.get("provider") == "deepseek"
    if entry.get("reasoning") or entry.get("thinking"):
        return True
    tier = entry.get("tier")
    tiers = {tier} if isinstance(tier, str) else set(tier or [])
    return bool(tiers & _THINKING_BY_DEFAULT_TIERS)


def catalog_cache_breakpoints(model_id: str) -> bool:
    """Whether a model needs EXPLICIT prompt-cache breakpoints on the wire (#586, D195) — true
    for the OpenAI GPT-5.6 family and later, false for everything else, including every
    uncatalogued id.

    False is the correct default in both directions, which is why this returns a bool rather than
    the `None`-for-uncatalogued shape the other capability lookups use: an earlier-family OpenAI
    model caches by longest-prefix fallback with no breakpoint sent, and a local/OpenRouter model
    behind an arbitrary runner may reject an unknown body field outright."""
    entry = _entry(model_id)
    return bool(entry.get("cache_breakpoints", False)) if entry else False


def catalog_effort_levels(model_id: str) -> set[str] | None:
    """Explicit set of `effort` levels a known catalog model id accepts (#518), or None if
    uncatalogued. Source of truth for effort capability across every provider — real per-model
    coverage (e.g. Gemini has no `max`), not a per-provider flag. A catalogued model with no
    `effort_levels` field has none at all, which `entry.get(..., [])` already expresses without
    a special case."""
    entry = _entry(model_id)
    return set(entry.get("effort_levels", [])) if entry else None


def catalog_tokenizer_ratio(model_id: str) -> float | None:
    """Explicit tokenizer-ratio multiplier for a known catalog model id (#574), or None if
    uncatalogued or the model doesn't declare one, which behaves exactly as
    the chars/4 `est_tokens` heuristic (`pipeline/section.py`) already assumes. See
    `model_catalog.yaml`'s `tokenizer_ratio` field comment for the source and rationale. Callers wanting a safe default
    for "no declared ratio" should treat None as 1.0 (`model_client.tokenizer_ratio` does this)."""
    entry = _entry(model_id)
    return float(entry["tokenizer_ratio"]) if entry and "tokenizer_ratio" in entry else None


def _parse_hhmm(value: str) -> time:
    """`"01:00"` -> `time(1, 0)`. Raises on anything else, at import: a price window nobody can
    parse would otherwise silently price every call at the base rate, which is the direction that
    under-charges."""
    hh, _, mm = str(value).partition(":")
    return time(int(hh), int(mm))


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _parse_days(window: dict) -> frozenset[int] | None:
    """A window's optional `days: [mon, ...]` -> weekday numbers (Monday is 0), or None when the
    key is absent (every day). Raises on an unknown name, at import, like `_parse_hhmm`: a typo
    that silently matched no day would price the window at the base rate, which under-charges."""
    if "days" not in window:
        return None
    return frozenset(_WEEKDAYS.index(str(d).lower()) for d in window["days"])


# model id -> [(start, end, multiplier, days), ...], UTC, in declaration order; `days` is a set of
# weekday numbers or None for every day (D250). Empty for the vast majority of models, which
# price the same around the clock — see model_catalog.yaml's `price_periods` comment for the shape
# and why the base rates are the cheap ones.
_PRICE_PERIODS = {
    m["id"]: [(_parse_hhmm(w["from"]), _parse_hhmm(w["to"]), float(w["multiplier"]), _parse_days(w))
              for w in m["price_periods"]]
    for m in _CATALOG["models"] if m.get("price_periods")
}


def _in_window(now: time, start: time, end: time) -> bool:
    """Half-open `[start, end)` membership, wrapping midnight when `start > end` (`22:00`->
    `02:00` is 22:00-23:59 plus 00:00-01:59). A window with `start == end` matches nothing rather
    than everything: an empty span is the reading that can't accidentally double every rate."""
    if start < end:
        return start <= now < end
    if start > end:
        return now >= start or now < end
    return False


def price_multiplier(model_id: str, at: datetime | None = None) -> float:
    """What `model_id`'s per-token rates are multiplied by right now (or at `at`) — 1.0 for every
    model that prices flat around the clock, and a declared window's multiplier while the UTC
    clock sits inside it (D217). See `model_catalog.yaml`'s `price_periods` comment.

    `at` is interpreted in UTC: an aware datetime is converted, a naive one is assumed to already
    be UTC (the shape `datetime.now(timezone.utc)` produces, which is the default). Windows are matched in
    declaration order and the first hit wins, so overlapping windows resolve to the earlier one
    rather than compounding. A window that declares `days` also needs the UTC weekday of `at` to
    be one of them; the weekday is the UTC calendar day the moment falls on, which is also how the
    window's hours are read (a midnight-wrapping window would be checked on the day it is entered
    on the clock, not the day it began — none declares both `days` and a wrap today)."""
    windows = _PRICE_PERIODS.get(model_id.lower())
    if not windows:
        return 1.0
    moment = at or datetime.now(timezone.utc)
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    now = moment.time()
    for start, end, multiplier, days in windows:
        if days is not None and moment.weekday() not in days:
            continue
        if _in_window(now, start, end):
            return multiplier
    return 1.0


def all_models() -> list[dict]:
    """Every catalog model's id/name/provider/input/output list price, USD per token — for
    projecting a cost estimate across the whole catalog (#469) rather than a single resolved
    model. Order matches `model_catalog.yaml`."""
    return [{"id": m["id"], "name": m.get("name", m["id"]), "provider": m["provider"],
             "input": float(m["input"]), "output": float(m["output"])} for m in _CATALOG["models"]]
