"""Relationships between entities, one row per pair and meaning (D291).

Documents describe the same relationship in different words: one calls a person "lawyer at" a
firm, the next "counsel with". Each document's own wording stays where it was recorded (the
registry's `roles`, the stored extraction); nothing here rewrites it. This module adds two things on
top:

- **A view.** `View` gathers every stated relationship (`statements`) from the registry's forward
  roles and from every committed document's stored extraction, so a relationship stated in four
  documents counts four, and groups them per ordered pair of entities and per *label key*. A key is
  `normalize(wording)`: case, spacing, punctuation, "&", articles and a plain plural `-s` only, so
  "Director of" and "the director of" share a key and "counsel to" and "counsel for" do not.
  The graph draws one edge per pair, entity notes and the app list one row per counterpart and
  meaning, and the export carries the canonical label with the wording.
- **The grouping log of earlier versions.** ``.watchdog/registry/relationships.json``::

      {"schema_version": 1,
       "groups": [{"id", "from", "to", "keys": [...], "canonical", "wordings": [...],
                   "decided_by": "model", "model", "reason", "at", "run",
                   "status": "active" | "superseded" | "split",
                   "superseded_at", "split_by", "split_at"}],
       "evaluated": {"<from>|<to>": [key, ...]}}

  Until D520 the finalizer model grouped different wordings of one relationship after each run and
  code recorded the groups here. Nothing adds a group now; the ones an investigation holds are still
  shown under their canonical label, and the reporter can still split one (`split`). `evaluated`
  belonged to that pass and is no longer read. Ids follow the merge log to the record that absorbed
  them.

Writers take the registry lock (I7); `View` only reads.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from watchdog.pipeline.json_io import _read_json_or

SCHEMA_VERSION = 1
LOG_FILE = "relationships.json"

_ARTICLES = frozenset({"a", "an", "the"})
_LEADING = frozenset({"is", "are"})


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def path(vault: Path) -> Path:
    return Path(vault) / ".watchdog" / "registry" / LOG_FILE


# ── normalizing a wording ───────────────────────────────────────────────────────────────

def _singular(word: str) -> str:
    """A plain plural `-s` dropped ("partners" → "partner"), leaving "-ss", "-us", "-is" and
    short words ("has", "owns") alone. Only for comparing keys; a wording is never shown altered."""
    if len(word) >= 5 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def normalize(label: str | None) -> str:
    """The key two wordings share when they differ only in case, spacing, punctuation, "&" for
    "and", an article, a leading "is"/"are", or a plain plural. Prepositions, tense and every other
    word are kept: "counsel to" and "counsel for", "director of" and "former director of" are
    different keys, and are shown apart."""
    text = unicodedata.normalize("NFKC", label or "").casefold().replace("&", " and ")
    words = [w for w in re.split(r"[^\w]+", text) if w and w != "_"]
    words = [_singular(w) for w in words if w not in _ARTICLES]
    while len(words) > 1 and words[0] in _LEADING:
        words = words[1:]
    return " ".join(words)


# ── the log ───────────────────────────────────────────────────────────────────────────────

def _empty() -> dict:
    return {"schema_version": SCHEMA_VERSION, "groups": [], "evaluated": {}}


def load(vault: Path | None) -> dict:
    """The log, or an empty one when the file is missing or unreadable."""
    if vault is None:
        return _empty()
    data = _read_json_or(path(vault), None)
    if not isinstance(data, dict):
        return _empty()
    data.setdefault("schema_version", SCHEMA_VERSION)
    if not isinstance(data.get("groups"), list):
        data["groups"] = []
    if not isinstance(data.get("evaluated"), dict):
        data["evaluated"] = {}
    return data


def too_new(data: dict) -> bool:
    v = data.get("schema_version")
    return isinstance(v, int) and v > SCHEMA_VERSION


def _save(vault: Path, data: dict) -> None:
    from watchdog.pipeline.write_vault import _write_json_atomic
    p = path(vault)
    p.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(p, data)


# ── the view ──────────────────────────────────────────────────────────────────────────────

def _target_text(role: dict) -> str | None:
    """The id a role's target had as extracted, when the model matched it to an entity (D332)."""
    from watchdog.pipeline.entity_facts import _inferred_target
    return _inferred_target(role)


def _page(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


class View:
    """Every stated relationship of a vault, grouped. `index` is an `entity_facts.FactIndex` (a
    commit pass passes its in-memory one); `log` the grouping log (read when omitted). `docs`
    limits the stored extractions read to those shas (an entity's page needs only its own)."""

    def __init__(self, vault: Path, index=None, log: dict | None = None, docs=None):
        from watchdog.pipeline import entity_facts
        self.vault = Path(vault)
        self.index = index if index is not None else entity_facts.FactIndex(self.vault, marks={})
        self.entities = self.index.entities
        self.documents = self.index.documents
        self.log = log if log is not None else load(self.vault)
        self.docs = set(docs) if docs is not None else None
        self._statements: list[dict] | None = None
        self._groups: dict[tuple, list[dict]] | None = None
        self._active: dict[tuple, dict] | None = None

    # which record an id names now
    def current(self, eid: str | None) -> str | None:
        """`eid`, or the record that absorbed it by a merge not undone, or None."""
        if not eid:
            return None
        if eid in self.entities:
            return eid
        absorbed = self.index._absorbed_by()
        seen, queue = {eid}, list(absorbed.get(eid, ()))
        while queue:
            nxt = queue.pop(0)
            if nxt in seen:
                continue
            seen.add(nxt)
            if nxt in self.entities:
                return nxt
            queue.extend(absorbed.get(nxt, ()))
        return None

    # every statement
    def statements(self) -> list[dict]:
        """One dict per (from, to, wording, document): `from`, `to`, `label` (the document's
        wording), `key`, `sha`, `page`, `basis`, `date_range`, and `to_name`/`to_type` for a target
        never profiled as its own entity. Registry roles first (they cover documents with no stored
        extraction), then each stored extraction's roles."""
        if self._statements is not None:
            return self._statements
        out: list[dict] = []
        seen: set[tuple] = set()

        def add(frm, to, label, sha, page, basis, date_range, to_name=None, to_type=None,
                target_text=None):
            label = (label or "").strip()
            key = normalize(label)
            if not frm or not to or frm == to or not key:
                return
            mark = (frm, to, label.casefold(), sha or "")
            if mark in seen:
                return
            seen.add(mark)
            out.append({"from": frm, "to": to, "label": label, "key": key, "sha": sha or None,
                        "page": _page(page), "basis": "inferred" if basis == "inferred" else "stated",
                        "date_range": (date_range or "").strip() or None,
                        "to_name": to_name, "to_type": to_type, "target_text": target_text})

        for eid in sorted(self.entities):
            ent = self.entities[eid]
            if not isinstance(ent, dict):
                continue
            for r in ent.get("roles") or []:
                if not isinstance(r, dict) or r.get("is_reverse"):
                    continue
                tid = r.get("target_id")
                to = self.current(tid) or tid
                add(eid, to, r.get("relationship"), r.get("source_sha256"), r.get("page"),
                    r.get("basis"), r.get("date_range"),
                    None if to in self.entities else (r.get("target_name") or tid),
                    None if to in self.entities else r.get("target_type"),
                    _target_text(r))
        for sha in sorted(self.documents):
            if self.docs is not None and sha not in self.docs:
                continue
            doc = self.index.document(sha)
            for eid, label, tid, page, basis, date_range, target_text in (doc or {}).get("roles") or []:
                frm = self.index.resolve(sha, eid)
                to = self.index.resolve(sha, tid)
                if frm and to:
                    add(frm, to, label, sha, page, basis, date_range, target_text=target_text)
        self._statements = out
        return out

    # the log, by current ids
    def active_groups(self) -> dict[tuple, dict]:
        """(from, to, key) → the active group holding that key, ids followed through merges."""
        if self._active is not None:
            return self._active
        out: dict[tuple, dict] = {}
        for g in sorted((g for g in self.log.get("groups") or []
                         if isinstance(g, dict) and g.get("status", "active") == "active"),
                        key=lambda g: g.get("at") or ""):
            frm, to = self.current(g.get("from")), self.current(g.get("to"))
            if not frm or not to or frm == to:
                continue
            for k in g.get("keys") or []:
                out.setdefault((frm, to, k), g)
        self._active = out
        return out

    # grouped
    def groups(self) -> dict[tuple, list[dict]]:
        """(from, to) → its relationships, one per canonical group (see `group_statements`)."""
        if self._groups is None:
            self._groups = group_statements(self.statements(), self.active_groups(), self._doc_order)
        return self._groups

    def _doc_order(self, sha: str | None) -> tuple:
        """Sources in document-date order (undated last), then title."""
        from watchdog.pipeline.entity_facts import _date_key
        rec = self.documents.get(sha or "") or {}
        date = ((self.index.document(sha) or {}).get("date") if sha else None) or rec.get("date_of_document")
        return (_date_key(date if isinstance(date, str) else None),
                str(rec.get("title") or rec.get("filename") or ""), sha or "")

    def edges(self, profiled_only: bool = True) -> list[dict]:
        """One edge per unordered pair, for the network: `a`/`b` (the pair, `a` the source of its
        best-documented relationship), `relationships` (both directions' rows), `docs` (distinct
        shas across them), `directed` (every row runs a → b)."""
        pairs: dict[tuple, list[dict]] = {}
        for (frm, to), rows in self.groups().items():
            if profiled_only and (frm not in self.entities or to not in self.entities):
                continue
            pairs.setdefault(tuple(sorted((frm, to))), []).extend(rows)
        out = []
        for (lo, hi), rows in sorted(pairs.items()):
            rows = sorted(rows, key=lambda r: (-len(r["docs"]), r["label"].casefold(), r["from"]))
            a = rows[0]["from"]
            b = hi if a == lo else lo
            docs: list[str] = []
            for r in rows:
                docs += [d for d in r["docs"] if d not in docs]
            out.append({"a": a, "b": b, "relationships": rows, "docs": docs,
                        "directed": all(r["from"] == a for r in rows)})
        return out

    def for_entity(self, eid: str) -> list[dict]:
        """The entity's relationships, one row per counterpart and meaning, with `direction`
        (`out` when the entity is the subject) and `other` (the counterpart's id). Sorted by
        counterpart name, outgoing first, best documented first."""
        rows = []
        for (frm, to), group in self.groups().items():
            if eid not in (frm, to):
                continue
            for r in group:
                out = frm == eid
                other = to if out else frm
                rec = self.entities.get(other) or {}
                rows.append({**r, "direction": "out" if out else "in", "other": other,
                             "other_name": rec.get("name") or r.get("to_name") or other,
                             "other_type": rec.get("type") or r.get("to_type") or "Unknown",
                             "profiled": other in self.entities})
        rows.sort(key=lambda r: (r["other_name"].casefold(), r["direction"] != "out",
                                 -len(r["docs"]), r["label"].casefold()))
        return rows

    def canonical(self, frm: str, to: str, label: str) -> str:
        """The label a wording on (from, to) is shown under."""
        key = normalize(label)
        g = self.active_groups().get((self.current(frm) or frm, self.current(to) or to, key))
        if g and (g.get("canonical") or "").strip():
            return g["canonical"].strip()
        for r in self.groups().get((self.current(frm) or frm, self.current(to) or to)) or []:
            if key in r["keys"]:
                return r["label"]
        return (label or "").strip()


def group_statements(statements: list[dict], active: dict[tuple, dict],
                     doc_order=lambda sha: (sha or "",)) -> dict[tuple, list[dict]]:
    """(from, to) → its relationships, one per canonical group: `from`, `to`, `label` (the
    canonical label, else the wording most documents use), `keys`, `group` (the log entry's id,
    when grouped), `wordings` (each distinct wording with its sources), `sources` (sha, page,
    wording, basis, date_range), `docs` (distinct shas), `basis` (inferred only when every source
    is), `date_ranges`, `to_name`, `to_type`. `active` maps (from, to, key) to a log group."""
    buckets: dict[tuple, dict[str, list[dict]]] = {}
    for s in statements:
        g = active.get((s["from"], s["to"], s["key"]))
        bucket = g["id"] if g else "key:" + s["key"]
        buckets.setdefault((s["from"], s["to"]), {}).setdefault(bucket, []).append(s)
    out: dict[tuple, list[dict]] = {}
    for pair, by_bucket in buckets.items():
        rows = []
        for bucket, stmts in by_bucket.items():
            stmts.sort(key=lambda s: (doc_order(s["sha"]), s["page"] or 0, s["label"]))
            g = active.get((pair[0], pair[1], stmts[0]["key"])) if not bucket.startswith("key:") else None
            wordings: dict[str, dict] = {}
            for s in stmts:
                w = wordings.setdefault(s["label"].casefold(), {"text": s["label"], "sources": []})
                w["sources"].append({"sha": s["sha"], "page": s["page"]})
            # The wording most of its documents use; on a tie, the earliest document's.
            counts = Counter(s["label"] for s in stmts)
            common = max(counts, key=lambda w: counts[w])
            label = (g.get("canonical") or "").strip() if g else ""
            docs: list[str] = []
            ranges: list[str] = []
            for s in stmts:
                if s["sha"] and s["sha"] not in docs:
                    docs.append(s["sha"])
                if s["date_range"] and s["date_range"] not in ranges:
                    ranges.append(s["date_range"])
            rows.append({
                "from": pair[0], "to": pair[1], "label": label or common,
                "keys": sorted({s["key"] for s in stmts}),
                "group": g.get("id") if g else None,
                "wordings": list(wordings.values()),
                "sources": [{**{k: s[k] for k in ("sha", "page", "label", "basis", "date_range")},
                             "target_text": s.get("target_text")} for s in stmts],
                "docs": docs,
                "basis": "inferred" if all(s["basis"] == "inferred" for s in stmts) else "stated",
                # The model matched the counterpart (D332) in every source: shown as inferred.
                "target_inferred": all(s.get("target_text") for s in stmts),
                "target_texts": list(dict.fromkeys(s["target_text"] for s in stmts
                                                   if s.get("target_text"))),
                "date_ranges": ranges,
                "to_name": next((s["to_name"] for s in stmts if s["to_name"]), None),
                "to_type": next((s["to_type"] for s in stmts if s["to_type"]), None),
            })
        rows.sort(key=lambda r: (-len(r["docs"]), r["label"].casefold()))
        out[pair] = rows
    return out


def rows_for_entry(entry: dict) -> list[dict]:
    """`View.for_entity` rows from one registry entry's own roles (forward and reverse), grouped
    by normalized wording only: for rendering a note with no vault to read."""
    eid = entry.get("id") or ""
    stmts, seen = [], set()
    for r in entry.get("roles") or []:
        if not isinstance(r, dict):
            continue
        label = (r.get("relationship") or "").strip()
        other = r.get("target_id")
        if not label or not other or other == eid:
            continue
        frm, to = (other, eid) if r.get("is_reverse") else (eid, other)
        mark = (frm, to, label.casefold(), r.get("source_sha256") or "")
        if mark in seen:
            continue
        seen.add(mark)
        stmts.append({"from": frm, "to": to, "label": label, "key": normalize(label),
                      "sha": r.get("source_sha256"), "page": _page(r.get("page")),
                      "basis": "inferred" if r.get("basis") == "inferred" else "stated",
                      "date_range": (r.get("date_range") or "").strip() or None,
                      "to_name": r.get("target_name"), "to_type": r.get("target_type"),
                      "target_text": _target_text(r)})
    rows = []
    for (frm, to), group in group_statements(stmts, {}).items():
        for r in group:
            out = frm == eid
            other = to if out else frm
            rows.append({**r, "direction": "out" if out else "in", "other": other,
                         "other_name": r.get("to_name") or other,
                         "other_type": r.get("to_type") or "Unknown", "profiled": True})
    rows.sort(key=lambda r: (r["other_name"].casefold(), r["direction"] != "out", -len(r["docs"]),
                             r["label"].casefold()))
    return rows


def split(vault: Path, gid: str, by: str | None = None) -> dict:
    """Undo one grouping: its wordings are shown apart again, and no later run may group any two of
    them on that pair. Recorded as a version of the vault's history; the two entities' notes are
    refreshed. Returns the log entry. Raises LookupError for an unknown or inactive group."""
    from watchdog.pipeline import entity_notes, history
    from watchdog.pipeline.verification import reporter_name
    from watchdog.pipeline.write_vault import _registry_lock
    vault = Path(vault)
    registry = vault / ".watchdog" / "registry"
    scope = [f".watchdog/registry/{LOG_FILE}"]
    if not history.run_in_progress(vault):
        scope += ["entities/"]
    with history.recording(vault, {"kind": "relationship_split", "group": gid}, scope):
        with _registry_lock(registry):
            data = load(vault)
            if too_new(data):
                raise ValueError("This investigation's relationship log was written by a newer "
                                 "version of Watchdog. Update Watchdog to change it.")
            entry = next((g for g in data["groups"] if isinstance(g, dict) and g.get("id") == gid
                          and g.get("status", "active") == "active"), None)
            if entry is None:
                raise LookupError(f"No current grouping has the id {gid}.")
            entry.update({"status": "split", "split_by": (by or "").strip() or reporter_name(),
                          "split_at": _now()})
            _save(vault, data)
        view = View(vault, log=data)
        ids = {i for i in (view.current(entry.get("from")), view.current(entry.get("to"))) if i}
        try:
            entity_notes.refresh(vault, ids)
        except OSError:
            pass
    return entry
