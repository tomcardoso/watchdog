"""Shared low-level JSON file I/O helpers (#636).

Stdlib-only by design (mirrors `pipeline/abort.py`'s pattern) so both the operations and any
`pipeline/*.py` module can import it with no circular-import risk.
"""

import errno
import json
import os
import threading
import time
from pathlib import Path


# An `OSError` that every later write would meet too.
DISK_FULL = frozenset({errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)})


class RecordsDamaged(RuntimeError):
    """One of the investigation's record files exists but can't be read (D452). Raised instead of
    writing over it: the message is for the reporter."""

    def __init__(self, path: Path):
        self.path = Path(path)
        super().__init__(f"One of this investigation's record files is damaged: {self.path.name}. "
                         "Nothing was written over it. Choose Check investigations on the list of "
                         "investigations, or under Settings, to repair it.")


def _read_json(path: Path):
    """Read and parse a JSON file. Raises `OSError` (e.g. `FileNotFoundError`) if the file
    can't be read, or `json.JSONDecodeError` if it's corrupt — same as the inline
    `json.loads(path.read_text(encoding="utf-8"))` this replaces at each call site."""
    return json.loads(path.read_text(encoding="utf-8"))


def _read_json_or(path: Path, default, catch=(OSError, json.JSONDecodeError)):
    """Read and parse a JSON file, returning `default` if reading raises one of `catch`
    (missing/corrupt by default)."""
    try:
        return _read_json(path)
    except catch:
        return default


def write_text_atomic(path: Path, text: str, durable: bool = True) -> None:
    """Write `text` to `path` through a temporary file beside it, which then replaces it: a crash,
    a Stop or a full disk mid-write leaves the old file whole, never half of the new one (D452).
    `durable` also has the disk confirm the contents before the replacement, so a power cut can't
    leave an empty file under the final name; pass False for a file rebuilt from others."""
    path = Path(path)
    if path.is_symlink():
        path = path.resolve()
    # Not named after `path`: the longer name would not fit for one near the system's limit (D504).
    tmp = path.with_name(f".{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            if durable:
                f.flush()
                os.fsync(f.fileno())
        try:
            os.chmod(tmp, path.stat().st_mode & 0o777)
        except OSError:
            pass
        replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def replace(tmp: Path, path: Path) -> None:
    """`os.replace`, tried again for a moment on Windows, where it is refused while another
    program (Obsidian, a virus scanner) or another part of Watchdog has the target
    open. Every file written beside itself and moved into place goes through here."""
    for wait in (0.02, 0.05, 0.1, 0.2, 0.4, 0.8):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(wait)
    os.replace(tmp, path)


def write_json_atomic(path: Path, data) -> None:
    """Write `data` as compact JSON through `write_text_atomic`. For files another step parses
    whole, like a queue descriptor."""
    write_text_atomic(path, json.dumps(data, ensure_ascii=False))


# The files under `.watchdog/registry/` that hold what nothing else does: what the documents
# produced and what the reporter decided. `registry.json` and `manifest.json` are summaries of these.
RECORD_FILES = ("entities.json", "documents.json", "merges.json", "verification.json",
                "resolutions.json", "requests.json", "relationships.json", "hidden.json",
                "request_sources.json", "review_worth.json")


def damaged_records(vault: Path) -> list[Path]:
    """The investigation's record files that can't be read."""
    reg = Path(vault) / ".watchdog" / "registry"
    return [reg / name for name in RECORD_FILES if damaged(reg / name)]


def damaged(path: Path) -> bool:
    """True when a record file is there but isn't a JSON object: cut off, emptied, or not JSON. A
    missing file is not damaged; neither is one that can't be opened just now (`OSError`)."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return False
    try:
        return not isinstance(json.loads(raw.decode("utf-8")), dict)
    except ValueError:
        return True


def write_records(path: Path, data) -> None:
    """Write one of the investigation's registry files, indented. Readers treat a damaged file as
    empty so a screen still opens, so a record file (`RECORD_FILES`) is checked here, before it is
    replaced: raises `RecordsDamaged` rather than save over records that could not be read."""
    path = Path(path)
    if path.name in RECORD_FILES and damaged(path):
        raise RecordsDamaged(path)
    write_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def write_private_json(path: Path, data) -> None:
    """Write `data` as JSON to a file only its owner can read (0600), for the config and
    credentials files (#304). The file is created with that mode rather than chmod-ed after
    writing, so a newly created file holding API keys is never world-readable, even briefly.

    The write is atomic (#690): the JSON goes to a 0600 temporary file beside the target, which
    then replaces it, so a crash or a full disk mid-write leaves the old file whole rather than a
    truncated credentials file."""
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            else:  # Windows: no fchmod; os.chmod only toggles the read-only bit there anyway
                os.chmod(tmp, 0o600)
            os.write(fd, (json.dumps(data, indent=2) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
