"""Obsidian's own list of vaults (`obsidian.json`), which Watchdog keeps in step with its
investigations so each one opens in Obsidian without the reporter adding it by hand.

Every function here is best-effort: Obsidian not being installed, or its file being missing or
unreadable, never stops the change to the investigation itself.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path


def config_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "obsidian" / "obsidian.json"
    # An unset or empty XDG_CONFIG_HOME means ~/.config (`Path("")` is ".", which is truthy).
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "obsidian" / "obsidian.json"


def installed() -> bool:
    try:
        return config_path().parent.exists()
    except Exception:  # noqa: BLE001
        return False


def register(vault: Path) -> None:
    """Add `vault` to Obsidian's list. Nothing is done when Obsidian has never run here (no folder):
    the app adds an investigation the first time it is opened in Obsidian (D483)."""
    cfg = config_path()
    if not cfg.parent.is_dir():
        return
    try:
        data = json.loads(cfg.read_text()) if cfg.exists() else {"vaults": {}}
        data.setdefault("vaults", {})[secrets.token_hex(8)] = {
            "path": str(vault),
            "ts": int(datetime.now(timezone.utc).timestamp() * 1000),
        }
        cfg.write_text(json.dumps(data))
    except Exception as e:  # noqa: BLE001
        _warn("add", vault, e)


def unregister(vault: Path) -> None:
    _edit(lambda vaults: {k: v for k, v in vaults.items() if v.get("path") != str(vault)})


def relocate(old: Path | str, new: Path) -> None:
    """Point Obsidian's entry for `old` at `new` (an investigation renamed or moved). The entry's
    `ts` becomes now: a running Obsidian has not read the new path, and the app's warning before
    opening (D418) goes by when the entry was added."""
    def move(vaults: dict) -> dict:
        for v in vaults.values():
            if v.get("path") == str(old):
                v["path"] = str(new)
                v["ts"] = int(datetime.now(timezone.utc).timestamp() * 1000)
        return vaults
    _edit(move)


def _edit(change) -> None:
    cfg = config_path()
    try:
        if not cfg.exists():
            return
        data = json.loads(cfg.read_text())
        data["vaults"] = change(data.get("vaults", {}))
        cfg.write_text(json.dumps(data))
    except Exception as e:  # noqa: BLE001
        _warn("update", cfg, e)


def _warn(action: str, path: Path, e: Exception) -> None:
    """Best-effort still, but never silent: a refused write here once went unnoticed for weeks
    (D483). Goes to the backend's log."""
    print(f"WARN Obsidian's vault list: could not {action} {path}: {e}", file=sys.stderr)
