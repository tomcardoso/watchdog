"""Which of Review's open items are worth the reporter's time, and which are only noise (D492).

Every contradiction, inferred link and document request used to wait in Review alike, so a real
investigation held hundreds and the reporter read none. This housekeeping chore puts each open one
in a place, once:

- ``worth``: settling it could change what the reporter believes or does next. It joins **Worth
  your time**, with a title and a reason the model wrote.
- ``sides``: opposing parties' versions of a dispute, which is not an error in the record.
- ``slip``: a likely typing, scanning or conversion mistake, or one thing written two ways.
- ``have``: a request for a document the investigation already seems to hold.
- ``repeat``: the same two facts already compared under another entity. Code decides this one.
- ``other``: everything else, left where it was.

`sides`, `slip`, `have` and `repeat` are **set aside** (`SET_ASIDE`): out of the queues and their
counts, listed together with the reason, and one click from being put back. Nothing is resolved or
deleted, so the model can hide nothing for good. An item on the list stays on it until it is
marked handled or the reporter moves it: a later run never takes one off, except to say the
document asked for has since arrived.

What the model jotted while reading a document (`reading_notes`, D504) is an item too, one a
document. It is only ever `worth` or `other`: it is in no queue and no count, so notes with nothing
chosen from them stay on the document's page.

- **When.** Last in post-processing (`orchestrate._worth_pass`), for the items never put to the
  model, or changed since: an entity with new inferred links, or a request that a newly added
  document resembles (`_fingerprint`). No call when there are none.
- **Two steps.** Items are judged up to 60 a call. When that proposes more than fits a short list
  (`LIST_AIM`), a second call sees all the proposals beside what is on the list and says which join.
- **The state** is ``.watchdog/registry/review_worth.json``::

      {"schema_version": 1, "items": {"<rid>": {"place", "title", "why", "held": [sha, ...],
        "key", "by": "model" | "code" | "reporter", "model", "at", "run"}}}

  keyed on the same ids as `resolutions.json`. It is a judgement about items, not a record of the
  documents: with the file gone, the next run makes it again.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

from watchdog.pipeline import housekeeping
from watchdog.pipeline.json_io import _read_json_or

SCHEMA_VERSION = 1
STATE_FILE = "review_worth.json"
# Its own lock: `remap` runs inside an entity merge, which already holds the registry's.
_LOCK = ".worth-lock"

WORTH, SIDES, SLIP, HAVE, REPEAT, OTHER = "worth", "sides", "slip", "have", "repeat", "other"
SET_ASIDE = (SIDES, HAVE, SLIP, REPEAT)
KINDS = ("contradictions", "leads", "requests", "notes")
NOTES_MAX = 1500     # characters of one document's reading notes put to the model

LIST_AIM = 12        # past about this many the list stops being short, so a second call chooses
TITLE_MAX = 200
WHY_MAX = 320
HELD_SHOWN = 4       # documents already held that a request is compared with
_HELD_MIN = 0.5      # share of the request's telling words a held document's name must carry
_CLAIMS_SHOWN = 8
_LISTED_SHOWN = 40


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def path(vault: Path) -> Path:
    return Path(vault) / ".watchdog" / "registry" / STATE_FILE


def load(vault: Path) -> dict:
    """The state, or an empty one when the file is missing or unreadable."""
    data = _read_json_or(path(vault), None)
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return {"schema_version": SCHEMA_VERSION, "items": {}}
    return data


def too_new(data: dict) -> bool:
    v = data.get("schema_version")
    return isinstance(v, int) and v > SCHEMA_VERSION


def _save(vault: Path, data: dict) -> None:
    from watchdog.pipeline.write_vault import _write_json_atomic
    p = path(vault)
    p.parent.mkdir(parents=True, exist_ok=True)
    data["schema_version"] = SCHEMA_VERSION
    _write_json_atomic(p, data)


# ── documents the investigation may already hold ─────────────────────────────────────────

_WORD = re.compile(r"[^\W_]+")
_PLAIN = frozenset("a an and any at by copy document documents file filed for from full in into its of "
                   "on or original the to with that this which underlying related complete dated date".split())


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").casefold())
            if (len(w) > 2 or w.isdigit()) and w not in _PLAIN}


class Held:
    """The committed documents by the words of their title, type and file name, to find the few a
    request might be asking for."""

    def __init__(self, documents: dict):
        self.docs = {sha: d for sha, d in documents.items() if isinstance(d, dict)}
        self.words = {sha: _words(" ".join(str(d.get(k) or "") for k in
                                           ("title", "document_type", "filename", "date_of_document")))
                      for sha, d in self.docs.items()}
        seen: dict[str, int] = {}
        for ws in self.words.values():
            for w in ws:
                seen[w] = seen.get(w, 0) + 1
        n = max(1, len(self.docs))
        self._weight = lambda w: math.log(1 + n / seen.get(w, 0.5))

    def like(self, what: str, not_in: set[str] = frozenset()) -> list[str]:
        """The held documents whose names carry at least two of `what`'s words and `_HELD_MIN` of
        their weight, closest first: a rare word (a file number, a surname) counts for more. The
        documents that made the request are left out."""
        want = _words(what)
        total = sum(self._weight(w) for w in want)
        if not total:
            return []
        found = []
        for sha, ws in self.words.items():
            both = want & ws
            if sha in not_in or len(both) < 2:
                continue
            share = sum(self._weight(w) for w in both) / total
            if share >= _HELD_MIN:
                found.append((-share, sha))
        return [sha for _, sha in sorted(found)[:HELD_SHOWN]]

    def line(self, sha: str) -> str:
        d = self.docs.get(sha) or {}
        bits = [d.get("title") or d.get("filename") or sha[:12]]
        if d.get("document_type"):
            bits.append(d["document_type"])
        if d.get("date_of_document"):
            bits.append(str(d["date_of_document"]))
        return " · ".join(bits)


# ── what the model is asked ──────────────────────────────────────────────────────────────

def _fingerprint(kind: str, data) -> str:
    """What an item was judged on. A contradiction's id already is its content."""
    if kind == "contradictions":
        return ""
    return hashlib.sha1(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


_DOC = re.compile(r"\[\[documents/(?P<slug>[^|\]#]+)(?:#\^(?P<fact>[^|\]]+))?(?:\|(?P<title>[^\]]*))?\]\]")


def fact_pair(callout: str) -> frozenset[str] | None:
    """The two facts a contradiction compares, when both sides name theirs."""
    facts = [m.group("fact") for m in _DOC.finditer(callout) if m.group("fact")]
    return frozenset(facts) if len(set(facts)) == 2 else None


def candidates(vault: Path, include_background: bool = False) -> list[dict]:
    """Every open contradiction, inferred link, document request and set of reading notes, as the chore sees it:
    ``{"rid", "kind", "lines", "key", "held", "pair", "note", "entity", "name"}``.
    One that rests only on background documents (D488) is not in Review, so it is not judged."""
    from watchdog.pipeline import leads, requests
    vault = Path(vault)
    docs = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    docs = docs if isinstance(docs, dict) else {}
    by_slug = {str(d.get("document_note") or "").split("/")[-1]: d for d in docs.values() if isinstance(d, dict)}

    def side(line: str) -> str:
        m = _DOC.search(line)
        value = re.sub(r"\*\*", "", line[:m.start()] if m else line).strip(" -—")
        if not m:
            return value
        d = by_slug.get(m.group("slug")) or {}
        about = " · ".join(str(x) for x in (d.get("title") or m.group("title"), d.get("document_type"),
                                            d.get("date_of_document")) if x)
        return f"{value} — in: {about}"

    found = leads.scan(vault, include_background)
    out = []
    for c in found["contradictions"]:
        for callout in c["callouts"]:
            text = [re.sub(r"^\s*>\s?", "", ln).strip() for ln in callout["text"].splitlines()]
            text = [ln for ln in text if ln]
            head = re.sub(r"^\[!contradiction\]\s*", "", text[0]) if text else callout["summary"]
            out.append({"rid": callout["rid"], "kind": "contradictions", "key": "", "held": [],
                        "pair": fact_pair(callout["text"]), "entity": c["id"], "name": c["name"],
                        "note": c["note_path"] or None,
                        "lines": [f"conflict about {c['name']}: {head}", *(f"  - {side(ln)}" for ln in text[1:])]})
    for i in found["inferred"]:
        claims = list(i["claims"])
        lines = [f"link: relationships inferred for {i['name']}", *(f"  - {x}" for x in claims[:_CLAIMS_SHOWN])]
        if len(claims) > _CLAIMS_SHOWN:
            lines.append(f"  - and {len(claims) - _CLAIMS_SHOWN} more")
        out.append({"rid": i["rid"], "kind": "leads", "key": _fingerprint("leads", sorted(claims)), "held": [],
                    "pair": None, "entity": i["id"], "name": i["name"], "note": i["note_path"] or None,
                    "lines": lines})
    held = Held(docs)
    for r in (requests.open_requests if include_background else requests.review_requests)(vault):
        out.append(_request_item(r, held))
    out += note_items(vault, docs, include_background=include_background)
    return out


# ── what the model jotted while reading (D504) ───────────────────────────────────────────

def note_id(sha: str) -> str:
    return f"note:{sha[:12]}"


def reading_notes(vault: Path, sha: str) -> str:
    """What the model that read the document noted for the reporter, or "" (none, or a document
    processed before notes were kept)."""
    art = _read_json_or(Path(vault) / ".watchdog" / "extracted" / f"{sha}.json", None)
    doc = art.get("document") if isinstance(art, dict) else None
    text = doc.get("reading_notes") if isinstance(doc, dict) else None
    return text.strip() if isinstance(text, str) else ""


def note_lines(text: str) -> list[str]:
    """The notes one to a line, without their bullets."""
    lines = (re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", ln).strip() for ln in text.splitlines())
    return [ln for ln in lines if ln]


def note_items(vault: Path, docs: dict, only: set[str] | None = None,
               include_background: bool = False) -> list[dict]:
    """One item for each document with reading notes the reporter has not dealt with; with `only`,
    those of the documents behind these ids, the rest not even opened."""
    from watchdog.pipeline import background, resolutions
    done = resolutions.resolved_ids(vault)
    skip = frozenset() if include_background else background.shas(vault)
    out = []
    for sha, d in docs.items():
        rid = note_id(sha)
        if not isinstance(d, dict) or rid in done or sha in skip or (only is not None and rid not in only):
            continue
        text = reading_notes(vault, sha)
        if text:
            out.append(_note_item(sha, d, text))
    return out


def _note_item(sha: str, d: dict, text: str) -> dict:
    title = d.get("title") or d.get("filename") or sha[:12]
    about = " · ".join(str(x) for x in (title, d.get("document_type"), d.get("date_of_document")) if x)
    return {"rid": note_id(sha), "kind": "notes", "key": _fingerprint("notes", text), "held": [], "pair": None,
            "entity": None, "name": title, "note": d.get("document_note"), "sha": sha, "notes": note_lines(text),
            "lines": [f"notes: written while reading {about}",
                      *(f"  - {ln}" for ln in note_lines(text[:NOTES_MAX]))]}


def _request_item(r: dict, held: Held) -> dict:
    asked_by = {s.get("sha256") for s in r.get("sources") or [] if isinstance(s, dict)}
    like = held.like(r.get("what") or "", asked_by)
    lines = [f"document: {r.get('what') or ''}"]
    if r.get("why_it_matters"):
        lines.append(f"  why: {r['why_it_matters']}")
    if len(asked_by) > 1:
        lines.append(f"  mentioned in {len(asked_by)} documents")
    lines += [f"  held {chr(97 + n)}: {held.line(sha)}" for n, sha in enumerate(like)]
    return {"rid": r.get("rid"), "kind": "requests", "key": _fingerprint("requests", like), "held": like,
            "pair": None, "entity": None, "name": r.get("what") or "", "note": None, "lines": lines}


def pending(found: list[dict], data: dict) -> list[dict]:
    """The items to put to the model: never judged, or changed since. One the reporter placed is
    never asked again, nor is a repeat code can see."""
    state = data.get("items") or {}
    first = _first_of_pair(found)
    out = []
    for it in found:
        was = state.get(it["rid"])
        if isinstance(was, dict) and (was.get("by") == "reporter" or was.get("key") == it["key"]):
            continue
        if it["pair"] and first[it["pair"]] != it["rid"]:
            continue
        out.append(it)
    return out


def _first_of_pair(found: list[dict]) -> dict[frozenset, str]:
    out: dict[frozenset, str] = {}
    for it in found:
        if it["pair"]:
            out.setdefault(it["pair"], it["rid"])
    return out


def on_list(found: list[dict], data: dict) -> list[dict]:
    """The state entries on the list now whose items are still open."""
    state = data.get("items") or {}
    return [state[it["rid"]] for it in found
            if isinstance(state.get(it["rid"]), dict) and state[it["rid"]].get("place") == WORTH]


def _listed(titles: list[str]) -> str:
    if not titles:
        return "ALREADY ON THE LIST: nothing yet."
    lines = [f"- {t}" for t in titles[:_LISTED_SHOWN]]
    if len(titles) > _LISTED_SHOWN:
        lines.append(f"- and {len(titles) - _LISTED_SHOWN} more")
    return f"ALREADY ON THE LIST ({len(titles)}):\n" + "\n".join(lines)


_SPACE = re.compile(r"\s+")


def _line(text, limit: int) -> str | None:
    """`text` as one plain line, or None when it is empty, too long or carries link markup."""
    if not isinstance(text, str):
        return None
    text = _SPACE.sub(" ", text).strip()
    return text if text and len(text) <= limit and "[[" not in text and "<!--" not in text else None


def validate(item: dict, answer: dict):
    """Code's check on one answer: ``{"place", "title", "why", "held"}``, or None to reject. A place
    that does not fit the item's kind is `other`, which moves nothing."""
    place = answer.get("place")
    if place not in (WORTH, SIDES, SLIP, HAVE, OTHER):
        return None
    blank = {"place": OTHER, "title": "", "why": "", "held": []}
    if place == WORTH:
        title, why = _line(answer.get("title"), TITLE_MAX), _line(answer.get("why"), WHY_MAX)
        return {**blank, "place": WORTH, "title": title.rstrip("."), "why": why} if title and why else None
    if place in (SIDES, SLIP):
        return {**blank, "place": place} if item["kind"] == "contradictions" else blank
    if place == HAVE:
        letter = str(answer.get("held") or "").strip().casefold()
        n = ord(letter) - 97 if len(letter) == 1 else -1
        return {**blank, "place": HAVE, "held": [item["held"][n]]} if 0 <= n < len(item["held"]) else blank
    return blank


SCHEMA = housekeeping.answers_schema(
    {"place": {"type": "string", "enum": [WORTH, SIDES, SLIP, HAVE, OTHER]},
     "held": {"type": "string", "description": "the letter of the held document, for `have` only"},
     "title": {"type": "string", "description": "for `worth` only: one plain sentence or question"},
     "why": {"type": "string", "description": "for `worth` only: what settling it would change"}},
    ["place", "held", "title", "why"])

SHORTLIST_SCHEMA = housekeeping.answers_schema({"keep": {"type": "boolean"}}, ["keep"])


def chore(brief: str | None = None, titles: list[str] = ()) -> housekeeping.Chore:
    """The judging chore, with the investigation's brief and what is on the list."""
    def build(items: list[dict]) -> str:
        from watchdog.pipeline import prompts
        body = "\n\n".join("\n".join([f"{n}. {it['lines'][0]}", *it["lines"][1:]])
                           for n, it in enumerate(items, 1))
        return prompts.build_review_worth_prompt(brief, _listed(list(titles)), body)
    return housekeeping.Chore(task="review-worth", schema=SCHEMA, build_prompt=build, validate=validate,
                              max_items=60)


def shortlist_chore(brief: str | None = None, titles: list[str] = ()) -> housekeeping.Chore:
    """The choosing chore, over what the judging calls proposed (each a `validate` result)."""
    def build(items: list[dict]) -> str:
        from watchdog.pipeline import prompts
        body = "\n".join(f"{n}. {it['title']}\n   {it['why']}" for n, it in enumerate(items, 1))
        return prompts.build_review_shortlist_prompt(brief, _listed(list(titles)), body)
    return housekeeping.Chore(task="review-shortlist", schema=SHORTLIST_SCHEMA, build_prompt=build,
                              validate=lambda _item, a: a["keep"] if isinstance(a.get("keep"), bool) else None,
                              max_items=80)


def needs_shortlist(proposed: int, listed: int) -> bool:
    return proposed > 0 and proposed + listed > LIST_AIM


# ── recording ────────────────────────────────────────────────────────────────────────────

def record(vault: Path, found: list[dict], judged: dict[str, dict], *, model: str | None = None,
           run: str | None = None) -> dict[str, int]:
    """Write the places in `judged` (rid → a `validate` result) and the repeats code can see, under
    the registry lock, and forget items that no longer exist. What the reporter placed is kept, and
    an item on the list leaves it only for `have`. Returns how many were newly put in each place."""
    from watchdog.pipeline import requests, resolutions
    from watchdog.pipeline.write_vault import _registry_lock
    vault = Path(vault)
    registry = vault / ".watchdog" / "registry"
    n = {p: 0 for p in (WORTH, *SET_ASIDE, OTHER)}
    if not registry.is_dir():
        return n
    with _registry_lock(registry, _LOCK):
        data = load(vault)
        if too_new(data):
            return n
        state, at = data["items"], _now()

        def put(it: dict, value: dict, by: str) -> None:
            was = state.get(it["rid"])
            if isinstance(was, dict):
                if was.get("by") == "reporter":
                    return
                if was.get("place") == WORTH and value["place"] not in (WORTH, HAVE):
                    was["key"] = it["key"]
                    return
            if not isinstance(was, dict) or was.get("place") != value["place"]:
                n[value["place"]] += 1
            state[it["rid"]] = {**value, "key": it["key"], "by": by,
                                "model": model if by == "model" else None, "at": at, "run": run}

        first = _first_of_pair(found)
        for it in found:
            if it["rid"] in judged:
                put(it, judged[it["rid"]], "model")
            elif it["pair"] and first[it["pair"]] != it["rid"]:
                put(it, {"place": REPEAT, "title": "", "why": "", "held": []}, "code")
        # A handled item can be brought back, so its place is kept; one that is gone is not.
        # So is that of one resting on documents now kept as background (D488).
        known = {it["rid"] for it in candidates(vault, include_background=True)} | set(resolutions.resolved_ids(vault)) \
            | set(requests.load(vault).get("requests") or {})
        data["items"] = {rid: v for rid, v in state.items() if rid in known}
        _save(vault, data)
    return n


def place(vault: Path, rids: list[str], where: str) -> list[str]:
    """The reporter's own placing: `WORTH` puts items on the list, `OTHER` takes them off it or
    brings back what was set aside. No later run changes it. Returns the ids changed."""
    from watchdog.pipeline.write_vault import _registry_lock
    if where not in (WORTH, OTHER):
        raise ValueError(f"Unknown place: {where}")
    vault = Path(vault)
    with _registry_lock(vault / ".watchdog" / "registry", _LOCK):
        data = load(vault)
        if too_new(data):
            raise ValueError("This investigation's Review list was written by a newer version of "
                             "Watchdog. Update Watchdog to change it.")
        changed = []
        for rid in rids:
            was = data["items"].get(rid)
            was = was if isinstance(was, dict) else {"title": "", "why": "", "held": [], "key": "", "model": None}
            if was.get("place") == where:
                continue
            data["items"][rid] = {**was, "place": where, "by": "reporter", "at": _now()}
            changed.append(rid)
        if changed:
            _save(vault, data)
    return changed


def remap(vault: Path, moves: dict[str, str]) -> None:
    """Follow items folded into another (a request named twice, an entity merge): one that was on
    the list, or that the reporter placed, keeps its place under the surviving id, so nothing
    leaves the list by being merged."""
    from watchdog.pipeline.write_vault import _registry_lock
    if not path(vault).exists():
        return
    with _registry_lock(path(vault).parent, _LOCK):
        data = load(vault)
        state, changed = data["items"], False
        if too_new(data):
            return
        for old, new in moves.items():
            was = state.pop(old, None)
            if not isinstance(was, dict):
                continue
            changed = True
            kept = state.get(new) if isinstance(state.get(new), dict) else {}
            if kept.get("by") == "reporter" or kept.get("place") == WORTH:
                continue
            if was.get("by") == "reporter" or was.get("place") == WORTH:
                state[new] = was
        if changed:
            _save(vault, data)


def estimate_items(vault: Path, shas: list[str]) -> list[dict]:
    """The items the pass would send after the staged documents `shas` commit: what is waiting now
    plus their own document requests. Conflicts and links the batch will add are not known yet."""
    vault = Path(vault)
    found = pending(candidates(vault), load(vault))
    docs = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    held = Held(docs if isinstance(docs, dict) else {})
    for sha in shas:
        art = _read_json_or(vault / ".watchdog" / "extracted" / f"{sha}.json", None)
        staged = art.get("document_requests") if isinstance(art, dict) else None
        doc = art.get("document") if isinstance(art, dict) else None
        if isinstance(doc, dict) and isinstance(doc.get("reading_notes"), str) and doc["reading_notes"].strip():
            found.append(_note_item(sha, doc, doc["reading_notes"]))
        for r in staged if isinstance(staged, list) else []:
            if isinstance(r, dict) and r.get("what"):
                found.append(_request_item({**r, "sources": [{"sha256": sha}]}, held))
    return found
