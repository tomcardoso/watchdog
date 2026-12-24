"""An original is never left where nothing points at it (D501): stopped between reading and
recording, in an investigation moved or copied while documents wait, or beside a broken note."""

import errno
import json
import shutil
from pathlib import Path

import pytest

from watchdog.pipeline import originals, preprocess_batch as ppb, write_vault
from watchdog.pipeline.preprocess import sha256_file


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    for d in ("incoming", ".watchdog/queue", ".watchdog/registry"):
        (v / d).mkdir(parents=True)
    return v


@pytest.fixture(autouse=True)
def reader(monkeypatch):
    """Files read as their own text, without Docling or GLiNER."""
    def read(path, **kw):
        text = path.read_bytes().decode("utf-8", "replace")
        return {"sha256": sha256_file(path), "filename": path.name, "page_count": 1,
                "char_count": len(text), "pages": [{"page": 1, "markdown": text}],
                "metadata": {}, "source_path": str(path)}
    monkeypatch.setattr(ppb, "preprocess_one", read)
    monkeypatch.setattr(ppb, "add_harvest", lambda result, **kw: None)


def _drop(vault, name="order.txt", text="An order of the court"):
    f = vault / "incoming" / name
    f.write_text(text, encoding="utf-8")
    return f, sha256_file(f)


def _queued(vault, sha):
    return json.loads((vault / ".watchdog" / "queue" / f"{sha}.json").read_text(encoding="utf-8"))


def _extraction(vault, sha, name="order.txt", original=None):
    path = vault / ".watchdog" / "extracted" / f"{sha}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({
        "document": {"sha256": sha, "filename": name, "title": "Order", "page_count": 1,
                     "original_path": original or _queued(vault, sha)["source_path"]},
        "entities": [], "morgue_document_type": "order"}), encoding="utf-8")
    return path


def _saved_original(vault, sha):
    docs = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())
    return vault / docs[sha]["morgue_path"]


def test_the_record_names_the_original_relative_to_the_investigation(vault):
    f, sha = _drop(vault)
    ppb.run_ingest(vault, workers=1)
    assert _queued(vault, sha)["source_path"] == f".watchdog/staging/{sha}/order.txt"
    assert (vault / _queued(vault, sha)["source_path"]).is_file()
    assert not f.exists()


@pytest.mark.parametrize("at", ["_compute_near_dup", "write_json_atomic", "stage"])
def test_a_stop_at_any_point_leaves_nothing_hidden(vault, monkeypatch, at):
    f, sha = _drop(vault)
    (vault / "incoming" / "order.txt.yml").write_text("source: a court\n")

    def stop(*a, **kw):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(originals if at == "stage" else ppb, at, stop)
        ppb.run_ingest(vault, workers=1)
    assert f.exists()                                    # what the message says is true
    assert ppb.run_ingest(vault, workers=1) == []        # not taken for a duplicate
    assert not f.exists() and not (vault / "incoming" / "order.txt.yml").exists()
    assert originals.staged(vault, sha).name == "order.txt"
    assert "a court" in _queued(vault, sha)["sidecar"]


def test_a_full_disk_leaves_the_file_waiting(vault, monkeypatch):
    f, sha = _drop(vault)

    def full(*a):
        raise OSError(errno.ENOSPC, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(ppb, "write_json_atomic", full)
        with pytest.raises(OSError):
            ppb.run_ingest(vault, workers=1)
    assert f.exists() and originals.staged(vault, sha) is None


def test_one_file_that_cannot_be_recorded_does_not_stop_the_others(vault, monkeypatch, capsys):
    bad, _ = _drop(vault, "bad.txt", "one")
    _, good = _drop(vault, "good.txt", "two")
    real = ppb.write_json_atomic

    def write(path, data):
        if data["filename"] == "bad.txt":
            raise OSError(errno.EIO, "Input/output error")
        real(path, data)
    monkeypatch.setattr(ppb, "write_json_atomic", write)
    ppb.run_ingest(vault, workers=1)
    assert bad.exists() and _queued(vault, good)
    assert "1 left in incoming/" in capsys.readouterr().out


def test_a_document_saved_before_its_original_was_moved_still_gets_it(vault, monkeypatch):
    f, sha = _drop(vault)

    def refuse(*a):
        raise OSError("in use")
    with monkeypatch.context() as m:
        m.setattr(originals, "stage", refuse)
        ppb.run_ingest(vault, workers=1)
    assert f.exists()
    write_vault.run(_extraction(vault, sha), vault, quiet=True)
    assert _saved_original(vault, sha).read_text() == "An order of the court"
    assert not f.exists()


def test_an_original_left_by_an_earlier_version_returns_to_incoming(vault, capsys):
    f, sha = _drop(vault)
    hidden = vault / ".watchdog" / "staging" / sha
    hidden.mkdir(parents=True)
    f.rename(hidden / "order.txt")
    _drop(vault, "order.txt", "another file of that name")
    assert originals.stranded(vault)
    ppb.run_ingest(vault, workers=1)
    assert "order-2.txt" in capsys.readouterr().out
    assert _queued(vault, sha)["filename"] == "order-2.txt"
    assert originals.stranded(vault) == []


@pytest.mark.parametrize("record", ["queue", "queue/_failed", "queue/_kept", "extracted"])
def test_an_original_a_record_leads_to_is_left_alone(vault, record):
    hidden = vault / ".watchdog" / "staging" / ("a" * 64)
    hidden.mkdir(parents=True)
    (hidden / "x.txt").write_text("x")
    d = vault / ".watchdog" / record
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{'a' * 64}.json").write_text("{}")
    assert originals.recover(vault) == ([], [])
    assert (hidden / "x.txt").exists()


def _queued_by_an_earlier_version(vault):
    """A waiting document whose record holds the original's whole path, as 1.3.0 wrote it."""
    _, sha = _drop(vault)
    ppb.run_ingest(vault, workers=1)
    qf = vault / ".watchdog" / "queue" / f"{sha}.json"
    data = json.loads(qf.read_text())
    data["source_path"] = str(vault / data["source_path"])
    qf.write_text(json.dumps(data))
    return sha


def test_a_moved_investigation_still_finds_its_waiting_originals(vault, tmp_path):
    sha = _queued_by_an_earlier_version(vault)
    moved = tmp_path / "elsewhere"
    vault.rename(moved)
    write_vault.run(_extraction(moved, sha), moved, quiet=True)
    assert _saved_original(moved, sha).is_file()
    assert originals.staged(moved, sha) is None


def test_processing_a_copy_leaves_the_first_investigation_alone(vault, tmp_path):
    sha = _queued_by_an_earlier_version(vault)
    copy = tmp_path / "copy"
    shutil.copytree(vault, copy)
    write_vault.run(_extraction(copy, sha), copy, quiet=True)
    assert _saved_original(copy, sha).is_file()
    assert originals.staged(vault, sha) is not None


def test_a_path_outside_the_investigation_is_never_followed(vault, tmp_path):
    other = tmp_path / "other.txt"
    other.write_text("someone else's file")
    assert originals.locate(vault, "a" * 64, str(other), "other.txt") is None


def test_a_document_saved_without_its_original_gets_it_back(vault, tmp_path):
    """What 1.3.0 left after a move: a saved document, its original still in the hidden folder."""
    sha = _queued_by_an_earlier_version(vault)
    write_vault.run(_extraction(vault, sha), vault, quiet=True)
    (vault / ".watchdog" / "queue" / f"{sha}.json").unlink()
    filed = _saved_original(vault, sha)
    hidden = vault / ".watchdog" / "staging" / sha
    hidden.mkdir(parents=True, exist_ok=True)
    filed.rename(hidden / "order.txt")
    ppb.run_ingest(vault, workers=1)
    assert filed.is_file()

    filed.unlink()                                       # and by adding the file again
    f, _ = _drop(vault)
    assert ppb.run_ingest(vault, workers=1) == []
    assert filed.is_file() and not f.exists()


def test_a_missing_original_is_said(vault, capsys):
    sha = "b" * 64
    write_vault.run(_extraction(vault, sha, original=".watchdog/staging/x/order.txt"), vault, quiet=True)
    assert "is not in this investigation" in capsys.readouterr().err


# ── details files (.yml) ──────────────────────────────────────────────────────────

def test_a_note_in_the_windows_encoding_is_read(vault):
    _, sha = _drop(vault)
    _, other = _drop(vault, "b.txt", "two")
    (vault / "incoming" / "order.txt.yml").write_bytes("notes: Reçu de Jérôme\r\n".encode("cp1252"))
    ppb.run_ingest(vault, workers=1)
    assert "Reçu de Jérôme" in _queued(vault, sha)["sidecar"]
    assert _queued(vault, other)


@pytest.mark.parametrize("text", ["source: [unclosed", "obtained: 2026-02-30", "just words", "[" * 1500])
def test_a_broken_note_never_stops_a_file_and_is_kept(vault, capsys, text):
    _, sha = _drop(vault)
    side = vault / "incoming" / "order.txt.yml"
    side.write_text(text)
    ppb.run_ingest(vault, workers=1)
    assert _queued(vault, sha)["sidecar"] is None
    assert side.read_text() == text
    assert "could not be read as details" in capsys.readouterr().out


def test_details_and_research_read_a_note_in_another_encoding(vault):
    from watchdog.pipeline import details, research
    _drop(vault)
    (vault / "incoming" / "order.txt.yml").write_bytes(
        "source: https://example.org/Jérôme\n".encode("cp1252"))
    assert details.read_waiting(Path(vault), "incoming/order.txt")["source"].endswith("Jérôme")
    details.set_waiting(vault, "incoming/order.txt", {"notes": "reçu"})
    assert details.read_waiting(vault, "incoming/order.txt")["notes"] == "reçu"
    assert any("example.org" in u for u in research.seen_urls(vault))
