"""One piece of writing the reporter asks for between runs: the story so far (D510) or an entity's
summary (D511). It takes the processing lock as a run does, so nothing is added underneath it, keeps
its own usage file, and stops at the spending limit before the call."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from watchdog import progress


class Busy(RuntimeError):
    """A run holds the investigation."""


def writing_stage() -> tuple[str | None, str, str | None]:
    """`(backend, model, effort)` of the finishing step's writing model, as a run resolves it (D339)."""
    from watchdog.ops.ingest import RunOptions, resolve_plan
    plan = resolve_plan(RunOptions())
    return plan.overrides["story_backend"], plan.overrides["story_model"], plan.post_effort


def run(vault: Path, *, label: str, stage: str, busy: str, cause: dict,
        work: Callable[[str | None, str, str | None], Awaitable], model: str | None = None,
        backend: str | None = None, effort: str | None = None, check_keys: bool = True) -> dict:
    """Await `work(backend, model, effort)` under the processing lock and return `{"result", "error",
    "spending_limit"}`. The model is the configured writing model unless given. Raises `Busy` with
    the `busy` text when a run holds the lock."""
    from watchdog import model_client
    from watchdog.pipeline import history, orchestrate
    from watchdog.pipeline.ingest_setup import STALE_SECONDS
    from watchdog.pipeline.locks import acquire_or_take_stale, heartbeat, lock_contents, release_lock
    from watchdog.vault_paths import processing_lock

    vault = Path(vault)
    if model is None:
        backend, model, effort = writing_stage()
    if check_keys:
        from watchdog.auth import check_run_keys
        check_run_keys(vault, [backend])
    lock = processing_lock(vault)
    if not acquire_or_take_stale(lock, lock_contents(label), STALE_SECONDS):
        raise Busy(busy)
    out: dict = {"result": None, "error": None, "spending_limit": None}
    try:
        with heartbeat(lock):
            orchestrate._begin_usage_run(vault)
            try:
                out["spending_limit"] = orchestrate._spending_stop()
                if not out["spending_limit"]:
                    progress.emit("stage", stage=stage, done=None, total=None)
                    with history.recording(vault, cause):
                        out["result"] = asyncio.run(work(backend, model, effort))
            except model_client.CALL_FAILURES as e:
                out["error"] = str(e)
            finally:
                orchestrate._end_usage_run(vault)
    finally:
        release_lock(lock)
    return out
