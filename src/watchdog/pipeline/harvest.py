"""Tier 0 candidate harvest (#361/D123).

Benchmark hand-scoring found extraction misses "buried" facts — a single sentence after a
table, a table row, a one-line disclosure — even on strong models, and cheap models miss most
of them. Nearly every miss is anchored by a money figure, date, percentage, proper noun, or
court file number, all of which a deterministic pass or a small local NER model can find
without an LLM. This module harvests those candidate spans from the chewed text; the
orchestrator renders them into a per-page checklist injected into the extraction prompt
(`prompts.build_extract_prompt`/`build_section_prompt`), converting recall ("notice it") into
verification ("here it is — is it material?").

Deterministic harvesting (`harvest`) is pure regex, no I/O. `harvest_entities` additionally
loads the optional local GLiNER NER model — import-guarded and wrapped so a missing package or
any model failure degrades to an empty list rather than breaking ingest.

Since D365 the harvest runs in pre-processing: `harvest_pages` harvests every page once and the
result is kept in the document's queue descriptor; extraction calls `candidates`, which reads the
pages its text covers from that store and only harvests live what the store lacks.
"""

import contextlib
import io
import os
import re
import sys
import threading
import time
import warnings

# ── deterministic patterns ────────────────────────────────────────────────────────────────
# A change to what these find for a page must bump `_REGEX_VERSION` below (D365).

_PAGE_MARKER_RE = re.compile(r"<!-- PAGE (\d+) -->")

# Either a comma-grouped integer part with an optional decimal, or a plain (ungrouped) number
# with an optional decimal — covers both "66,671" and "590"/"66.7" without matching a bare
# short run of digits mid-word.
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"

# Word scale ("million") or a single-letter scale ("M") with no digit/letter run-on, e.g.
# "$85.9M" but not the "M" inside "$590Mile".
_SCALE = r"(?:\s*(?:million|billion|thousand)|\s*[MBK](?![A-Za-z]))?"
_MONEY_RE = re.compile(
    rf"\$\s*\((?:{_NUM})\){_SCALE}"    # $(66,671) — parens are paired, not independently optional
    rf"|\$\s*(?:{_NUM}){_SCALE}",      # $66.7 million, $590, $1,412, $85.9M, $ 4,903
    re.IGNORECASE,
)

# Bare (no $) comma-grouped figures of 4+ digits, with an optional decimal tail — table numbers
# in financial statements. The comma-group requirement (at least one ",\d{3}" group) is what
# guarantees 4+ digits, so a bare 4-digit year like "2020" never matches here.
_FIGURE_RE = re.compile(r"\(?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?")

_PERCENT_RE = re.compile(r"\d+(?:\.\d+)?%")

_MONTHS = [
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
    # Bilingual Canadian documents also carry French month names.
    "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
    "octobre", "novembre", "décembre",
]
_MONTH_ALT = "|".join(_MONTHS)
# English abbreviated forms, e.g. "Sep. 26, 2021" / "Sept 26, 2021" — "Sept" ordered before "Sep"
# so the four-letter form matches whole rather than leaving a stray "t".
_MONTHS_ABBR = ["Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sept", "Sep", "Oct", "Nov", "Dec"]
_MONTH_ABBR_ALT = "|".join(_MONTHS_ABBR)
_MONTH_TOKEN = rf"(?:{_MONTH_ALT}|(?:{_MONTH_ABBR_ALT})\.?)"
_DATE_RE = re.compile(
    rf"\b{_MONTH_TOKEN}\s+\d{{1,2}},?\s+\d{{4}}\b"         # January 30, 2021 / Sep. 26, 2021
    rf"|\b\d{{1,2}}\s+{_MONTH_TOKEN}\s+\d{{4}}\b"          # 30 January 2021 / 17 mars 2021
    rf"|\b\d{{4}}-\d{{2}}-\d{{2}}\b",                      # 2021-01-30
    re.IGNORECASE,
)

# Court file number shapes, e.g. CV-21-00656040-00CL.
_DOCKET_RE = re.compile(r"\b[A-Z]{1,4}-\d{2}-\d{4,}(?:-[A-Z0-9]+)*\b")

# Bare small numbers inside a markdown table row (Docling's rendering of table cells) — the
# comma-grouped _FIGURE_RE above only catches 4+ digit figures, so a bare "223" or "590" in a
# financial-note table row is otherwise never harvested. Table-context only: the same digits in
# prose are noise (see the `|`-count gate in `_harvest_table_figures`).
_TABLE_NUM_RE = re.compile(r"\b\d{1,6}(?:\.\d+)?\b")
# A standalone 4-digit year is a table column header ("2020"), not a figure worth flagging.
_TABLE_YEAR_RE = re.compile(r"\A(?:18|19|20)\d\d\Z")

_KIND_PRIORITY = ["money", "docket", "date", "percent", "figure",
                  "person", "organization", "location"]
_PAGE_CAP = 80
_DOC_REPEAT_CAP = 3   # a (kind, value) recurring on more than this many pages is page furniture


def _split_marked(text: str) -> list[tuple[int | None, str]]:
    """Split extraction-ready text on `<!-- PAGE N -->` markers into (page, body) chunks, in
    document order. Text before the first marker has no page number."""
    parts = _PAGE_MARKER_RE.split(text)
    pages: list[tuple[int | None, str]] = []
    if parts[0]:
        pages.append((None, parts[0]))
    for i in range(1, len(parts), 2):
        pages.append((int(parts[i]), parts[i + 1] if i + 1 < len(parts) else ""))
    return pages


def pages_text(pages: list[dict]) -> str:
    """A document's extraction-ready text: each page's markdown under its `<!-- PAGE N -->`
    marker, pages joined by a `---` separator. The whole-document prompt carries exactly this, and
    the stored harvest (`harvest_pages`) is computed from it."""
    return "\n\n---\n\n".join(
        f"<!-- PAGE {pg['page']} -->\n\n{pg.get('markdown', '')}" for pg in pages
    )


def split_pages(text: str) -> dict[int, str]:
    """Page-number -> text map for callers that need per-page text rather than a flat
    candidate list (`harvest_entities`). Text before the first marker has no page to attribute
    a candidate to, so it's dropped here."""
    return {page: body for page, body in _split_marked(text) if page is not None}


def _normalize(kind: str, value: str) -> str:
    """Dedupe key for a candidate value: names are case/whitespace-folded (GLiNER can return
    the same name with different casing or spacing across mentions); figures/dates/percentages/
    dockets keep their digits and punctuation exactly, since a comma or a parenthesis there is
    part of the value, not noise."""
    if kind in ("person", "organization", "location"):
        return " ".join(value.split()).casefold()
    return value.strip()


def _harvest_table_figures(text: str, page: int | None, other_spans: list[tuple[int, int]]) -> list[dict]:
    """Bare small numbers from markdown table rows (lines with 2+ `|`), excluding spans already
    covered by another kind's match on that line and standalone 4-digit years (column headers).
    Prose lines (no `|`) are never touched — this is table-context only."""
    cands = []
    offset = 0
    for line in text.splitlines(keepends=True):
        if line.count("|") >= 2:
            for m in _TABLE_NUM_RE.finditer(line):
                if _TABLE_YEAR_RE.match(m.group()):
                    continue
                start, end = offset + m.start(), offset + m.end()
                if any(start < e and s < end for s, e in other_spans):
                    continue
                cands.append({"page": page, "kind": "figure", "value": m.group()})
        offset += len(line)
    return cands


def _harvest_page(text: str, page: int | None) -> list[dict]:
    """Raw (undeduped) deterministic candidates for one page's text."""
    cands = []
    money_spans = []
    other_spans = []   # money/figure/percent/date/docket spans — for table-figure exclusion
    for m in _MONEY_RE.finditer(text):
        money_spans.append(m.span())
        other_spans.append(m.span())
        cands.append({"page": page, "kind": "money", "value": m.group()})
    for m in _FIGURE_RE.finditer(text):
        # A bare figure that's really the digits inside a money match (e.g. the "66,671"
        # inside "$(66,671)") is not a separate candidate.
        if any(m.start() < e and s < m.end() for s, e in money_spans):
            continue
        other_spans.append(m.span())
        cands.append({"page": page, "kind": "figure", "value": m.group()})
    for m in _PERCENT_RE.finditer(text):
        other_spans.append(m.span())
        cands.append({"page": page, "kind": "percent", "value": m.group()})
    for m in _DATE_RE.finditer(text):
        other_spans.append(m.span())
        cands.append({"page": page, "kind": "date", "value": m.group()})
    for m in _DOCKET_RE.finditer(text):
        other_spans.append(m.span())
        cands.append({"page": page, "kind": "docket", "value": m.group()})
    cands.extend(_harvest_table_figures(text, page, other_spans))
    return cands


def _dedupe_and_cap(candidates: list[dict]) -> list[dict]:
    """Within a page, dedupe by (kind, normalized value). Across the document, a (kind, value)
    recurring on more than `_DOC_REPEAT_CAP` pages (a running header/footer) keeps only its
    first occurrences and drops the rest. Finally each page is capped at `_PAGE_CAP`,
    truncating lowest-priority kinds first — no cap across the whole document."""
    pages_order: list[int | None] = []
    by_page: dict[int | None, list[dict]] = {}
    for c in candidates:
        p = c["page"]
        if p not in by_page:
            by_page[p] = []
            pages_order.append(p)
        by_page[p].append(c)

    for p in pages_order:
        seen: set[tuple[str, str]] = set()
        deduped = []
        for c in by_page[p]:
            key = (c["kind"], _normalize(c["kind"], c["value"]))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(c)
        by_page[p] = deduped

    occurrences: dict[tuple[str, str], int] = {}
    for p in pages_order:
        kept = []
        for c in by_page[p]:
            key = (c["kind"], _normalize(c["kind"], c["value"]))
            n = occurrences.get(key, 0)
            if n >= _DOC_REPEAT_CAP:
                continue
            occurrences[key] = n + 1
            kept.append(c)
        by_page[p] = kept

    result = []
    for p in pages_order:
        ranked = sorted(by_page[p], key=lambda c: _KIND_PRIORITY.index(c["kind"]))
        result.extend(ranked[:_PAGE_CAP])
    return result


def harvest(text: str) -> list[dict]:
    """Deterministic candidates (money, figure, percent, date, docket) from extraction-ready
    text carrying `<!-- PAGE N -->` markers. Each candidate is `{"page", "kind", "value"}`."""
    candidates = []
    for page, body in _split_marked(text):
        candidates.extend(_harvest_page(body, page))
    return _dedupe_and_cap(candidates)


# ── GLiNER (optional local NER) ───────────────────────────────────────────────────────────

_GLINER_MODEL = "urchade/gliner_multi-v2.1"
_GLINER_LABELS = ["person", "organization", "location"]
_GLINER_THRESHOLD = 0.4
# Approximate word-count window standing in for GLiNER's ~384-token input limit, with overlap
# so a name straddling a window boundary is still caught whole by the neighbouring window.
# 200 words, not 384: subword tokenization inflates words to tokens by ~1.5–2x on dense text,
# and GLiNER silently truncates over-long inputs — verified on the benchmark corpus, where
# 300-word windows still drew "truncated to 384" warnings on table-heavy pages.
_GLINER_WINDOW_WORDS = 200
_GLINER_WINDOW_OVERLAP = 50

# Windows sent to GLiNER per model call. One window at a time left the model running a batch of
# one, ~600 calls for a 300-page document; GLiNER pads a batch and masks the padding, so a window's
# names do not depend on what it is batched with. 8 is GLiNER's own default batch size.
_GLINER_BATCH = 8

_gliner_model = None   # module-level singleton — loaded once per process
_gliner_lock = threading.Lock()  # serializes the one-time load; see _load_gliner
# Where the model runs (D437): the Mac's GPU (`mps`) when PyTorch has it and `_GLINER_ON_GPU` is
# on, else the CPU. A failure
# on the GPU moves the model to the CPU for the rest of the process. GPU calls go one at a time:
# documents harvest from several threads, and one GPU gains nothing from overlapping them.
_gliner_device = "cpu"
_gpu_lock = threading.Lock()
# This thread's last harvest's time spent loading the model and waiting for the GPU (D439), so
# a reading's `names` time can be told apart from GLiNER's own work.
_overheads = threading.local()


def last_overheads() -> dict:
    """`names_load` and `names_wait` seconds of this thread's last GLiNER run (0 when none)."""
    return {"names_load": getattr(_overheads, "load", 0.0),
            "names_wait": getattr(_overheads, "wait", 0.0)}


# Off (D439): on an M4 Pro, GLiNER on the GPU was no faster than on the CPU on short files and
# about a fifth slower on long ones, sharing the GPU with Docling. Turn on to measure again with a
# later model or PyTorch; the `reads` table's `names_device` and `names` show the result.
_GLINER_ON_GPU = False


def _gpu_available() -> bool:
    if not _GLINER_ON_GPU or sys.platform != "darwin":
        return False
    try:
        import torch
        return bool(torch.backends.mps.is_available())
    except Exception:  # noqa: BLE001 — no usable PyTorch
        return False


def gliner_device() -> str:
    """Where GLiNER ran in this process: `mps` or `cpu`."""
    return _gliner_device


@contextlib.contextmanager
def _quiet_stderr():
    """Suppress stderr at the OS file-descriptor level for the duration of the block, on top of
    whatever Python-level suppression (`redirect_stderr`, `warnings` filters) the caller also has
    active. `contextlib.redirect_stderr` only swaps Python's `sys.stderr` object; huggingface_hub's
    own logging handler doesn't consult it — it holds a direct reference to the real stream,
    captured at import time — so its "unauthenticated requests" notice writes straight past
    redirect_stderr regardless of the warnings/logging filters in effect (#456). An fd-level
    dup2 catches that write no matter which mechanism produced it."""
    saved_fd = os.dup(2)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, 2)
        yield
    finally:
        os.dup2(saved_fd, 2)
        os.close(devnull_fd)
        os.close(saved_fd)


def _load_gliner():
    global _gliner_model
    if _gliner_model is not None:
        return _gliner_model
    # harvest_entities runs concurrently across documents via asyncio.to_thread, so without this
    # lock two threads can both see `_gliner_model is None` and call `from_pretrained()` at once —
    # racing on the global `ssl` module patch below (one thread's `finally` can unpatch it while
    # the other's download is still in flight) and on the stderr suppression a few lines down,
    # which is exactly how the HF Hub "unauthenticated requests" notice and torch's jit.script
    # FutureWarning leaked past it once (#456 was about the separate predict()-time warning, not
    # this load race).
    with _gliner_lock:
        if _gliner_model is not None:
            return _gliner_model
        # Verify the model download via the OS trust store rather than certifi's bundled list —
        # same corporate-proxy fix as D122. `inject_into_ssl` patches the global `ssl` module,
        # so it's scoped to just this one-time load via `finally` (harmless no-op when cached).
        import truststore
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        # Ignored permanently, not just for this load call: harvest_entities runs concurrently
        # across documents via asyncio.to_thread, and a scoped `warnings.catch_warnings()` context
        # per predict() call (the previous approach) is documented as not thread-safe — concurrent
        # enter/exit pairs race on the shared global filter list, letting a truncation warning from
        # one thread leak out when another thread's context has already restored it (#456). A
        # permanent filter, set once here before any concurrent predict() call can start, needs no
        # restore and so can't race.
        warnings.filterwarnings("ignore", category=UserWarning, module=r"gliner(\..*)?")
        truststore.inject_into_ssl()
        try:
            with warnings.catch_warnings(), contextlib.redirect_stderr(io.StringIO()), _quiet_stderr():
                warnings.simplefilter("ignore", UserWarning)
                # The import itself, not just from_pretrained(), must be inside this block:
                # importing gliner cascades into transformers/torch, and torch's own
                # `torch.jit.script is not supported in Python 3.14+` FutureWarning fires as a
                # side effect of that import — before from_pretrained() is ever called. Outside
                # this block (as it was before), redirect_stderr/_quiet_stderr aren't active yet
                # and the warning writes straight to the real terminal.
                from gliner import GLiNER
                model = GLiNER.from_pretrained(_GLINER_MODEL)
        finally:
            truststore.extract_from_ssl()
        global _gliner_device
        if _gpu_available():
            try:
                model = model.to("mps") or model
                _gliner_device = "mps"
            except Exception:  # noqa: BLE001 — the CPU always works
                _gliner_device = "cpu"
        _gliner_model = model
    return _gliner_model


def _to_cpu() -> None:
    """After a failure on the GPU: the model goes to the CPU for the rest of this process."""
    global _gliner_model, _gliner_device
    with _gliner_lock:
        if _gliner_device != "mps" or _gliner_model is None:
            return
        _gliner_model = _gliner_model.to("cpu") or _gliner_model
        _gliner_device = "cpu"


def _chunk_words(text: str) -> list[str]:
    words = text.split()
    if not words:
        return []
    step = max(1, _GLINER_WINDOW_WORDS - _GLINER_WINDOW_OVERLAP)
    return [" ".join(words[i:i + _GLINER_WINDOW_WORDS]) for i in range(0, len(words), step)]


def _entity_predictions(text_by_page: dict[int, str]) -> dict[int, list[dict]] | None:
    """GLiNER's raw predictions for each page, in reading order, before any dedupe or cap; None
    when the model fails to load or run (a failure on any page loses every page, as it always
    has for `harvest_entities`)."""
    _overheads.load = _overheads.wait = 0.0
    loaded = _gliner_model is not None
    started = time.monotonic()
    try:
        model = _load_gliner()
    except Exception:
        return None
    if not loaded:
        _overheads.load = time.monotonic() - started
    try:
        # gliner warns on stderr when a window still exceeds its token limit — truncation is
        # already mitigated by the conservative window size above; the permanent filter set in
        # _load_gliner keeps it out of the run's output without a per-call context manager
        # (concurrent documents call this from worker threads, see _load_gliner).
        windows = [(page, chunk) for page, text in text_by_page.items() for chunk in _chunk_words(text)]
        texts = [chunk for _, chunk in windows]
        if _gliner_device == "mps":
            try:
                asked = time.monotonic()
                with _gpu_lock:
                    _overheads.wait = time.monotonic() - asked
                    found = _predict_windows(model, texts)
            except Exception:  # noqa: BLE001 — once more on the CPU
                _to_cpu()
                found = _predict_windows(_gliner_model, texts)
        else:
            found = _predict_windows(model, texts)
        out = {page: [] for page in text_by_page}
        for (page, _), ents in zip(windows, found):
            out[page].extend({"page": page, "kind": ent["label"], "value": ent["text"]} for ent in ents)
        return out
    except Exception:
        return None


def _predict_windows(model, windows: list[str]) -> list[list[dict]]:
    """GLiNER's entities for each window, in order, `_GLINER_BATCH` windows per model call: through
    `inference` (GLiNER 0.2.17 and later), else the older `batch_predict_entities`, else one
    `predict_entities` call per window. Batches are cut here rather than by GLiNER so an older
    `batch_predict_entities`, which runs every text it is given at once, never holds a whole
    document's windows in memory."""
    infer = getattr(model, "inference", None)
    batch = getattr(model, "batch_predict_entities", None)
    found: list[list[dict]] = []
    for i in range(0, len(windows), _GLINER_BATCH):
        group = windows[i:i + _GLINER_BATCH]
        if callable(infer):
            got = infer(group, _GLINER_LABELS, threshold=_GLINER_THRESHOLD, batch_size=_GLINER_BATCH)
        elif callable(batch):
            got = batch(group, _GLINER_LABELS, threshold=_GLINER_THRESHOLD)
        else:
            got = [model.predict_entities(w, _GLINER_LABELS, threshold=_GLINER_THRESHOLD) for w in group]
        if len(got) != len(group):
            raise ValueError(f"GLiNER answered {len(got)} windows for {len(group)}")
        found.extend(got)
    return found


def harvest_entities(text_by_page: dict[int, str]) -> list[dict]:
    """Person/organization/location candidates via the local GLiNER model (mandatory dependency
    since D223). Returns `[]` silently if the model fails to load or run for any reason — an
    uncatalogued install (an editable checkout missing this dependency, a corrupted model cache)
    degrades to the deterministic-only harvest rather than failing ingest."""
    preds = _entity_predictions(text_by_page)
    if preds is None:
        return []
    return _dedupe_and_cap([c for cands in preds.values() for c in cands])


# ── stored harvest (D365) ─────────────────────────────────────────────────────────────────
#
# Pre-processing harvests each page once and keeps the result in the document's queue
# descriptor (`harvest` key); extraction then only merges the pages its text covers and formats
# the checklist. What is stored per page is that page's candidates deduplicated within the page,
# first occurrence first: exactly what `_dedupe_and_cap`'s first step would keep, so running
# `_dedupe_and_cap` over the covered pages afterwards (the cross-page repeat cap and the per-page
# cap) gives the same list as harvesting the text live.

# Bump when the regexes, `_harvest_page` or `_harvest_table_figures` change what they find for a
# page: a stored harvest with an older value is ignored and that half is harvested live.
_REGEX_VERSION = 1
STORE_FORMAT = 1


def regex_stamp() -> dict:
    return {"version": _REGEX_VERSION}


def names_stamp() -> dict:
    """Everything GLiNER's per-page output depends on besides the page text."""
    return {"model": _GLINER_MODEL, "labels": list(_GLINER_LABELS),
            "threshold": _GLINER_THRESHOLD, "window": _GLINER_WINDOW_WORDS,
            "overlap": _GLINER_WINDOW_OVERLAP}


def _page_unique(cands: list[dict]) -> list[list[str]]:
    seen: set[tuple[str, str]] = set()
    out = []
    for c in cands:
        key = (c["kind"], _normalize(c["kind"], c["value"]))
        if key not in seen:
            seen.add(key)
            out.append([c["kind"], c["value"]])
    return out


def harvest_pages(pages: list[dict]) -> dict:
    """The stored harvest for a document's pages (D365): per page, the regex candidates and
    GLiNER's names, each deduplicated within the page. Page text is the page's body as it sits in
    the whole-document text (`pages_text`), so the whole-document checklist is unchanged.

    If GLiNER fails, `names` is None and extraction finds names live instead (and degrades to
    none, as before, if the model fails there too); pre-processing never fails over it."""
    bodies = split_pages(pages_text(pages))
    regex = {str(p): _page_unique(_harvest_page(body, p)) for p, body in bodies.items()}
    preds = _entity_predictions(bodies)
    names = None if preds is None else {str(p): _page_unique(c) for p, c in preds.items()}
    return {"format": STORE_FORMAT, "regex_stamp": regex_stamp(), "regex": regex,
            "names_stamp": names_stamp(), "names": names}


def _stored_half(stored, half: str, stamp: dict) -> dict | None:
    if not isinstance(stored, dict) or stored.get("format") != STORE_FORMAT:
        return None
    if stored.get(f"{half}_stamp") != stamp:
        return None
    pages = stored.get(half)
    return pages if isinstance(pages, dict) else None


def candidates(text: str, stored: dict | None = None, *, before_live_names=None) -> list[dict]:
    """The candidate list for extraction-ready `text` (a whole document's or one section's):
    regex candidates then names, as `harvest(text) + harvest_entities(split_pages(text))` returns
    them. Pages found in `stored` (a `harvest_pages` result whose stamp matches this code) are
    read from it; anything else is harvested live from `text`, page by page.

    `before_live_names`, if given, is called once just before GLiNER is run live, so a caller can
    say on its progress row that the slow step is happening."""
    chunks = _split_marked(text)
    page_nums = [p for p, _ in chunks]
    if not chunks or None in page_nums or len(set(page_nums)) != len(page_nums):
        # Text not made of numbered pages (a character-split section) or an unexpected shape:
        # today's live harvest. With no numbered page there are no names to find.
        names_live = split_pages(text)
        if names_live and before_live_names is not None:
            before_live_names()
        return harvest(text) + (harvest_entities(names_live) if names_live else [])

    bodies = dict(chunks)
    regex_store = _stored_half(stored, "regex", regex_stamp()) or {}
    reg_raw = []
    for p in page_nums:
        kept = regex_store.get(str(p))
        if isinstance(kept, list):
            reg_raw.extend({"page": p, "kind": k, "value": v} for k, v in kept)
        else:
            reg_raw.extend(_harvest_page(bodies[p], p))

    names_store = _stored_half(stored, "names", names_stamp()) or {}
    missing = {p: bodies[p] for p in page_nums if not isinstance(names_store.get(str(p)), list)}
    live = {}
    if missing:
        if before_live_names is not None:
            before_live_names()
        live = _entity_predictions(missing)
        if live is None:
            # The model failed: no names for any page, as `harvest_entities` has always done.
            return _dedupe_and_cap(reg_raw)
    names_raw = []
    for p in page_nums:
        if p in live:
            names_raw.extend(live[p])
        else:
            names_raw.extend({"page": p, "kind": k, "value": v} for k, v in names_store[str(p)])
    return _dedupe_and_cap(reg_raw) + _dedupe_and_cap(names_raw)


def format_checklist(candidates: list[dict]) -> str:
    """Compact, token-lean checklist grouped by page, one line per page:
    `p.52: [money] $590 · [percent] 2.0% · [person] Robert Haché`. Page `None` renders as
    `p.?:`. Empty input renders as an empty string."""
    if not candidates:
        return ""
    pages_order: list[int | None] = []
    by_page: dict[int | None, list[dict]] = {}
    for c in candidates:
        p = c["page"]
        if p not in by_page:
            by_page[p] = []
            pages_order.append(p)
        by_page[p].append(c)

    lines = []
    for p in pages_order:
        label = f"p.{p}" if p is not None else "p.?"
        items = " · ".join(f"[{c['kind']}] {c['value']}" for c in by_page[p])
        lines.append(f"{label}: {items}")
    return "\n".join(lines)
