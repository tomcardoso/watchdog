"""The state of the one run this process is executing, what it prints and logs, and how a document
that failed is set aside. Shared by the parts of a run: extraction and post-processing
(`orchestrate`), saving (`saving`) and stopping (`run_stop`)."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from pathlib import Path

from watchdog import progress
from watchdog.pipeline import abort
from watchdog.pipeline.json_io import _read_json_or
from watchdog.vault_paths import processing_log


@dataclass
class _RunState:
    """State for the one run (`run()` or a standalone `finalize()`) this process is executing —
    one run per process, behind the vault's run lock. Reset by `_begin_usage_run`/`_end_usage_run`
    and by `run()` itself."""
    # The run's progress lines during extraction (#151); None outside it, so `_say`
    # falls back to plain printing.
    board: "progress.Lines | None" = None
    # Per-call token/cost records (A2), one per model call; None outside a run, so helpers tested
    # directly don't need one.
    usage: "list[dict] | None" = None
    # The run's `usage-<ts>.partial.jsonl` (#407): each record is appended as it completes, so a
    # crash still leaves it on disk. None whenever `usage` is.
    usage_partial_path: "Path | None" = None
    # The run's id in the global telemetry store (#611) — the same `<ts>` as the usage file.
    run_id: "str | None" = None
    # Tags for the run's telemetry rows (#611): the benchmark arm, if any, and the model/effort
    # knobs the run was called with.
    benchmark_arm_id: "str | None" = None
    config_snapshot: "dict | None" = None
    # Whether the run writes to the global telemetry store (the `telemetry` configure key).
    telemetry_on: bool = False
    # The label of the key a batch run submits or collects with (#690): batch-collected items are
    # recorded without a ModelResult to carry it.
    batch_key_label: "str | None" = None
    # Admission control's in-flight reservations (#563): sha -> estimated tokens of the next call of
    # a document admitted but not finished. Made by `_admit` as it admits, so a document in the same
    # burst sees the ones before it and never one still waiting (D449). Released in `_guarded`'s
    # `finally`.
    admission_reserved: "dict[str, int]" = field(default_factory=dict)
    # The investigation the run records spend for, and the spend already recorded before this
    # run began, keyed by the reset time it was counted from (D324). None outside a run.
    vault: "Path | None" = None
    spend_baseline: "tuple[str | None, float] | None" = None
    # The estimate this run was started on (D404), kept with its usage; None when it had none.
    estimate: "dict | None" = None
    # Saving each call's reasoning (D368): on for the run when the `save_reasoning` setting is on
    # or a benchmark arm is running; `reasoning_seq` numbers the run's reasoning files.
    save_reasoning: bool = False
    reasoning_seq: int = 0
    # A call slot for each section a sectioned document runs beyond the one slot it already holds
    # (D429): `run()` sets it to take one of the run's `concurrency` slots, and on a subscription
    # one of this computer's shared slots too. None outside a run: those sections then run
    # one at a time.
    section_slot: "object | None" = None
    # Set when a rate limit or an outage stops the run: a document under way finishes the call it
    # is on and stops at its next checkpoint (`_check_spend`, D448).
    halted: bool = False


_run = _RunState()



class SpendingLimitReached(Exception):
    """The investigation's recorded spend has reached its spending limit (D324). Raised at a
    checkpoint before a model call, never mid-call; the run stops the way a rate limit stops it."""


class RunHalted(SpendingLimitReached):
    """A rate limit or an outage stopped the run while this document was under way (D448). Raised
    at the spending limit's checkpoints and handled the same way: the queue file and the finished
    sections' checkpoints stay, and nothing new is sent."""


def _say(msg: str) -> None:
    """Print a progress line, through the run's progress lines when they are open."""
    line = f"  {msg}"
    if _run.board is not None:
        _run.board.note(line)
    else:
        print(line, flush=True)


def _progress_line(sha: str, line: str) -> None:
    """Print a document's current step, as one line of the run's output."""
    if _run.board is not None:
        _run.board.update(sha, f"  {line}")
    else:
        _say(line)


def _settle(sha: str, line: str) -> None:
    """Print a document's final line (OK / ✗)."""
    if _run.board is not None:
        _run.board.finish(sha, line)
    else:
        print(line, flush=True)


def _log(vault: Path, msg: str) -> None:
    log = processing_log(vault)
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def _queued_filename(vault: Path, sha: str) -> str | None:
    """Best-effort filename for a sha from its queue descriptor (active or _failed/)."""
    for sub in ("", "_failed"):
        p = vault / ".watchdog" / "queue" / sub / f"{sha}.json"
        if p.exists():
            data = _read_json_or(p, None)
            return data.get("filename") if data is not None else None
    return None


def _fail(vault: Path, sha: str, filename: str, reason: str) -> dict:
    """Log the failure and clean up this doc's artifacts (queue → _failed/) for retry."""
    # Resolve the filename (the catch-all path has only the sha) *before* abort.run moves
    # the queue file, so the ✗ line and log name the file instead of a bare sha.
    name = filename or _queued_filename(vault, sha) or sha[:7]
    _settle(sha, f"  ✗  {name}  {reason}")
    progress.emit("doc", sha=sha, filename=name, state="failed", detail=reason)
    _log(vault, f"FAILED {name}: {reason}")
    # keep_section_checkpoints (#498): an automatic failure should still let a later retry resume
    # from whatever sections already succeeded, rather than re-paying for them from section 1.
    abort.run(vault, sha, keep_section_checkpoints=True)   # removes staging/section temp, moves the queue file to _failed/
    return {"sha256": sha, "filename": filename or name, "status": "failed", "reason": reason}
