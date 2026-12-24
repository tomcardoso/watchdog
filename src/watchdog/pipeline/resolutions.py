"""Resolution / acknowledgment store (#266).

The vault had no memory of what the journalist had already dealt with: the watchlist
re-reported every historical hit, the lead sweep re-listed the same items on every ingest, and
contradiction callouts piled up append-only with no way to mark one handled short of editing the
note by hand. This is the one deterministic mechanism serving all three — a small acknowledgment
store the report generators consult, so acknowledged items drop out of the active list and the
reports gain the workable-queue property. Pure I1-side Python: no model calls, no judgement.

Stored at ``.watchdog/registry/resolutions.json``::

    {"schema_version": 1, "resolved": {"<rid>": {"at": "<iso>", "label": "<human label>"}}}

Resolution ids (``rid``) are stable, human-copyable tokens the reports print next to each item
(embedded as an unobtrusive ``<!--wid:<rid>-->`` marker so the id travels with the item):

  * ``lead:<signal>:<entity_id>`` — ``signal`` ∈ ``unprofiled`` | ``isolated`` | ``inferred``.
    Review lists only ``inferred``, as *leads* (D399, D522); a mark made on one of the others while
    Review still listed them is kept, and Claude's ``leads`` tool leaves the item out
  * ``contradiction:<hash>``      — ``sha1[:12]`` of the normalized callout text
  * ``alert:<sha7>:<hash>``       — document ``sha256[:7]`` + ``sha1[:8]`` of the watch term
  * ``request:<hash>``            — ``sha1[:12]`` of the normalized ``what`` text (#365), keyed
    vault-wide (not per source document, #416) so the same artifact cited by several documents
    is one request carrying every citing document, not one per citation

The app's Review screen marks an item handled (``resolve``) or reopens it (``unresolve``).
"""

import datetime
import hashlib
import json
import re
from pathlib import Path

from watchdog.pipeline.json_io import _read_json, write_records

_SCHEMA_VERSION = 1


def _path(vault: Path) -> Path:
    return vault / ".watchdog" / "registry" / "resolutions.json"


def _short(text: str, n: int) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:n]


def _callout_text(callout: str) -> str:
    """Normalize a contradiction callout to stable text for hashing: strip blockquote
    markers and collapse whitespace so cosmetic reflow doesn't change the id. A link to a fact's
    line (`#^f-…`) and the rendered "disputed" label are dropped too (D283): a contradiction is the
    same one whether or not its sides link to their facts, and whatever the reporter's marks."""
    stripped = re.sub(r"(?m)^\s*>\s?", "", callout)
    stripped = re.sub(r"#\^f-[0-9a-f]+(?:-\d+)?", "", stripped).replace(" · *disputed*", "")
    return re.sub(r"\s+", " ", stripped).strip().lower()


# ── Stable id builders ──────────────────────────────────────────────────────────

def lead_id(signal: str, entity_id: str) -> str:
    return f"lead:{signal}:{entity_id}"


# The two lead signals that are extraction leftovers rather than judgement calls: Review no
# longer lists them (D399, D522), though Claude's ``leads`` tool still finds them. Their ids keep the ``lead:`` prefix.
GAP_PREFIXES = ("lead:unprofiled:", "lead:isolated:")


def is_gap_id(rid: str) -> bool:
    return isinstance(rid, str) and rid.startswith(GAP_PREFIXES)


def contradiction_id(callout: str) -> str:
    return f"contradiction:{_short(_callout_text(callout), 12)}"


def alert_id(sha256: str, term: str) -> str:
    return f"alert:{sha256[:7]}:{_short(term, 8)}"


def duplicate_id(sha256: str) -> str:
    return f"duplicate:{sha256[:12]}"


def mixed_id(entity_id: str) -> str:
    return f"mixed:{entity_id}"


def request_id(what: str) -> str:
    normalized = re.sub(r"\s+", " ", what).strip().lower()
    return f"request:{_short(normalized, 12)}"


def split_callouts(contradictions: str) -> list[str]:
    """Split an accumulated ``## Contradictions`` body into individual callout blocks
    (blocks are separated by blank lines, the join `dedup_callouts`/note-render uses)."""
    if not contradictions.strip():
        return []
    return [b for b in re.split(r"\n\s*\n", contradictions.strip()) if b.strip()]


def dedup_callouts(callouts: list[str]) -> list[str]:
    """Dedup callout blocks by normalized text (#288), keeping first-seen original wording."""
    seen: set[str] = set()
    result: list[str] = []
    for callout in callouts:
        callout = callout.strip()
        if not callout:
            continue
        key = _callout_text(callout)
        if key not in seen:
            seen.add(key)
            result.append(callout)
    return result


def filter_callouts(callouts: list[str], resolved: frozenset[str]) -> list[str]:
    """Drop resolved callouts from a list (#266 / #288).

    A callout whose ``contradiction_id`` is resolved is removed; the rest keep their order.
    Registry state is untouched — this is a render-time overlay, so unresolving restores it."""
    if not resolved:
        return callouts
    return [c for c in callouts if contradiction_id(c) not in resolved]


# ── Store I/O ───────────────────────────────────────────────────────────────────

def load(vault: Path) -> dict:
    """Load the store, returning a fresh empty structure on missing/corrupt file."""
    try:
        data = _read_json(_path(vault))
    except (OSError, json.JSONDecodeError):
        return {"schema_version": _SCHEMA_VERSION, "resolved": {}}
    if not isinstance(data, dict) or not isinstance(data.get("resolved"), dict):
        return {"schema_version": _SCHEMA_VERSION, "resolved": {}}
    return data


def resolved_ids(vault: Path) -> frozenset[str]:
    """The set of acknowledged rids — the one thing the report generators need."""
    return frozenset(load(vault).get("resolved", {}))


def save(vault: Path, data: dict) -> None:
    path = _path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_records(path, data)


def resolve(vault: Path, rids, label: str = "") -> list[str]:
    """Mark rids resolved. Returns the rids newly added (already-resolved ones are skipped)."""
    data = load(vault)
    resolved = data.setdefault("resolved", {})
    now = datetime.datetime.now().isoformat(timespec="seconds")
    added: list[str] = []
    for rid in rids:
        rid = rid.strip()
        if not rid or rid in resolved:
            continue
        resolved[rid] = {"at": now, "label": label}
        added.append(rid)
    if added:
        save(vault, data)
    return added


def unresolve(vault: Path, rids) -> list[str]:
    """Remove rids from the store. Returns the rids actually removed."""
    data = load(vault)
    resolved = data.setdefault("resolved", {})
    removed: list[str] = []
    for rid in rids:
        rid = rid.strip()
        if rid in resolved:
            del resolved[rid]
            removed.append(rid)
    if removed:
        save(vault, data)
    return removed


# ── Merge propagation (#219 / D54) ───────────────────────────────────────────────

def remap_entity(vault: Path, old_id: str, new_id: str) -> int:
    """Follow an entity merge: rewrite ``lead:<signal>:<old_id>`` rids onto ``new_id`` so a
    resolution survives the merge. Contradiction and alert rids are keyed on content, not entity
    id, so they need no remap. Returns the number of rids rewritten."""
    from watchdog.pipeline import worth
    worth.remap(vault, {lead_id("inferred", old_id): lead_id("inferred", new_id)})
    data = load(vault)
    resolved = data.get("resolved", {})
    suffix = f":{old_id}"
    to_move = [rid for rid in resolved if rid.startswith("lead:") and rid.endswith(suffix)]
    if not to_move:
        return 0
    for rid in to_move:
        new_rid = rid[: -len(suffix)] + f":{new_id}"
        resolved.setdefault(new_rid, resolved.pop(rid))
    save(vault, data)
    return len(to_move)


def remap_rid(vault: Path, old_rid: str, new_rid: str) -> bool:
    """Move a resolved-state entry from ``old_rid`` to ``new_rid`` wholesale (#416) — used when
    the document-request dedup pass folds one rid's entry into another's, so a request the
    journalist already resolved under its old id doesn't reappear as newly open under the
    survivor's id. A no-op (and returns ``False``) if ``old_rid`` was never resolved or
    ``new_rid`` is already resolved."""
    if old_rid == new_rid:
        return False
    data = load(vault)
    resolved = data.get("resolved", {})
    if old_rid not in resolved or new_rid in resolved:
        return False
    resolved[new_rid] = resolved.pop(old_rid)
    save(vault, data)
    return True
