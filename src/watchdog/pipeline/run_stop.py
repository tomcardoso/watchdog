"""What one document's failure does to the rest of a run: the one rule both ways of extracting
follow, document by document (`orchestrate.run`) and as a discounted batch
(`orchestrate._submit_batch`), so the two can't drift apart (D506).

A failure that is the document's own sets that document aside and the others go on. A limit, an
outage or a refused key would meet every document, so it stops the run and leaves the unfinished
ones queued. `Stops.attempt` tells them apart."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Awaitable, Callable

from watchdog import model_client, progress
from watchdog.pipeline.run_state import (
    SpendingLimitReached, _fail, _log, _queued_filename, _run, _say,
)

# What stops a run rather than failing a document.
STOPPING = (model_client.RateLimitError, model_client.ProviderAuthError, SpendingLimitReached)


def _cancelled(sha: str) -> dict:
    return {"sha256": sha, "filename": "", "status": "cancelled"}


class Stops:
    """Whether and why a run is stopping. `tasks` are the documents' tasks, cancelled by a stop
    that must not let calls go on; `under_way` those past every wait. `wait` is whether the caller
    resumes by itself after a rate limit; `rate` gives the run's recent tokens per minute."""

    def __init__(self, vault: Path, *, wait: bool = False, rate: Callable[[list], int] | None = None):
        self.vault = vault
        self.wait = wait
        self.rate = rate
        self.cancelled = asyncio.Event()
        self.reason: dict = {}      # {"rate_limit": "<notice>"} when a limit stopped the batch
        self.tasks: list = []
        self.under_way: set = set()

    def request(self, rate_limit: str | None = None, resets_at: int | None = None,
                unavailable: bool = False, auth_error: str | None = None,
                spending_limit: str | None = None) -> None:
        """Stop the batch once: flag it, record why, cancel in-flight work. Idempotent.

        A spending-limit stop (D324) cancels nothing, and a rate limit or an outage (D448)
        only the documents not yet under way: a call already sent is paid for either way, so
        each in-flight document stops at its own next checkpoint instead. A refused key or
        account still cancels everything, since a call left running could be billed in a way
        the reporter did not choose (D406)."""
        if self.cancelled.is_set():
            return
        self.cancelled.set()
        if rate_limit:
            self.reason["rate_limit"] = rate_limit
            self.reason["resets_at"] = resets_at
            self.reason["unavailable"] = unavailable
        if auth_error:
            self.reason["auth_error"] = auth_error
        if spending_limit:
            self.reason["spending_limit"] = spending_limit
            return
        _run.halted = bool(rate_limit)
        for t in self.tasks:
            if not (_run.halted and t in self.under_way):
                t.cancel()

    def interrupt(self) -> None:
        """Stop pressed (SIGINT)."""
        if self.cancelled.is_set():
            # A spending limit, a rate limit or an outage lets in-flight documents run to
            # their next checkpoint; Stop still cancels them.
            if (self.reason.get("spending_limit") or _run.halted) and not self.reason.get("interrupted"):
                self.reason["interrupted"] = True
                for t in self.tasks:
                    t.cancel()
            return
        print()
        _say("Interrupted — finishing current writes, then stopping…")
        self.request()

    def spending(self, sha: str, msg: str, started: bool = False) -> dict:
        if started:   # its row showed it under way; it is back in the queue
            progress.emit("doc", sha=sha, filename=_queued_filename(self.vault, sha) or "",
                          state="queued",
                          detail="the run is stopping" if _run.halted else "spending limit")
        if not self.cancelled.is_set():
            print()
            _say(msg)
            progress.emit("message", text=msg)
            _log(self.vault, f"SPENDING LIMIT {msg}")
            self.request(spending_limit=msg)
        return _cancelled(sha)

    async def attempt(self, sha: str, work: Callable[[], Awaitable[dict]]) -> dict:
        """`work()`'s result for one document, or what its failure means: set aside, or left
        queued because the run is stopping."""
        try:
            return await work()
        except model_client.RateLimitError as e:  # session-wide — stop, leave queued for resume
            return self._provider_limit(sha, e)
        except model_client.ProviderAuthError as e:
            # A bad key or an empty balance fails every document the same way —
            # stop and leave them queued rather than quarantine each one.
            if not self.cancelled.is_set():
                print()
                _say(f"The provider refused this run — {e}")
                _say("Stopping; finished documents are saved and the rest stay queued. "
                     "Fix the key or balance in Settings, then add documents again.")
                self.request(auth_error=str(e))
            return _cancelled(sha)
        except SpendingLimitReached as e:    # between calls — queue file and checkpoints stay
            return self.spending(sha, str(e), started=True)
        except asyncio.CancelledError:       # a Stop mid-document — queue file stays
            return _cancelled(sha)
        except Exception as e:               # one bad doc must not sink the batch
            return _fail(self.vault, sha, "", f"unexpected error: {e}")

    def _provider_limit(self, sha: str, e: model_client.RateLimitError) -> dict:
        name = _queued_filename(self.vault, sha) or ""
        if self.cancelled.is_set():     # the same limit, met by a call that was already under way
            progress.emit("doc", sha=sha, filename=name, state="queued", detail="the run is stopping")
            return _cancelled(sha)
        print()
        # An outage (D444) stops and resumes the run the same way.
        down = isinstance(e, model_client.ProviderUnavailableError)
        what = "Provider unavailable" if down else "Rate limit reached"
        progress.emit("doc", sha=sha, filename=name, state="failed",
                      detail="provider unavailable" if down else "rate limit")
        progress.emit("message", text=f"{what}: {e}")
        _say(f"{what} — {e}")
        if down:
            _log(self.vault, f"PROVIDER UNAVAILABLE {e}")
        # #563: ground the "lower extract_concurrency" advice below in the actual
        # numbers instead of leaving it a guess — the tokens/min this run was
        # sustaining right before the stop, and (when the provider sent them) the
        # last-seen remaining/limit off the 429 itself.
        detail_parts = []
        rate = self.rate(_run.usage) if self.rate and _run.usage and not down else 0
        if rate:
            detail_parts.append(f"~{rate:,} tokens/min observed")
        rl = e.rate_limit or {}
        remaining, limit = rl.get("remaining_tokens"), rl.get("limit_tokens")
        if remaining is not None and limit is not None:
            detail_parts.append(f"provider reported {remaining:,}/{limit:,} tokens remaining")
        elif limit is not None:
            detail_parts.append(f"provider token limit {limit:,}/min")
        if detail_parts:
            _say(f"{'; '.join(detail_parts)} — consider a lower extract_concurrency.")
        if self.wait:
            _say("Stopping; finished documents are saved. Waiting to resume automatically once it "
                 f"{'is back' if down else 'resets'}.")
        else:
            _say("Stopping; finished documents are saved. Add documents again "
                 f"once it {'is back' if down else 'resets'} to continue.")
        self.request(rate_limit=str(e), resets_at=e.resets_at, unavailable=down)
        others = sum(1 for t in self.under_way if not t.done()) - 1
        if others > 0:
            _say(f"{others} other document{'s' if others != 1 else ''} already "
                 f"under way will finish what was sent first.")
        return _cancelled(sha)
