"""Global, cross-vault store of per-call model usage (D193, D247), and of how long each file
took to read on this computer (`reads`, D436).

The same records `orchestrate._record_usage` writes to each vault's usage files, in one SQLite
database, so a question across vaults or models is one query. The per-vault JSON files stay
authoritative for Usage. A row adds the vault path and name, any benchmark arm, a hash
of the prompt sent, the codebase version and the run's config snapshot. Raw responses are not
stored. A write failure never breaks a run: the caller logs it.

On by default; the `telemetry` setting stops new rows, and deleting an investigation with its folder
removes a vault's rows. Rows hold vault paths and document filenames, so the file is as sensitive
as the vaults it describes."""

import json
import sqlite3
import sys
import threading
from pathlib import Path
from watchdog import config as user_config

# Set to a path to use instead of `<config.home()>/telemetry.db` (tests). None: under Watchdog's
# own folder, decided at call time by `config.home()` like every other file kept there.
DB_PATH: Path | None = None


def db_path() -> Path:
    return DB_PATH if DB_PATH is not None else user_config.home() / "telemetry.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    vault_path TEXT NOT NULL,
    vault_name TEXT NOT NULL,
    benchmark_arm_id TEXT,
    task TEXT NOT NULL,
    model TEXT NOT NULL,
    backend TEXT NOT NULL,
    effort TEXT,
    auth_mode TEXT,
    filename TEXT,
    detail TEXT,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cache_read_tokens INTEGER NOT NULL,
    cache_write_tokens INTEGER NOT NULL,
    cost_usd REAL,
    latency_s REAL,
    attempts INTEGER,
    failed INTEGER,
    end_ts REAL,
    reasoning_tokens INTEGER,
    api_ms REAL,
    num_turns INTEGER,
    stop_reason TEXT,
    est_input_tokens INTEGER,
    prompt_hash TEXT,
    codebase_version TEXT NOT NULL,
    config_json TEXT,
    pruned_json TEXT,
    rate_limit_json TEXT,
    batch_id TEXT,
    batch_submitted_at TEXT,
    batch_ended_at TEXT,
    batch_collected_at TEXT,
    key_label TEXT,
    key_source TEXT,
    auth_method TEXT,
    overage INTEGER
);
CREATE TABLE IF NOT EXISTS run_estimates (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    vault_path TEXT NOT NULL,
    vault_name TEXT NOT NULL,
    benchmark_arm_id TEXT,
    recorded_ts REAL,
    codebase_version TEXT NOT NULL,
    estimate_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reads (
    id INTEGER PRIMARY KEY,
    chew_id TEXT NOT NULL,
    vault_path TEXT NOT NULL,
    vault_name TEXT NOT NULL,
    recorded_ts REAL NOT NULL,
    codebase_version TEXT NOT NULL,
    filename TEXT,
    sha256 TEXT,
    file_type TEXT,
    outcome TEXT NOT NULL,
    pages INTEGER,
    size_bytes INTEGER,
    elapsed_s REAL,
    device TEXT,
    ocr_used INTEGER,
    ocr_engine TEXT,
    docling_version TEXT,
    platform TEXT,
    machine TEXT,
    workers INTEGER,
    chunk_workers INTEGER,
    timings_json TEXT,
    error TEXT,
    names_device TEXT
);
CREATE INDEX IF NOT EXISTS idx_reads_vault ON reads(vault_path);
CREATE INDEX IF NOT EXISTS idx_reads_chew ON reads(chew_id);
CREATE INDEX IF NOT EXISTS idx_run_estimates_run ON run_estimates(run_id, vault_path);
CREATE INDEX IF NOT EXISTS idx_calls_run ON calls(run_id);
CREATE INDEX IF NOT EXISTS idx_calls_task_model ON calls(task, model, effort);
CREATE INDEX IF NOT EXISTS idx_calls_vault ON calls(vault_path);
"""


# Columns added after the table first shipped, added to an existing store on open. The last three
# say how a Claude call was billed (D406, D407, D408): the credential source and sign-in Claude
# Code reported, and whether extra usage was paying when the call was stopped.
_ADDED_COLUMNS = (("key_label", "TEXT"), ("key_source", "TEXT"), ("auth_method", "TEXT"),
                  ("overage", "INTEGER"))
# The same for `reads`: where GLiNER ran (D437), added after the table first shipped in a test build.
_ADDED_READS_COLUMNS = (("names_device", "TEXT"),)


# One connection per process, reused across calls and closed at the end of a run (`close`). It is
# keyed by path so a test that repoints `DB_PATH` gets a fresh connection, not a stale one.
_conn: sqlite3.Connection | None = None
_conn_path: Path | None = None
_lock = threading.Lock()


def enabled() -> bool:
    """The `telemetry` configure key — on unless set to false. An unreadable config counts as on,
    the same default an absent key gets; `dig`/`bark` already refuse to run on a corrupt one."""
    return user_config.get("telemetry") is not False


def _connect() -> sqlite3.Connection:
    """The process's connection to `DB_PATH`, opened and given its schema on first use. WAL mode
    lets another process (a processing (`dig`) against another vault, a benchmark arm) write at the
    same time; the short busy timeout bounds how long a contended write can hold up the event
    loop this runs on — a write that still can't get the lock fails and is logged, never waited
    out. Caller holds `_lock`."""
    global _conn, _conn_path
    if _conn is not None and _conn_path == db_path():
        return _conn
    _close_locked()
    db_path().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path(), timeout=0.5, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=500")
    # Overwrite deleted rows' content rather than leaving it in free pages, so a purged vault's
    # filenames aren't recoverable from the file. Many builds default this off (D261).
    conn.execute("PRAGMA secure_delete=ON")
    conn.executescript(_SCHEMA)
    # Columns added after a store was first created (#690: which labelled key paid).
    have = {row[1] for row in conn.execute("PRAGMA table_info(calls)")}
    for name, kind in _ADDED_COLUMNS:
        if name not in have:
            conn.execute(f"ALTER TABLE calls ADD COLUMN {name} {kind}")
    have = {row[1] for row in conn.execute("PRAGMA table_info(reads)")}
    for name, kind in _ADDED_READS_COLUMNS:
        if name not in have:
            conn.execute(f"ALTER TABLE reads ADD COLUMN {name} {kind}")
    conn.commit()
    _conn, _conn_path = conn, db_path()
    return conn


def _close_locked() -> None:
    global _conn, _conn_path
    if _conn is not None:
        try:
            _conn.close()
        finally:
            _conn, _conn_path = None, None


def close() -> None:
    """Close the process's connection, if open. Called at the end of every run."""
    with _lock:
        _close_locked()


def purge_vault(vault: Path) -> int:
    """Delete every row recorded for `vault`; returns how many. A no-op when the store doesn't
    exist — purging must never create it. Waits longer for the write lock than a recorded call
    does: a purge someone asked for must not be dropped because a run elsewhere was writing."""
    if not db_path().exists():
        return 0
    n = _write("DELETE FROM calls WHERE vault_path = ?", (str(vault.resolve()),))
    _write("DELETE FROM run_estimates WHERE vault_path = ?", (str(vault.resolve()),))
    _write("DELETE FROM reads WHERE vault_path = ?", (str(vault.resolve()),))
    # secure_delete doesn't reach frames already in the -wal file; a truncating checkpoint copies
    # them into the main file (where they are overwritten) and empties the log. Best-effort: a
    # reader elsewhere can block it, and the next checkpoint then does the same.
    with _lock:
        try:
            _connect().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
    return n


def _write(sql: str, params: tuple) -> int:
    """Run one write statement under a longer lock wait than a recorded call's, rolling back on
    failure so the shared connection isn't left inside an open transaction."""
    with _lock:
        conn = _connect()
        conn.execute("PRAGMA busy_timeout=10000")
        try:
            cur = conn.execute(sql, params)
            conn.commit()
            return cur.rowcount
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.execute("PRAGMA busy_timeout=500")


def relocate_vault(old: Path, new: Path) -> int:
    """Point a renamed or moved vault's rows at its new path (D261), so a later `delete --purge`
    still finds them. `old` must be resolved before the folder moves. Returns rows updated; a
    no-op when the store doesn't exist."""
    if not db_path().exists():
        return 0
    for table in ("run_estimates", "reads"):
        _write(f"UPDATE {table} SET vault_path = ?, vault_name = ? WHERE vault_path = ?",
               (str(new.resolve()), new.name, str(old)))
    return _write("UPDATE calls SET vault_path = ?, vault_name = ? WHERE vault_path = ?",
                  (str(new.resolve()), new.name, str(old)))


def stage_runs(model: str, backend: str, tasks: tuple[str, ...], limit: int) -> list[dict]:
    """The last `limit` priced runs, across every investigation, in which `model` on `backend`
    made calls with a task in `tasks`, newest first (D405): for each, the summed
    ``{"input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "cost_usd"}``
    of those calls. Benchmark arms and Ask Claude sessions are left out, as are runs with no cost
    recorded (a subscription, the sample). Reads only: an absent store is not created, and any
    failure to read it is an empty answer, since an estimate must not fail on its fallback."""
    if not tasks or not db_path().exists():
        return []
    marks = ",".join("?" * len(tasks))
    sql = f"""SELECT SUM(input_tokens), SUM(cache_read_tokens), SUM(cache_write_tokens),
                     SUM(output_tokens), SUM(cost_usd)
              FROM calls
              WHERE model = ? AND backend = ? AND task IN ({marks})
                AND benchmark_arm_id IS NULL AND run_id NOT LIKE 'session-%'
              GROUP BY run_id, vault_path
              HAVING SUM(cost_usd) > 0 AND SUM(input_tokens) > 0
              ORDER BY MAX(id) DESC LIMIT ?"""
    try:
        with _lock:
            rows = _connect().execute(sql, (model, backend, *tasks, limit)).fetchall()
    except sqlite3.Error:
        return []
    keys = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "cost_usd")
    return [dict(zip(keys, (v or 0 for v in row))) for row in rows]


def recent_run_calls(model: str | None, backend: str | None, limit: int) -> list[list[dict]]:
    """The calls of the last `limit` processing runs, across every investigation, that extracted
    with `model` (on `backend`, when given), newest first, for the time estimate (#842): each
    call's task, filename, model, backend, batch id, latency and end time. Benchmark arms and Ask
    Claude sessions are left out. Reads only, like `stage_runs`: no store, or a failure to read
    it, is an empty answer."""
    if not model or not db_path().exists():
        return []
    where = "model = ? AND task IN ('extract', 'extract-section')" + (" AND backend = ?" if backend else "")
    args = (model, backend) if backend else (model,)
    runs_sql = f"""SELECT run_id, vault_path FROM calls
                   WHERE {where} AND benchmark_arm_id IS NULL AND run_id NOT LIKE 'session-%'
                   GROUP BY run_id, vault_path ORDER BY MAX(id) DESC LIMIT ?"""
    calls_sql = """SELECT task, filename, model, backend, batch_id, latency_s, end_ts FROM calls
                   WHERE run_id = ? AND vault_path = ?"""
    keys = ("task", "filename", "model", "backend", "batch_id", "latency_s", "end_ts")
    try:
        with _lock:
            conn = _connect()
            runs = conn.execute(runs_sql, (*args, limit)).fetchall()
            return [[dict(zip(keys, row)) for row in conn.execute(calls_sql, run)] for run in runs]
    except sqlite3.Error:
        return []


def record_estimate(estimate: dict, *, vault: Path, run_id: str,
                    benchmark_arm_id: str | None = None) -> None:
    """Keep the estimate a run was started on (D404): one `run_estimates` row whose `run_id` and
    `vault_path` are those of the run's `calls` rows, so what was forecast for each stage can be
    set against what its calls cost. `estimate` is `ingest_setup.estimate_record`'s dict, stored
    as JSON. Raises on failure, like `record_call`; the caller logs and carries on."""
    import time
    import watchdog
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO run_estimates (run_id, vault_path, vault_name, benchmark_arm_id,
                                          recorded_ts, codebase_version, estimate_json)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (run_id, str(vault.resolve()), vault.name, benchmark_arm_id, time.time(),
             getattr(watchdog, "__version__", "unknown"), json.dumps(estimate, ensure_ascii=False)))
        conn.commit()


def record_read(result: dict, *, vault: Path, chew_id: str, path: Path | None = None,
                outcome: str, workers: int | None = None, chunk_workers: int | None = None) -> None:
    """One `reads` row for a file pre-processing finished (D436): how long it took, where the time
    went (`timings`, by step), and what read it (Docling's device, the OCR engine). `result`
    is the file's pre-processing result; `chew_id` groups the files of one reading. No page text
    is stored. Raises on failure, like `record_call`; the caller carries on."""
    import platform
    import time
    import watchdog
    meta = result.get("metadata") if isinstance(result.get("metadata"), dict) else {}
    timings = result.get("timings") if isinstance(result.get("timings"), dict) else None
    name = result.get("filename") or (path.name if path else None)
    try:
        size = path.stat().st_size if path and path.exists() else None
    except OSError:
        size = None
    ocr_used = meta.get("ocr_used")
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO reads (chew_id, vault_path, vault_name, recorded_ts, codebase_version,
                                  filename, sha256, file_type, outcome, pages, size_bytes,
                                  elapsed_s, device, ocr_used, ocr_engine, docling_version,
                                  platform, machine, workers, chunk_workers, timings_json, error,
                                  names_device)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (chew_id, str(vault.resolve()), vault.name, time.time(),
             getattr(watchdog, "__version__", "unknown"), name, result.get("sha256") or None,
             (Path(name).suffix.lower().lstrip(".") or None) if name else None, outcome,
             result.get("page_count"), size, result.get("elapsed_s"),
             meta.get("docling_device"), None if ocr_used is None else int(bool(ocr_used)),
             meta.get("ocr_engine"), meta.get("docling_version"), meta.get("platform") or sys.platform,
             platform.machine() or None, workers, chunk_workers,
             json.dumps(timings) if timings else None,
             str(result["error"])[:500] if result.get("error") else None,
             meta.get("names_device")))
        conn.commit()


def record_call(record: dict, *, vault: Path, run_id: str, benchmark_arm_id: str | None,
                prompt_hash: str | None, config_snapshot: dict | None) -> None:
    """Insert one call record into the global store. `record` is the same flat dict
    `orchestrate._record_usage` builds for a vault's JSON usage file; this adds the fields that
    file doesn't carry (vault identity, benchmark tag, prompt hash, codebase version, config
    snapshot).

    Raises on failure (a locked db, disk full, a corrupt file) rather than swallowing — the
    caller (`orchestrate._record_usage`) is responsible for catching this and logging a WARN via
    the vault's own `processing.log` instead of letting it propagate, since a telemetry write must
    never fail or slow down the actual ingest it's observing. Left raising here, not swallowed
    in this module, so a test can assert the failure path without needing a vault/log to check."""
    import watchdog
    row = (
        run_id, str(vault.resolve()), vault.name, benchmark_arm_id,
        record["task"], record["model"], record["backend"], record.get("effort"),
        record.get("auth_mode"), record.get("filename"), record.get("detail"),
        record["input_tokens"], record["output_tokens"],
        record["cache_read_tokens"], record["cache_write_tokens"],
        record.get("cost_usd"), record.get("latency_s"), record.get("attempts"),
        1 if record.get("failed") else 0, record.get("end_ts"),
        record.get("reasoning_tokens"), record.get("api_ms"), record.get("num_turns"),
        record.get("stop_reason"), record.get("est_input_tokens"), prompt_hash,
        watchdog.__version__,
        json.dumps(config_snapshot, ensure_ascii=False) if config_snapshot else None,
        json.dumps(record["pruned"], ensure_ascii=False) if record.get("pruned") else None,
        json.dumps(record["rate_limit"], ensure_ascii=False) if record.get("rate_limit") else None,
        record.get("batch_id"), record.get("batch_submitted_at"),
        record.get("batch_ended_at"), record.get("batch_collected_at"),
        record.get("key_label"), record.get("key_source"), record.get("auth_method"),
        1 if record.get("overage") else None,
    )
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO calls (
                run_id, vault_path, vault_name, benchmark_arm_id,
                task, model, backend, effort, auth_mode, filename, detail,
                input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                cost_usd, latency_s, attempts, failed, end_ts,
                reasoning_tokens, api_ms, num_turns, stop_reason, est_input_tokens,
                prompt_hash, codebase_version, config_json, pruned_json, rate_limit_json,
                batch_id, batch_submitted_at, batch_ended_at, batch_collected_at, key_label,
                key_source, auth_method, overage
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            row,
        )
        conn.commit()
