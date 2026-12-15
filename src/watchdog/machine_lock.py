"""App-wide slots on this computer: work that every investigation's runs share (D420).

A run's own locks live in its investigation (`pipeline/locks.py`), so runs in two investigations
never wait for each other there. Some work is limited by the computer, not the investigation:
pre-processing sizes its pool to every core and its OCR to the memory there is, so two at once
would each claim the whole machine; and extraction on a Claude subscription draws on one
account's rate limit, which throttles past a few calls at once (D136). `hold` (and `ahold`, for a
coroutine) gives out a fixed number of slots for such work, kept under `~/.watchdog/locks/`.

Each slot is an OS lock (`flock`, or `msvcrt.locking` on Windows) on its own file, so the system
releases it when its process ends, however it ends: a crashed worker never leaves a slot taken.
The holder writes who it is (investigation, pid, start time) to a file beside the lock, which a
waiting process reads to say what it is waiting for. A platform with neither lock gives every
caller a slot at once, as the registry lock does (`write_vault._registry_lock`).

Waiting polls once a second rather than blocking in the OS call, so Stop (Ctrl+C) reaches a
waiting process at once; it raises `WaitCancelled`.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Callable, Iterator

from watchdog import config

try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None
try:
    import msvcrt as _msvcrt  # Windows-only stdlib module
except ImportError:
    _msvcrt = None

POLL_SECONDS = 1.0

# The slot pre-processing takes, one per computer (D420).
PREPROCESSING = "pre-processing"
# The slots a document's extraction takes on a Claude subscription, as many as the run's
# concurrency, shared by every investigation's run (D421).
SUBSCRIPTION_CALLS = "subscription-calls"


class WaitCancelled(Exception):
    """Stop arrived while waiting for a slot: nothing was started."""


def lock_dir() -> Path:
    """Where the slots' files live. A function so tests can move it."""
    return config.home() / "locks"


def _try_lock(fh) -> bool:
    try:
        if _fcntl is not None:
            _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        elif _msvcrt is not None:
            fh.seek(0)
            _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def _unlock(fh) -> None:
    try:
        if _fcntl is not None:
            _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
        elif _msvcrt is not None:
            fh.seek(0)
            _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


def _holder_path(name: str, i: int) -> Path:
    return lock_dir() / f"{name}-{i}.json"


def holders(name: str, capacity: int = 1) -> list[dict]:
    """Who holds slots of `name`, as their holder files say: `{"vault", "pid", "started_at"}`.
    A holder file can outlive its lock by a moment (or for good, after a crash), so this says only
    who held a slot last; whether it is held is the lock's to say."""
    out = []
    for i in range(capacity):
        try:
            rec = json.loads(_holder_path(name, i).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _take(name: str, capacity: int, about: Path | None):
    """One free slot's open, locked file and its number, or None when every slot is held."""
    folder = lock_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(capacity):
        try:
            fh = open(folder / f"{name}-{i}.lock", "a+")
        except OSError:
            continue
        if _try_lock(fh):
            record = {"vault": str(about) if about else None, "pid": os.getpid(),
                      "started_at": datetime.datetime.now().isoformat(timespec="seconds")}
            try:
                _holder_path(name, i).write_text(json.dumps(record), encoding="utf-8")
            except OSError:
                pass   # only the waiting message loses its detail
            return fh, i
        fh.close()
    return None


@contextmanager
def hold(name: str, *, capacity: int = 1, about: Path | None = None,
         on_wait: Callable[[list[dict]], None] | None = None,
         poll: float = POLL_SECONDS, stop=None) -> Iterator[None]:
    """Hold one of `capacity` slots named `name` for the block, waiting until one is free.

    `about` is the investigation the work is for, written for others to read while they wait.
    `on_wait(holders)` is called once, the first time no slot is free. Stop while waiting raises
    `WaitCancelled`, and so does `stop` (a `threading.Event`) once set, for a wait in a thread
    that Stop's interrupt never reaches (D431)."""
    if _fcntl is None and _msvcrt is None:
        yield
        return
    taken = _take(name, capacity, about)
    if taken is None:
        if on_wait is not None:
            on_wait(holders(name, capacity))
        try:
            while taken is None:
                if stop is not None and stop.is_set():
                    raise WaitCancelled()
                time.sleep(poll)
                taken = _take(name, capacity, about)
        except KeyboardInterrupt:
            raise WaitCancelled() from None
    try:
        yield
    finally:
        _release(name, taken)


def _release(name: str, taken) -> None:
    fh, i = taken
    try:
        _holder_path(name, i).unlink(missing_ok=True)
    except OSError:
        pass
    _unlock(fh)
    fh.close()


@asynccontextmanager
async def ahold(name: str, *, capacity: int = 1, about: Path | None = None,
                on_wait: Callable[[list[dict]], None] | None = None,
                poll: float = POLL_SECONDS):
    """`hold` for a coroutine: the wait sleeps on the event loop, so the run's other documents
    carry on, and cancelling the task (Stop) ends the wait with `asyncio.CancelledError`."""
    if _fcntl is None and _msvcrt is None:
        yield
        return
    taken = _take(name, capacity, about)
    if taken is None:
        if on_wait is not None:
            on_wait(holders(name, capacity))
        while taken is None:
            await asyncio.sleep(poll)
            taken = _take(name, capacity, about)
    try:
        yield
    finally:
        _release(name, taken)
