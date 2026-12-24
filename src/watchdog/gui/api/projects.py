"""`projects.*` — the registered investigations and their health, read from `projects.json` and
each vault's own registries. Mutations (new, rename, archive, …) run operations through
`action.run`, so nothing here writes."""

from __future__ import annotations

import json
from pathlib import Path

from watchdog.gui import vaultio
from watchdog.gui.rpc import RpcError, method
from watchdog.vault_paths import processing_log

_HEALTH = {"folder not found": "missing", "not a watchdog vault": "not_a_vault"}
_LOG_DEFAULT_LINES = 500
_LOG_MAX_LINES = 20000


def _find(slug: str) -> tuple[str, dict]:
    """The registry entry listed under exactly `slug` (as `projects.find` resolves it): never a
    prefix, so a stale slug can't reach another investigation."""
    projects = vaultio.registered_projects()
    if isinstance(slug, str) and slug in projects:
        return slug, projects[slug]
    raise RpcError("That investigation isn't registered.", code="not_found")


def project_dict(slug: str, info: dict) -> dict:
    """The app's `Project`: registry fields, a health verdict and cheap counts."""
    from watchdog.projects import check_health, load_registry
    from watchdog.vault import count_awaiting_post, count_awaiting_processing, count_failed, count_incoming

    vault = Path(info.get("path") or "")
    health = check_health({"path": str(vault)})
    health = _HEALTH.get(health, health) if health else None
    reg = None
    if health is None:
        try:
            reg = load_registry(vault)
        except (json.JSONDecodeError, OSError):
            health = "registry_corrupt"
    live = health in (None, "registry_corrupt")
    reg = reg if isinstance(reg, dict) else {}
    return {
        "slug": slug,
        "name": info.get("name") or slug,
        "description": info.get("description") or None,
        "path": str(vault),
        "archived": bool(info.get("archived")),
        # The app's sample investigation (D303), built with prepared answers for learning.
        "sample": bool(info.get("sample")),
        "created": info.get("created_at") or None,
        "health": health,
        # Whether the user has allowed Watchdog to work in this folder (watchdog/access.py);
        # always true when the app isn't enforcing access.
        "access": _access_granted(vault),
        "stats": {
            "documents": int(reg.get("document_count") or 0),
            "entities": int(reg.get("entity_count") or 0),
            "last_ingest": reg.get("last_updated") or None,
            "incoming": count_incoming(vault) if live else 0,
            "awaiting": (count_awaiting_processing(vault) + count_awaiting_post(vault)) if live else 0,
            "failed": count_failed(vault) if live else 0,
            # The version history's size on disk (D288), from a small cache the store keeps.
            "history_bytes": _history_bytes(vault) if live else None,
        },
    }


def _history_bytes(vault: Path) -> int | None:
    from watchdog.pipeline import history
    try:
        return history.history_bytes(vault)
    except OSError:
        return None


@method("projects.list")
def list_projects(all: bool = False) -> list[dict]:
    projects = vaultio.registered_projects()
    rows = [project_dict(slug, info) for slug, info in projects.items()
            if isinstance(info, dict) and (all or not info.get("archived"))]
    rows.sort(key=lambda p: p["name"].lower())
    return rows


@method("projects.get")
def get(slug: str) -> dict:
    slug, info = _find(slug)
    return project_dict(slug, info)


@method("projects.log")
def log(slug: str, lines: int | None = None) -> dict:
    slug, info = _find(slug)
    path = processing_log(Path(info.get("path") or ""))
    text = vaultio.read_text(path)
    out = [ln.rstrip("\r") for ln in text.splitlines()]
    n = _LOG_DEFAULT_LINES if lines is None else max(0, min(int(lines), _LOG_MAX_LINES))
    return {"lines": out[-n:] if n else []}


@method("projects.doctor")
def doctor() -> dict:
    """Listed investigations whose folder is gone or whose registry summary is damaged."""
    from watchdog.projects import damaged_findings, doctor_findings

    missing, corrupt = doctor_findings(vaultio.registered_projects())
    issues = []
    for slug, info, files in damaged_findings(vaultio.registered_projects()):
        issues.append({
            "kind": "damaged_records", "slug": slug, "name": info["name"], "path": info["path"],
            "problem": (f"{'A record file' if len(files) == 1 else 'Some record files'} can't be "
                        f"read: {', '.join(files)}"),
            "suggestion": ("Repair puts back the last good version from the investigation's "
                           "history and keeps the damaged file. Changes made since that version "
                           "are not in it."),
        })
    for slug, info, problem in missing:
        issues.append({
            "kind": "missing", "slug": slug, "name": info["name"], "path": info["path"],
            "problem": f"{problem.capitalize()}: {info['path']}",
            "suggestion": ("Use Move to point Watchdog at the folder's new location, or Remove "
                           "to take it off the list."),
        })
    for slug, info in corrupt:
        reg_path = Path(info["path"]) / ".watchdog" / "registry" / "registry.json"
        issues.append({
            "kind": "corrupt_registry", "slug": slug, "name": info["name"], "path": info["path"],
            "problem": f"Registry file is corrupt: {reg_path}",
            "suggestion": ("It's a regenerated summary cache — delete it and it will rebuild on "
                           "the next processing or post-processing run."),
        })
    return {"issues": issues}


@method("projects.leftovers")
def leftovers() -> list[str]:
    """The folders of investigations deleted earlier whose conversations or job output are still
    on this computer (`watchdog.traces`, D511)."""
    from watchdog import traces
    return traces.leftovers()


def _access_granted(vault) -> bool:
    from watchdog import access
    return not access.enforced() or access.is_granted(vault)
