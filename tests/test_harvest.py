"""Tier 0 candidate harvest (#361/D123): deterministic regex spans + GLiNER entities (mandatory
dependency since D223, though the runtime fallback below still degrades gracefully)."""

import builtins
import sys
import threading
import time
import types
import warnings

import pytest

from watchdog.pipeline import harvest


def _paged(text, page=1):
    return f"<!-- PAGE {page} -->\n\n{text}"


# ── money / figure ────────────────────────────────────────────────────────────────────────

def test_money_forms():
    text = _paged("Fees of $66.7 million, $(66,671), $590, and $1,412 thousand were noted.")
    values = {c["value"] for c in harvest.harvest(text) if c["kind"] == "money"}
    assert values == {"$66.7 million", "$(66,671)", "$590", "$1,412 thousand"}


def test_money_dollar_space_and_letter_scale():
    text = _paged("Total $ 4,903 was recorded, up from $85.9M last year.")
    values = {c["value"] for c in harvest.harvest(text) if c["kind"] == "money"}
    assert {"$ 4,903", "$85.9M"} <= values


def test_bare_figures_are_not_labelled_money():
    text = _paged("Total assets were 186,820 and liabilities (89,207) as reported.")
    figs = {c["value"] for c in harvest.harvest(text) if c["kind"] == "figure"}
    assert figs == {"186,820", "(89,207)"}
    assert not [c for c in harvest.harvest(text) if c["kind"] == "money"]


def test_figure_regex_does_not_double_count_digits_inside_a_money_match():
    text = _paged("The adjustment was $(66,671) in total.")
    kinds = [c["kind"] for c in harvest.harvest(text)]
    assert kinds.count("money") == 1
    assert kinds.count("figure") == 0


def test_figure_captures_decimal_tail_whole():
    text = _paged("Revenue for the period was 16,423.53 in total.")
    figs = {c["value"] for c in harvest.harvest(text) if c["kind"] == "figure"}
    assert "16,423.53" in figs
    assert "16,423" not in figs


# ── percent / date / docket ──────────────────────────────────────────────────────────────

def test_percent_forms():
    text = _paged("Rates were 85.4%, 2.0%, and 8.50% respectively.")
    pct = {c["value"] for c in harvest.harvest(text) if c["kind"] == "percent"}
    assert pct == {"85.4%", "2.0%", "8.50%"}


def test_date_forms_iso_month_name_and_french():
    text = _paged("Filed January 30, 2021, then 30 January 2021, then 2021-01-30, then 17 mars 2021.")
    dates = {c["value"] for c in harvest.harvest(text) if c["kind"] == "date"}
    assert dates == {"January 30, 2021", "30 January 2021", "2021-01-30", "17 mars 2021"}


def test_date_forms_abbreviated_english_months():
    text = _paged("Signed Sep. 26, 2021, then Sept 26, 2021, then Jan 4, 2020.")
    dates = {c["value"] for c in harvest.harvest(text) if c["kind"] == "date"}
    assert {"Sep. 26, 2021", "Sept 26, 2021", "Jan 4, 2020"} <= dates


def test_docket_form():
    text = _paged("Court file no. CV-21-00656040-00CL was opened.")
    dockets = {c["value"] for c in harvest.harvest(text) if c["kind"] == "docket"}
    assert dockets == {"CV-21-00656040-00CL"}


# ── table-row bare figures ───────────────────────────────────────────────────────────────

def test_table_row_bare_figures_are_harvested():
    text = _paged("| Consulting fees | 223 order |")
    figs = {c["value"] for c in harvest.harvest(text) if c["kind"] == "figure"}
    assert "223" in figs


def test_bare_figures_in_prose_are_not_harvested():
    text = _paged("The report noted about 223 people were affected.")
    figs = [c for c in harvest.harvest(text) if c["kind"] == "figure"]
    assert figs == []


def test_table_row_standalone_year_is_not_harvested_as_figure():
    text = _paged("| Revenue | 2020 | 2021 |")
    figs = {c["value"] for c in harvest.harvest(text) if c["kind"] == "figure"}
    assert "2020" not in figs
    assert "2021" not in figs


# ── page attribution ─────────────────────────────────────────────────────────────────────

def test_page_attribution_and_pre_marker_text_is_page_none():
    text = "Filed for $500 before any marker.\n\n<!-- PAGE 3 -->\n\n$700 more on page three."
    cands = harvest.harvest(text)
    pre = [c for c in cands if c["page"] is None]
    on3 = [c for c in cands if c["page"] == 3]
    assert any(c["value"] == "$500" for c in pre)
    assert any(c["value"] == "$700" for c in on3)


def test_text_with_no_markers_at_all_is_page_none():
    cands = harvest.harvest("Just $500 with no page markers at all.")
    assert cands and all(c["page"] is None for c in cands)


# ── dedupe + cap ──────────────────────────────────────────────────────────────────────────

def test_recurring_header_capped_at_three_pages():
    text = "".join(
        f"<!-- PAGE {n} -->\n\nCV-21-00656040-00CL header text.\n\n" for n in range(1, 11)
    )
    cands = harvest.harvest(text)
    docket_pages = [c["page"] for c in cands if c["kind"] == "docket"]
    assert docket_pages == [1, 2, 3]


def test_per_page_cap_eighty_with_priority_order():
    # 85 distinct bare figures (low priority) plus 2 money values (top priority) on one page —
    # over the 80 cap, so priority ordering must keep both money candidates and drop the
    # lowest-priority (figure) candidates first, in their original order of appearance.
    figures = " ".join(f"{n},000" for n in range(100, 185))
    text = _paged(f"{figures} $500 and $1,412 were also noted.")
    cands = harvest.harvest(text)
    assert len(cands) == 80
    values = {c["value"] for c in cands}
    assert "$500" in values and "$1,412" in values
    assert "100,000" in values          # first-appearing figure survives
    assert "177,000" in values          # 78th figure (2 money + 78 figures == 80)
    assert "178,000" not in values      # 79th figure dropped by the cap
    assert "184,000" not in values


# ── format_checklist ─────────────────────────────────────────────────────────────────────

def test_format_checklist_exact_format():
    cands = [
        {"page": 52, "kind": "money", "value": "$590"},
        {"page": 52, "kind": "percent", "value": "2.0%"},
        {"page": 52, "kind": "percent", "value": "3.5%"},
        {"page": 52, "kind": "person", "value": "Robert Haché"},
    ]
    assert harvest.format_checklist(cands) == (
        "p.52: [money] $590 · [percent] 2.0% · [percent] 3.5% · [person] Robert Haché"
    )


def test_format_checklist_empty_input():
    assert harvest.format_checklist([]) == ""


def test_format_checklist_page_none_renders_as_p_question_mark():
    cands = [{"page": None, "kind": "money", "value": "$1"}]
    assert harvest.format_checklist(cands) == "p.?: [money] $1"


# ── GLiNER absence ────────────────────────────────────────────────────────────────────────

def test_harvest_entities_returns_empty_when_gliner_not_installed(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "gliner":
            raise ImportError("no module named gliner")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(harvest, "_gliner_model", None)
    assert harvest.harvest_entities({1: "Some text about Robert Haché."}) == []


def test_harvest_and_checklist_unaffected_by_missing_gliner(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "gliner":
            raise ImportError("no module named gliner")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(harvest, "_gliner_model", None)
    text = _paged("Fees of $590 were charged.")
    cands = harvest.harvest(text) + harvest.harvest_entities(harvest.split_pages(text))
    assert harvest.format_checklist(cands) == "p.1: [money] $590"


def test_load_gliner_suppresses_load_time_warnings_and_stderr(monkeypatch, capsys):
    """`from_pretrained` emits a deprecation UserWarning and writes an unauthenticated-requests
    notice straight to stderr on load (#419) — neither is a predict-time warning, so they slip
    past harvest_entities' own catch_warnings. The live ingest board isn't resilient to
    arbitrary foreign stderr, so this load path must stay silent by construction."""
    class _FakeGLiNER:
        @staticmethod
        def from_pretrained(name):
            warnings.warn("The `resume_download` argument is deprecated", UserWarning)
            print("Warning: you are sending unauthenticated requests", file=sys.stderr)
            return "fake-model"

    monkeypatch.setitem(sys.modules, "gliner", types.SimpleNamespace(GLiNER=_FakeGLiNER))
    monkeypatch.setattr(harvest, "_gliner_model", None)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        model = harvest._load_gliner()

    assert model == "fake-model"
    assert caught == []
    assert capsys.readouterr().err == ""


def test_load_gliner_suppresses_output_written_during_the_import_itself(monkeypatch, capsys):
    """`import gliner` cascades into transformers/torch, and torch's own `torch.jit.script is
    not supported in Python 3.14+` FutureWarning fires as a side effect of that import — before
    from_pretrained() is ever called. A live run leaked this warning to the real terminal
    because the `from gliner import GLiNER` statement sat outside the redirect_stderr/
    _quiet_stderr block that only wrapped from_pretrained(); the import itself must be inside
    it too. Simulated with a plain stderr write from a fake `__import__` (rather than a real
    `warnings.warn`) so this isn't confused by warnings.catch_warnings()'s own recording, which
    would observe the warning object regardless of whether the surrounding redirect is active —
    the thing that actually matters here is whether writes to stderr while `gliner` is being
    imported reach the real terminal."""
    real_import = builtins.__import__

    class _FakeGLiNER:
        @staticmethod
        def from_pretrained(name):
            return "fake-model"

    def fake_import(name, *args, **kwargs):
        if name == "gliner":
            print("torch.jit.script is not supported in Python 3.14+", file=sys.stderr)
            return types.SimpleNamespace(GLiNER=_FakeGLiNER)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(harvest, "_gliner_model", None)

    model = harvest._load_gliner()

    assert model == "fake-model"
    assert capsys.readouterr().err == ""


def test_load_gliner_installs_permanent_predict_time_filter(monkeypatch):
    """Predict-time truncation warnings used to be suppressed via a `warnings.catch_warnings()`
    context scoped to each `harvest_entities` call — the stdlib documents that context manager as
    not thread-safe, and `harvest_entities` runs concurrently across documents via
    `asyncio.to_thread`, so one thread's `__exit__` could restore the filters while another
    thread's predict() call still expected them suppressed, leaking a warning (#456). `_load_gliner`
    now installs a permanent, module-scoped filter instead, which needs no restore and can't race.
    Simulated with `warn_explicit` (rather than a real gliner call) so this doesn't depend on the
    installed gliner version's exact warning text or call site."""
    class _FakeGLiNER:
        @staticmethod
        def from_pretrained(name):
            return "fake-model"

    monkeypatch.setitem(sys.modules, "gliner", types.SimpleNamespace(GLiNER=_FakeGLiNER))
    monkeypatch.setattr(harvest, "_gliner_model", None)

    harvest._load_gliner()

    with warnings.catch_warnings(record=True) as caught:
        warnings.warn_explicit("Sentence of length 999 has been truncated to 384", UserWarning,
                               "processor.py", 417, module="gliner.data_processing.processor")
    assert caught == []


def test_load_gliner_singleton_is_thread_safe(monkeypatch):
    """`harvest_entities` runs concurrently across documents via `asyncio.to_thread` (up to the
    ingest pipeline's parallelism cap), so `_load_gliner`'s lazy-singleton check must be safe
    against concurrent callers. Without a lock, two threads can both see `_gliner_model is None`
    and both call `from_pretrained` — racing on the global `ssl` patch (one thread's `finally`
    can unpatch it mid-download for the other) and on the load-time stderr/warnings suppression,
    which is how HF Hub's unauthenticated-request notice and torch's jit.script warning leaked
    through on a live run. The sleep inside the fake `from_pretrained` widens the race window so
    this fails reliably without the lock."""
    class _FakeGLiNER:
        call_count = 0

        @classmethod
        def from_pretrained(cls, name):
            cls.call_count += 1
            time.sleep(0.05)
            return object()

    monkeypatch.setitem(sys.modules, "gliner", types.SimpleNamespace(GLiNER=_FakeGLiNER))
    monkeypatch.setattr(harvest, "_gliner_model", None)

    results = []
    threads = [threading.Thread(target=lambda: results.append(harvest._load_gliner()))
               for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert _FakeGLiNER.call_count == 1
    assert len({id(r) for r in results}) == 1


# ── real-corpus regression fixtures (#361 benchmark misses) ────────────────────────────────

def test_regression_university_administrative_fee():
    text = _paged("the University charged an administrative fee of $590 to the endowment")
    values = {c["value"] for c in harvest.harvest(text) if c["kind"] == "money"}
    assert "$590" in values


def test_regression_cash_restated():
    text = _paged("cash of $7,505 as previously reported was restated to $5,185")
    values = {c["value"] for c in harvest.harvest(text) if c["kind"] == "money"}
    assert {"$7,505", "$5,185"} <= values


def test_regression_owed_to_nosm():
    text = _paged("owed to NOSM of $1,412 (2020 – $28)")
    values = {c["value"] for c in harvest.harvest(text) if c["kind"] == "money"}
    assert {"$1,412", "$28"} <= values


# ── GLiNER windows in batches ─────────────────────────────────────────────────

def _names(chunk):
    return [{"label": "person", "text": w} for w in chunk.split() if w[:1].isupper()]


class _OneAtATime:
    def predict_entities(self, chunk, labels, threshold):
        return _names(chunk)


class _Batched:
    """GLiNER 0.2.17+: `inference` over a list of texts."""
    def __init__(self):
        self.groups = []

    def inference(self, texts, labels, threshold, batch_size):
        self.groups.append(len(texts))
        assert batch_size == harvest._GLINER_BATCH
        return [_names(t) for t in texts]

    def predict_entities(self, chunk, labels, threshold):   # must not be used when batching works
        raise AssertionError("predict_entities called")


class _OldBatched:
    """An older GLiNER: `batch_predict_entities` only."""
    def __init__(self):
        self.groups = []

    def batch_predict_entities(self, texts, labels, threshold):
        self.groups.append(len(texts))
        return [_names(t) for t in texts]


def _pages(n_pages: int, words_per_page: int) -> dict[int, str]:
    return {p: " ".join(f"Name{p}x{i}" if i % 7 == 0 else "word" for i in range(words_per_page))
            for p in range(1, n_pages + 1)}


@pytest.mark.parametrize("batched_cls", [_Batched, _OldBatched])
def test_batched_predictions_equal_window_by_window(monkeypatch, batched_cls):
    pages = _pages(5, 420)   # 3 windows a page, 15 in all: two groups of 8 and 7
    monkeypatch.setattr(harvest, "_load_gliner", lambda: _OneAtATime())
    one_by_one = harvest._entity_predictions(pages)
    model = batched_cls()
    monkeypatch.setattr(harvest, "_load_gliner", lambda: model)
    assert harvest._entity_predictions(pages) == one_by_one
    assert model.groups == [8, 7]


def test_a_page_without_words_still_has_an_empty_entry(monkeypatch):
    monkeypatch.setattr(harvest, "_load_gliner", lambda: _Batched())
    assert harvest._entity_predictions({1: "", 2: "Alice met Bob"}) == {
        1: [], 2: [{"page": 2, "kind": "person", "value": "Alice"},
                   {"page": 2, "kind": "person", "value": "Bob"}]}


def test_a_batch_answer_of_the_wrong_length_loses_the_names(monkeypatch):
    class Short(_Batched):
        def inference(self, texts, labels, threshold, batch_size):
            return super().inference(texts, labels, threshold, batch_size)[:-1]

    monkeypatch.setattr(harvest, "_load_gliner", lambda: Short())
    assert harvest._entity_predictions({1: "Alice met Bob"}) is None


# ── the Mac's GPU (D437) ─────────────────────────────────────────────────────────────────

class _Movable(_Batched):
    def __init__(self, fail_on_gpu=False):
        super().__init__()
        self.device = "cpu"
        self.moves = []
        self.fail_on_gpu = fail_on_gpu

    def to(self, device):
        self.moves.append(device)
        self.device = device
        return self

    def inference(self, texts, labels, threshold, batch_size):
        if self.fail_on_gpu and self.device == "mps":
            raise RuntimeError("MPS backend out of memory")
        return super().inference(texts, labels, threshold, batch_size)


def _fake_gliner(monkeypatch, model):
    import sys
    import types
    mod = types.ModuleType("gliner")
    mod.GLiNER = types.SimpleNamespace(from_pretrained=lambda name: model)
    monkeypatch.setitem(sys.modules, "gliner", mod)
    monkeypatch.setattr(harvest, "_gliner_model", None)
    monkeypatch.setattr(harvest, "_gliner_device", "cpu")


def test_gliner_loads_onto_the_gpu_when_there_is_one(monkeypatch):
    model = _Movable()
    _fake_gliner(monkeypatch, model)
    monkeypatch.setattr(harvest, "_gpu_available", lambda: True)
    assert harvest._load_gliner() is model
    assert model.moves == ["mps"] and harvest.gliner_device() == "mps"
    assert harvest._entity_predictions(_pages(1, 50))[1]


def test_gliner_stays_on_the_cpu_without_a_gpu(monkeypatch):
    model = _Movable()
    _fake_gliner(monkeypatch, model)
    monkeypatch.setattr(harvest, "_gpu_available", lambda: False)
    harvest._load_gliner()
    assert model.moves == [] and harvest.gliner_device() == "cpu"


def test_a_gpu_failure_moves_gliner_to_the_cpu_and_answers_anyway(monkeypatch):
    model = _Movable(fail_on_gpu=True)
    _fake_gliner(monkeypatch, model)
    monkeypatch.setattr(harvest, "_gpu_available", lambda: True)
    pages = _pages(2, 300)
    found = harvest._entity_predictions(pages)
    assert found and all(found[p] for p in pages)
    assert model.moves == ["mps", "cpu"] and harvest.gliner_device() == "cpu"


def test_gliner_load_and_gpu_wait_are_told_apart(monkeypatch):
    """D439: a reading's GLiNER time names the model load (first file) and the wait for the GPU."""
    model = _Movable()
    _fake_gliner(monkeypatch, model)
    monkeypatch.setattr(harvest, "_gpu_available", lambda: True)
    harvest._entity_predictions(_pages(1, 50))
    first = harvest.last_overheads()
    assert set(first) == {"names_load", "names_wait"} and first["names_load"] >= 0
    harvest._entity_predictions(_pages(1, 50))
    assert harvest.last_overheads()["names_load"] == 0.0


def test_gliner_stays_on_the_cpu_by_default(monkeypatch):
    """D439: measured no faster on the GPU, so the GPU path is off unless turned on."""
    monkeypatch.setattr(harvest.sys, "platform", "darwin")
    assert harvest._GLINER_ON_GPU is False and harvest._gpu_available() is False
