"""Documents a reporter keeps as background (#844, D488): a view overlay, never an edit.

A large investigation holds documents kept just in case beside the ones the story rests on, and
every one of them adds items to Review. A document on this list still counts for everything else:
its facts, its entities, Search, the Timeline, Ask Claude and every model input are unchanged. Only
Review, and the counts and reports drawn from it, set aside an item that rests on nothing but
background documents (`rests_on_background`). An item that also involves one other document stays,
and so does a watchlist alert, since the reporter asked for that term by name.

Stored at ``.watchdog/registry/background.json``, keyed on the document's hash, so a document
processed again keeps its mark::

    {"schema_version": 1, "documents": {"<sha256>": {"at": "<iso>", "by": "<reporter>"}}}
"""

from __future__ import annotations

import datetime
import json
from collections.abc import Iterable
from pathlib import Path

from watchdog.pipeline.json_io import _read_json, _read_json_or, write_records

SCHEMA_VERSION = 1
FILE = "background.json"


def path(vault: Path) -> Path:
    return Path(vault) / ".watchdog" / "registry" / FILE


def load(vault: Path) -> dict:
    """The store, or a fresh empty one when it is missing or unreadable."""
    try:
        data = _read_json(path(vault))
    except (OSError, json.JSONDecodeError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("documents"), dict):
        return {"schema_version": SCHEMA_VERSION, "documents": {}}
    return data


def shas(vault: Path) -> frozenset[str]:
    """The hashes of the documents marked as background."""
    return frozenset(load(vault)["documents"])


def rests_on_background(docs: Iterable[str | None], background: frozenset[str]) -> bool:
    """Whether every document in `docs` is background. False when none is known, so an item whose
    documents can't be told is never set aside."""
    known = {d for d in docs if d}
    return bool(background) and bool(known) and known <= background


def run_mark(vault: Path, ids: list[str], on: bool) -> dict:
    """Mark the documents `ids` as background, or (`on` false) take the mark off. Raises
    `ValueError` naming one that is not in the investigation."""
    from watchdog.pipeline import history
    from watchdog.pipeline.verification import reporter_name
    from watchdog.pipeline.write_vault import _registry_lock

    ids = [i.strip() for i in dict.fromkeys(ids) if isinstance(i, str) and i.strip()]
    if not ids:
        raise ValueError("Choose at least one document.")
    reg = Path(vault) / ".watchdog" / "registry"
    docs = _read_json_or(reg / "documents.json", {})
    missing = [i for i in ids if not isinstance(docs.get(i), dict)]
    if missing:
        raise ValueError(f"There is no document “{missing[0][:12]}” in this investigation.")
    names = [docs[i].get("title") or docs[i].get("filename") or i[:12] for i in ids]
    with _registry_lock(reg):
        data = load(vault)
        listed = data["documents"]
        changed = [i for i in ids if (i in listed) != on]
        if changed:
            with history.recording(vault, {"kind": "background" if on else "not_background",
                                           "names": names[:3], "count": len(ids)},
                                   [f".watchdog/registry/{FILE}"]):
                for i in changed:
                    if on:
                        listed[i] = {"at": datetime.datetime.now().isoformat(timespec="seconds"),
                                     "by": reporter_name()}
                    else:
                        del listed[i]
                write_records(path(vault), data)
    return {"changed": changed, "background": on, "names": names[:3]}
