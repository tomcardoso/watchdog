"""
Watchdog batch preprocessor — run by the `chew` and `add` operations, not from Claude Code.

Chews all files in incoming/, writes per-file results to
.watchdog/queue/<sha256>.json, moves originals to .watchdog/staging/<sha256>/,
and prints a Claude Code handoff message when done.
"""

import collections
import errno
import json
import queue as _queue
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from pathlib import Path

from watchdog import progress
from watchdog.pipeline import harvest, originals, sidecar, text_positions, transcribe
from watchdog.pipeline.language import name as language_name
from watchdog.pipeline.json_io import _read_json_or, write_json_atomic
from watchdog.pipeline.preprocess import _perf_cpu_count, pdf_page_count, sha256_file
from watchdog import config as user_config
from watchdog.vault_paths import (INCOMING_NAME, SET_ASIDE_NAMES, incoming_dir, incoming_failed_dir,
                                  incoming_skipped_dir, unreadable_reasons)

DEFAULT_FILE_TIMEOUT = 600
# What a slow computer may need for one page: a page to be recognized takes 10 seconds or more on one.
PAGE_TIMEOUT = 20

# One recording transcribes at a time (see _chew in _run_ingest_inner).
_MEDIA_SLOT = threading.Semaphore(1)

class NearDupIndex:
    """Every MinHash signature a new document should be compared against, held as one matrix.

    Built once per chew (#696) from the committed documents (`documents.json`) *and* the documents
    already chewed but not yet ingested (the queue), then grown as this chew stages each document.
    `_compute_near_dup` used to re-read `documents.json` for every document and compare only
    against it, so near-duplicates landing in the same drop — common with court records, where one
    filing turns up in several productions — were never flagged, and each comparison was a Python
    loop over every prior signature. One vectorized comparison per document now covers all three
    populations; the similarity is the fraction of hash slots on which two signatures agree.
    """

    def __init__(self):
        import numpy as np
        self._np = np
        self._meta: list[dict] = []
        self._sigs = np.zeros((0, 0), dtype=np.uint64)
        self._n = 0

    @classmethod
    def from_vault(cls, vault: Path) -> "NearDupIndex":
        index = cls()
        documents_path = vault / ".watchdog" / "registry" / "documents.json"
        try:
            documents = json.loads(documents_path.read_text()) if documents_path.exists() else {}
        except (OSError, json.JSONDecodeError):
            documents = {}
        for sha, doc in documents.items():
            index.add(sha, doc.get("filename", ""), doc.get("minhash"), doc.get("document_note", ""))
        queue = vault / ".watchdog" / "queue"
        for qf in sorted(queue.glob("*.json")) if queue.exists() else []:
            if qf.stem in documents:
                continue
            try:
                q = json.loads(qf.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            index.add(qf.stem, q.get("filename", ""), (q.get("near_dup") or {}).get("candidate_minhash"))
        return index

    def add(self, sha: str, filename: str, sig: list[int] | None, document_note: str = "") -> None:
        if not sig:
            return
        np = self._np
        if self._n == 0 and self._sigs.shape[1] != len(sig):
            self._sigs = np.zeros((64, len(sig)), dtype=np.uint64)
        if len(sig) != self._sigs.shape[1]:
            return   # a signature from a different NUM_HASHES is never a match
        if self._n == len(self._sigs):
            grown = np.zeros((2 * len(self._sigs), self._sigs.shape[1]), dtype=np.uint64)
            grown[: self._n] = self._sigs
            self._sigs = grown
        self._sigs[self._n] = sig
        self._meta.append({"sha256": sha, "filename": filename, "document_note": document_note})
        self._n += 1

    def matches(self, sig: list[int], threshold: float) -> list[dict]:
        if not sig or self._n == 0 or len(sig) != self._sigs.shape[1]:
            return []
        np = self._np
        sims = (self._sigs[: self._n] == np.asarray(sig, dtype=np.uint64)).mean(axis=1)
        out = []
        for i in np.nonzero(sims >= threshold)[0]:
            meta = self._meta[i]
            out.append({**meta, "similarity": round(float(sims[i]), 4)})
        # Same key order as before: sha256, filename, similarity, document_note.
        return [{"sha256": m["sha256"], "filename": m["filename"], "similarity": m["similarity"],
                 "document_note": m["document_note"]} for m in out]


def _dup_threshold() -> float:
    return user_config.get("dup_threshold", 0.85)


def _compute_near_dup(result: dict, vault: Path, index: NearDupIndex | None = None) -> dict:
    """Compute near-duplicate check for a freshly chewed document. Never raises.

    `index` (#696) is the chew-wide `NearDupIndex`; without one, a fresh index is built from the
    vault — committed and queued documents — for this one call. The document is added to the
    index afterwards, so later documents in the same chew are compared against it."""
    try:
        from watchdog.pipeline.near_dup import shingles_from_text, minhash
        text = " ".join(p.get("markdown", "") for p in result.get("pages", []))
        if not text.strip():
            return {"near_duplicates": [], "top_similarity": 0.0, "candidate_minhash": []}
        if index is None:
            index = NearDupIndex.from_vault(vault)
        candidate_mh = minhash(shingles_from_text(text))
        matches = index.matches(candidate_mh, _dup_threshold())
        matches.sort(key=lambda x: x["similarity"], reverse=True)
        top = matches[0]["similarity"] if matches else 0.0
        sha = result.get("sha256", "")
        if sha:
            index.add(sha, result.get("filename", ""), candidate_mh)
        return {"near_duplicates": matches, "top_similarity": top, "candidate_minhash": candidate_mh}
    except Exception:
        return {"near_duplicates": [], "top_similarity": 0.0, "candidate_minhash": []}

_cancel_event = threading.Event()

SKIP_NAMES    = {".ds_store", ".ingest-lock", ".processing-lock", ".chew-lock",
                 ".preprocessing-lock", "thumbs.db", "desktop.ini"}
SKIP_SUFFIXES = {".yml"}
_OS_JUNK      = {".ds_store", "thumbs.db", "desktop.ini"}

_PAGE_UNIT = {
    ".pdf": "page", ".docx": "page", ".doc": "page", ".pptx": "page", ".ppt": "page",
    ".xlsx": "sheet", ".xls": "sheet", ".ods": "sheet", ".numbers": "sheet",
}


def _page_label(path: Path, count: int) -> str:
    unit = _PAGE_UNIT.get(path.suffix.lower())
    if unit is None or count == 0:
        return ""
    return f"{count} {unit}{'s' if count != 1 else ''}"


def _media_label(result: dict) -> str:
    """A recording's length for its finished row ("42 min recording"), or "" for a document."""
    media = (result.get("metadata") or {}).get("media") or {}
    seconds = media.get("duration_seconds")
    if not seconds:
        return ""
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min {media.get('kind') or 'recording'}"


def _ocr_note(result: dict, is_garbled: bool) -> str:
    """The OCR annotation for a finished file's row, or "" for nothing to say.

    Names the page count when OCR was page-scoped (#605) — "garbled OCR" alone
    would read as though the whole document had been re-read off its page images.
    """
    meta = result.get("metadata", {})
    ocr_pages = meta.get("ocr_pages") or []
    if ocr_pages:
        scope = f"{len(ocr_pages)} of {result.get('page_count', 0)} pages"
        note = f"garbled OCR on {scope}" if is_garbled else f"OCR on {scope}"
    else:
        note = "garbled OCR" if is_garbled else ""
    lang = meta.get("language") or {}
    words = [language_name(c) for c in lang.get("reread") or {}]
    if words:
        note = "  ·  ".join(n for n in (note, f"read in {' and '.join(words)}") if n)
    if lang.get("ask"):
        note = "  ·  ".join(n for n in (note, "partly in another language") if n)
    from watchdog.pipeline.postflight import _pages_label as pages_label
    for key, words in (("pages_without_text", "no text on"), ("ocr_unsure_pages", "hard to read:")):
        if pages := meta.get(key):
            note = "  ·  ".join(n for n in (note, f"{words} {pages_label(pages)}") if n)
    return note


def _count_pdf_pages(path: Path) -> int:
    if path.suffix.lower() != ".pdf":
        return 1
    try:
        r = subprocess.run(
            ["qpdf", "--show-npages", str(path)],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode == 0:
            return int(r.stdout.strip())
    except Exception:
        pass
    # qpdf is optional (the app ships without it): count with pypdf instead.
    try:
        from pypdf import PdfReader
        return max(1, len(PdfReader(str(path)).pages))
    except Exception:
        return 1


def file_timeout(path: Path) -> int:
    """Seconds to allow one document: the normal per-file limit, or `PAGE_TIMEOUT` for each page of
    a long PDF when that is more (D493). The limit guards against a hung process, not a slow one,
    and each slice of a long PDF still has its own (`chunk_timeout`)."""
    if path.suffix.lower() != ".pdf":
        return DEFAULT_FILE_TIMEOUT
    return max(DEFAULT_FILE_TIMEOUT, pdf_page_count(path) * PAGE_TIMEOUT)


def _adaptive_workers(files: list[Path]) -> tuple[int, int, dict]:
    perf = _perf_cpu_count()
    with ThreadPoolExecutor(max_workers=min(8, len(files))) as pool:
        counts = list(pool.map(_count_pdf_pages, files))
    page_counts = dict(zip(files, counts))
    median = sorted(counts)[len(counts) // 2]
    if median <= 10:
        return max(2, perf // 2), max(2, perf // 5), page_counts
    elif median <= 50:
        return max(2, perf // 3), max(2, perf // 3), page_counts
    else:
        return max(2, perf // 5), max(2, perf // 2), page_counts


def _resolve_workers(
    files: list[Path],
    explicit_pre: int | None,
    explicit_chunk: int | None = None,
) -> tuple[int, int, bool, dict | None]:
    # A worker count below 1 reaches ThreadPoolExecutor's own `max_workers must be greater than
    # 0` ValueError (#636) — catch it here with a clear message instead.
    if explicit_pre is not None and explicit_pre < 1:
        sys.exit(f"Error: The pre-processing worker count must be at least 1 (got {explicit_pre}).")
    if explicit_chunk is not None and explicit_chunk < 1:
        sys.exit(f"Error: The chunk worker count must be at least 1 (got {explicit_chunk}).")

    cfg = user_config.read()

    pre_cfg   = cfg.get("chew_workers", "auto")
    chunk_cfg = cfg.get("chunk_workers", "auto")

    needs_adaptive = (
        (explicit_pre is None and pre_cfg == "auto") or
        (explicit_chunk is None and chunk_cfg == "auto")
    )

    if needs_adaptive:
        adaptive_pre, adaptive_chunk, page_counts = _adaptive_workers(files)
    else:
        adaptive_pre = adaptive_chunk = 0
        page_counts = None

    pre   = explicit_pre if explicit_pre is not None else (
        adaptive_pre if pre_cfg == "auto" else int(pre_cfg)
    )
    chunk = explicit_chunk if explicit_chunk is not None else (
        adaptive_chunk if chunk_cfg == "auto" else int(chunk_cfg)
    )
    pre   = min(pre, max(1, len(files)))

    return pre, chunk, needs_adaptive, page_counts


# Steps of reading a file, in the order they happen, with the words the run's output uses. Docling's
# own stages are read from the conversion (`docling_<stage>`); any other stage it reports is
# summed as "other Docling steps".
_TIMING_STEPS = [
    ("startup", "starting a process"),
    ("plan", "checking text layers"),
    ("models", "loading models"),
    ("convert", "converting"),
    ("transcribe", "transcribing"),
    ("language", "language"),
    ("names", "finding names (GLiNER)"),
]
_DOCLING_STEPS = [
    ("docling_page_parse", "reading pages"),
    ("docling_layout", "layout"),
    ("docling_table_structure", "tables"),
    ("docling_ocr", "OCR"),
]


def _duration(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def timing_summary(results) -> str | None:
    """Where this chew's time went, by step, summed over the files read (each file's `timings`),
    or None when no file reported any. Files and slices run side by side, so the sums can add up
    to more than the chew's own time; they say which step to make faster, not how long it took."""
    totals: dict[str, float] = {}
    for result in results:
        timings = result.get("timings") if isinstance(result, dict) else None
        if "error" in result or not isinstance(timings, dict):
            continue
        for key, seconds in timings.items():
            if key != "total" and isinstance(seconds, (int, float)):
                totals[key] = totals.get(key, 0.0) + seconds
    if not totals:
        return None
    parts = []
    for key, label in _TIMING_STEPS:
        if totals.get(key, 0) < 0.5:
            continue
        part = f"{label} {_duration(totals[key])}"
        if key == "convert":
            known = {k for k, _ in _DOCLING_STEPS}
            inner = [f"{name} {_duration(totals[k])}" for k, name in _DOCLING_STEPS
                     if totals.get(k, 0) >= 0.5]
            other = sum(v for k, v in totals.items() if k.startswith("docling_") and k not in known)
            if other >= 0.5:
                inner.append(f"other Docling steps {_duration(other)}")
            if inner:
                part += f" ({', '.join(inner)})"
        parts.append(part)
    if not parts:
        return None
    return ("  Time by step, summed over files (steps run side by side, so this can exceed the total):\n"
            f"  {'  ·  '.join(parts)}")


def _prune_empty_dirs(root: Path) -> None:
    for d in sorted(root.rglob("*"), reverse=True):
        if d.is_dir() and d != root:
            for f in d.iterdir():
                if f.is_file() and f.name.lower() in _OS_JUNK:
                    try:
                        f.unlink()
                    except OSError:
                        pass
            try:
                d.rmdir()
            except OSError:
                pass


def _in_set_aside_folder(root: Path, f: Path) -> bool:
    """True if `f` sits inside an `incoming/failed` or `incoming/skipped` folder below `root`
    (`root` itself may be one — chewing it explicitly retries its files)."""
    parts = f.relative_to(root).parts
    for i, part in enumerate(parts[:-1]):
        parent = root.joinpath(*parts[:i]).name
        if part in SET_ASIDE_NAMES and parent == INCOMING_NAME:
            return True
    return False


def read_unreadable(vault: Path) -> dict[str, dict]:
    """`{file name: {"reason", "at"}}` for the files now in `incoming/failed/`; a file moved out
    since it failed is left out."""
    data = _read_json_or(unreadable_reasons(vault), {})
    failed = incoming_failed_dir(vault)
    return {name: entry for name, entry in data.items()
            if isinstance(entry, dict) and (failed / name).is_file()} if isinstance(data, dict) else {}


def record_unreadable(vault: Path, name: str, reason: str) -> None:
    """Keep why `name` could not be read, in full, so the Documents screen can say so after the
    run's output is gone. Entries for files no longer in `incoming/failed/` are dropped."""
    from datetime import datetime
    from watchdog.pipeline.write_vault import _write_json_atomic
    data = read_unreadable(vault)
    data[name] = {"reason": reason, "at": datetime.now().isoformat(timespec="seconds")}
    path = unreadable_reasons(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _write_json_atomic(path, data)
    except OSError:
        pass   # the reason is still in the run's output


def find_files(paths: list[Path]) -> list[Path]:
    files = []
    for p in paths:
        p = Path(p)
        if p.is_file():
            if p.name.lower() not in SKIP_NAMES and p.suffix.lower() not in SKIP_SUFFIXES:
                files.append(p)
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if not f.is_file():
                    continue
                if f.name.lower() in SKIP_NAMES:
                    continue
                if f.suffix.lower() in SKIP_SUFFIXES:
                    continue
                if _in_set_aside_folder(p, f):
                    continue
                files.append(f)
    return files


def preprocess_one(
    path: Path,
    timeout: int = DEFAULT_FILE_TIMEOUT,
    chunk_workers: int | None = None,
    language: str | None = None,
    workers: "WorkerPool | None" = None,
) -> dict:
    """Read one file in a process of its own, or, given `workers`, in one of the chew's
    pre-processing workers (D430)."""
    if workers is not None:
        return workers.convert(path, timeout=timeout, chunk_workers=chunk_workers, language=language)
    t0 = time.time()
    cmd = [sys.executable, "-m", "watchdog.pipeline.preprocess", str(path)]
    if chunk_workers is not None:
        cmd += ["--chunk-workers", str(chunk_workers)]
    if language:
        cmd += ["--language", language]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace")
        # stdout is the one JSON result; stderr carries library chatter plus, for a recording,
        # progress lines (transcribe.stderr_emitter), which are forwarded to this process's own
        # progress stream as they arrive rather than at exit.
        out_parts: list[str] = []
        err_parts: list[str] = []

        def read_out() -> None:
            out_parts.append(proc.stdout.read())

        def read_err() -> None:
            for line in iter(proc.stderr.readline, ""):
                event = progress.parse(line.rstrip("\r\n"))
                if event is not None:
                    kind = event.pop("kind", None)
                    if kind:
                        progress.emit(kind, **event)
                else:
                    err_parts.append(line)

        readers = [threading.Thread(target=read_out, daemon=True),
                   threading.Thread(target=read_err, daemon=True)]
        for t in readers:
            t.start()
        deadline = t0 + timeout
        while proc.poll() is None:
            time.sleep(0.2)
            if _cancel_event.is_set():
                proc.kill()
                proc.wait()
                return {"error": "cancelled", "source_path": str(path),
                        "elapsed_s": round(time.time() - t0, 1), "char_count": 0}
            if time.time() >= deadline:
                proc.kill()
                proc.wait()
                result = {"error": f"Timed out after {timeout}s"}
                result["source_path"] = str(path)
                result["elapsed_s"]   = round(time.time() - t0, 1)
                result["char_count"]  = 0
                return result
        for t in readers:
            t.join(timeout=5)
        stdout, stderr = "".join(out_parts), "".join(err_parts)
        elapsed = round(time.time() - t0, 1)
        if not stdout.strip():
            result = {"error": stderr.strip()[:300] or "Empty output from preprocessor"}
        else:
            result = json.loads(stdout)
    except Exception as e:
        elapsed = round(time.time() - t0, 1)
        result = {"error": str(e)}

    return _finish_result(result, path, elapsed)


def _finish_result(result: dict, path: Path, elapsed: float) -> dict:
    result["source_path"] = str(path)
    result["elapsed_s"]   = elapsed
    result["char_count"]  = sum(len(p.get("markdown", "")) for p in result.get("pages", []))
    timings = result.get("timings")
    if isinstance(timings, dict) and isinstance(timings.get("total"), (int, float)):
        # Starting Python and importing Watchdog, before the subprocess's own clock starts.
        timings["startup"] = round(max(0.0, elapsed - timings["total"]), 2)
    return result


# ── Pre-processing workers (D430) ──────────────────────────────────────────────────────────
# A process per file loaded Docling's models for every file. A worker (`preprocess --serve`)
# reads one file after another with its models loaded. Each still runs alone in its own process,
# so a crash or a hang costs one file: the worker is killed and the next file gets a fresh one.
# A worker is retired after `_WORKER_FILES` files, so memory a library leaks cannot grow without
# bound over a long drop.
_WORKER_FILES = 25
_WORKER_STDERR_LINES = 40


class _WorkerLost(Exception):
    pass


class _ChewWorker:
    COMMAND = [sys.executable, "-m", "watchdog.pipeline.preprocess", "--serve"]

    def __init__(self):
        self.proc = subprocess.Popen(
            self.COMMAND,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
        self.files = 0
        self._answers: _queue.Queue = _queue.Queue()
        self._stderr: collections.deque = collections.deque(maxlen=_WORKER_STDERR_LINES)
        threading.Thread(target=self._read_answers, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_answers(self) -> None:
        for line in iter(self.proc.stdout.readline, ""):
            self._answers.put(line)
        self._answers.put(None)   # the worker's stdout closed: it ended

    def _read_stderr(self) -> None:
        for line in iter(self.proc.stderr.readline, ""):
            self._stderr.append(line.rstrip("\r\n"))

    def ask(self, request: dict, timeout: float) -> dict:
        try:
            self.proc.stdin.write(json.dumps(request) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            raise _WorkerLost(self._ended("stopped before it was given the file"))
        deadline = time.time() + timeout
        while True:
            if _cancel_event.is_set():
                raise _WorkerLost("cancelled")
            if time.time() >= deadline:
                raise _WorkerLost(f"Timed out after {timeout}s")
            try:
                line = self._answers.get(timeout=0.2)
            except _queue.Empty:
                continue
            if line is None:
                raise _WorkerLost(self._ended("stopped while reading the file"))
            return json.loads(line)

    def _ended(self, what: str) -> str:
        tail = " ".join(x for x in list(self._stderr)[-3:] if x.strip())
        return f"The pre-processing worker {what}" + (f": {tail[:300]}" if tail else "")

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.kill()

    def kill(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            pass


class WorkerPool:
    """Up to `size` workers for one chew, started as files need them and closed with `close`."""

    def __init__(self, size: int, files_per_worker: int = _WORKER_FILES):
        self.size = max(1, size)
        self.files_per_worker = files_per_worker
        self._idle: list[_ChewWorker] = []
        self._all: set[_ChewWorker] = set()
        self._lock = threading.Lock()

    def _take(self) -> _ChewWorker:
        with self._lock:
            if self._idle:
                return self._idle.pop()
        worker = _ChewWorker()
        with self._lock:
            self._all.add(worker)
        return worker

    def _drop(self, worker: _ChewWorker, *, kill: bool) -> None:
        with self._lock:
            self._all.discard(worker)
        worker.kill() if kill else worker.close()

    def convert(self, path: Path, *, timeout: float = DEFAULT_FILE_TIMEOUT,
                chunk_workers: int | None = None, language: str | None = None) -> dict:
        """The file's result, as `preprocess_one` gives it."""
        t0 = time.time()
        worker = self._take()
        request = {"file": str(path), "chunk_workers": chunk_workers, "language": language}
        try:
            result = worker.ask(request, timeout)
        except _WorkerLost as e:
            self._drop(worker, kill=True)
            result = {"error": str(e)}
        except Exception as e:  # noqa: BLE001 — an unreadable answer: the worker is not trusted again
            self._drop(worker, kill=True)
            result = {"error": f"Pre-processing failed: {e}"}
        else:
            worker.files += 1
            if worker.files >= self.files_per_worker:
                self._drop(worker, kill=False)
            else:
                with self._lock:
                    self._idle.append(worker)
        return _finish_result(result, path, round(time.time() - t0, 1))

    def close(self, *, kill: bool = False) -> None:
        with self._lock:
            workers = list(self._all)
            self._all.clear()
            self._idle.clear()
        for worker in workers:
            worker.kill() if kill else worker.close()


def add_harvest(result: dict, on_start=None) -> None:
    """Store the document's candidate harvest in its result (D365): the regex spans and the local
    GLiNER model's names for every page, computed once here so extraction only reads them. Only
    for a result that will be queued (read without error, with text). Never raises: a GLiNER
    failure is recorded inside the harvest (`names` is None) and anything else leaves the result
    without one, which extraction harvests live."""
    if "error" in result or not result.get("char_count") or not result.get("pages"):
        return
    if _cancel_event.is_set():
        return
    if on_start is not None:
        on_start()
    try:
        result["harvest"] = harvest.harvest_pages(result["pages"])
        if isinstance(result.get("metadata"), dict):
            result["metadata"]["names_device"] = harvest.gliner_device()   # mps or cpu (D437)
    except Exception:  # noqa: BLE001 — the harvest never fails pre-processing
        result.pop("harvest", None)


def _prefetch_transcription_model(files: list[Path]) -> None:
    """Fetch the transcription model once, before any worker starts, when the drop has a
    recording and the model is not on disk: two recordings would otherwise race to download the
    same 0.5-1.6 GB. A failure is not fatal; each recording then fails with the reason, and
    everything else is read as usual."""
    if not any(transcribe.is_media(Path(f)) for f in files):
        return
    try:
        transcribe.os_environ_quiet()
        name = transcribe.configured_model()
        if not transcribe.model_cached(name):
            print(f"\n  {transcribe.download_label(name)}, one time only…")
            transcribe.ensure_model(name, progress.emit)
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠  {e}")


def _same_bytes(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_size == b.stat().st_size and sha256_file(a) == sha256_file(b)
    except OSError:
        return False


def _set_aside(f: Path, folder: Path) -> str:
    """Move `f` and its `.yml` sidecar into `folder` (`incoming/failed` or `incoming/skipped`),
    returning the name it has there. A different file already set aside under that name is kept:
    the new one gets a number. The same file set aside again replaces its earlier copy, so adding
    one duplicate repeatedly leaves one copy. A file that can't be moved stays where it is."""
    folder.mkdir(exist_ok=True)
    dest = folder / f.name
    n = 1
    while dest.exists() and not _same_bytes(f, dest):
        n += 1
        dest = folder / f"{f.stem}-{n}{f.suffix}"
    side = sidecar.beside(f)
    try:
        f.replace(dest)
    except OSError:
        return f.name
    if side.exists():
        try:
            side.replace(dest.with_name(dest.name + ".yml"))
        except OSError:
            pass
    return dest.name


def _filter_already_seen(files: list, vault: Path, incoming: Path, queue: Path,
                         set_aside: list | None = None) -> list:
    """Drop files whose exact content is already known, before paying for OCR (#146).

    Each file's sha256 is checked against the document registry (already ingested) and the pending
    queue (already chewed this round, awaiting ingest), plus the shas seen earlier in this same
    batch (intra-batch duplicates). A match is moved to ``incoming/skipped/`` with a warning
    rather than re-OCR'd and re-queued — the journalist keeps the file, it just isn't processed
    again. (Exact bytes only; a near-duplicate has a different sha and is handled by the MinHash
    check at ingest.) Each match is added to `set_aside` (see `run_ingest`).
    """
    docs_path = vault / ".watchdog" / "registry" / "documents.json"
    documents = _read_json_or(docs_path, {})
    ingested = documents if isinstance(documents, dict) else {}
    queued = {p.stem for p in queue.glob("*.json")}

    keep, seen = [], set()
    for f in files:
        try:
            sha = sha256_file(f)
        except OSError:
            keep.append(f)
            continue
        if sha in queued and sha not in ingested and _finish_move(vault, f, sha):
            continue
        if sha in ingested and originals.put_back(vault, ingested[sha], f):
            print(f"  Put the original of {f.name} back: its saved document had lost it.")
            continue
        reason = ("already ingested" if sha in ingested
                  else "already queued" if sha in queued
                  else "duplicate in this batch" if sha in seen
                  else None)
        if reason is None:
            seen.add(sha)
            keep.append(f)
            continue
        name = _set_aside(f, incoming_skipped_dir(vault))
        if set_aside is not None:
            set_aside.append({"name": name, "reason": reason, "failed": False})
        print(f"  ⚠ duplicate  {f.name}  "
              f"{reason} → incoming/skipped/")
        progress.emit("chew", state="file", name=f.name, outcome="duplicate", pages=None)
    return keep


def language_questions(vault: Path, shas: list[str] | None = None) -> list[dict]:
    """The queued documents partly in another language whose scanned pages could be read again
    in it (D383), for the question Add documents asks before processing: sha, filename and
    `pages` (language -> 1-indexed pages). `shas` limits it to those documents."""
    out = []
    for qf in sorted((vault / ".watchdog" / "queue").glob("*.json")):
        if shas is not None and qf.stem not in shas:
            continue
        try:
            data = json.loads(qf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        ask = ((data.get("metadata") or {}).get("language") or {}).get("ask")
        if isinstance(ask, dict) and ask:
            out.append({"sha": qf.stem, "filename": data.get("filename", qf.stem), "pages": ask})
    return out


def reread_queued(vault: Path, shas: list[str]) -> list[dict]:
    """Read the other-language scanned pages of these queued documents again, each in its
    language plus English (D383): the reporter's yes to the question Add documents asks. Local
    only. The queue descriptor gets the new page text, its candidate harvest and near-duplicate
    check again, and the text positions file the new lines' boxes. Under the pre-processing lock,
    as everything else that writes the queue. Returns, per document, what was read again."""
    from watchdog.pipeline import locks as _locks
    from watchdog.pipeline.ingest_setup import STALE_SECONDS, busy_message
    from watchdog.vault_paths import preprocessing_lock
    lock_file = preprocessing_lock(vault)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    if not _locks.acquire_or_take_stale(lock_file, _locks.lock_contents("chew"), STALE_SECONDS):
        sys.exit(f"Error: {busy_message(_locks.held(lock_file, STALE_SECONDS))}")
    done = []
    from watchdog import machine_lock
    try:
        questions = language_questions(vault, shas)
        if questions:
            # OCR again, so it takes the computer's pre-processing slot as a chew does (D420).
            with machine_lock.hold(machine_lock.PREPROCESSING, about=vault,
                                   on_wait=_waiting_for_preprocessing):
                _reread(vault, questions, done)
    except machine_lock.WaitCancelled:
        print("\n  Cancelled before reading started. The pages keep their first reading.\n")
    finally:
        _locks.release_lock(lock_file)
    return done


def _reread(vault: Path, questions: list[dict], done: list[dict]) -> None:
    """`reread_queued`'s work, under both its locks: appends to `done` as each document finishes."""
    from watchdog.pipeline import preprocess
    for q in questions:
        qf = vault / ".watchdog" / "queue" / f"{q['sha']}.json"
        result = json.loads(qf.read_text(encoding="utf-8"))
        source = originals.locate(vault, q["sha"], result.get("source_path"), result.get("filename"))
        info = result["metadata"]["language"]
        if source is None:
            info.setdefault("notes", []).append(
                "Its original file was no longer there to read again, so its pages keep their first reading.")
            info.pop("ask", None)
            write_json_atomic(qf, result)
            continue
        stored = text_positions.path_for(vault, q["sha"])
        try:
            result["text_positions"] = json.loads(stored.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result.pop("text_positions", None)
        ask = {code: [int(p) for p in pages] for code, pages in info.pop("ask").items()}
        print(f"  Reading {result.get('filename')} again: "
              + "; ".join(f"{language_name(c)} on {len(p)} page{'s' if len(p) != 1 else ''}"
                          for c, p in ask.items()))
        outcome = preprocess.reread(source, result, ask)
        if outcome["reread"]:
            info["reread"] = {**(info.get("reread") or {}), **outcome["reread"]}
        if outcome["notes"]:
            info["notes"] = (info.get("notes") or []) + outcome["notes"]
            for note in outcome["notes"]:
                print(f"     ⚠  {note}")
        result["char_count"] = sum(len(p.get("markdown", "")) for p in result.get("pages", []))
        result.pop("harvest", None)
        add_harvest(result)
        result["near_dup"] = _compute_near_dup(result, vault)
        text_positions.write(vault, q["sha"], result.pop("text_positions", None))
        write_json_atomic(qf, result)
        done.append({"sha": q["sha"], "filename": result.get("filename"),
                     "reread": outcome["reread"]})


def run_ingest(
    vault: Path,
    workers: int | None = None,
    chunk_workers: int | None = None,
    files: list | None = None,
    stop: threading.Event | None = None,
) -> list[dict]:
    """Pre-process `files` (default: everything in `incoming/`) into the queue, under the
    pre-processing lock. `stop`, once set, ends the reading as Stop does: files not yet read stay
    in `incoming/` (for reading in a thread beside extraction, D431).

    Returns the files this reading set aside, `{name, reason, failed}` each: `failed` ones could
    not be read, the others are exact duplicates or, with no `reason`, had no readable text. The
    app tells the reporter about these and not about ones set aside before (D450)."""
    incoming = incoming_dir(vault)
    queue    = vault / ".watchdog" / "queue"
    queue.mkdir(parents=True, exist_ok=True)

    # Acquire the chew lock atomically (#257). Previously the lock was written unconditionally,
    # so two pre-processing runs (the folder watcher and a manual one) could run concurrently
    # on one vault and race the staging renames/near-dup computes. O_CREAT|O_EXCL admits exactly
    # one; a lock whose chew died is taken over at once, one that can't be checked once it is
    # past the age window (D293).
    from watchdog.pipeline import locks as _locks
    from watchdog.pipeline.ingest_setup import STALE_SECONDS, busy_message
    from watchdog.vault_paths import preprocessing_lock
    lock_file = preprocessing_lock(vault)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    if not _locks.acquire_or_take_stale(lock_file, _locks.lock_contents("chew"), STALE_SECONDS):
        holder = _locks.held(lock_file, STALE_SECONDS)
        sys.exit(f"Error: {busy_message(holder)}")

    from watchdog.pipeline.locks import heartbeat
    set_aside: list[dict] = []
    try:
        # OCR over thousands of pages routinely outlasts the 30-minute staleness window (#696).
        with heartbeat(lock_file):
            _run_ingest_inner(vault, incoming, queue, workers, chunk_workers, files,
                              stop, set_aside)
    finally:
        _locks.release_lock(lock_file)
    return set_aside


def _run_ingest_inner(
    vault: Path,
    incoming: Path,
    queue: Path,
    workers: int | None,
    chunk_workers: int | None,
    files: list | None,
    stop: threading.Event | None = None,
    set_aside: list | None = None,
) -> None:
    set_aside = [] if set_aside is None else set_aside
    _recover_originals(vault)
    if files is None:
        files = find_files([incoming])
    files = _filter_already_seen(files, vault, incoming, queue, set_aside)
    if not files:
        queued = len(list(queue.glob("*.json")))
        if queued:
            run_it = ""
            print(f"\n  incoming/ is empty — {queued} file{'s' if queued != 1 else ''} ready.{run_it}\n")
        else:
            print("\n  incoming/ is empty — nothing to chew.\n")
        return

    # One pre-processing at a time on this computer, whichever investigation it is for (D420):
    # each sizes its pool to every core. The investigation's own lock is held meanwhile, so it
    # still shows as busy.
    from watchdog import machine_lock
    try:
        with machine_lock.hold(machine_lock.PREPROCESSING, about=vault,
                               on_wait=_waiting_for_preprocessing, stop=stop):
            _chew_files(vault, incoming, workers, chunk_workers, files, stop,
                        set_aside)
    except machine_lock.WaitCancelled:
        print("\n  Cancelled before pre-processing started. The files remain in incoming/.\n")


def _finished(futures, stop: threading.Event | None):
    """`futures` as each finishes, like `as_completed`; with `stop`, a set event raises
    `KeyboardInterrupt` between files, so the caller stops as it does for Stop."""
    if stop is None:
        yield from as_completed(futures)
        return
    pending = set(futures)
    while pending:
        if stop.is_set():
            raise KeyboardInterrupt
        done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
        yield from done


def _record_read(result: dict, **kw) -> None:
    """Keep the file's reading time in the telemetry store (D436), unless telemetry is off. Never
    fails the reading: a store that cannot be written is noted once and left."""
    from watchdog import telemetry_db
    try:
        if telemetry_db.enabled():
            telemetry_db.record_read(result, **kw)
    except Exception as e:  # noqa: BLE001 — telemetry must never break a reading
        if not getattr(_record_read, "warned", False):
            _record_read.warned = True
            print(f"  (Reading times were not recorded: {e})", flush=True)


def _waiting_for_preprocessing(holders: list[dict]) -> None:
    """Say what this pre-processing waits for: a `waiting` progress event the app names the
    other investigation from, and a log line."""
    other = next((h.get("vault") for h in holders if h.get("vault")), None)
    progress.emit("waiting", stage="chew", reason="pre-processing", vault=other)
    where = f" in {Path(other).name}" if other else " in another investigation"
    print(f"\n  Waiting for pre-processing{where} to finish: one investigation pre-processes "
          f"at a time on this computer.\n", flush=True)


def _docling_on_gpu() -> bool:
    """Whether this computer's Docling conversions run on the Mac's GPU (D435)."""
    if sys.platform != "darwin":
        return False
    try:
        from watchdog.pipeline.preprocess import docling_device
        return docling_device() == "mps"
    except Exception:  # noqa: BLE001 — unknown: no limit
        return False


_DISK_FULL = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}


def _queue_document(vault: Path, path: Path, result: dict, index: "NearDupIndex | None") -> list[str]:
    """Queue one file that was read, then move its original to the staging folder; returns notes
    for the run's output. The descriptor is written first (D503): stopped at any point, the file
    is either still in `incoming/` or beside a descriptor that names it."""
    sha256 = result.get("sha256", "")
    if not sha256:
        return []
    notes = []
    result["source_path"] = originals.staged_path(sha256, path.name)
    result["near_dup"] = _compute_near_dup(result, vault, index=index)
    result["document_type"] = None
    # Filter to the allowlisted fields, embed the clean copy in the queue JSON, and drop the
    # original: nothing reads a sidecar off disk past this point (D121). A dropped
    # (non-allowlisted) key is worth a note; it silently never reaches a model prompt or a
    # permanent vault write otherwise.
    side = sidecar.beside(path)
    raw = sidecar.read(side)
    result["sidecar"], dropped = sidecar.filter_and_render(raw)
    if dropped:
        notes.append(f"sidecar field(s) not recognized, dropped: {', '.join(dropped)}")
    readable = not (raw or "").strip() or bool(sidecar.parse(raw))
    if not readable:
        notes.append(f"{side.name} could not be read as details, so the document has none. The "
                     f"file stays in incoming/.")
    # OCR'd lines' positions go to their own file, kept past the commit, never into the queue
    # descriptor the model's input is read from (D289).
    text_positions.write(vault, sha256, result.pop("text_positions", None))
    # Written whole or not at all: a descriptor cut off mid-write would be unreadable to every
    # later step.
    write_json_atomic(vault / ".watchdog" / "queue" / f"{sha256}.json", result)
    try:
        originals.stage(vault, sha256, path)
    except OSError as e:
        # Queued all the same: saving finds the original in incoming/, and the next reading
        # moves it.
        notes.append(f"{path.name} could not be moved out of incoming/ yet: {e}")
    if readable and side.exists():
        try:
            side.unlink(missing_ok=True)
        except OSError:
            pass
    return notes


def _finish_move(vault: Path, path: Path, sha256: str) -> bool:
    """For a waiting file that is already queued: when its original never reached the staging
    folder (a Stop between the two), move it there and return True."""
    if originals.staged(vault, sha256):
        return False
    try:
        originals.stage(vault, sha256, path)
    except OSError:
        return True   # not a duplicate: it stays where it is, and saving finds it there
    side = sidecar.beside(path)
    queued = _read_json_or(vault / ".watchdog" / "queue" / f"{sha256}.json", {})
    if side.exists() and sidecar.filter_and_render(sidecar.read(side))[0] == queued.get("sidecar"):
        side.unlink(missing_ok=True)
    return True


def _recover_originals(vault: Path) -> None:
    """Bring back originals an earlier, interrupted reading left in the staging folder with no
    record, and say so."""
    filed, returned = originals.recover(vault)
    if returned:
        print(f"\n  Found {len(returned)} file{'s' if len(returned) != 1 else ''} an interrupted "
              f"reading had left behind, now back in incoming/: {', '.join(returned)}")
    if filed:
        print(f"\n  Filed {len(filed)} original{'s' if len(filed) != 1 else ''} missing from "
              f"{'their' if len(filed) != 1 else 'its'} saved "
              f"document{'s' if len(filed) != 1 else ''}: {', '.join(filed)}")


def _chew_files(
    vault: Path,
    incoming: Path,
    workers: int | None,
    chunk_workers: int | None,
    files: list,
    stop: threading.Event | None = None,
    set_aside: list | None = None,
) -> None:
    set_aside = [] if set_aside is None else set_aside
    total = len(files)
    pre_workers, chunk_workers, adaptive, page_counts = _resolve_workers(files, workers, chunk_workers)
    if page_counts:
        files = sorted(files, key=lambda f: page_counts.get(f, 1))
    _prefetch_transcription_model(files)
    batch_start = time.time()
    progress.emit("chew", state="start", total=total)

    adaptive_tag = ", adaptive" if adaptive else ""
    print(
        f"\n  Chewing {total} file{'s' if total != 1 else ''}"
        f"  ({pre_workers} file · {chunk_workers} chunk workers{adaptive_tag})\n"
    )

    # One line per finished file, then the summary (#158).
    live = progress.Lines()

    def _rel(path: Path) -> str:
        try:
            return str(path.relative_to(incoming))
        except ValueError:
            return path.name

    # The sample investigation's waiting files are read from their prepared text (D307), so the
    # prepared answers match what processing sends; every other file is read as usual.
    from watchdog.ops import sample as _sample
    in_sample = _sample.is_sample_folder(vault)

    def _read(path: Path) -> dict:
        if in_sample:
            prepared = _sample.prepared_conversion(vault, path)
            if prepared is not None:
                return prepared
        if transcribe.is_media(path):
            # Transcription already uses every core, so recordings go one at a time (D273).
            with _MEDIA_SLOT:
                return preprocess_one(path, timeout=transcribe.media_timeout(path, DEFAULT_FILE_TIMEOUT),
                                      chunk_workers=chunk_workers)
        # A sidecar's `language:` replaces detection (D383); it sits beside the file until staged.
        declared = sidecar.language(sidecar.read(sidecar.beside(path)))
        return preprocess_one(path, timeout=file_timeout(path), chunk_workers=chunk_workers,
                              language=declared, workers=workers)

    # On the Mac's GPU, Docling reads one file at a time (D439): several files' Docling processes,
    # their slices and GLiNER on one GPU left a 4-page file stalled until its time limit on a live
    # test. GLiNER for one file still runs while the next file is read.
    docling_gate = threading.Semaphore(1 if _docling_on_gpu() else max(1, pre_workers))

    def _chew(path: Path) -> dict:
        with docling_gate:
            result = _read(path)
        # In this process, not the per-file preprocess subprocess, so GLiNER loads once per run
        # rather than once per file (D365).
        started = time.monotonic()
        add_harvest(result, on_start=lambda: live.update(
            str(path), f"  →  {_rel(path)}  harvesting candidates…"))
        if isinstance(result.get("timings"), dict) and "harvest" in result:
            result["timings"]["names"] = round(time.monotonic() - started, 2)
            # What of that was not GLiNER's own work: loading the model (the first file) and
            # waiting for another file's turn on the GPU.
            for key, secs in harvest.last_overheads().items():
                if secs:
                    result["timings"][key] = round(secs, 2)
        return result

    results: dict[str, dict] = {}
    _cancel_event.clear()
    chew_id = uuid.uuid4().hex[:12]   # groups this reading's rows in the telemetry store (D436)

    # Built once for the whole chew, before any document is staged (#696).
    neardup_index = None
    try:
        neardup_index = NearDupIndex.from_vault(vault)
    except Exception:
        pass   # _compute_near_dup builds its own per call; near-dup never fails a chew
    # One pre-processing worker per file thread, each keeping Docling's models loaded (D430).
    workers = WorkerPool(pre_workers)
    pool = ThreadPoolExecutor(max_workers=pre_workers)
    futures = {pool.submit(_chew, f): f for f in files}
    done = 0
    skipped = 0
    unrecorded = 0
    try:
        for future in _finished(futures, stop):
            path   = futures[future]
            try:
                result = future.result()
            except Exception as e:  # noqa: BLE001 — one file's surprise never stops the others
                result = _finish_result({"error": f"{type(e).__name__}: {e}"}, path, 0.0)
            results[str(path)] = result
            done += 1
            if done % 50 == 0:
                _prune_empty_dirs(incoming)

            is_err     = "error" in result
            is_empty   = not is_err and result.get("char_count", 0) == 0
            is_garbled = not is_err and not is_empty and result.get("metadata", {}).get("garbled_detected", False)
            if is_err:
                status = "ERR"
            elif is_empty:
                status = "SKP"
            else:
                status = "OK "

            progress.emit("chew", state="file", name=_rel(path),
                          outcome="failed" if is_err else "skipped" if is_empty else "ok",
                          pages=None if is_err else result.get("page_count"), done=done, total=total)
            if not in_sample:   # the sample's prepared text says nothing about this computer
                _record_read(result, vault=vault, chew_id=chew_id, path=path,
                             outcome="failed" if is_err else "skipped" if is_empty else "ok",
                             workers=pre_workers, chunk_workers=chunk_workers)
            rel       = _rel(path)
            label     = _media_label(result) or _page_label(path, result.get("page_count", 0))
            label_str = f"  {label}" if label else ""
            ocr_note  = _ocr_note(result, is_garbled)
            garb_str  = f"  ·  {ocr_note}" if ocr_note else ""

            # This file's outcome, as one line of the run's output.
            live.finish(str(path), f"  {status}  {rel}{label_str}{garb_str}")
            for note in ((result.get("metadata") or {}).get("language") or {}).get("notes") or []:
                live.note(f"       ⚠  {note}")

            if is_err:
                name = _set_aside(path, incoming_failed_dir(vault))
                if not path.exists():
                    record_unreadable(vault, name, result["error"])
                set_aside.append({"name": name, "reason": result["error"], "failed": True})
                live.note(f"       → incoming/failed/  {result['error']}")
            elif is_empty:
                skipped += 1
                name = _set_aside(path, incoming_skipped_dir(vault))
                set_aside.append({"name": name, "reason": None, "failed": False})
                live.note("       → incoming/skipped/  no text content extracted")
            else:
                try:
                    for note in _queue_document(vault, path, result, neardup_index):
                        live.note(f"       ⚠  {note}")
                except OSError as e:
                    if e.errno in _DISK_FULL:   # every file after it would fail the same way
                        raise
                    unrecorded += 1
                    live.note(f"       ⚠  {rel} was read but could not be queued, and stays in "
                              f"incoming/: {e}")

    except KeyboardInterrupt:
        _cancel_event.set()
        for fut in futures:
            fut.cancel()
        workers.close(kill=True)
        pool.shutdown(wait=True, cancel_futures=True)
        _prune_empty_dirs(incoming)
        print(f"\n  Cancelled — {done} of {total} files processed. Unfinished files remain in incoming/.\n")
        return
    else:
        pool.shutdown(wait=False)
    finally:
        workers.close()


    _prune_empty_dirs(incoming)

    errs = sum(1 for r in results.values() if "error" in r)
    ok   = total - errs - skipped - unrecorded
    elapsed_total = round(time.time() - batch_start, 1)
    progress.emit("chew", state="end", ok=ok, skipped=skipped, failed=errs)

    parts = [f"{ok} file{'s' if ok != 1 else ''} ready"]
    if skipped:
        parts.append(f"{skipped} skipped")
    if errs:
        parts.append(f"{errs} failed")
    if unrecorded:
        parts.append(f"{unrecorded} left in incoming/")
    parts.append(f"{elapsed_total}s")

    print()
    print(f"  {'  ·  '.join(parts)}")
    if any((r.get("harvest") or {"names": {}}).get("names") is None for r in results.values()):
        # The harvest is otherwise silent about it (D365): the documents are read and queued without
        # the names half of their checklist.
        print("  ⚠  Name detection did not run, so these documents were read without its list of names. "
              "Settings → Setup says whether it works on this computer.")
    summary = timing_summary(results.values())
    if summary:
        print(summary)

    print()
