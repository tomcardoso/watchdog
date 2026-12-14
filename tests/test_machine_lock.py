"""This computer's shared slots (`watchdog.machine_lock`, D420): one investigation pre-processes
at a time, and a second waits for it rather than both claiming the machine."""

import subprocess
import sys
import textwrap
import threading
import time

import pytest

from watchdog import machine_lock
from watchdog.gui.jobs import Job
import watchdog.pipeline.preprocess_batch as ppb


def _stop_waiting(monkeypatch):
    """Stop (Ctrl+C) arrives during the first wait."""
    def sleep(_s):
        raise KeyboardInterrupt
    monkeypatch.setattr(machine_lock.time, "sleep", sleep)


def test_a_free_slot_is_taken_at_once_and_names_its_investigation(tmp_path):
    waited = []
    with machine_lock.hold("work", about=tmp_path / "harbour", on_wait=waited.append):
        assert waited == []
        [holder] = machine_lock.holders("work")
        assert holder["vault"] == str(tmp_path / "harbour")
    assert machine_lock.holders("work") == []


def test_a_held_slot_makes_the_next_wait_and_says_for_whom(tmp_path, monkeypatch):
    _stop_waiting(monkeypatch)
    waited = []
    with machine_lock.hold("work", about=tmp_path / "harbour"):
        with pytest.raises(machine_lock.WaitCancelled):
            with machine_lock.hold("work", about=tmp_path / "council", on_wait=waited.append):
                pytest.fail("ran while the only slot was held")
    assert [h["vault"] for h in waited[0]] == [str(tmp_path / "harbour")]
    with machine_lock.hold("work"):       # released: free again
        pass


def test_capacity_gives_out_that_many_slots(monkeypatch):
    _stop_waiting(monkeypatch)
    with machine_lock.hold("calls", capacity=2):
        with machine_lock.hold("calls", capacity=2):
            with pytest.raises(machine_lock.WaitCancelled):
                with machine_lock.hold("calls", capacity=2):
                    pytest.fail("a third slot")


def _holder_process(lock_dir, ready):
    code = textwrap.dedent(f"""
        import pathlib, sys, time
        from watchdog import machine_lock
        machine_lock.lock_dir = lambda: pathlib.Path({str(lock_dir)!r})
        with machine_lock.hold("work", about=pathlib.Path("elsewhere")):
            pathlib.Path({str(ready)!r}).write_text("held")
            time.sleep(60)
    """)
    return subprocess.Popen([sys.executable, "-c", code])


def _wait_for(path, seconds=20):
    end = time.time() + seconds
    while not path.exists():
        assert time.time() < end, "the holder process never took the slot"
        time.sleep(0.05)


def test_another_process_waits_until_the_holder_ends(tmp_path):
    ready = tmp_path / "ready"
    proc = _holder_process(machine_lock.lock_dir(), ready)
    try:
        _wait_for(ready)
        waited = []
        started = time.time()
        killer = threading.Timer(0.5, proc.kill)
        killer.start()
        # A crashed holder releases the slot: the system drops its lock with the process.
        with machine_lock.hold("work", on_wait=waited.append, poll=0.05):
            assert time.time() - started >= 0.4
        assert [h["vault"] for h in waited[0]] == ["elsewhere"]
    finally:
        proc.kill()
        proc.wait()


# ── pre-processing ─────────────────────────────────────────────────────────────

def _vault(tmp_path):
    vault = tmp_path / "vault"
    incoming, queue, staging = vault / "incoming", vault / ".watchdog" / "queue", vault / ".watchdog" / "staging"
    for d in (incoming, queue, staging):
        d.mkdir(parents=True)
    return vault, incoming, queue, staging


def test_a_chew_waits_while_another_investigation_pre_processes(tmp_path, monkeypatch, capsys):
    vault, incoming, queue, staging = _vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")
    events = []
    monkeypatch.setattr(ppb.progress, "emit", lambda kind, **kw: events.append((kind, kw)))
    monkeypatch.setattr(ppb, "preprocess_one", lambda *a, **k: pytest.fail("converted while waiting"))
    _stop_waiting(monkeypatch)
    other = tmp_path / "Harbour contracts"
    with machine_lock.hold(machine_lock.PREPROCESSING, about=other):
        ppb._run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])
    assert events == [("waiting", {"stage": "chew", "reason": "pre-processing", "vault": str(other)})]
    out = capsys.readouterr().out
    assert "Waiting for pre-processing in Harbour contracts" in out
    assert "Cancelled before pre-processing started" in out
    assert f.exists() and list(queue.glob("*.json")) == []


def test_a_chew_with_nothing_to_read_never_waits(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _vault(tmp_path)
    _stop_waiting(monkeypatch)
    with machine_lock.hold(machine_lock.PREPROCESSING, about=tmp_path / "other"):
        ppb._run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[])


def test_a_chew_takes_the_slot_while_it_converts(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")
    seen = []

    def convert(path, *a, **k):
        seen.append(machine_lock.holders(machine_lock.PREPROCESSING))
        return {"sha256": "aabbcc", "pages": [{"markdown": "hello"}], "char_count": 5, "source_path": str(path)}
    monkeypatch.setattr(ppb, "preprocess_one", convert)
    ppb._run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])
    assert [h["vault"] for h in seen[0]] == [str(vault)]
    assert machine_lock.holders(machine_lock.PREPROCESSING) == []
    assert (queue / "aabbcc.json").exists()


# ── the job's progress ─────────────────────────────────────────────────────────

def test_a_job_shows_its_wait_until_the_work_starts(tmp_path):
    job = Job(tmp_path, "add", {}, "Adding documents", None)
    job.apply_progress({"kind": "waiting", "stage": "chew", "reason": "pre-processing", "vault": "/x/Harbour"})
    assert job.to_dict()["progress"]["waiting"] == {"reason": "pre-processing", "vault": "/x/Harbour"}
    job.apply_progress({"kind": "chew", "state": "start", "total": 3})
    assert job.to_dict()["progress"]["waiting"] is None
