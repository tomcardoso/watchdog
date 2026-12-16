"""Reading and extracting side by side (D431): the queue feed, extraction taking documents as
they are queued, the reading thread's stop, and the add operation's choice of when to do it."""

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from watchdog import machine_lock
from watchdog.gui.jobs import Job
from watchdog.ops import ingest
from watchdog.pipeline import orchestrate, preprocess_batch
from watchdog.pipeline.reading_feed import QueueFeed

from tests.test_orchestrate import _extraction, _mock, _queue_doc
from tests.test_write_vault import make_vault


def _ask(vault, sha):
    """Mark a queued document as partly in another language (D383)."""
    qf = vault / ".watchdog" / "queue" / f"{sha}.json"
    data = json.loads(qf.read_text())
    data["metadata"] = {"language": {"ask": {"fr": [1]}}}
    qf.write_text(json.dumps(data))


# ── the feed ──────────────────────────────────────────────────────────────────────────

def test_feed_returns_each_new_document_once_and_holds_language_questions(tmp_path):
    vault = make_vault(tmp_path)
    done = {"v": False}
    feed = QueueFeed(vault, lambda: done["v"])
    assert feed.poll() == ([], False)

    _queue_doc(vault, sha="one", filename="one.pdf")
    _queue_doc(vault, sha="two", filename="two.pdf")
    _ask(vault, "two")
    assert feed.poll() == (["one"], False)
    assert feed.held == ["two"]

    done["v"] = True
    _queue_doc(vault, sha="three", filename="three.pdf")
    assert feed.poll() == (["three"], True)
    assert feed.poll() == ([], True)


def test_feed_accept_keeps_documents_seen_before_but_never_held_ones(tmp_path):
    """A run started again after a rate-limit wait takes up the documents it had not finished."""
    vault = make_vault(tmp_path)
    _queue_doc(vault, sha="one", filename="one.pdf")
    _queue_doc(vault, sha="two", filename="two.pdf")
    _ask(vault, "two")
    feed = QueueFeed(vault, lambda: True)
    assert feed.accept(["one", "two"]) == ["one"]
    assert feed.accept(["one", "two"]) == ["one"]
    assert feed.held == ["two"]


def test_feed_reports_reading_finished_before_it_scans(tmp_path):
    """The poll that says reading ended also returns the last document reading queued."""
    vault = make_vault(tmp_path)

    def finished():
        _queue_doc(vault, sha="last", filename="last.pdf")   # queued just as reading ends
        return True

    assert QueueFeed(vault, finished).poll() == (["last"], True)


# ── extraction taking documents as they are queued ──────────────────────────────────

def test_run_extracts_documents_queued_while_it_runs_then_finalizes_once(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    _queue_doc(vault, sha="one", filename="one.pdf")
    _mock(monkeypatch, extraction=_extraction())
    finalized = []
    real_finalize = orchestrate.finalize

    async def _spy(*a, **k):
        finalized.append(sorted(p.stem for p in (vault / ".watchdog" / "queue").glob("*.json")))
        return await real_finalize(*a, **k)
    monkeypatch.setattr(orchestrate, "finalize", _spy)

    calls = {"n": 0}

    def reading_done():
        calls["n"] += 1
        if calls["n"] == 2:
            _queue_doc(vault, sha="two", filename="two.pdf")
        if calls["n"] == 3:
            _queue_doc(vault, sha="three", filename="three.pdf")
            _ask(vault, "three")
        return calls["n"] >= 4

    feed = QueueFeed(vault, reading_done)
    feed.interval = 0.01
    summary = asyncio.run(orchestrate.run(vault, feed=feed))

    assert sorted(r["sha256"] for r in summary["results"]) == ["one", "two"]
    assert summary["extracted"] == 2
    assert len(finalized) == 1                      # one post-processing, after reading ended
    assert feed.held == ["three"]
    # The held document stays queued, unextracted, for the language question.
    assert (vault / ".watchdog" / "queue" / "three.json").exists()


def test_run_with_a_feed_waits_for_documents_when_the_queue_starts_empty(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    _mock(monkeypatch, extraction=_extraction())
    calls = {"n": 0}

    def reading_done():
        calls["n"] += 1
        if calls["n"] == 3:
            _queue_doc(vault, sha="late", filename="late.pdf")
        return calls["n"] >= 3

    feed = QueueFeed(vault, reading_done)
    feed.interval = 0.01
    summary = asyncio.run(orchestrate.run(vault, feed=feed))
    assert [r["sha256"] for r in summary["results"]] == ["late"]
    assert summary["extracted"] == 1


def test_a_feed_is_refused_with_a_batch_backend(tmp_path):
    vault = make_vault(tmp_path)
    with pytest.raises(ValueError):
        asyncio.run(orchestrate.run(vault, extract_backend="claude-batch",
                                    feed=QueueFeed(vault, lambda: True)))


# ── the reading thread's stop ────────────────────────────────────────────────────────

def test_finished_raises_keyboard_interrupt_once_stop_is_set():
    stop = threading.Event()
    gate = threading.Event()
    with ThreadPoolExecutor(2) as pool:
        quick = pool.submit(lambda: "quick")
        slow = pool.submit(gate.wait)
        it = preprocess_batch._finished({quick: 1, slow: 2}, stop)
        assert next(it) is quick
        stop.set()
        with pytest.raises(KeyboardInterrupt):
            next(it)
        gate.set()


def test_finished_without_stop_is_as_completed():
    with ThreadPoolExecutor(2) as pool:
        futs = {pool.submit(lambda i=i: i): i for i in range(3)}
        assert sorted(f.result() for f in preprocess_batch._finished(futs, None)) == [0, 1, 2]


def test_machine_lock_wait_ends_when_stop_is_set(tmp_path, monkeypatch):
    monkeypatch.setattr(machine_lock, "_take", lambda *a, **k: None)
    monkeypatch.setattr(machine_lock, "holders", lambda *a, **k: [])
    stop = threading.Event()
    stop.set()
    with pytest.raises(machine_lock.WaitCancelled):
        with machine_lock.hold("x", stop=stop, poll=0.01):
            pass


# ── the add operation ───────────────────────────────────────────────────────────────

def _incoming_file(vault, name="new.pdf"):
    (vault / "incoming").mkdir(exist_ok=True)
    (vault / "incoming" / name).write_bytes(b"%PDF-1.4\n")


def test_add_reads_first_without_overlap(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    _incoming_file(vault)
    order = []
    monkeypatch.setattr(ingest, "preprocess", lambda *a, **k: order.append(("read", k.get("stop"))))
    monkeypatch.setattr(ingest, "process", lambda v, o, *, finalize, feed=None: order.append(("run", feed)) or {})
    monkeypatch.setattr(ingest, "can_overlap", lambda *a: True)
    ingest.add_documents(vault)
    assert order == [("read", None), ("run", None)]


def test_add_reads_first_when_the_run_needs_a_yes(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    _incoming_file(vault)
    order = []
    monkeypatch.setattr(ingest, "preprocess", lambda *a, **k: order.append("read"))
    monkeypatch.setattr(ingest, "process", lambda v, o, *, finalize, feed=None: order.append(("run", feed)) or {})
    monkeypatch.setattr(ingest, "can_overlap", lambda *a: False)
    ingest.add_documents(vault, overlap=True)
    assert order == ["read", ("run", None)]


def test_add_with_overlap_reads_in_a_thread_beside_the_run(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    _incoming_file(vault)
    monkeypatch.setattr(ingest, "can_overlap", lambda *a: True)
    reading = threading.Event()
    finish_reading = threading.Event()

    def fake_read(v, *a, stop=None, **k):
        reading.set()
        finish_reading.wait(5)

    def fake_process(v, o, *, finalize, feed=None):
        assert finalize and feed is not None
        assert reading.wait(5)                       # reading is under way during the run
        assert feed.poll()[1] is False
        finish_reading.set()
        deadline = time.time() + 5
        while not feed.poll()[1] and time.time() < deadline:
            time.sleep(0.01)
        return {"results": [], "cancelled": False}

    monkeypatch.setattr(ingest, "preprocess", fake_read)
    monkeypatch.setattr(ingest, "process", fake_process)
    assert ingest.add_documents(vault, overlap=True) == {"results": [], "cancelled": False}


def test_stop_ends_the_reading_but_a_limit_lets_it_finish(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    monkeypatch.setattr(ingest, "can_overlap", lambda *a: True)
    seen = {}

    def fake_read(v, *a, stop=None, **k):
        seen["stop"] = stop
        assert stop.wait(5)                          # ends only once told to

    for summary, stopped in (({"results": [], "cancelled": True}, True),
                             ({"results": [], "cancelled": True, "spending_limit": "x"}, False)):
        _incoming_file(vault)
        monkeypatch.setattr(ingest, "preprocess", fake_read if stopped else (lambda *a, stop=None, **k: seen.update(stop=stop)))
        monkeypatch.setattr(ingest, "process", lambda v, o, *, finalize, feed=None, s=summary: s)
        ingest.add_documents(vault, overlap=True)
        assert seen["stop"].is_set() is stopped


def test_held_documents_are_reported_in_the_result(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)
    _incoming_file(vault)
    monkeypatch.setattr(ingest, "can_overlap", lambda *a: True)
    monkeypatch.setattr(ingest, "preprocess", lambda *a, **k: None)

    def fake_process(v, o, *, finalize, feed=None):
        feed.held.append("abc")
        return {"results": []}
    monkeypatch.setattr(ingest, "process", fake_process)
    assert ingest.add_documents(vault, overlap=True)["held_for_language"] == 1


@pytest.mark.parametrize("opts", [ingest.RunOptions(limit=2), ingest.RunOptions(force=True),
                                  ingest.RunOptions(reextract=["a"])])
def test_no_overlap_for_a_limited_forced_or_retried_run(tmp_path, opts):
    assert ingest.can_overlap(make_vault(tmp_path), opts) is False


def test_overlap_follows_the_confirmation_rules(tmp_path, monkeypatch):
    vault = make_vault(tmp_path)

    class Plan:
        extract = ("claude-api", "m")
        backends = ["claude-api"]
        config = {}

        def backends_in_use(self, **k):
            return self.backends
    monkeypatch.setattr(ingest, "resolve_plan", lambda o: Plan())
    monkeypatch.setattr(ingest, "_require_auth", lambda b: {"mode": "api-key"})
    # A paid key with auto-approve off: the pause is shown, so reading comes first.
    monkeypatch.setattr(ingest, "local_only_note", lambda b: None)
    assert ingest.can_overlap(vault, ingest.RunOptions()) is False
    # Every stage on this computer: no pause.
    monkeypatch.setattr(ingest, "local_only_note", lambda b: "local")
    assert ingest.can_overlap(vault, ingest.RunOptions()) is True
    # Auto-approve that approves.
    monkeypatch.setattr(ingest, "local_only_note", lambda b: None)
    Plan.config = {"auto_approve": True}
    monkeypatch.setattr(ingest, "_auto_approve_verdict", lambda **k: {"approve": True})
    assert ingest.can_overlap(vault, ingest.RunOptions()) is True
    monkeypatch.setattr(ingest, "_auto_approve_verdict", lambda **k: {"blocker": "paid"})
    assert ingest.can_overlap(vault, ingest.RunOptions()) is False


# ── the app's progress ───────────────────────────────────────────────────────────────

def test_job_progress_keeps_reading_apart_once_extraction_starts(tmp_path):
    job = Job(tmp_path, "add", {}, "Adding documents", "add")
    job.apply_progress({"kind": "chew", "state": "start", "total": 4})
    assert job.progress["stage"] == "chew"
    job.apply_progress({"kind": "stage", "stage": "dig", "done": 0, "total": 0})
    job.apply_progress({"kind": "chew", "state": "file", "name": "a.pdf", "outcome": "ok",
                        "pages": 1, "done": 1, "total": 4})
    p = job.progress
    assert p["stage"] == "dig" and p["total"] == 0
    assert p["reading"] == {"done": 1, "total": 4, "active": True}
    assert p["file_count"] == 1
    job.apply_progress({"kind": "chew", "state": "end", "ok": 4, "skipped": 0, "failed": 0})
    assert job.progress["reading"]["active"] is False
    assert job.progress["stage"] == "dig"


def test_chew_with_waiting_reads_the_chosen_files_and_incoming_in_one_pass(tmp_path, monkeypatch):
    """D437: Add documents reads everything in one job; `waiting` takes incoming/ along."""
    from watchdog.pipeline import preprocess_batch as ppb
    vault = make_vault(tmp_path)
    _incoming_file(vault, "waiting.pdf")
    outside = tmp_path / "chosen.pdf"
    outside.write_bytes(b"%PDF-1.4\n")
    calls = []
    monkeypatch.setattr(ppb, "run_ingest", lambda v, **k: calls.append(k.get("files")))
    ingest.preprocess(vault, [str(outside)], waiting=True)
    assert calls == [None]                           # all of incoming/, chosen file copied in
    assert (vault / "incoming" / "chosen.pdf").exists()
    calls.clear()
    ingest.preprocess(vault, [str(outside)])
    assert len(calls) == 1 and len(calls[0]) == 1    # only the chosen file (a second copy)
