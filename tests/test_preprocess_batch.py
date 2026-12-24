"""Tests for preprocess_batch helpers (find_files + preprocess_one paths)."""

import io
import json
import subprocess
import sys

import pytest


from watchdog.pipeline.preprocess_batch import (
    find_files,
    preprocess_one,
    _count_pdf_pages,
    _adaptive_workers,
    _resolve_workers,
    _run_ingest_inner,
    run_ingest,
    _page_label,
    _prune_empty_dirs,
)
import watchdog.pipeline.preprocess_batch as ppb


# ── find_files ────────────────────────────────────────────────────────────────

def test_single_file_included(tmp_path):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    assert find_files([str(f)]) == [f]


def test_yml_sidecar_excluded(tmp_path):
    pdf = tmp_path / "doc.pdf"
    yml = tmp_path / "doc.pdf.yml"
    pdf.write_bytes(b"")
    yml.write_bytes(b"")
    result = find_files([str(tmp_path)])
    assert pdf in result
    assert yml not in result


def test_ds_store_excluded(tmp_path):
    f = tmp_path / ".DS_Store"
    f.write_bytes(b"")
    assert find_files([str(tmp_path)]) == []


def test_failed_subdir_excluded(tmp_path):
    tmp_path = tmp_path / "incoming"
    tmp_path.mkdir()
    ok = tmp_path / "ok.pdf"
    failed_dir = tmp_path / "failed"
    failed_dir.mkdir()
    bad = failed_dir / "bad.pdf"
    ok.write_bytes(b"")
    bad.write_bytes(b"")
    result = find_files([str(tmp_path)])
    assert ok in result
    assert bad not in result


def test_directory_recursion(tmp_path):
    sub = tmp_path / "subdir"
    sub.mkdir()
    f = sub / "nested.pdf"
    f.write_bytes(b"")
    result = find_files([str(tmp_path)])
    assert f in result


def test_output_in_sorted_order(tmp_path):
    for name in ["c.pdf", "a.pdf", "b.pdf"]:
        (tmp_path / name).write_bytes(b"")
    result = find_files([str(tmp_path)])
    names = [r.name for r in result]
    assert names == sorted(names)


def test_empty_directory_returns_empty(tmp_path):
    assert find_files([str(tmp_path)]) == []


def test_nonexistent_path_returns_empty(tmp_path):
    assert find_files([str(tmp_path / "nope.pdf")]) == []


def test_ingest_lock_excluded(tmp_path):
    lock = tmp_path / ".processing-lock"
    lock.write_bytes(b"")
    assert find_files([str(tmp_path)]) == []



# ── preprocess_one ────────────────────────────────────────────────────────────

class _FakePopen:
    """Minimal Popen mock: the process has already exited, its output waiting in the pipes."""
    def __init__(self, stdout="", stderr=""):
        self.stdout = io.StringIO(stdout)
        self.stderr = io.StringIO(stderr)
        self.cmd_seen = None

    def poll(self):
        return 0

    def kill(self): pass
    def wait(self): pass


class _FakePopenTimeout:
    """Popen mock for a process that never exits."""
    def __init__(self):
        self.stdout = io.StringIO("")
        self.stderr = io.StringIO("")

    def poll(self):
        return None

    def kill(self): pass
    def wait(self): pass


def _fake_popen_factory(stdout="", stderr="", captured=None):
    def fake_popen(cmd, **kw):
        p = _FakePopen(stdout, stderr)
        if captured is not None:
            captured["cmd"] = cmd
        return p
    return fake_popen


def test_preprocess_one_success(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    payload = {"filename": "doc.pdf", "pages": [{"page": 1, "markdown": "hello world"}]}
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        _fake_popen_factory(stdout=json.dumps(payload)))
    result = preprocess_one(f)
    assert result["filename"] == "doc.pdf"
    assert result["char_count"] == len("hello world")
    assert result["source_path"] == str(f)


def test_preprocess_one_empty_output_is_error(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        _fake_popen_factory(stdout="", stderr="something went wrong"))
    result = preprocess_one(f)
    assert "error" in result
    assert result["source_path"] == str(f)


def test_preprocess_one_timeout_is_error(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        lambda cmd, **kw: _FakePopenTimeout())
    result = preprocess_one(f, timeout=0)  # deadline=now, triggers on first poll
    assert "error" in result
    assert "timed out" in result["error"].lower()
    assert result["source_path"] == str(f)


def test_preprocess_one_char_count_sums_pages(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    payload = {
        "filename": "doc.pdf",
        "pages": [
            {"page": 1, "markdown": "abc"},
            {"page": 2, "markdown": "de"},
        ],
    }
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        _fake_popen_factory(stdout=json.dumps(payload)))
    result = preprocess_one(f)
    assert result["char_count"] == 5


def test_preprocess_one_passes_chunk_workers(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    payload = {"filename": "doc.pdf", "pages": []}
    captured = {}
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        _fake_popen_factory(stdout=json.dumps(payload), captured=captured))
    preprocess_one(f, chunk_workers=6)
    assert "--chunk-workers" in captured["cmd"]
    assert "6" in captured["cmd"]


def test_preprocess_one_omits_chunk_workers_when_none(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    payload = {"filename": "doc.pdf", "pages": []}
    captured = {}
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        _fake_popen_factory(stdout=json.dumps(payload), captured=captured))
    preprocess_one(f)
    assert "--chunk-workers" not in captured["cmd"]


# ── _count_pdf_pages ──────────────────────────────────────────────────────────

def test_count_pdf_pages_non_pdf_returns_one(tmp_path):
    f = tmp_path / "doc.txt"
    f.write_text("hello")
    assert _count_pdf_pages(f) == 1


def test_count_pdf_pages_reads_qpdf_output(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")

    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, stdout="42\n", stderr="")

    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.run", fake_run)
    assert _count_pdf_pages(f) == 42


def test_count_pdf_pages_qpdf_failure_returns_one(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")

    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="error")

    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.run", fake_run)
    assert _count_pdf_pages(f) == 1


# ── _adaptive_workers ─────────────────────────────────────────────────────────

def test_adaptive_workers_short_docs_favor_preprocess(tmp_path, monkeypatch):
    files = [tmp_path / f"doc{i}.pdf" for i in range(5)]
    for f in files:
        f.write_bytes(b"")
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch._count_pdf_pages", lambda p: 1)
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch._perf_cpu_count", lambda: 10)

    pre, chunk, counts = _adaptive_workers(files)
    assert pre >= chunk
    assert set(counts.keys()) == set(files)


def test_adaptive_workers_long_docs_favor_chunk(tmp_path, monkeypatch):
    files = [tmp_path / "big.pdf"]
    files[0].write_bytes(b"")
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch._count_pdf_pages", lambda p: 200)
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch._perf_cpu_count", lambda: 10)

    pre, chunk, counts = _adaptive_workers(files)
    assert chunk >= pre


# ── _resolve_workers ──────────────────────────────────────────────────────────

def test_resolve_workers_auto_uses_adaptive(tmp_path, monkeypatch):
    files = [tmp_path / "a.pdf", tmp_path / "b.pdf"]
    for f in files:
        f.write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))  # no config.json → both default to "auto"
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch._count_pdf_pages", lambda p: 1)
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch._perf_cpu_count", lambda: 10)

    _, _, adaptive, counts = _resolve_workers(files, explicit_pre=None)
    assert adaptive is True
    assert counts is not None


def test_resolve_workers_config_int_overrides_adaptive(tmp_path, monkeypatch):
    files = [tmp_path / f"doc{i}.pdf" for i in range(3)]
    for f in files:
        f.write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".watchdog").mkdir()
    (tmp_path / ".watchdog" / "config.json").write_text(
        json.dumps({"chew_workers": 2, "chunk_workers": 3})
    )

    pre, chunk, adaptive, counts = _resolve_workers(files, explicit_pre=None)
    assert pre == 2
    assert chunk == 3
    assert adaptive is False
    assert counts is None


def test_resolve_workers_explicit_pre_overrides_config(tmp_path, monkeypatch):
    files = [tmp_path / f"doc{i}.pdf" for i in range(10)]
    for f in files:
        f.write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".watchdog").mkdir()
    (tmp_path / ".watchdog" / "config.json").write_text(
        json.dumps({"chew_workers": 2, "chunk_workers": 3})
    )

    pre, chunk, *_ = _resolve_workers(files, explicit_pre=7)
    assert pre == 7
    assert chunk == 3  # chunk still from config


def test_resolve_workers_explicit_chunk_overrides_config(tmp_path, monkeypatch):
    files = [tmp_path / f"doc{i}.pdf" for i in range(4)]
    for f in files:
        f.write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".watchdog").mkdir()
    (tmp_path / ".watchdog" / "config.json").write_text(
        json.dumps({"chew_workers": 2, "chunk_workers": 3})
    )

    pre, chunk, *_ = _resolve_workers(files, explicit_pre=None, explicit_chunk=8)
    assert pre == 2   # from config
    assert chunk == 8  # from explicit flag


@pytest.mark.parametrize("bad_value", [0, -1])
def test_resolve_workers_rejects_non_positive_explicit_pre(tmp_path, monkeypatch, bad_value):
    # A worker count of -1 (or 0) must fail with a clean error, not ThreadPoolExecutor's raw
    # "max_workers must be greater than 0" ValueError (#636).
    files = [tmp_path / "a.pdf"]
    files[0].write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(SystemExit, match="pre-processing worker count"):
        _resolve_workers(files, explicit_pre=bad_value)


@pytest.mark.parametrize("bad_value", [0, -1])
def test_resolve_workers_rejects_non_positive_explicit_chunk(tmp_path, monkeypatch, bad_value):
    # A chunk worker count of -1 (or 0) must fail with a clean error, not a raw ValueError (#636).
    files = [tmp_path / "a.pdf"]
    files[0].write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(SystemExit, match="chunk worker count"):
        _resolve_workers(files, explicit_pre=None, explicit_chunk=bad_value)


def test_resolve_workers_caps_pre_to_file_count(tmp_path, monkeypatch):
    files = [tmp_path / "only.pdf"]
    files[0].write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".watchdog").mkdir()
    (tmp_path / ".watchdog" / "config.json").write_text(
        json.dumps({"chew_workers": 8, "chunk_workers": 2})
    )

    pre, *_ = _resolve_workers(files, explicit_pre=None)
    assert pre == 1  # capped to len(files)


# ── chew mutual exclusion (#257) ──────────────────────────────────────────────

def test_chew_refuses_when_a_fresh_chew_lock_exists(tmp_path):
    """Two chews on one vault (e.g. `watchdog watch` + a manual `watchdog chew`) previously both
    ran, racing staging renames. A fresh .preprocessing-lock now makes the second refuse."""
    import time
    vault = tmp_path / "vault"
    (vault / ".watchdog").mkdir(parents=True)
    (vault / "incoming").mkdir()
    lock = vault / ".watchdog" / ".preprocessing-lock"
    fresh = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    lock.write_text(f"started_at: {fresh}\npid: 999\n")

    with pytest.raises(SystemExit) as exc:
        run_ingest(vault)
    assert "already being added" in str(exc.value)
    assert lock.read_text().startswith(f"started_at: {fresh}")   # incumbent untouched



def test_resolve_workers_returns_page_counts_when_adaptive(tmp_path, monkeypatch):
    files = [tmp_path / f"doc{i}.pdf" for i in range(3)]
    for f in files:
        f.write_bytes(b"")
    monkeypatch.setenv("HOME", str(tmp_path))
    call_counts = {f: i + 1 for i, f in enumerate(files)}
    monkeypatch.setattr(
        "watchdog.pipeline.preprocess_batch._count_pdf_pages",
        lambda p: call_counts[p],
    )
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch._perf_cpu_count", lambda: 10)

    _, _, _, counts = _resolve_workers(files, explicit_pre=None)
    assert counts == call_counts


# ── _prune_empty_dirs ─────────────────────────────────────────────────────────

def test_prune_empty_dirs_removes_empty_subdir(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    _prune_empty_dirs(tmp_path)
    assert not sub.exists()


def test_prune_empty_dirs_removes_dir_with_only_ds_store(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / ".DS_Store").write_bytes(b"")
    _prune_empty_dirs(tmp_path)
    assert not sub.exists()


def test_prune_empty_dirs_keeps_dir_with_real_file(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "doc.pdf").write_bytes(b"")
    _prune_empty_dirs(tmp_path)
    assert sub.exists()


# ── _page_label ───────────────────────────────────────────────────────────────

def test_page_label_pdf_plural(tmp_path):
    assert _page_label(tmp_path / "doc.pdf", 3) == "3 pages"

def test_page_label_pdf_singular(tmp_path):
    assert _page_label(tmp_path / "doc.pdf", 1) == "1 page"

def test_page_label_xlsx_sheets(tmp_path):
    assert _page_label(tmp_path / "data.xlsx", 4) == "4 sheets"

def test_page_label_xlsx_singular(tmp_path):
    assert _page_label(tmp_path / "data.xlsx", 1) == "1 sheet"

def test_page_label_image_omitted(tmp_path):
    assert _page_label(tmp_path / "scan.jpg", 1) == ""

def test_page_label_txt_omitted(tmp_path):
    assert _page_label(tmp_path / "notes.txt", 5) == ""

def test_page_label_zero_omitted(tmp_path):
    assert _page_label(tmp_path / "doc.pdf", 0) == ""

def test_page_label_case_insensitive(tmp_path):
    assert _page_label(tmp_path / "DOC.PDF", 2) == "2 pages"


# ── _run_ingest_inner skipping ─────────────────────────────────────────────────

def _make_vault(tmp_path):
    vault    = tmp_path / "vault"
    incoming = vault / "incoming"
    queue    = vault / ".watchdog" / "queue"
    staging  = vault / ".watchdog" / "staging"
    incoming.mkdir(parents=True)
    queue.mkdir(parents=True)
    staging.mkdir(parents=True)
    return vault, incoming, queue, staging


def test_empty_doc_moves_to_skipped(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "photo.jpg"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "abc123", "pages": [], "char_count": 0, "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    assert (incoming / "skipped" / "photo.jpg").exists()
    assert not f.exists()
    assert list(queue.glob("*.json")) == []


def test_a_long_pdf_is_given_time_for_its_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(ppb, "pdf_page_count", lambda path: {"long.pdf": 398, "short.pdf": 12}[path.name])
    assert ppb.file_timeout(tmp_path / "long.pdf") == 398 * ppb.PAGE_TIMEOUT
    assert ppb.file_timeout(tmp_path / "short.pdf") == ppb.DEFAULT_FILE_TIMEOUT
    assert ppb.file_timeout(tmp_path / "notes.docx") == ppb.DEFAULT_FILE_TIMEOUT

    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "long.pdf"
    f.write_bytes(b"")
    given = []
    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, timeout, **kw: given.append(timeout) or {
        "sha256": "abc123", "pages": [], "char_count": 0, "source_path": str(path)
    })
    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])
    assert given == [398 * ppb.PAGE_TIMEOUT]


def test_empty_doc_not_written_to_queue(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "scan.png"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "deadbeef", "pages": [], "char_count": 0, "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    assert not (queue / "deadbeef.json").exists()


def test_nonempty_doc_still_queued(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "aabbcc", "pages": [{"markdown": "hello"}], "char_count": 5,
        "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    assert (queue / "aabbcc.json").exists()
    assert not (incoming / "skipped").exists()


def test_summary_includes_skipped_count(tmp_path, monkeypatch, capsys):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "image.jpg"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "abc", "pages": [], "char_count": 0, "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    out = capsys.readouterr().out
    assert "skipped" in out


def test_garbled_doc_shows_annotation(tmp_path, monkeypatch, capsys):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "scan.pdf"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "gg99", "pages": [{"markdown": "hello"}], "char_count": 5,
        "page_count": 1, "source_path": str(path),
        "metadata": {"garbled_detected": True},
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    out = capsys.readouterr().out
    assert "garbled" in out
    assert (queue / "gg99.json").exists()  # still queued


def test_page_scoped_ocr_row_names_the_page_count(tmp_path, monkeypatch, capsys):
    """When only some pages were OCR'd (#605), the row must say so — a bare
    "garbled OCR" reads as though all 202 pages were re-read off page images."""
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "filing.pdf"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "pp01", "pages": [{"markdown": "hello"}], "char_count": 5,
        "page_count": 202, "source_path": str(path),
        "metadata": {"garbled_detected": True, "ocr_used": True, "ocr_pages": [101, 102]},
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    out = capsys.readouterr().out
    assert "2 of 202 pages" in out


def test_ocr_row_without_garble_reports_scope_not_garble(tmp_path, monkeypatch, capsys):
    """Scanned inserts with no text layer are OCR'd but aren't garbled — the row
    must not accuse the document of a broken text layer it never had."""
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "pp02", "pages": [{"markdown": "hello"}], "char_count": 5,
        "page_count": 34, "source_path": str(path),
        "metadata": {"garbled_detected": False, "ocr_used": True,
                     "ocr_pages": [25, 26, 27, 28, 29, 30, 31]},
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    out = capsys.readouterr().out
    assert "OCR on 7 of 34 pages" in out
    assert "garbled" not in out


def test_garbled_doc_still_queued(tmp_path, monkeypatch, capsys):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "scan.pdf"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "gg00", "pages": [{"markdown": "hello"}], "char_count": 5,
        "page_count": 2, "source_path": str(path),
        "metadata": {"garbled_detected": True},
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    assert (queue / "gg00.json").exists()
    assert not (incoming / "skipped").exists()
    assert not (incoming / "failed").exists()


# ── sidecar handling (D121) ─────────────────────────────────────────────────────

def test_sidecar_filtered_and_embedded_in_queue_json(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")
    (incoming / "report.pdf.yml").write_text(
        "source: https://sedar.com/x\nobtained: 2026-06-05\n", encoding="utf-8")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "aabbcc", "pages": [{"markdown": "hello"}], "char_count": 5,
        "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    entry = json.loads((queue / "aabbcc.json").read_text())
    assert "source: https://sedar.com/x" in entry["sidecar"]
    assert not (incoming / "report.pdf.yml").exists()


def test_sidecar_absent_leaves_queue_field_none(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "aabbcc", "pages": [{"markdown": "hello"}], "char_count": 5,
        "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    entry = json.loads((queue / "aabbcc.json").read_text())
    assert entry["sidecar"] is None


def test_sidecar_unknown_field_dropped_and_warned(tmp_path, monkeypatch, capsys):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")
    (incoming / "report.pdf.yml").write_text(
        "source: https://sedar.com/x\nweird_field: nope\n", encoding="utf-8")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "aabbcc", "pages": [{"markdown": "hello"}], "char_count": 5,
        "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    entry = json.loads((queue / "aabbcc.json").read_text())
    assert "weird_field" not in entry["sidecar"]
    assert "source: https://sedar.com/x" in entry["sidecar"]
    assert "weird_field" in capsys.readouterr().out


def test_sidecar_moved_to_failed_alongside_source(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "broken.pdf"
    f.write_bytes(b"")
    (incoming / "broken.pdf.yml").write_text("source: https://x\n", encoding="utf-8")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "error": "boom", "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    assert (incoming / "failed" / "broken.pdf.yml").exists()
    assert not (incoming / "broken.pdf.yml").exists()


def test_sidecar_moved_to_skipped_alongside_source(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "blank.jpg"
    f.write_bytes(b"")
    (incoming / "blank.jpg.yml").write_text("source: https://x\n", encoding="utf-8")

    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "deadbeef", "pages": [], "char_count": 0, "source_path": str(path)
    })

    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])

    assert (incoming / "skipped" / "blank.jpg.yml").exists()
    assert not (incoming / "blank.jpg.yml").exists()


# ── near-dup within one chew and against the queue (#696) ──────────────────────

_FILING = ("The applicant Acme Holdings Inc filed a notice of motion in the Superior Court of "
           "Justice seeking an order approving the sale of the Front Street property to the "
           "purchaser for the sum of four million dollars, with the monitor consenting and the "
           "secured creditors served on the fourteenth day of March.")


def _empty_vault(tmp_path):
    vault = tmp_path / "vault"
    (vault / ".watchdog" / "registry").mkdir(parents=True)
    (vault / ".watchdog" / "queue").mkdir(parents=True)
    return vault


def test_near_dup_flags_a_match_earlier_in_the_same_chew(tmp_path):
    from watchdog.pipeline.preprocess_batch import NearDupIndex, _compute_near_dup
    vault = _empty_vault(tmp_path)
    index = NearDupIndex.from_vault(vault)
    first = _compute_near_dup({"sha256": "a", "filename": "a.pdf",
                               "pages": [{"markdown": _FILING}]}, vault, index=index)
    assert first["near_duplicates"] == []
    second = _compute_near_dup({"sha256": "b", "filename": "b.pdf",
                                "pages": [{"markdown": _FILING + " Filed."}]}, vault, index=index)
    assert [m["sha256"] for m in second["near_duplicates"]] == ["a"]
    assert second["near_duplicates"][0]["filename"] == "a.pdf"


def test_near_dup_flags_a_match_still_in_the_queue(tmp_path):
    """A document chewed earlier but not yet ingested sits only in the queue; a later chew must
    still compare against it."""
    from watchdog.pipeline.near_dup import shingles_from_text, minhash
    from watchdog.pipeline.preprocess_batch import _compute_near_dup
    vault = _empty_vault(tmp_path)
    (vault / ".watchdog" / "queue" / "q1.json").write_text(json.dumps({
        "filename": "queued.pdf",
        "near_dup": {"candidate_minhash": minhash(shingles_from_text(_FILING))}}))
    out = _compute_near_dup({"sha256": "new", "pages": [{"markdown": _FILING}]}, vault)
    assert [m["sha256"] for m in out["near_duplicates"]] == ["q1"]


def test_chew_flags_near_duplicates_dropped_together(tmp_path, monkeypatch):
    """End to end: two near-identical filings dropped into one `incoming/` — the later-staged one
    names the earlier as its near-duplicate in its queue file."""
    from watchdog.pipeline import preprocess_batch as ppb
    monkeypatch.setenv("HOME", str(tmp_path))
    vault = _empty_vault(tmp_path)
    incoming = vault / "incoming"
    incoming.mkdir()
    for name in ("a.pdf", "b.pdf"):
        (incoming / name).write_bytes(name.encode())
    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": ppb.sha256_file(path), "filename": path.name,
        "pages": [{"page": 1, "markdown": _FILING + (" Filed." if path.name == "b.pdf" else "")}],
        "page_count": 1, "char_count": len(_FILING), "source_path": str(path),
    })
    ppb.run_ingest(vault, workers=1)
    queued = {json.loads(q.read_text())["filename"]: json.loads(q.read_text())["near_dup"]
              for q in (vault / ".watchdog" / "queue").glob("*.json")}
    flagged = [name for name, nd in queued.items() if nd["near_duplicates"]]
    assert len(queued) == 2 and len(flagged) == 1
    other = ({"a.pdf", "b.pdf"} - set(flagged)).pop()
    assert queued[flagged[0]]["near_duplicates"][0]["filename"] == other


def test_near_dup_index_scores_the_share_of_matching_slots_past_its_initial_capacity(tmp_path):
    import random
    from watchdog.pipeline.near_dup import NUM_HASHES

    def minhash_similarity(a, b):      # the definition the vectorized index must reproduce
        return sum(x == y for x, y in zip(a, b)) / len(a)
    from watchdog.pipeline.preprocess_batch import NearDupIndex
    rng = random.Random(696)
    base = [rng.randrange(1000) for _ in range(NUM_HASHES)]
    index, sigs = NearDupIndex(), {}
    for i in range(200):   # past the 64-row initial allocation
        sig = [v if rng.random() < i / 200 else rng.randrange(1000) for v in base]
        sigs[f"s{i}"] = sig
        index.add(f"s{i}", f"{i}.pdf", sig)
    got = {m["sha256"]: m["similarity"] for m in index.matches(base, 0.5)}
    want = {sha: round(minhash_similarity(base, sig), 4) for sha, sig in sigs.items()
            if minhash_similarity(base, sig) >= 0.5}
    assert got == want and got


# ── progress lines (#158) ───────────────────────────────────────────────────────

def test_a_run_prints_one_line_per_finished_file(tmp_path, monkeypatch, capsys):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "report.pdf"
    f.write_bytes(b"")
    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": "feed01", "pages": [{"markdown": "hi"}], "char_count": 2,
        "page_count": 1, "source_path": str(path),
    })
    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])
    out = capsys.readouterr().out
    assert "report.pdf" in out and "\x1b[" not in out
    assert (queue / "feed01.json").exists()


def test_skipped_subdir_excluded_from_find_files(tmp_path):
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "skipped").mkdir()
    (incoming / "skipped" / "photo.jpg").write_bytes(b"")
    (incoming / "doc.pdf").write_bytes(b"")
    result = find_files([str(incoming)])
    names = [f.name for f in result]
    assert "doc.pdf" in names
    assert "photo.jpg" not in names


def test_failed_and_skipped_excluded_only_directly_under_incoming(tmp_path):
    # A folder of the user's own that happens to be called "failed" is still read (D266); only
    # incoming/failed and incoming/skipped are set aside. Chewing the set-aside folder itself
    # explicitly (to retry its files) still works.
    incoming = tmp_path / "incoming"
    for sub in ("failed", "skipped", "mine/failed"):
        (incoming / sub).mkdir(parents=True)
        (incoming / sub / "x.pdf").write_bytes(b"")
    (incoming / "ok.pdf").write_bytes(b"")
    names = sorted(f.relative_to(incoming).as_posix() for f in find_files([incoming]))
    assert names == ["mine/failed/x.pdf", "ok.pdf"]
    assert [f.name for f in find_files([incoming / "failed"])] == ["x.pdf"]


# ── why a file could not be read ──────────────────────────────────────────────

def test_a_failed_file_keeps_its_full_reason(tmp_path, monkeypatch):
    from watchdog.pipeline import preprocess_batch
    vault = tmp_path / "v"
    (vault / ".watchdog").mkdir(parents=True)
    (vault / "incoming").mkdir()
    (vault / "incoming" / "locked.pdf").write_bytes(b"%PDF-1.4")
    reason = "Docling conversion failed: " + "x" * 200   # longer than the run log once showed
    monkeypatch.setattr(preprocess_batch, "preprocess_one", lambda path, **kw: {"error": reason})
    preprocess_batch.run_ingest(vault, workers=1)
    assert (vault / "incoming" / "failed" / "locked.pdf").is_file()
    assert preprocess_batch.read_unreadable(vault)["locked.pdf"]["reason"] == reason


def test_unreadable_reasons_forget_files_no_longer_in_failed(tmp_path):
    from watchdog.pipeline.preprocess_batch import read_unreadable, record_unreadable
    failed = tmp_path / "incoming" / "failed"
    failed.mkdir(parents=True)
    (failed / "a.pdf").write_bytes(b"x")
    (failed / "b.pdf").write_bytes(b"x")
    record_unreadable(tmp_path, "a.pdf", "first")
    record_unreadable(tmp_path, "b.pdf", "second")
    (failed / "a.pdf").rename(tmp_path / "incoming" / "a.pdf")   # moved back to retry
    assert {k: v["reason"] for k, v in read_unreadable(tmp_path).items()} == {"b.pdf": "second"}
    record_unreadable(tmp_path, "b.pdf", "third")
    stored = json.loads((tmp_path / ".watchdog" / "unreadable.json").read_text(encoding="utf-8"))
    assert {k: v["reason"] for k, v in stored.items()} == {"b.pdf": "third"}


# ── each document's language (D383) ─────────────────────────────────────────────

def test_sidecar_language_reaches_the_reader(tmp_path, monkeypatch):
    vault, incoming, queue, staging = _make_vault(tmp_path)
    f = incoming / "avis.pdf"
    f.write_bytes(b"")
    (incoming / "avis.pdf.yml").write_text("language: French\n", encoding="utf-8")
    seen = {}

    def fake_one(path, *a, **kw):
        seen["language"] = kw.get("language")
        return {"sha256": "aabbcc", "pages": [{"markdown": "bonjour"}], "char_count": 7,
                "source_path": str(path)}

    monkeypatch.setattr(ppb, "preprocess_one", fake_one)
    _run_ingest_inner(vault, incoming, queue, staging, workers=1, chunk_workers=None, files=[f])
    assert seen["language"] == "fr"
    assert "language: French" in json.loads((queue / "aabbcc.json").read_text())["sidecar"]


def test_preprocess_one_passes_the_language_on(monkeypatch, tmp_path):
    seen = {}

    class FakeProc:
        stdout = io.StringIO('{"pages": []}')
        stderr = io.StringIO("")
        def poll(self):
            return 0

    def fake_popen(cmd, **kw):
        seen["cmd"] = cmd
        return FakeProc()

    monkeypatch.setattr(ppb.subprocess, "Popen", fake_popen)
    preprocess_one(tmp_path / "a.pdf", language="fr")
    assert seen["cmd"][-2:] == ["--language", "fr"]


def test_ocr_note_says_what_was_read_in_another_language():
    meta = {"ocr_pages": [2], "language": {"reread": {"fr": [2]}}}
    assert ppb._ocr_note({"page_count": 3, "metadata": meta}, False) == "OCR on 1 of 3 pages  ·  read in French"
    assert ppb._ocr_note({"metadata": {"language": {"ask": {"fr": [1]}}}}, False) == "partly in another language"


def _queued(vault, sha, source, ask):
    q = vault / ".watchdog" / "queue"
    q.mkdir(parents=True, exist_ok=True)
    (q / f"{sha}.json").write_text(json.dumps({
        "filename": "mixed.pdf", "sha256": sha, "source_path": str(source), "page_count": 2,
        "pages": [{"page": 1, "markdown": "English"}, {"page": 2, "markdown": "Francais mal lu"}],
        "metadata": {"ocr_used": True, "ocr_engine": "ocrmac",
                     "language": {"code": "en", "mixed": True, "ask": ask}}}))


def test_language_questions_lists_queued_documents_with_pages_to_ask_about(tmp_path):
    _queued(tmp_path, "a" * 64, tmp_path / "x.pdf", {"fr": [2]})
    _queued(tmp_path, "b" * 64, tmp_path / "y.pdf", {})
    assert ppb.language_questions(tmp_path) == [
        {"sha": "a" * 64, "filename": "mixed.pdf", "pages": {"fr": [2]}}]
    assert ppb.language_questions(tmp_path, ["b" * 64]) == []


def test_reread_queued_rewrites_the_queue_descriptor(tmp_path, monkeypatch):
    from watchdog.pipeline import preprocess, text_positions
    source = tmp_path / "mixed.pdf"
    source.write_bytes(b"%PDF")
    sha = "a" * 64
    _queued(tmp_path, sha, source, {"fr": [2]})
    text_positions.write(tmp_path, sha, {"engine": "ocrmac", "pages": {"1": {"width": 1, "height": 1, "lines": []}}})
    calls = []

    def fake_reread(path, result, by_lang):
        calls.append((path, by_lang))
        assert set(result["text_positions"]["pages"]) == {"1"}     # the stored boxes are merged into
        result["pages"][1]["markdown"] = "Français bien lu"
        result["text_positions"]["pages"]["2"] = {"width": 1, "height": 1, "lines": []}
        return {"reread": {"fr": [2]}, "notes": []}

    monkeypatch.setattr(preprocess, "reread", fake_reread)
    monkeypatch.setattr(ppb, "add_harvest", lambda result, on_start=None: result.__setitem__("harvest", {"ok": 1}))
    monkeypatch.setattr(ppb, "_compute_near_dup", lambda result, vault, index=None: {"near_duplicates": []})
    done = ppb.reread_queued(tmp_path, [sha])
    assert calls == [(source, {"fr": [2]})]
    assert done == [{"sha": sha, "filename": "mixed.pdf", "reread": {"fr": [2]}}]
    entry = json.loads((tmp_path / ".watchdog" / "queue" / f"{sha}.json").read_text())
    assert entry["pages"][1]["markdown"] == "Français bien lu"
    assert entry["metadata"]["language"]["reread"] == {"fr": [2]} and "ask" not in entry["metadata"]["language"]
    assert entry["harvest"] == {"ok": 1} and "text_positions" not in entry
    assert text_positions.available_pages(tmp_path, sha) == [1, 2]
    assert ppb.language_questions(tmp_path) == []
    assert not (tmp_path / ".watchdog" / ".preprocessing-lock").exists()


def test_reread_queued_without_the_original_keeps_the_first_reading(tmp_path, monkeypatch):
    from watchdog.pipeline import preprocess
    sha = "a" * 64
    _queued(tmp_path, sha, tmp_path / "gone.pdf", {"fr": [2]})
    monkeypatch.setattr(preprocess, "reread", lambda *a: pytest.fail("nothing to read"))
    assert ppb.reread_queued(tmp_path, [sha]) == []
    lang = json.loads((tmp_path / ".watchdog" / "queue" / f"{sha}.json").read_text())["metadata"]["language"]
    assert "ask" not in lang and "no longer there" in lang["notes"][0]


def test_write_json_atomic_replaces_whole_and_leaves_no_partial_file(tmp_path, monkeypatch):
    """A queue descriptor is written through a temporary file and renamed into place, so a write
    that fails partway leaves the earlier file (or none), never a cut-off one a later step would
    fail to parse."""
    from watchdog.pipeline import json_io
    target = tmp_path / "abc.json"
    json_io.write_json_atomic(target, {"filename": "résumé.pdf", "pages": []})
    assert json.loads(target.read_text(encoding="utf-8"))["filename"] == "résumé.pdf"
    assert [p.name for p in tmp_path.iterdir()] == ["abc.json"]      # no temporary file left

    def boom(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(json_io.os, "replace", boom)
    with pytest.raises(OSError):
        json_io.write_json_atomic(target, {"filename": "new.pdf"})
    assert json.loads(target.read_text(encoding="utf-8"))["filename"] == "résumé.pdf"
    # The temporary name never matches the `*.json` every queue reader globs for.
    assert not any(p.name != "abc.json" and p.suffix == ".json" for p in tmp_path.iterdir())


# ── Step timings ──────────────────────────────────────────────────────────────

def test_preprocess_one_adds_startup_from_the_child_total(tmp_path, monkeypatch):
    """The time before the child's own clock starts (Python, imports) is the file's elapsed
    time less the total the child reported."""
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    payload = {"pages": [{"page": 1, "markdown": "x"}], "timings": {"convert": 1.0, "total": 0.0}}
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        _fake_popen_factory(stdout=json.dumps(payload)))
    result = preprocess_one(f)
    assert result["timings"]["startup"] == pytest.approx(result["elapsed_s"], abs=0.05)


def test_preprocess_one_without_timings_adds_none(tmp_path, monkeypatch):
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"")
    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        _fake_popen_factory(stdout=json.dumps({"pages": []})))
    assert "timings" not in preprocess_one(f)


def test_timing_summary_sums_steps_over_files_in_order():
    results = [
        {"timings": {"startup": 2.0, "models": 30.0, "convert": 50.0, "docling_layout": 40.0,
                     "docling_table_structure": 5.0, "docling_page_assemble": 1.0,
                     "names": 20.0, "total": 90.0}},
        {"timings": {"startup": 3.0, "models": 40.0, "convert": 25.0, "docling_layout": 20.0,
                     "names": 50.0, "total": 70.0}},
        {"error": "broken", "timings": {"models": 999.0}},
        {"pages": []},
    ]
    summary = ppb.timing_summary(results)
    assert summary.splitlines()[1] == (
        "  starting a process 5s  ·  loading models 1m 10s  ·  converting 1m 15s "
        "(layout 1m 00s, tables 5s, other Docling steps 1s)  ·  finding names (GLiNER) 1m 10s")


def test_timing_summary_is_none_without_timings():
    assert ppb.timing_summary([{"pages": []}, {"error": "x"}]) is None


def test_duration_formats_hours():
    assert ppb._duration(3 * 3600 + 5 * 60 + 9) == "3h 05m"


# ── Pre-processing workers (D430) ─────────────────────────────────────────────

def _text_file(tmp_path, name, text="Plain words on a page."):
    f = tmp_path / name
    f.write_text(text, encoding="utf-8")
    return f


def test_a_worker_reads_one_file_after_another(tmp_path):
    pool = ppb.WorkerPool(1)
    try:
        first = pool.convert(_text_file(tmp_path, "a.txt", "First file."))
        second = pool.convert(_text_file(tmp_path, "b.txt", "Second file."))
        pids = {w.proc.pid for w in pool._all}
    finally:
        pool.close()
    assert first["pages"][0]["markdown"].startswith("First file")
    assert second["pages"][0]["markdown"].startswith("Second file")
    assert first["source_path"].endswith("a.txt") and second["char_count"] > 0
    assert "total" in second["timings"] and "startup" in second["timings"]
    assert len(pids) == 1


def test_a_missing_file_is_an_error_and_the_worker_carries_on(tmp_path):
    pool = ppb.WorkerPool(1)
    try:
        missing = pool.convert(tmp_path / "gone.txt")
        after = pool.convert(_text_file(tmp_path, "here.txt"))
        assert len(pool._all) == 1
    finally:
        pool.close()
    assert "not found" in missing["error"].lower()
    assert "error" not in after


def test_a_worker_is_retired_after_its_quota(tmp_path):
    pool = ppb.WorkerPool(1, files_per_worker=2)
    try:
        pool.convert(_text_file(tmp_path, "1.txt"))
        first_pid = next(iter(pool._all)).proc.pid
        pool.convert(_text_file(tmp_path, "2.txt"))
        assert not pool._all                          # retired after two files
        pool.convert(_text_file(tmp_path, "3.txt"))
        assert next(iter(pool._all)).proc.pid != first_pid
    finally:
        pool.close()


def test_a_worker_that_dies_fails_only_its_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ppb._ChewWorker, "COMMAND", [
        sys.executable, "-c",
        "import sys; sys.stdin.readline(); sys.stderr.write('boom happened\\n'); sys.exit(3)"])
    pool = ppb.WorkerPool(1)
    try:
        result = pool.convert(_text_file(tmp_path, "a.txt"))
        assert not pool._all
    finally:
        pool.close()
    assert "stopped while reading the file" in result["error"]
    assert result["char_count"] == 0 and result["source_path"].endswith("a.txt")


def test_a_worker_that_hangs_is_killed_at_the_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(ppb._ChewWorker, "COMMAND", [
        sys.executable, "-c", "import sys, time; sys.stdin.readline(); time.sleep(60)"])
    pool = ppb.WorkerPool(1)
    try:
        result = pool.convert(_text_file(tmp_path, "a.txt"), timeout=0.5)
        assert not pool._all
    finally:
        pool.close(kill=True)
    assert result["error"] == "Timed out after 0.5s"


def test_preprocess_one_hands_the_file_to_the_workers_when_given(tmp_path, monkeypatch):
    seen = {}

    class Pool:
        def convert(self, path, **kw):
            seen.update(kw, path=path)
            return {"pages": []}

    monkeypatch.setattr("watchdog.pipeline.preprocess_batch.subprocess.Popen",
                        lambda *a, **k: pytest.fail("a process per file was started"))
    f = _text_file(tmp_path, "a.txt")
    preprocess_one(f, chunk_workers=3, language="fr", workers=Pool())
    assert seen["path"] == f and seen["chunk_workers"] == 3 and seen["language"] == "fr"


def test_chew_records_each_file_in_the_telemetry_store(tmp_path, monkeypatch):
    """D436: every file read gets a `reads` row, grouped by one chew id; telemetry off keeps none."""
    import sqlite3
    from watchdog import telemetry_db
    from watchdog.pipeline import preprocess_batch as ppb
    monkeypatch.setenv("HOME", str(tmp_path))
    vault = _empty_vault(tmp_path)
    incoming = vault / "incoming"
    incoming.mkdir()
    for name in ("a.pdf", "b.pdf"):
        (incoming / name).write_bytes(name.encode() * 10)
    monkeypatch.setattr(ppb, "preprocess_one", lambda path, *a, **kw: {
        "sha256": ppb.sha256_file(path), "filename": path.name,
        "pages": [{"page": 1, "markdown": f"Text of {path.name}"}], "page_count": 1,
        "char_count": 20, "source_path": str(path), "elapsed_s": 1.0,
        "timings": {"total": 0.9}, "metadata": {"docling_device": "cpu"},
    })
    ppb.run_ingest(vault, workers=1)
    conn = sqlite3.connect(telemetry_db.db_path())
    rows = conn.execute("SELECT filename, outcome, device, chew_id FROM reads ORDER BY filename").fetchall()
    conn.close()
    assert [(r[0], r[1], r[2]) for r in rows] == [("a.pdf", "ok", "cpu"), ("b.pdf", "ok", "cpu")]
    assert len({r[3] for r in rows}) == 1

    monkeypatch.setattr(telemetry_db, "enabled", lambda: False)
    (incoming / "c.pdf").write_bytes(b"c" * 10)
    ppb.run_ingest(vault, workers=1)
    conn = sqlite3.connect(telemetry_db.db_path())
    assert conn.execute("SELECT COUNT(*) FROM reads").fetchone()[0] == 2
    conn.close()


# ── Docling one file at a time on the Mac's GPU (D439) ────────────────────────

def _peak_reads(tmp_path, monkeypatch, on_gpu):
    import threading
    import time
    from watchdog.pipeline import preprocess_batch
    vault = tmp_path / "v"
    (vault / ".watchdog").mkdir(parents=True)
    (vault / "incoming").mkdir()
    for i in range(4):
        (vault / "incoming" / f"f{i}.pdf").write_bytes(b"%PDF-1.4 " + bytes([48 + i]))
    in_flight, peak, lock = [0], [0], threading.Lock()

    def fake(path, **kw):
        with lock:
            in_flight[0] += 1
            peak[0] = max(peak[0], in_flight[0])
        time.sleep(0.05)
        with lock:
            in_flight[0] -= 1
        return {"error": "unreadable"}
    monkeypatch.setattr(preprocess_batch, "preprocess_one", fake)
    monkeypatch.setattr(preprocess_batch, "_docling_on_gpu", lambda: on_gpu)
    preprocess_batch.run_ingest(vault, workers=3)
    return peak[0]


def test_files_are_read_side_by_side_on_the_cpu(tmp_path, monkeypatch):
    assert _peak_reads(tmp_path, monkeypatch, on_gpu=False) > 1


def test_docling_reads_one_file_at_a_time_on_the_gpu(tmp_path, monkeypatch):
    assert _peak_reads(tmp_path, monkeypatch, on_gpu=True) == 1
