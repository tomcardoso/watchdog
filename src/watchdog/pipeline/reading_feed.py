"""Documents handed to extraction while pre-processing is still reading the rest (D431).

Adding documents normally reads every file, then extracts. When nothing in the run needs the
reporter's yes first (every stage on this computer, or auto-approve on a Claude subscription, D263,
D306), the run starts extracting while pre-processing goes on in another thread: `QueueFeed` is
how the extraction learns of each document as it is queued.

A document whose scanned pages are in another language is held back (D383): it stays queued,
unextracted, for the question Add documents asks once the run ends. Queue files are written whole
or not at all (`write_json_atomic`), so a file seen in the queue is always complete.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable


def _asks_language(path: Path) -> bool:
    """True when the queued document at `path` carries a language question (D383)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    ask = ((data.get("metadata") or {}).get("language") or {}).get("ask")
    return isinstance(ask, dict) and bool(ask)


class QueueFeed:
    """New queued documents for an extraction run, while `reading_done()` is False.

    `accept` filters a list of queued shas to those the run may send (not held for a language
    question) and records them; `poll` returns the documents queued since the
    last call and whether reading has finished. Reading's state is checked before the queue is
    scanned, so the call that reports it finished also returns the last documents it queued."""

    interval = 1.0   # seconds between looks at the queue

    def __init__(self, vault: Path, reading_done: Callable[[], bool]):
        self.vault = vault
        self.reading_done = reading_done
        self.seen: set[str] = set()
        self.held: list[str] = []

    @property
    def queue_dir(self) -> Path:
        return self.vault / ".watchdog" / "queue"

    def accept(self, shas: list[str]) -> list[str]:
        """`shas` without the documents held for a language question, each checked once. A
        document seen before is kept, so a run started again after a rate-limit wait takes up
        the documents it had not finished."""
        out = []
        for sha in shas:
            if sha not in self.seen:
                self.seen.add(sha)
                if _asks_language(self.queue_dir / f"{sha}.json"):
                    self.held.append(sha)
            if sha not in self.held:
                out.append(sha)
        return out

    def poll(self) -> tuple[list[str], bool]:
        finished = self.reading_done()
        queued = sorted(p.stem for p in self.queue_dir.glob("*.json")) if self.queue_dir.is_dir() else []
        return self.accept([s for s in queued if s not in self.seen]), finished
