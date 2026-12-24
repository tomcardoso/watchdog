"""Skip-at-chew for exact duplicates (#146): a file already ingested, already queued, or
repeated within the batch is moved aside before OCR rather than re-processed."""

import json
from pathlib import Path

from watchdog.pipeline.preprocess import sha256_file
from watchdog.pipeline.preprocess_batch import _filter_already_seen


def _vault(tmp_path: Path) -> Path:
    v = tmp_path / "vault"
    (v / "incoming").mkdir(parents=True)
    (v / ".watchdog" / "queue").mkdir(parents=True)
    (v / ".watchdog" / "registry").mkdir(parents=True)
    return v


def _queue_record(v: Path, f: Path) -> None:
    """`f` as an earlier reading left it: a descriptor in the queue, its original staged."""
    sha = sha256_file(f)
    (v / ".watchdog" / "queue" / f"{sha}.json").write_text("{}")
    staged = v / ".watchdog" / "staging" / sha
    staged.mkdir(parents=True, exist_ok=True)
    (staged / f.name).write_bytes(f.read_bytes())


def test_filter_skips_ingested_queued_and_intrabatch(tmp_path):
    v = _vault(tmp_path)
    incoming = v / "incoming"
    queue = v / ".watchdog" / "queue"

    ingested = incoming / "ingested.txt"
    ingested.write_text("already in the vault")
    queued = incoming / "queued.txt"
    queued.write_text("waiting in the queue")
    fresh = incoming / "fresh.txt"
    fresh.write_text("brand new content")
    dup1 = incoming / "dup1.txt"
    dup1.write_text("same bytes")
    dup2 = incoming / "dup2.txt"
    dup2.write_text("same bytes")   # identical to dup1

    (v / ".watchdog" / "registry" / "documents.json").write_text(
        json.dumps({sha256_file(ingested): {"filename": "ingested.txt"}}))
    _queue_record(v, queued)

    kept = _filter_already_seen([ingested, queued, fresh, dup1, dup2], v, incoming, queue)

    assert {f.name for f in kept} == {"fresh.txt", "dup1.txt"}        # first occurrence survives
    assert {p.name for p in (incoming / "skipped").glob("*")} == {
        "ingested.txt", "queued.txt", "dup2.txt"}
    # Kept files stay put in incoming; skipped ones are moved out.
    assert fresh.exists() and dup1.exists()
    assert not ingested.exists() and not queued.exists() and not dup2.exists()


def test_filter_keeps_everything_when_nothing_seen(tmp_path):
    v = _vault(tmp_path)
    incoming = v / "incoming"
    queue = v / ".watchdog" / "queue"
    a = incoming / "a.txt"
    a.write_text("one")
    b = incoming / "b.txt"
    b.write_text("two")

    kept = _filter_already_seen([a, b], v, incoming, queue)
    assert {f.name for f in kept} == {"a.txt", "b.txt"}
    assert not (incoming / "skipped").exists()


# ── what one reading set aside (D450) ─────────────────────────────────────────

def _read_with(monkeypatch, results):
    from watchdog.pipeline import preprocess_batch as ppb
    monkeypatch.setattr(ppb, "preprocess_one", lambda path, **kw: dict(results[path.name]))
    monkeypatch.setattr(ppb, "add_harvest", lambda result, **kw: None)


def test_chew_returns_only_what_this_reading_set_aside(tmp_path, monkeypatch):
    """A duplicate set aside by an earlier run is not reported again by the next one."""
    from watchdog.ops import ingest
    v = _vault(tmp_path)
    incoming = v / "incoming"
    monkeypatch.setattr(ingest, "require_vault", lambda vault: None)
    known = incoming / "copy.txt"
    known.write_text("already in the vault")
    (v / ".watchdog" / "registry" / "documents.json").write_text(
        json.dumps({sha256_file(known): {"filename": "original.txt"}}))
    (incoming / "locked.pdf").write_bytes(b"locked")
    (incoming / "blank.pdf").write_bytes(b"blank")
    _read_with(monkeypatch, {"locked.pdf": {"error": "password"},
                             "blank.pdf": {"sha256": "b" * 64, "char_count": 0, "pages": []}})

    first = ingest.chew(None, v)["set_aside"]
    assert sorted(first, key=lambda r: r["name"]) == [
        {"name": "blank.pdf", "reason": None, "failed": False},
        {"name": "copy.txt", "reason": "already ingested", "failed": False},
        {"name": "locked.pdf", "reason": "password", "failed": True}]

    assert ingest.chew(None, v)["set_aside"] == []
    assert (incoming / "skipped" / "copy.txt").is_file()   # kept until the reporter removes it


def test_the_same_duplicate_added_again_is_reported_and_kept_once(tmp_path):
    v = _vault(tmp_path)
    incoming, queue = v / "incoming", v / ".watchdog" / "queue"
    for _ in range(2):
        f = incoming / "copy.txt"
        f.write_text("same")
        _queue_record(v, f)
        aside = []
        assert _filter_already_seen([f], v, incoming, queue, aside) == []
        assert aside == [{"name": "copy.txt", "reason": "already queued", "failed": False}]
    assert [p.name for p in (incoming / "skipped").iterdir()] == ["copy.txt"]


def test_a_set_aside_file_keeps_its_sidecar_and_never_replaces_a_different_file(tmp_path):
    v = _vault(tmp_path)
    incoming, queue = v / "incoming", v / ".watchdog" / "queue"
    (incoming / "skipped").mkdir()
    (incoming / "skipped" / "scan.txt").write_text("an earlier, different file")
    f = incoming / "scan.txt"
    f.write_text("duplicate")
    (incoming / "scan.txt.yml").write_text("source: a court\n")
    _queue_record(v, f)
    aside = []
    _filter_already_seen([f], v, incoming, queue, aside)
    assert aside[0]["name"] == "scan-2.txt"
    assert (incoming / "skipped" / "scan.txt").read_text() == "an earlier, different file"
    assert (incoming / "skipped" / "scan-2.txt.yml").read_text() == "source: a court\n"
    assert not (incoming / "scan.txt.yml").exists()
