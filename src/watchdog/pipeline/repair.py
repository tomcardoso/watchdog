"""Repairing an investigation's damaged record files (D452).

A record file (`json_io.RECORD_FILES`) that can't be read is never written over: every operation
that would stops with `RecordsDamaged`. `repair` puts each one's last good version back from the
investigation's history (D286) and keeps the damaged file in `.watchdog/damaged/`. A file with no
good version in history is only set aside when nothing of the reporter's or the documents' is lost
by starting it again (`request_sources.json` and `review_worth.json`, which the next run makes again); any other
is left where it is, and said so.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from watchdog.pipeline import history
from watchdog.pipeline.json_io import damaged_records, write_text_atomic

REBUILDABLE = frozenset({"request_sources.json", "review_worth.json"})


def _last_good(vault: Path, rel: str) -> tuple[str, str | None] | None:
    """`(text, when it was recorded)` of the newest version in history that can be read."""
    index = history._load_index(history.history_dir(vault))
    for v, blob in reversed((index["files"].get(rel) or {}).get("h") or []):
        try:
            text = history._text(vault, blob)
            if text is not None and isinstance(json.loads(text), dict):
                return text, (index["versions"].get(str(v)) or {}).get("at")
        except (OSError, ValueError):
            continue
    return None


def repair(vault: Path) -> dict:
    """Repair every damaged record file. Returns ``{"restored": [{file, from}], "set_aside": [file],
    "unrepaired": [file], "kept_in": path or None}``."""
    from watchdog.pipeline.write_vault import _registry_lock
    vault = Path(vault)
    out: dict = {"restored": [], "set_aside": [], "unrepaired": [], "kept_in": None}
    reg = vault / ".watchdog" / "registry"
    if not reg.is_dir():
        return out
    aside = vault / ".watchdog" / "damaged" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with _registry_lock(reg):
        for path in damaged_records(vault):
            good = _last_good(vault, path.relative_to(vault).as_posix())
            if good is None and path.name not in REBUILDABLE:
                out["unrepaired"].append(path.name)
                continue
            aside.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, aside / path.name)
            out["kept_in"] = aside.relative_to(vault).as_posix()
            if good is None:
                path.unlink()
                out["set_aside"].append(path.name)
            else:
                write_text_atomic(path, good[0])
                out["restored"].append({"file": path.name, "from": good[1]})
        if out["restored"]:
            history.safe_snapshot(vault, {"kind": "repair", "files": [r["file"] for r in out["restored"]]})
    return out
