"""Where a document's original is between being read and being saved (D500).

Pre-processing moves an original from `incoming/` to `.watchdog/staging/<sha256>/`, and saving moves
it on to `morgue/`. The queue descriptor is written before the first move, so a Stop, a crash or a
full disk leaves the original either in `incoming/` or beside a descriptor that names it, never in
the hidden folder with nothing pointing at it. `recover` finds the ones earlier versions left there.

Paths are stored relative to the investigation. Earlier versions stored the whole path, which went
stale when the folder was moved or renamed and, in a copy of it, named the first folder's file. So a
path outside the investigation is never followed: the file is looked for by its SHA-256.
"""

from __future__ import annotations

import shutil
from pathlib import Path, PurePosixPath, PureWindowsPath

from watchdog.pipeline.file_names import fit
from watchdog.pipeline.json_io import _read_json_or
from watchdog.vault_paths import incoming_dir


def staging_dir(vault: Path) -> Path:
    return Path(vault) / ".watchdog" / "staging"


def staged_path(sha256: str, name: str) -> str:
    """Where an original called `name` waits to be saved, relative to the investigation."""
    return f".watchdog/staging/{sha256}/{name}"


def _name(recorded: str | None) -> str:
    recorded = recorded or ""
    return PureWindowsPath(recorded).name if "\\" in recorded else PurePosixPath(recorded).name


def _files(folder: Path) -> list[Path]:
    try:
        return sorted(f for f in folder.iterdir() if f.is_file() and not f.name.startswith("."))
    except OSError:
        return []


def staged(vault: Path, sha256: str, recorded: str | None = None) -> Path | None:
    """The original in the staging folder: the recorded name, else the only file there."""
    if not sha256:
        return None
    folder = staging_dir(vault) / sha256
    if (name := _name(recorded)) and (folder / name).is_file():
        return folder / name
    files = _files(folder)
    return files[0] if files else None


def locate(vault: Path, sha256: str, recorded: str | None, filename: str | None = None) -> Path | None:
    """The original waiting to be saved, or None when it isn't in the investigation. A `recorded`
    path outside the investigation is another folder's file and is ignored."""
    vault = Path(vault)
    if found := staged(vault, sha256, recorded):
        return found
    if recorded:
        path = vault / recorded
        try:
            if path.is_file() and path.resolve().is_relative_to(vault.resolve()):
                return path
        except OSError:
            pass
    # Recorded, but stopped before the move: still in incoming/, known by its bytes.
    from watchdog.pipeline.preprocess import sha256_file
    names = {n for n in (filename, _name(recorded)) if n}
    incoming = incoming_dir(vault)
    for f in sorted(incoming.rglob("*")) if incoming.is_dir() and names else []:
        try:
            if f.name in names and f.is_file() and sha256_file(f) == sha256:
                return f
        except OSError:
            continue
    return None


def stage(vault: Path, sha256: str, path: Path) -> None:
    """Move `path` to the staging folder. Raises OSError, leaving the file where it is."""
    folder = staging_dir(vault) / sha256
    folder.mkdir(parents=True, exist_ok=True)
    path.replace(folder / path.name)


def put_back(vault: Path, record, path: Path) -> bool:
    """Move `path` to where a saved document's `record` says its original is, when nothing is
    there. False when the original is in place or it can't be done."""
    vault = Path(vault)
    morgue = record.get("morgue_path") if isinstance(record, dict) else None
    if not morgue:
        return False
    target = vault / morgue
    try:
        if target.exists() or not target.resolve().is_relative_to(vault.resolve()):
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(target))
    except OSError:
        return False
    return True


def _recorded(vault: Path) -> set[str]:
    """Every document with a record that leads to its staged original."""
    w = Path(vault) / ".watchdog"
    return {p.stem for d in (w / "queue", w / "queue" / "_failed", w / "queue" / "_kept", w / "extracted")
            for p in d.glob("*.json")}


def stranded(vault: Path) -> list[tuple[str, list[Path]]]:
    """`(sha256, files)` for each staging folder holding an original that no record leads to."""
    root = staging_dir(vault)
    folders = {d.name: files for d in (root.iterdir() if root.is_dir() else ())
               if d.is_dir() and (files := _files(d))}
    if not folders:
        return []
    known = _recorded(vault)
    documents = _read_json_or(Path(vault) / ".watchdog" / "registry" / "documents.json", None)
    out = []
    for sha, files in sorted(folders.items()):
        if (Path(vault) / ".watchdog" / "queue" / f"{sha}.json").exists():
            continue
        rec = documents.get(sha) if isinstance(documents, dict) else None
        if isinstance(rec, dict):
            # Saved, but the original was never filed (the folder was moved in between).
            morgue = rec.get("morgue_path")
            if morgue and not (Path(vault) / morgue).exists():
                out.append((sha, files))
        elif sha not in known:
            out.append((sha, files))
    return out


def recover(vault: Path) -> tuple[list[str], list[str]]:
    """Give each stranded original its place back: a saved document's goes where its record says,
    any other returns to `incoming/` to be read. Returns the names of each kind. The caller holds
    the pre-processing lock. A file that can't be moved is left for the next time."""
    vault = Path(vault)
    filed, returned = [], []
    documents = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    for sha, files in stranded(vault):
        rec = documents.get(sha) if isinstance(documents, dict) else None
        try:
            if isinstance(rec, dict):
                if put_back(vault, rec, files[0]):
                    filed.append(files[0].name)
            else:
                for f in files:
                    target = incoming_dir(vault) / f.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    n = 1
                    while target.exists():
                        n += 1
                        target = target.with_name(fit(f.stem, f"-{n}{f.suffix}"))
                    shutil.move(str(f), str(target))
                    returned.append(target.name)
            (staging_dir(vault) / sha).rmdir()
        except OSError:
            continue
    return filed, returned
