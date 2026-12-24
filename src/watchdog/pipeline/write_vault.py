#!/usr/bin/env python3
"""Write every vault artifact for one staged extraction: the deterministic writer the finalize
commit pass replays (D126, I7).

Extraction JSON as consumed here, after `postflight.explode_key_facts` has fanned the dated
`key_facts` out into per-entity `timeline_events` (D26). The model itself emits only `key_facts`
and the entity graph:
{
  "document": {
    "sha256": str, "filename": str, "original_path": str,
    "title": str, "document_type": str, "date_of_document": str|null,
    "page_count": int, "source": str|null, "obtained": str|null,
    "sidecar": str|null,  // filtered/allowlisted .yml text (D121) — re-written into morgue
    "near_duplicate_of": str|null, "shingles": [],
    "summary": str,
    "key_facts": [{"fact": str, "page": int|null, "basis": "stated"|"inferred",
                   "date": str|null, "entities": [str], "quote": str|null}]
  },
  "entities": [
    {
      "id": str, "name": str, "type": str, "aliases": [],
      "contradictions": [str]|null,    // each a `> [!contradiction]` callout block
      "timeline_events": [             // reconstructed by postflight from this id's dated facts
        {
          "date": str,   // YYYY-MM-DD, YYYY-MM, or YYYY
          "event": str,
          "page": int|null,
          "basis": "stated"|"inferred"
        }
      ],
      "roles": [
        {
          "relationship": str, "target_id": str,   // target_name/target_type resolved from id
          "page": int|null, "basis": "stated"|"inferred",
          "date_range": str|null
        }
      ]
    }
  ],
  "morgue_entity_id": str|null,           // null: no identifiable subject (morgue/_no-subject/)
  "morgue_document_type": str
}"""

import hashlib
import json
import re
import shutil
import sys
import time
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import yaml

from watchdog.pipeline.entity_norm import name_variants
from watchdog.pipeline.entity_type import canonical_type
from watchdog.pipeline.file_names import LIMIT, fit, short_slug
from watchdog.pipeline.json_io import _read_json_or, write_records, write_text_atomic
from watchdog.vault_paths import full_text_path, incoming_dir

try:
    from fcntl import flock as _flock, LOCK_EX as _LOCK_EX, LOCK_UN as _LOCK_UN
    _HAS_FLOCK = True
except ImportError:
    _HAS_FLOCK = False  # Windows

try:
    import msvcrt as _msvcrt  # Windows-only stdlib module
except ImportError:
    _msvcrt = None  # macOS/Linux


# ── Helpers ───────────────────────────────────────────────────────────────────

def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# The morgue folder for an original whose extraction named no primary subject (D393). Not an
# entity id: `slugify` never produces a leading underscore, so no entity can collide with it.
NO_SUBJECT_DIR = "_no-subject"


def slugify(text: str) -> str:
    """Convert arbitrary text to a URL-safe kebab-case slug, cut to fit a file name (D504)."""
    s = text.lower().strip()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"[\s_]+", "-", s)
    s = re.sub(r"-+", "-", s)
    return short_slug(s.strip("-"))


def _type_dir(entity_type: str) -> str:
    """Directory name for an entity type. Entity ``id`` is slugified upstream in postflight
    (#303), but ``type`` is not — it stays a display value (e.g. "Person"), so this is the
    one place it becomes a path segment; route it through the full ``slugify`` (not just
    ``.lower()``) so a hostile value (e.g. containing ``../``) can't traverse out of the
    entities directory."""
    return slugify(entity_type) or "entity"


def _doc_slug(filename: str) -> str:
    return slugify(Path(filename).stem) or "document"


def _unique_doc_slug(vault_path: Path, slug: str, sha256: str, filename: str,
                     documents_reg: dict) -> str:
    """The document-note slug for `sha256` — `slug` unless another document already owns it.

    Ownership is decided by the registry, not by the note's `file:` line: two different documents
    can share a filename (every production has its `Order.pdf`), and keying on the filename let
    the second silently overwrite the first's note (D241). A document already in the registry keeps
    the note it has, so a forced re-extraction's commit replaces its own note rather than forking a new one.
    A note on disk that no registry entry claims (hand-made, or left by a crash) is still respected
    when it names a different file, as before."""
    own = (documents_reg.get(sha256) or {}).get("document_note")
    if own:
        return own.removeprefix("documents/")
    taken = {e.get("document_note") for s, e in documents_reg.items() if s != sha256}
    candidate = vault_path / "documents" / f"{slug}.md"
    clash = f"documents/{slug}" in taken
    if not clash and candidate.exists():
        try:
            head = candidate.read_text(encoding="utf-8", errors="replace")
            clash = f"file: {filename}" not in head
        except OSError:
            pass
    return f"{slug}-{sha256[:6]}" if clash else slug


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _original_name(filename: str, sha256: str) -> str:
    """The name an original is filed under: its own, with the start of `sha256` added when given
    or when its own is too long to leave room for the sidecar beside it."""
    p = Path(filename)
    if not sha256 and len(filename.encode("utf-8")) + 4 <= LIMIT:
        return filename
    return fit(p.stem, f"-{sha256[:6]}{p.suffix}" if sha256 else p.suffix, room=4)


def find_original(vault_path: Path, filename: str, sha256: str) -> str | None:
    """Where in `morgue/` the original with these bytes is, vault-relative, or None. Looks only at
    files under the names `_unique_morgue_path` gives `filename`."""
    names = {filename, _original_name(filename, ""), _original_name(filename, sha256)}
    for f in sorted((vault_path / "morgue").rglob("*")):
        if f.name in names and f.is_file() and _file_sha256(f) == sha256:
            return f.relative_to(vault_path).as_posix()
    return None


def _unique_morgue_path(vault_path: Path, morgue_dir: str, filename: str, sha256: str,
                        documents_reg: dict, arriving: bool = True) -> str:
    """Where a document's original is, or goes. One already filed stays where it is, whatever
    subject or type a new extraction gives it (D451): the file is moved only once, and every link
    to its pages names that place. A new one goes to `<morgue_dir>/<filename>`, or
    `<stem>-<sha6><suffix>` there when another document already holds that path — the original is
    moved, not copied, so a clash would replace another document's only copy of its source file
    (D241). `arriving` is False when the original is no longer waiting to be filed."""
    placed = (documents_reg.get(sha256) or {}).get("morgue_path")
    if placed and (vault_path / placed).is_file():
        return placed
    if not arriving:
        found = find_original(vault_path, filename, sha256)
        if found or placed:
            return found or placed
    relative = f"{morgue_dir}/{_original_name(filename, '')}"
    taken = {p for s, e in documents_reg.items() if s != sha256
             for p in (e.get("morgue_path"), full_text_path(e))}
    existing = vault_path / relative
    if relative in taken or (existing.is_file() and _file_sha256(existing) != sha256):
        relative = f"{morgue_dir}/{_original_name(filename, sha256)}"
    return relative


def _text_path(vault_path: Path, morgue_relative: str, sha256: str, text: str | None,
               documents_reg: dict) -> str | None:
    """Where the document's full text goes beside its original: `<stem>.md`, or `<stem>-text.md`
    when that is the original itself or belongs to another document (`order.pdf` and `order.docx`
    in one folder, D451). None when there is neither text to write nor any written before."""
    rec = documents_reg.get(sha256) or {}
    own = full_text_path(rec) if rec.get("morgue_path") == morgue_relative else None
    others = {p for s, e in documents_reg.items() if s != sha256
              for p in (e.get("morgue_path"), full_text_path(e))}
    if own and own != morgue_relative and own not in others:
        return own
    if text is None:
        return rec.get("text_path")
    p = Path(morgue_relative)

    def free(candidate: str) -> bool:
        if candidate == morgue_relative or candidate in others:
            return False
        try:       # a file no record names is left alone, unless it is this very text
            return (vault_path / candidate).read_text(encoding="utf-8") == text
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return False
    names = [fit(p.stem, end) for end in (".md", "-text.md", f"-text-{sha256[:6]}.md")]
    return next((c for c in (p.with_name(n).as_posix() for n in names) if free(c)),
                p.with_name(names[-1]).as_posix())


def _defang(text: str) -> str:
    """Defang ``[[``/``]]`` in model-supplied text before it is written into a vault note (#305,
    #508) — otherwise a hostile value can close a wikilink early and forge a second one pointing
    elsewhere in the vault. Covers wikilink display text/headings (name, title) as well as free
    text bodies (claim, reason, quote, relationship) since a quote in particular is resolved
    verbatim from the page text at post-flight (#529), giving a document author direct control
    over its contents."""
    from watchdog.pipeline.research import neutralize
    return neutralize(text or "")


def _defang_links(text: str) -> str:
    """`_defang` without its whitespace collapse — for multi-line bodies (a document summary)
    whose paragraph breaks must survive. Breaks `[[`/`]]` so model- or document-supplied text can
    never forge a wikilink, and an image, which Obsidian would load from the web (D512). A line reading "## Notes" is demoted: everything after the first one in
    a note is taken for the journalist's own section and kept."""
    from watchdog.pipeline.research import no_images
    text = no_images(text or "").replace("[[", "[ [").replace("]]", "] ]")
    return re.sub(r"^## (Notes[ \t]*)$", r"### \1", text, flags=re.MULTILINE)


def _assert_in_vault(path: Path, vault_path: Path, label: str) -> Path:
    """Refuse to write outside the vault (#303) — the resolve-based backstop behind entity
    id/type slugification, in case a malicious value slips past it. Matches the existing
    ``--extraction``/``--neardup-file`` containment guards in ``main()``, below."""
    resolved = path.resolve()
    if not resolved.is_relative_to(vault_path.resolve()):
        sys.exit(f"Error: refusing to write outside the vault ({label}): {resolved}")
    return path


class NameIndex:
    """(normalized name, canonical type) → entity id, over every name and alias in a registry.

    Built once and kept current with `add` (#696), rather than rebuilt from the whole registry for
    every document — on a batch of thousands that rebuild was O(documents × entities). The lookup
    matches a fresh rebuild exactly: a key shared by several entities resolves to the one inserted
    into the registry first, which is what `dict.setdefault` over the registry's insertion order
    gave. Valid while entities are only added or gain aliases — their name and type never change
    in `_merge_entity`, and nothing is removed during a fold."""

    def __init__(self, entities_reg: dict):
        self._pos: dict[str, int] = {}
        self._index: dict[tuple[str, str], str] = {}
        self._all: dict[tuple[str, str], set[str]] = {}
        for eid, entry in entities_reg.items():
            self.add(eid, entry)

    def add(self, eid: str, entry: dict) -> None:
        pos = self._pos.setdefault(eid, len(self._pos))
        etype = canonical_type(entry["type"])
        for n in [entry["name"], *entry.get("aliases", [])]:
            for key in self.keys(n, etype):
                self._all.setdefault(key, set()).add(eid)
                current = self._index.get(key)
                if current is None or self._pos[current] > pos:
                    self._index[key] = eid

    @staticmethod
    def keys(name: str, etype: str) -> list[tuple[str, str]]:
        """The keys one name is indexed under: its normalized forms (`name_variants`) and, for a place whose name
        reads as a street address, the address's street key (D388), so "1200 Example Ave NW" finds
        "1200 Example Avenue Northwest". A shared key is a lookup, not a verdict: the judge
        decides."""
        from watchdog.pipeline.identity import address_key
        etype = canonical_type(etype)
        keys = [(variant, etype) for variant in name_variants(name)]
        street = address_key(name, etype)
        if street:
            keys.append(("address:" + street, etype))
        return keys

    def get(self, key: tuple[str, str]) -> str | None:
        return self._index.get(key)

    def matches(self, name: str, etype: str) -> list[str]:
        """Every entity sharing any of `name`'s keys, in registry order — several records can
        share a name now that a same-name person is no longer folded on name alone (D279)."""
        found = set().union(*(self._all.get(key, ()) for key in self.keys(name, etype)))
        return sorted(found, key=lambda eid: self._pos[eid])


def _unique_entity_id(eid: str, taken) -> str:
    """`eid`, or `eid-2`, `eid-3`, … — the first not in `taken`."""
    n = 2
    while f"{eid}-{n}" in taken:
        n += 1
    return f"{eid}-{n}"


def _names_only_judge(entity: dict, existing_id: str, entities_reg: dict) -> bool:
    """`identity.classify` on names and aliases alone — the judge when no vault evidence is at
    hand. Only a high-confidence verdict folds."""
    from watchdog.pipeline import identity
    entry = entities_reg[existing_id]
    a = identity.Profile(entity["id"], entity["name"], entity["type"])
    for alias in entity.get("aliases") or []:
        a.add_surface(alias)
    b = identity.Profile(existing_id, entry["name"], entry["type"])
    for alias in entry.get("aliases") or []:
        b.add_surface(alias)
    verdict = identity.classify(a, b)
    return bool(verdict and verdict["tier"] == "high")


def _reconcile_entity_ids(incoming_entities: list[dict], entities_reg: dict,
                          name_index: NameIndex | None = None, judge=None) -> dict[str, str]:
    """Fold incoming entities onto existing ones only when `judge` says the match is high
    confidence (D279); otherwise keep them apart, so a medium or low match reaches the reconcile
    model or the reporter instead of being merged here.

    Two ways an incoming entity meets an existing one: the same slug (two documents both coin
    `john-smith`), or the same normalized (name, canonical type) under another slug, including an
    existing alias, or for a place the same street address written another way (D388).
    `judge(entity, existing_id)` decides each; it is `identity.classify` with the documents'
    evidence when called from `saving._batch_exact_fold`, and on names alone
    otherwise. A same-slug match that is not high gets a fresh slug (`john-smith-2`) so the two
    records stay separate. Non-person entities are judged first, so a person's roles already point
    at reconciled ids when shared employers and addresses are compared.

    Each entity that moves keeps the id it was extracted under in `extracted_id`. Returns the remap
    (old id -> new id) so the caller can rewrite the other fields that name entity ids —
    `morgue_entity_id`, `document.key_facts[].entities`."""
    norm_index = name_index if name_index is not None else NameIndex(entities_reg)
    if judge is None:
        def judge(entity, existing_id):
            return _names_only_judge(entity, existing_id, entities_reg)

    remap: dict[str, str] = {}
    taken = set(entities_reg) | {e["id"] for e in incoming_entities}
    # The id each entity had when this call began: the key the caller's other fields still use.
    start = {id(e): e["id"] for e in incoming_entities}

    def _move(entity: dict, new_id: str) -> None:
        old = entity["id"]
        entity.setdefault("extracted_id", old)
        entity["id"] = new_id
        remap[start[id(entity)]] = new_id
        for other in incoming_entities:
            for role in other.get("roles", []):
                if role.get("target_id") == old:
                    role["target_id"] = new_id

    ordered = sorted(incoming_entities, key=lambda e: canonical_type(e.get("type", "")) == "person")
    for entity in ordered:
        if entity["id"] in entities_reg:
            if judge(entity, entity["id"]):
                continue
            new_id = _unique_entity_id(entity["id"], taken)
            taken.add(new_id)
            _move(entity, new_id)
        for existing_id in norm_index.matches(entity["name"], entity["type"]):
            if existing_id == entity["id"] or existing_id not in entities_reg:
                continue
            if judge(entity, existing_id):
                _move(entity, existing_id)
                # Preserve the variant spelling so the entity stays findable next time.
                entity.setdefault("aliases", []).append(entity["name"])
                break

    return {old: new for old, new in remap.items() if old != new}


def _resolve_role_targets(incoming_entities: list[dict], entities_reg: dict) -> None:
    """Re-inflate the role fields the extractor no longer emits.

    Extraction identifies each role's target by ``target_id`` only; ``target_name`` and
    ``target_type`` are derivable from the target entity (this batch's entities first, then
    the registry). Filling them in here — after id reconciliation, before anything reads
    roles — keeps the slim extraction wire format while leaving every downstream consumer
    (note rendering, pre-flight context, the synthesis digest) unchanged. A dangling target
    falls back to the id as name and ``Unknown`` as type.
    """
    lookup: dict[str, tuple] = {e["id"]: (e.get("name"), e.get("type")) for e in incoming_entities}
    for entity in incoming_entities:
        for role in entity.get("roles", []):
            tid = role.get("target_id")
            # Looked up per target rather than by copying the whole registry into `lookup` for
            # every document (#696); this batch's entities still take precedence.
            if tid not in lookup and tid in entities_reg:
                entry = entities_reg[tid]
                lookup[tid] = (entry.get("name"), entry.get("type"))
            name, typ = lookup.get(tid, (None, None))
            if not role.get("target_name"):
                role["target_name"] = name or tid or ""
            if not role.get("target_type"):
                role["target_type"] = typ or "Unknown"


def _frontmatter(data: dict) -> str:
    return "---\n" + yaml.dump(
        data, default_flow_style=False, allow_unicode=True, sort_keys=False
    ) + "---\n"


def _extract_section(content: str, section_name: str) -> str:
    """Return the body of a named ## section, stripped, or empty string."""
    header = f"## {section_name}"
    idx = content.find(header)
    if idx == -1:
        return ""
    start = idx + len(header)
    next_section = content.find("\n## ", start)
    body = content[start:next_section] if next_section != -1 else content[start:]
    return body.strip()


# ── Timeline helpers ──────────────────────────────────────────────────────────

def _date_sort_key(date_str: str) -> str:
    """Pad date string for correct lexicographic chronological sorting."""
    if len(date_str) == 4:    # YYYY
        return date_str + "-00-00"
    if len(date_str) == 7:    # YYYY-MM
        return date_str + "-00"
    return date_str            # YYYY-MM-DD


def _render_date(date_str: str) -> str:
    """Format a date string for human-readable display."""
    try:
        if len(date_str) == 10:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            return f"{dt.day} {dt.strftime('%b %Y')}"
        if len(date_str) == 7:
            return datetime.strptime(date_str, "%Y-%m").strftime("%B %Y")
    except ValueError:
        pass
    return date_str  # YYYY or unparseable — return as-is


def _timeline_dedup_key(event: dict) -> str:
    # Full text, not a prefix — a truncated key can collide on a long fact's shared opening
    # clause (e.g. "On March 3, 2019, Acme Corp transferred...") while the divergent, material
    # part of the sentence lands past the cutoff, silently losing the second event.
    end = event.get("date_end") or ""
    return f"{event.get('date', '')}|{event.get('event', '').lower()}" + (f"|{end}" if end else "")


def _merge_timeline_events(existing: list[dict], incoming: list[dict], doc_sha256: str) -> list[dict]:
    """Merge new timeline events into existing list, deduplicating by (date, event text)."""
    existing_keys = {_timeline_dedup_key(e) for e in existing}
    result = list(existing)
    for event in incoming:
        key = _timeline_dedup_key(event)
        if key not in existing_keys:
            result.append({**event, "source_sha256": doc_sha256})
            existing_keys.add(key)
    return result


def _msvcrt_wait(fh, seconds: float = 10.0) -> None:
    """Take the Windows lock on `fh`, asking often: `LK_LOCK` asks only once a second, so with
    several writers one can miss its turn until it gives up."""
    deadline = time.monotonic() + seconds
    while True:
        fh.seek(0)
        try:
            _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.02)


@contextmanager
def _registry_lock(registry_dir: Path, name: str = ".write-lock"):
    """Exclusive per-vault lock so concurrent write-vault calls serialize safely. `name` picks a
    different lock file for a store only its own commands write (the verification ledger, D271),
    so those writes don't wait on a long commit pass.

    Uses `fcntl.flock` on macOS/Linux (blocks indefinitely until acquired) and
    `msvcrt.locking` on Windows (`_msvcrt_wait`: raises OSError after ~10s of contention
    rather than waiting indefinitely — a real behavioural difference from flock, not just a
    different API). The file is opened without truncating it and nothing is written to it:
    Windows refuses both, at once, while another writer holds the byte. If neither is
    available, this is a no-op and callers rely on in-process serialization only
    (D18) — cross-process writers are not locked out."""
    lock_path = registry_dir / name
    with open(lock_path, "a") as fh:
        if _HAS_FLOCK:
            _flock(fh, _LOCK_EX)
        elif _msvcrt is not None:
            _msvcrt_wait(fh)
        try:
            yield
        finally:
            if _HAS_FLOCK:
                _flock(fh, _LOCK_UN)
            elif _msvcrt is not None:
                fh.seek(0)
                _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)


@contextmanager
def _try_registry_lock(registry_dir: Path, name: str = ".write-lock"):
    """`_registry_lock` without waiting: yields True holding the lock, or False at once when
    another writer holds it (or the platform has no lock to take)."""
    lock_path = registry_dir / name
    with open(lock_path, "a") as fh:
        got = False
        try:
            if _HAS_FLOCK:
                from fcntl import LOCK_NB
                _flock(fh, _LOCK_EX | LOCK_NB)
                got = True
            elif _msvcrt is not None:
                fh.seek(0)
                _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
                got = True
        except OSError:
            got = False
        try:
            yield got
        finally:
            if got and _HAS_FLOCK:
                _flock(fh, _LOCK_UN)
            elif got and _msvcrt is not None:
                fh.seek(0)
                _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)


def _write_json_atomic(path: Path, data) -> None:
    """Write one of the registry's record files whole, never over a damaged one (`write_records`)."""
    write_records(path, data)


class RegistryBatch:
    """Hold the registries in memory across a commit pass and persist them every `flush_every`
    documents (D239), instead of re-reading and rewriting every registry file per document.

    The persist is still the commit point (D67): a document counts as committed only after a flush
    writes it, and `after_flush` callbacks (removing its queue file) run only then. A crash between
    flushes leaves those documents uncommitted and replayable; everything `run()` writes before the
    persist is replace-not-append. The registry lock is held for the whole batch."""

    def __init__(self, vault_path: Path, flush_every: int = 50):
        self.vault_path = vault_path
        self.registry_dir = vault_path / ".watchdog" / "registry"
        self.flush_every = flush_every
        self.entities: dict = {}
        self.documents: dict = {}
        self._pending = 0
        self._after_flush: list = []
        self._lock = None
        self._undo: tuple | None = None
        self._merge_log: list[dict] = []     # merge-log entries of the documents written so far
        self._merge_log_mark = 0
        self._note_ids: set[str] = set()     # entities whose notes the next flush renders (D280)
        self._overrides: dict[str, dict] = {}
        self._pending_notes: tuple | None = None

    def __enter__(self) -> "RegistryBatch":
        self.registry_dir.mkdir(parents=True, exist_ok=True)
        self._lock = _registry_lock(self.registry_dir)
        self._lock.__enter__()
        try:
            for attr, name in (("entities", "entities.json"), ("documents", "documents.json")):
                path = self.registry_dir / name
                setattr(self, attr, json.loads(path.read_text()) if path.exists() else {})
        except BaseException:
            self._lock.__exit__(None, None, None)
            raise
        return self

    def begin(self, entity_ids: set[str], doc_sha256: str) -> None:
        """Snapshot the registry entries one document may change, so `rollback` can undo a write
        that fails partway. Without a batch a failed write never persisted anything — its edits
        lived in a registry copy it then discarded — and a batch must not let the next flush write
        them either. Only the entries a write can touch are copied: the document's own entities,
        the targets its roles point at (`_add_reverse_role`), and its own documents entry."""
        missing = object()
        self._merge_log_mark = len(self._merge_log)
        self._undo = (
            {eid: deepcopy(self.entities[eid]) if eid in self.entities else missing
             for eid in entity_ids},
            doc_sha256,
            deepcopy(self.documents[doc_sha256]) if doc_sha256 in self.documents else missing,
            missing,
        )

    def rollback(self) -> None:
        """Restore the entries `begin` snapshotted; a no-op when nothing is open."""
        if self._undo is None:
            return
        entities, doc_sha256, document, missing = self._undo
        del self._merge_log[self._merge_log_mark:]
        self._pending_notes = None
        for eid, entry in entities.items():
            if entry is missing:
                self.entities.pop(eid, None)
            else:
                self.entities[eid] = entry
        if document is missing:
            self.documents.pop(doc_sha256, None)
        else:
            self.documents[doc_sha256] = document
        self._undo = None

    def committed(self, after_flush=None) -> None:
        """Record one document written; flush once `flush_every` have accumulated. `after_flush`
        runs once that document's registry entries are on disk."""
        self._undo = None
        if self._pending_notes is not None:
            ids, sha, extraction = self._pending_notes
            self._note_ids |= ids
            self._overrides[sha] = extraction
            self._pending_notes = None
        self._pending += 1
        if after_flush is not None:
            self._after_flush.append(after_flush)
        if self._pending >= self.flush_every:
            self.flush()

    def notes_for(self, entity_ids: set[str], doc_sha256: str, extraction: dict) -> None:
        """Queue the notes one document's write touched, rendered at the flush that commits it."""
        self._pending_notes = (set(entity_ids), doc_sha256, extraction)

    def render_notes(self) -> list[tuple[str, str, str]]:
        """Render every queued entity note from the batch's in-memory registries (D280)."""
        from watchdog.pipeline import entity_facts, entity_notes
        stale_ids, stale_docs = entity_notes.split_stale(entity_notes.take_stale(self.vault_path))
        self._note_ids |= {e for e in stale_ids if e in self.entities}
        if stale_docs:      # document notes a reporter's mark relabelled while this pass held the lock
            entity_notes.write_queued_documents(self.vault_path, stale_docs, self.entities,
                                                self.documents, embed=False)
        if not self._note_ids:
            return []
        index = entity_facts.FactIndex(self.vault_path, self.entities, self.documents,
                                       overrides=self._overrides)
        written = entity_notes.write_entities(self.vault_path, self._note_ids, self.entities,
                                              self.documents, index=index)
        self._note_ids, self._overrides = set(), {}
        return written

    def log_merges(self, entries: list[dict]) -> None:
        """Queue a document's merge-log entries (D279) for the flush that commits it."""
        self._merge_log.extend(entries)

    def flush(self) -> None:
        if not self._pending:
            return
        # Before the registries: a crash in between leaves entries for documents a replay commits
        # again, and `merge_log.record` is idempotent, so the log never misses a committed merge.
        written = self.render_notes()
        logged = bool(self._merge_log)
        if logged:
            from watchdog.pipeline import merge_log
            merge_log.record(self.vault_path, self._merge_log, render_note=False)
            self._merge_log = []
        _persist_registries(self.vault_path, self.entities, self.documents)
        if logged:
            merge_log.render(self.vault_path)     # after the registries, so it names the documents
        if written:
            from watchdog.pipeline import entity_notes
            entity_notes.index_notes(self.vault_path, written)
        self._pending = 0
        callbacks, self._after_flush = self._after_flush, []
        for callback in callbacks:
            callback()

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                self.flush()
        finally:
            self._lock.__exit__(exc_type, exc, tb)


def _persist_registries(vault_path: Path, entities_reg: dict, documents_reg: dict) -> None:
    """The commit point (D67): every registry file, each atomically, entities and documents first."""
    registry_dir = vault_path / ".watchdog" / "registry"
    registry_path = registry_dir / "registry.json"
    _write_json_atomic(registry_dir / "entities.json", entities_reg)
    _write_json_atomic(registry_dir / "documents.json", documents_reg)
    existing_registry = (
        _read_json_or(registry_path, {}, catch=(json.JSONDecodeError,))
        if registry_path.exists() else {}
    )
    existing_registry.update({
        "last_updated":   _now_iso(),
        "document_count": len(documents_reg),
        "entity_count":   len(entities_reg),
    })
    _write_json_atomic(registry_path, existing_registry)
    _update_manifest(vault_path, entities_reg)


def _update_manifest(vault_path: Path, entities_reg: dict) -> None:
    """Write a lightweight lookup index: id → name, type, aliases, note_path only."""
    manifest = {
        eid: {
            "name":      entry["name"],
            "type":      entry["type"],
            "aliases":   entry.get("aliases", []),
            "note_path": entry["note_path"],
        }
        for eid, entry in entities_reg.items()
    }
    manifest_path = vault_path / ".watchdog" / "registry" / "manifest.json"
    write_text_atomic(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                      durable=False)


# ── Relationship helpers ──────────────────────────────────────────────────────

def _page_link(morgue_path: str, page: int | None) -> str:
    """Return a clickable page link if both path and page are known, else plain text."""
    if morgue_path and page:
        return f"[[{morgue_path}#page={page}|p. {page}]]"
    if page:
        return f"p. {page}"
    return ""


# ── Entity registry operations ────────────────────────────────────────────────

def _new_entity(entity: dict, doc_sha256: str) -> dict:
    roles = [
        {**r, "source_sha256": doc_sha256, "is_reverse": False}
        for r in entity.get("roles", [])
    ]
    events = [
        {**e, "source_sha256": doc_sha256}
        for e in entity.get("timeline_events", [])
    ]
    return {
        "id":               entity["id"],
        "name":             entity["name"],
        "type":             entity["type"],
        "aliases":          list(entity.get("aliases", [])),
        "appears_in":       [doc_sha256],
        "note_path":        f"entities/{_type_dir(entity['type'])}/{short_slug(entity['id'])}",
        "roles":            roles,
        "timeline_events":  events,
        "contradictions":   [c.strip() for c in entity.get("contradictions") or [] if c.strip()],
        "date_first_seen":  _today(),
        "date_last_updated": _today(),
    }


def _merge_entity(existing: dict, incoming: dict, doc_sha256: str) -> None:
    """Mutate existing registry entry with data from incoming extraction entity."""
    known_lower = {a.lower() for a in existing.get("aliases", [])}
    for alias in incoming.get("aliases", []):
        if alias.lower() not in known_lower and alias.lower() != existing["name"].lower():
            existing.setdefault("aliases", []).append(alias)
            known_lower.add(alias.lower())

    if doc_sha256 not in existing.get("appears_in", []):
        existing.setdefault("appears_in", []).append(doc_sha256)

    existing_role_keys = {
        (r["relationship"].lower(), r["target_id"])
        for r in existing.get("roles", [])
    }
    for role in incoming.get("roles", []):
        key = (role["relationship"].lower(), role["target_id"])
        if key not in existing_role_keys:
            existing.setdefault("roles", []).append(
                {**role, "source_sha256": doc_sha256, "is_reverse": False}
            )
            existing_role_keys.add(key)

    existing["timeline_events"] = _merge_timeline_events(
        existing.get("timeline_events", []),
        incoming.get("timeline_events", []),
        doc_sha256,
    )

    existing_contradictions = existing.setdefault("contradictions", [])
    for callout in incoming.get("contradictions") or []:
        callout = callout.strip()
        if callout and callout not in existing_contradictions:
            existing_contradictions.append(callout)

    existing["date_last_updated"] = _today()


def _add_reverse_role(
    entities_reg: dict,
    from_entity: dict,
    role: dict,
    doc_sha256: str,
    modified: set,
) -> None:
    target_id = role.get("target_id")
    if not target_id or target_id not in entities_reg:
        return

    target = entities_reg[target_id]
    reverse_key = (role["relationship"].lower(), from_entity["id"])
    existing_keys = {
        (r["relationship"].lower(), r["target_id"])
        for r in target.get("roles", [])
    }
    if reverse_key in existing_keys:
        return

    target.setdefault("roles", []).append({
        "relationship":  role["relationship"],
        "target_id":     from_entity["id"],
        "target_type":   from_entity["type"],
        "target_name":   from_entity["name"],
        "page":          role.get("page"),
        "basis":         role.get("basis", "stated"),
        "date_range":    role.get("date_range"),
        "source_sha256": doc_sha256,
        "is_reverse":    True,
        # A target the model matched (D332) is marked on both ends of the relationship.
        **({"target_basis": "inferred", "extracted_target_id": role.get("extracted_target_id")}
           if role.get("target_basis") == "inferred" else {}),
    })
    target["date_last_updated"] = _today()
    modified.add(target_id)


def _retraction_ids(entities_reg: dict, doc_sha256: str) -> set[str]:
    """The entities holding anything recorded from `doc_sha256`."""
    return {eid for eid, e in entities_reg.items() if doc_sha256 in (e.get("appears_in") or [])
            or any(r.get("source_sha256") == doc_sha256 for r in e.get("roles") or [])
            or any(ev.get("source_sha256") == doc_sha256 for ev in e.get("timeline_events") or [])}


def _retract_document(entities_reg: dict, ids: set[str], doc_sha256: str) -> dict[str, dict]:
    """Take what an earlier extraction of a document gave these entities back out, before a new one
    of the same document is written (Retry extraction, D451); left in, what the new one no longer
    says would stay. Returns what each entity lost, for `_restore_shared`."""
    lost: dict[str, dict] = {}
    for eid in ids:
        entry = entities_reg[eid]
        gone = {"roles": [], "events": []}
        for field, key in (("roles", "roles"), ("timeline_events", "events")):
            items = entry.get(field) or []
            gone[key] = [i for i in items if i.get("source_sha256") == doc_sha256]
            entry[field] = [i for i in items if i.get("source_sha256") != doc_sha256]
        entry["appears_in"] = [s for s in entry.get("appears_in") or [] if s != doc_sha256]
        lost[eid] = gone
    return lost


def _restore_shared(vault_path: Path, entities_reg: dict, documents_reg: dict, lost: dict[str, dict],
                    doc_sha256: str) -> None:
    """Give back what another document also says. A relationship or a dated event stated by several
    documents is stored once, under the first of them, so taking that one's out must not lose it."""
    from watchdog.pipeline import entity_facts
    from watchdog.pipeline.merge_undo import _load_artifact
    index = None
    for eid, gone in lost.items():
        entry = entities_reg[eid]
        have = {((r.get("relationship") or "").lower(), r.get("target_id")) for r in entry.get("roles") or []}
        want = {((r.get("relationship") or "").lower(), r.get("target_id")) for r in gone["roles"]
                if not r.get("is_reverse")} - have
        events = {_timeline_dedup_key(e) for e in gone["events"]} \
            - {_timeline_dedup_key(e) for e in entry.get("timeline_events") or []}
        others = [s for s in entry.get("appears_in") or [] if s != doc_sha256]
        if not others or not (want or events):
            continue
        index = index or entity_facts.FactIndex(vault_path, entities_reg, documents_reg)
        for sha in others if want else ():
            for e in (_load_artifact(vault_path, sha) or {}).get("entities") or []:
                if not isinstance(e, dict) or index.resolve(sha, e.get("id") or "") != eid:
                    continue
                for r in e.get("roles") or []:
                    target = index.resolve(sha, r.get("target_id") or "") or r.get("target_id")
                    key = ((r.get("relationship") or "").lower(), target)
                    if key not in want:
                        continue
                    want.discard(key)
                    t = entities_reg.get(target) or {}
                    entry.setdefault("roles", []).append(
                        {**r, "target_id": target,
                         "target_name": t.get("name") or r.get("target_name") or target,
                         "target_type": t.get("type") or r.get("target_type") or "Unknown",
                         "source_sha256": sha, "is_reverse": False})
        for f in index.facts_for(eid, others) if events else ():
            event = {k: f[k] for k in ("date", "date_end", "date_text", "date_basis", "page") if f.get(k)}
            event |= {"event": (f.get("fact") or "").strip(), "basis": f.get("basis") or "stated"}
            if f.get("date") and _timeline_dedup_key(event) in events:
                entry["timeline_events"] = _merge_timeline_events(entry["timeline_events"], [event], f["sha"])
    # A reverse relationship follows the forward one it mirrors, if that is still stated.
    for eid, gone in lost.items():
        for r in gone["roles"]:
            source = entities_reg.get(r.get("target_id") or "") if r.get("is_reverse") else None
            for fwd in (source or {}).get("roles") or []:
                if (not fwd.get("is_reverse") and fwd.get("target_id") == eid
                        and (fwd.get("relationship") or "").lower() == (r.get("relationship") or "").lower()):
                    _add_reverse_role(entities_reg, source, fwd, fwd.get("source_sha256"), set())


def _drop_unsupported(vault_path: Path, entities_reg: dict, ids: set[str]) -> set[str]:
    """Remove the entities a new extraction of their only document no longer names: no document,
    relationship, event or contradiction left, and nothing the journalist wrote in the note. The
    note stays in version history. Returns the ids removed."""
    from watchdog.pipeline import own_text
    keeper = own_text.Keeper(vault_path)
    dropped = set()
    for eid in ids:
        entry = entities_reg[eid]
        if any(entry.get(k) for k in ("appears_in", "roles", "timeline_events", "contradictions")):
            continue
        note = _assert_in_vault(vault_path / f"{entry['note_path']}.md", vault_path, "entity note_path")
        old = note.read_text(encoding="utf-8") if note.exists() else None
        notes, moved = keeper.carried(f"{entry['note_path']}.md", old,
                                      ours=lambda fm, eid=eid: fm.get("id") == eid)
        if moved or own_text.written(notes):
            continue
        del entities_reg[eid]
        note.unlink(missing_ok=True)
        dropped.add(eid)
    return dropped


# ── Note builders ─────────────────────────────────────────────────────────────

def _page_markdown(vault_path: Path, sha256: str) -> str | None:
    """The document's text as one Markdown file, its pages joined with `<!-- PAGE N -->` markers so
    it is both greppable and page-aligned (#140), or None when there is none to write: the text is
    in the chew-time queue descriptor, present during ingest but gone on a re-run from disk."""
    queue_file = vault_path / ".watchdog" / "queue" / f"{sha256}.json"
    pages = _read_json_or(queue_file, {}).get("pages", [])
    if not pages:
        return None
    return "\n\n".join(
        f"<!-- PAGE {p.get('page')} -->\n\n{p.get('markdown', '')}".rstrip() for p in pages) + "\n"


def _index_corpus_passages(vault_path: Path, doc: dict, entity_entries: list[dict],
                            morgue_path: str = "") -> None:
    """Embed this document's source passages into the semantic index, with a contextual
    prefix built from what extraction produced — the document's title, type, and the
    entities it names. The prefix anchors a passage that lacks the document's who/what,
    improving retrieval (Anthropic contextual-retrieval). Also indexes the same raw pages
    into the full-text (exact-term) index (#109) — the two lanes are built from the same
    page text but serve different recall needs. Best-effort: the page text lives in the
    chew-time queue descriptor, gone on a finalize re-run from disk; skip if absent.
    """
    sha256 = doc["sha256"]
    queue_file = vault_path / ".watchdog" / "queue" / f"{sha256}.json"
    if not queue_file.exists():
        return
    pages = json.loads(queue_file.read_text(encoding="utf-8")).get("pages", [])
    if not pages:
        return
    names = [e.get("name", "") for e in entity_entries if e.get("name")][:20]
    title = doc.get("title") or doc.get("filename", "")
    dtype = doc.get("document_type") or "document"
    context = f"{title} — {dtype}."
    if names:
        context += " Mentions: " + ", ".join(names) + "."
    # Full text first: it needs no model, so a search model that fails to load can't cost it.
    from watchdog.pipeline.fulltext import add_document as fts_add_document
    fts_add_document(vault_path, doc["filename"], sha256, pages, morgue_path=morgue_path)
    from watchdog.pipeline.embed import add_document
    add_document(vault_path, doc["filename"], pages, context=context, sha256=sha256)


def _quote_verification_note(f: dict) -> str:
    """Suffix for a rendered quote, from the deterministic post-flight check (#267).

    ``quote_verified is False`` means the quote couldn't be matched on or near its cited
    page. ``quote_found_page`` means it was only found (via a normalized match) on a
    different page than cited — checked against `f["page"]` itself, not assumed to still
    differ, since post-flight corrects the citation to `quote_found_page` when that page is
    unique across the whole document (#560); after a correction the two agree and there is
    nothing left to flag. ``quote_spans_pages`` means the source sentence crosses a page break
    and no single page contains it, so the citation is left as the model wrote it. None of these
    keys present means either verification wasn't run (e.g. no page text available) or the quote
    matched exactly — nothing to flag.
    """
    if f.get("quote_verified") is False:
        return " *(quote not found on cited page — verify against source)*"
    spans_pages = f.get("quote_spans_pages")
    if spans_pages:
        return f" *(quote spans pages {spans_pages[0]}–{spans_pages[1]})*"
    found_page = f.get("quote_found_page")
    if found_page is not None and found_page != f.get("page"):
        return f" *(found on p. {found_page}, not the cited page)*"
    return ""


def _group_digits(token: str) -> str:
    """Re-comma a normalized figure token for display — the check strips grouping to compare,
    but a reporter reads 173,471, not 173471. Left alone if it isn't a plain integer."""
    int_part, _, dec_part = token.partition(".")
    if not int_part.isdigit():
        return token
    grouped = f"{int(int_part):,}"
    return f"{grouped}.{dec_part}" if dec_part else grouped


def _figure_verification_note(f: dict) -> str:
    """Suffix for a rendered fact, from the deterministic post-flight figure check (#363/#623).

    ``figures_unverified`` are figures found nowhere in the document — computed or garbled,
    and the reporter should check the source. ``figures_off_page`` are figures that are real
    but sit on a page other than the one cited; unlike a quote locator, a single off-page
    figure isn't strong enough evidence to correct the citation (a fact may legitimately draw
    figures from several pages), so it is flagged and the citation left alone. Neither key
    present means the fact's figures checked out, or that there was nothing to check.
    """
    parts = []
    missing = f.get("figures_unverified")
    if missing:
        figs = ", ".join(_group_digits(t) for t in missing)
        parts.append(f"figure{'s' if len(missing) > 1 else ''} {figs} not found in the document "
                     "— may be derived; verify against source")
    off_page = f.get("figures_off_page")
    if off_page:
        detail = ", ".join(
            f"{_group_digits(t)} (p. {'/'.join(str(p) for p in pages)})"
            for t, pages in off_page.items()
        )
        parts.append(f"figure{'s' if len(off_page) > 1 else ''} {detail} found on another page, "
                     "not the one cited")
    return f" *({'; '.join(parts)})*" if parts else ""


# The label a fact the reporter disputes carries on its line in a note (D285), as in entity notes.
DISPUTED_LABEL = " · ✗ disputed"


def _build_document_note(doc: dict, entity_entries: list[dict], morgue_path: str | None = None,
                         rec: dict | None = None, sha: str | None = None, marks: dict | None = None) -> str:
    """A document note from its extraction, with an empty Notes section; its writers put the
    journalist's own in (`own_text.Keeper.finish`, D453). `rec` (the registry entry) supplies the
    ingestion date, so a rebuild gives the same note. With the document's `sha`, each fact line
    ends in its block id (`^f-<hash>`), the target of every fact citation (D283), and, given the
    verification ledger's `marks`, a fact the reporter disputes is labelled "disputed" (D285)."""
    ingested = ((rec or {}).get("ingested_at") or "")[:10] or _today()
    fm = _frontmatter({
        "title":            doc.get("title", doc["filename"]),
        "type":             "Document",
        "document_type":    doc.get("document_type"),
        "file":             doc["filename"],
        "date_of_document": doc.get("date_of_document"),
        "date_ingested":    ingested,
        "source":           doc.get("source"),
        "obtained":         doc.get("obtained"),
        "entities_mentioned": [
            f"[[entities/{_type_dir(e['type'])}/{e['id']}|{_defang(e['name'])}]]"
            for e in entity_entries
        ],
        "page_count":       doc.get("page_count"),
        "near_duplicate_of": doc.get("near_duplicate_of"),
        "record_skill":     doc.get("record_skill"),
        "record_skill_hash": doc.get("record_skill_hash"),
        "extract_model":    doc.get("extract_model"),
        "extract_effort":   doc.get("extract_effort"),
    })

    body = ""
    if morgue_path:
        body += f"\n**Source file:** [[{morgue_path}]]\n"
        md_path = full_text_path({**(rec or {}), "morgue_path": morgue_path})
        if md_path and md_path != morgue_path:
            body += f"\n**Full text:** [[{md_path}]]\n"

    body += f"\n## Summary\n\n{_defang_links(doc.get('summary', ''))}\n"

    key_facts = doc.get("key_facts", [])
    if key_facts:
        body += "\n## Key facts\n\n"
        ids: list[str | None] = [None] * len(key_facts)
        disputed: set[int] = set()
        if sha:
            from watchdog.pipeline.citations import block_id
            from watchdog.pipeline.verification import attach, fact_ids
            kept = [i for i, kf in enumerate(key_facts)
                    if isinstance(kf, dict) and (kf.get("fact") or "").strip()]
            for i, fid in zip(kept, fact_ids(sha, [key_facts[i] for i in kept])):
                ids[i] = f" ^{block_id(fid)}"
                if (attach((marks or {}).get(fid), key_facts[i]) or {}).get("status") == "disputed":
                    disputed.add(i)
        for i, (kf, bid) in enumerate(zip(key_facts, ids)):
            pg = _page_link(morgue_path or "", kf.get("page"))
            page = f" ({pg})" if pg else ""
            basis_note = " *(inferred)*" if kf.get("basis") == "inferred" else ""
            label = DISPUTED_LABEL if i in disputed else ""
            body += (f"- {_defang(kf['fact'])}{page}{basis_note}{_figure_verification_note(kf)}"
                     f"{label}{bid or ''}\n")
            quote = _defang((kf.get("quote") or "").strip())
            if quote:
                body += f"  > {quote}{_quote_verification_note(kf)}\n"

    if entity_entries:
        body += "\n## Entities mentioned\n\n"
        for e in entity_entries:
            body += f"- [[entities/{_type_dir(e['type'])}/{e['id']}|{_defang(e['name'])}]]\n"

    body += "\n## Notes\n\n<!-- Reserved for journalist annotations — never overwritten by ingestion. -->\n"

    return fm + body


# ── Main operation ────────────────────────────────────────────────────────────

def run(extraction_path: Path, vault_path: Path, neardup_file: Path | None = None, neardup_data: dict | None = None, quiet: bool = False,
        batch: RegistryBatch | None = None) -> dict:
    """Commit one staged extraction to the vault. With `batch` (#696), the registries are read
    from and left in the batch's memory — persisting them is the batch's flush, not this call's —
    and the batch already holds the registry lock."""
    raw = extraction_path.read_text(encoding="utf-8")
    extraction = json.loads(raw)
    doc = extraction.get("document")
    if not doc:
        sys.exit(f"Error: extraction JSON missing required 'document' key ({extraction_path.name})")
    # The stored extraction is the record every entity note is rendered from (D280), so a document
    # committed from anywhere else is kept there too, as committed.
    stored = vault_path / ".watchdog" / "extracted" / f"{doc.get('sha256')}.json"
    if doc.get("sha256") and extraction_path.resolve() != stored.resolve():
        stored.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(stored, raw)
    incoming_entities = extraction.get("entities", [])
    # Collapse each entity's model-invented type onto the closed vocabulary (#335) before it
    # becomes load-bearing — the stored registry type, the `entities/<type>/` folder, the note
    # frontmatter, and the graph colour group all follow from this single canonical value.
    for _entity in incoming_entities:
        _entity["type"] = canonical_type(_entity.get("type", ""))
    doc_sha256 = doc["sha256"]
    # Found again at every commit rather than trusted as recorded: the investigation may have been
    # moved, renamed or copied since the document was read (D503).
    from watchdog.pipeline import originals
    source = originals.locate(vault_path, doc_sha256,
                              doc.get("original_path") or f"incoming/{doc['filename']}", doc["filename"])
    slug = _doc_slug(doc["filename"])
    doc_title = doc.get("title", doc["filename"])

    registry_dir = vault_path / ".watchdog" / "registry"
    registry_dir.mkdir(parents=True, exist_ok=True)

    with (nullcontext() if batch is not None else _registry_lock(registry_dir)):
        entities_path  = registry_dir / "entities.json"
        documents_path = registry_dir / "documents.json"
        log_path       = registry_dir / "processing.log"   # vault_paths.processing_log (D276)

        if batch is not None:
            entities_reg, documents_reg = batch.entities, batch.documents
        else:
            entities_reg  = json.loads(entities_path.read_text())  if entities_path.exists()  else {}
            documents_reg = json.loads(documents_path.read_text()) if documents_path.exists() else {}

        base_slug = slug
        slug = _unique_doc_slug(vault_path, slug, doc_sha256, doc["filename"], documents_reg)
        if slug != base_slug and not quiet:
            print(f"WARN  slug collision — using documents/{slug}.md for {doc['filename']}")

        # Resolved-contradiction overlay (#266): callouts the journalist has acknowledged are
        # dropped from the rendered note body. The registry keeps the full list, so unresolving
        # restores them on the next write.
        from watchdog.pipeline import requests, resolutions
        resolved_ids = resolutions.resolved_ids(vault_path)

        morgue_relative = _unique_morgue_path(
            vault_path,
            f"morgue/{short_slug(extraction.get('morgue_entity_id') or '') or NO_SUBJECT_DIR}"
            f"/{extraction.get('morgue_document_type', 'document')}",
            doc["filename"], doc_sha256, documents_reg,
            arriving=source is not None,
        )
        text = _page_markdown(vault_path, doc_sha256)
        text_relative = _text_path(vault_path, morgue_relative, doc_sha256, text, documents_reg)

        # ── 1. Update entity registry ─────────────────────────────────────────

        # Near-duplicate slugs coined by concurrent extraction tasks are already reconciled by
        # this point — the batch-wide pre-commit fold (#403 phase 2, saving._batch_exact_fold)
        # ran over the staged extraction JSON before any commit began.
        # Roles arrive as target_id only; re-inflate target_name/target_type deterministically.
        _resolve_role_targets(incoming_entities, entities_reg)
        # A document committed before (Retry extraction) replaces what it said then (D451).
        earlier = _retraction_ids(entities_reg, doc_sha256) if doc_sha256 in documents_reg else set()
        if batch is not None:
            batch.begin(
                {e["id"] for e in incoming_entities} | earlier
                | {r["target_id"] for e in incoming_entities for r in e.get("roles", [])
                   if r.get("target_id")},
                doc_sha256,
            )

        lost = _retract_document(entities_reg, earlier, doc_sha256)
        modified: set[str] = set(earlier)
        # Which entities this document *introduced* vs. added to — decided here, where it is
        # simply a fact about the registry, and reported back for the briefing (#381/D118). This
        # used to be read off the extractor's `match_id`, i.e. the model's belief about what it
        # had seen before, which was wrong whenever the entity it matched had not been written yet.
        new_ids: list[str] = []
        updated_ids: list[str] = []

        for entity in incoming_entities:
            eid = entity["id"]
            if eid in entities_reg:
                _merge_entity(entities_reg[eid], entity, doc_sha256)
                updated_ids.append(eid)
            else:
                entities_reg[eid] = _new_entity(entity, doc_sha256)
                new_ids.append(eid)
            modified.add(eid)

        for entity in incoming_entities:
            reg_entry = entities_reg[entity["id"]]
            for role in entity.get("roles", []):
                _add_reverse_role(entities_reg, reg_entry, role, doc_sha256, modified)

        if earlier:
            _restore_shared(vault_path, entities_reg, documents_reg, lost, doc_sha256)
            incoming_ids = {e["id"] for e in incoming_entities}
            modified -= _drop_unsupported(vault_path, entities_reg, earlier - incoming_ids)
            # The others' summaries are written again in this run; these would wait for the next.
            for eid in (earlier - incoming_ids) & modified:
                if isinstance(entities_reg[eid].get("synthesis"), dict):
                    entities_reg[eid]["synthesis"]["stale"] = "retry"

        # ── 2. Update document registry ──────────────────────────────────────

        # Prefer minhash from neardup_data dict, then sidecar file, then extraction field.
        if neardup_data and neardup_data.get("candidate_minhash"):
            sig = neardup_data["candidate_minhash"]
        elif neardup_file and neardup_file.exists():
            try:
                sig = json.loads(neardup_file.read_text()).get("candidate_minhash", [])
            except Exception:
                sig = doc.get("minhash", [])
        else:
            sig = doc.get("minhash", [])

        documents_reg[doc_sha256] = {
            "sha256":           doc_sha256,
            "filename":         doc["filename"],
            "title":            doc_title,
            "original_path":    (source.relative_to(vault_path).as_posix() if source else
                                 (documents_reg.get(doc_sha256) or {}).get("original_path")
                                 or f"incoming/{doc['filename']}"),
            "document_note":    f"documents/{slug}",
            "ingested_at":      _now_iso(),
            "page_count":       doc.get("page_count"),
            "document_type":    doc.get("document_type"),
            "record_skill":     doc.get("record_skill"),
            "record_skill_hash": doc.get("record_skill_hash"),
            "extract_model":    doc.get("extract_model"),
            "extract_effort":   doc.get("extract_effort"),
            "file_metadata":    doc.get("file_metadata") or {},
            "coverage_gap":     doc.get("coverage_gap"),
            "thin_extraction":  doc.get("thin_extraction"),
            "unreadable_text":  doc.get("unreadable_text"),
            "entities_extracted": [e["id"] for e in incoming_entities],
            "near_duplicate_of": doc.get("near_duplicate_of"),
            "minhash":          sig,
            "morgue_path":      morgue_relative,
        }
        if text_relative:
            documents_reg[doc_sha256]["text_path"] = text_relative
        if isinstance(doc.get("media"), dict):
            documents_reg[doc_sha256]["media"] = doc["media"]   # audio/video only (D273)
        if isinstance(doc.get("language"), dict):
            documents_reg[doc_sha256]["language"] = doc["language"]   # what it was read in (D383)

        # ── 2b. Record document requests ──────────────────────────────────────
        #
        # The model authors what/why/likely_source in the extraction; Python stamps the rid and
        # source provenance (§I1) — the same code/model split as the registries above. `record`
        # dedups by rid, so a repair retry of this document converges instead of duplicating.
        if earlier:
            requests.retract(vault_path, doc_sha256, extraction.get("document_requests") or [])
        requests.record(
            vault_path, extraction.get("document_requests") or [],
            sha256=doc_sha256, filename=doc["filename"],
            document_note=documents_reg[doc_sha256]["document_note"],
        )

        # ── 3. Entity notes ───────────────────────────────────────────────────
        #
        # An entity note is a view of stored data (D280): its Facts section is rendered from every
        # stored extraction that tags the entity, so it is rebuilt whole, never appended to. In a
        # batch the notes of every entity a flush covers are rendered once, at that flush, before
        # the registries persist; alone, they are rendered here. Either way a repair retry
        # converges, since the render reads only data.

        # (note_path, kind, title, content) tuples replayed into the embed + FTS indexes
        # after the commit point.
        note_index_jobs: list[tuple[str, str, str, str]] = []
        if batch is None:
            from watchdog.pipeline import entity_facts, entity_notes
            index = entity_facts.FactIndex(vault_path, entities_reg, documents_reg,
                                           overrides={doc_sha256: extraction})
            for np_, name, content in entity_notes.write_entities(
                    vault_path, modified, entities_reg, documents_reg, index=index,
                    resolved=resolved_ids):
                note_index_jobs.append((np_, "entity", name, content))

        # ── 4. Write document note ────────────────────────────────────────────

        doc_note_path = _assert_in_vault(
            vault_path / "documents" / f"{slug}.md", vault_path, "document note_path"
        )
        doc_note_path.parent.mkdir(parents=True, exist_ok=True)
        entity_entries_for_note = [entities_reg[e["id"]] for e in incoming_entities if e["id"] in entities_reg]
        old_doc_note = doc_note_path.read_text(encoding="utf-8") if doc_note_path.exists() else None
        from watchdog.pipeline import own_text
        from watchdog.pipeline.verification import marks as _ledger_marks
        doc_note_content = own_text.Keeper(vault_path).finish(
            f"documents/{slug}.md", old_doc_note,
            _build_document_note(doc, entity_entries_for_note, morgue_relative,
                                 rec=documents_reg[doc_sha256], sha=doc_sha256,
                                 marks=_ledger_marks(vault_path)),
            ours=lambda fm: fm.get("type") == "Document")
        own_text.write(vault_path, doc_note_path, doc_note_content)
        note_index_jobs.append((f"documents/{slug}", "document", doc_title, doc_note_content))

        # ── 5. Persist registries (atomic temp-then-rename) ──────────────────
        #
        # Inside a RegistryBatch (#696) this is the batch's flush, every `flush_every` documents.

        identity_log = (extraction.get("identity") or {}).get("log") or []
        if batch is None:
            if identity_log:
                from watchdog.pipeline import merge_log
                merge_log.record(vault_path, identity_log, render_note=False)
            _persist_registries(vault_path, entities_reg, documents_reg)
            if identity_log:
                merge_log.render(vault_path)
        elif identity_log:
            batch.log_merges(identity_log)
        if batch is not None:
            batch.notes_for(modified, doc_sha256, extraction)

        with open(log_path, "a", encoding="utf-8") as f:
            f.write(
                f"[{_now_iso()}] INGEST \"{doc['filename']}\" "
                f"sha256={doc_sha256} "
                f"entities={len(incoming_entities)} "
                f"type={doc.get('document_type', 'unknown')}\n"
            )

        # ── 6. Update derived data (search indexes) ───────────────────────────
        #
        # These are rebuilt-from-source: the embed/FTS indexes are keyed by note_path (upsert),
        # so replaying them after the commit point is idempotent — a repair retry converges
        # instead of doubling (#259). Kept inside the registry lock so writes stay race-free
        # with other write_vault calls.
        for idx_note_path, kind, idx_title, idx_content in note_index_jobs:
            try:
                from watchdog.pipeline.embed import add_note
                add_note(vault_path, idx_note_path, idx_content)
            except Exception as e:
                print(f"  Warning: embed index update failed for {idx_note_path}: {e}", file=sys.stderr)
            try:
                from watchdog.pipeline.fulltext import add_note as fts_add_note
                fts_add_note(vault_path, idx_note_path, kind, idx_title, idx_content)
            except Exception as e:
                print(f"  Warning: full-text index update failed for {idx_note_path}: {e}", file=sys.stderr)

        # Index the source passages (corpus stream) with a contextual prefix — now that
        # extraction has supplied the title, type, and entities the prefix needs (D43).
        try:
            _index_corpus_passages(vault_path, doc, entity_entries_for_note,
                                   morgue_path=morgue_relative)
        except Exception as e:
            print(f"  Warning: corpus index update failed for {doc['filename']}: {e}", file=sys.stderr)

        if earlier:
            from watchdog.pipeline import entity_facts, timeline
            timeline.replace_document(
                vault_path, extraction, [s for s in documents_reg if s != doc_sha256],
                entity_facts.FactIndex(vault_path, entities_reg, documents_reg, marks={}))

    # The global timeline is no longer rebuilt per document (#237): it is rendered
    # exclusively from the cross-document-deduped canonical NDJSON, which only exists after
    # `_post_ingest` runs the dedup pass at the end of a batch. A standalone write-vault
    # therefore leaves timeline.md to the next ingest run or explicit the timeline rebuild.

    # ── 7. Move source file to morgue ─────────────────────────────────────────

    morgue_dir = _assert_in_vault(
        vault_path / Path(morgue_relative).parent, vault_path, "morgue path"
    )
    morgue_dir.mkdir(parents=True, exist_ok=True)

    if source is not None and source.exists():
        morgue_name = Path(morgue_relative).name
        shutil.move(str(source), str(morgue_dir / morgue_name))
        # No sidecar file survives past chew (D121) — it's filtered/allowlisted into the queue
        # JSON there and carried onto `doc["sidecar"]` by orchestrate._stamp_document. Re-write it
        # as a .yml here so morgue still keeps a permanent, citable copy alongside the source.
        sidecar_text = doc.get("sidecar")
        if sidecar_text:
            (morgue_dir / f"{morgue_name}.yml").write_text(sidecar_text, encoding="utf-8")

        incoming_root = incoming_dir(vault_path)
        parent = source.parent
        while parent != incoming_root and parent.is_relative_to(incoming_root):
            try:
                parent.rmdir()
                parent = parent.parent
            except OSError:
                break

        staging_dir = vault_path / ".watchdog" / "staging"
        if parent.parent == staging_dir:
            try:
                parent.rmdir()
            except OSError:
                pass

    elif not (vault_path / morgue_relative).is_file():
        print(f"Warning: the original of {doc['filename']} is not in this investigation, so its page "
              f"links have nothing to open. Add the file again to bring it back.", file=sys.stderr)

    # Preserve the Docling text alongside the original so the full document stays greppable in the
    # vault — extraction now indexes this substrate rather than restating it (#140). Best effort.
    if text is not None and text_relative:
        try:
            write_text_atomic(_assert_in_vault(vault_path / text_relative, vault_path, "full text"),
                              text, durable=False)
        except OSError:
            pass

    if not quiet:
        print(
            f"OK  {doc['filename']}  "
            f"entities={len(incoming_entities)}  "
            f"doc=documents/{slug}"
        )

    return {"new_entities": new_ids, "updated_entities": updated_ids}
