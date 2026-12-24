"""What Review lists: everything waiting on the reporter, read from local files only (D252).

Six kinds:

  * contradictions — conflicting claims recorded on entity notes
  * leads          — entities with inferred relationships to verify
  * alerts         — unresolved watchlist hits in `briefings/alerts-*.md`
  * duplicates     — documents pre-processing's MinHash matched to an earlier one
  * merges         — two entity records that may be the same, left unmerged (D279), and one record
                     whose facts may be about two people or bodies (D494, no `pair`)
  * gaps           — entities named but never profiled, or mentioned often but unconnected: what the
                     extraction left unfinished, tidy-up rather than judgement (D399)

Marking an item handled records its id in `resolutions.json`, so it stops re-surfacing in every
report. Marking a `merges` item handled means "not the same": the pair is never merged
automatically afterwards.
"""

import re
from pathlib import Path

from watchdog.pipeline import leads as _leads
from watchdog.pipeline import resolutions
from watchdog.pipeline.json_io import _read_json_or

KINDS = ("contradictions", "leads", "alerts", "duplicates", "merges", "gaps")


_SAME_WORD = {"person": "person", "organization": "organization", "public-body": "public body",
              "place": "place", "asset": "asset", "proceeding": "proceeding"}


# The link is greedy up to the last `**` before the optional entity/count suffix, so a filename
# containing `**` stays whole.
_ALERT_LINE = re.compile(r"^- (?:\[[ xX]\] )?\*\*(?P<link>.+)\*\*(?P<rest>(?: · known entity .*?)?"
                         r"(?: \(\d+ matches\))?) ?<!--wid:(?P<rid>alert:[^>]+?)-->")


_ALERT_TERM = re.compile(r"^### `(?P<term>.+)`")


WIKILINK = re.compile(r"^\[\[(?P<target>[^|\]]+)(?:\|(?P<text>.+))?\]\]$")   # text may hold `]`

# The "known entity" link an alert line carries when the matched words are an entity's name.
_KNOWN_ENTITY = re.compile(r"known entity \[\[entities/(?:[^/|\]]+/)*(?P<id>[^/|\]]+?)(?:\.md)?(?:\|[^\]]*)?\]\]")


def _item(kind: str, rid: str, title: str, detail: list[str], note: str | None) -> dict:
    return {"kind": kind, "rid": rid, "title": title, "detail": detail, "note": note or None}


def _callout_lines(callout: str) -> list[str]:
    lines = [re.sub(r"^\s*>\s?", "", ln).rstrip() for ln in callout.splitlines()]
    lines = [re.sub(r"^\[!contradiction\]\s*", "", ln) for ln in lines]
    return [ln for ln in lines if ln.strip()]


def contradictions(found: dict) -> list[dict]:
    out = []
    for c in found["contradictions"]:
        for callout in c["callouts"]:
            lines = _callout_lines(callout.get("text", "")) or [callout["summary"]]
            item = _item("contradictions", callout["rid"], f"{c['name']} — {lines[0]}",
                         lines[1:], c["note_path"])
            item["entity"] = c["id"]
            # How many distinct documents a contradiction cites is a Start here signal (D327).
            item["doc_count"] = len({m.group("slug") for m in _leads.DOC_LINK.finditer(callout.get("text", ""))})
            out.append(item)
    return out


_MENTIONS_SHOWN = 5


def _unprofiled_detail(u: dict) -> list[str]:
    """Who names the target and how, one line per mention, so the reporter can judge the lead
    without opening anything; then a note when the target never had a name, only an id."""
    lines = []
    for m in u["mentions"][:_MENTIONS_SHOWN]:
        rel = f" — {m['relationship']} →" if m["relationship"] else " →"
        page = f" (p. {m['page']})" if m.get("page") else ""
        lines.append(f"{m['by']}{rel} {u['name']}{page}")
    if len(u["mentions"]) > _MENTIONS_SHOWN:
        lines.append(f"and {len(u['mentions']) - _MENTIONS_SHOWN} more")
    if not u["named"]:
        lines.append(f"Recorded only as the id “{u['id']}”: the AI model gave no name or entity "
                     "for it. Read the document to see who or what it refers to.")
    return lines


def _cited(shas: list[str], docs: dict) -> list[dict]:
    """The documents behind a lead, as Review's "Cited in" links."""
    return [{"sha": sha, "filename": (docs.get(sha) or {}).get("filename") or sha[:12],
             "note": (docs.get(sha) or {}).get("document_note")} for sha in shas]


def _gap_items(found: dict, docs: dict) -> list[dict]:
    """Named-but-never-profiled and mentioned-often-but-unconnected entities (D399). Their ids are
    the `lead:` ids they always had."""
    out = []
    for u in found["unprofiled"]:
        item = _item("gaps", u["rid"], f"{u['name']} — named but never profiled",
                     _unprofiled_detail(u), None)
        item["cited"] = _cited(u["docs"], docs)
        item.update(entity=u["id"], related=list(u.get("by_ids") or []), doc_count=u["doc_count"])
        out.append(item)
    for i in found["isolated"]:
        item = _item("gaps", i["rid"], f"{i['name']} — mentioned often but unconnected",
                     [f"Appears in {i['doc_count']} documents with no relationships"],
                     i.get("note_path"))
        item.update(entity=i["id"], doc_count=i["doc_count"])
        out.append(item)
    return out


def _lead_items(found: dict) -> list[dict]:
    """Inferred relationships to verify: the leads that still need the reporter's judgement."""
    out = []
    for i in found["inferred"]:
        item = _item("leads", i["rid"], f"{i['name']} — inferred relationships to verify",
                     list(i["claims"]), i["note_path"])
        item.update(entity=i["id"], doc_count=i.get("doc_count") or 0)
        out.append(item)
    return out


def _alerts(vault: Path, resolved: frozenset[str]) -> list[dict]:
    """Watchlist hits from every `alerts-*.md`, newest file first, one item per id."""
    d = vault / "briefings"
    files = sorted(d.glob("alerts-*.md"), key=lambda p: p.name, reverse=True) if d.is_dir() else []
    seen: dict[str, dict] = {}
    for path in files:
        term, current = None, None
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if m := _ALERT_TERM.match(line):
                term, current = m.group("term"), None
            elif m := _ALERT_LINE.match(line):
                rid = m.group("rid").strip()
                current = None
                if rid in resolved or rid in seen:
                    continue
                link = WIKILINK.match(m.group("link"))
                note = link.group("target") if link else None
                name = (link.group("text") or link.group("target")) if link else m.group("link")
                title = f"`{term}` in {name}" if term else name
                current = seen[rid] = _item("alerts", rid, title, [], note)
                current["term"] = term
                current["document"] = name
                known = _KNOWN_ENTITY.search(m.group("rest") or "")
                current["entity"] = known.group("id") if known else None
                current["doc_count"] = 1
            elif current is not None and line.startswith("  - "):
                current["detail"].append(line[4:])
            elif not line.strip():
                current = None
    return list(seen.values())


def duplicates(vault: Path, resolved: frozenset[str], include_background: bool = False) -> list[dict]:
    from watchdog.pipeline import background
    marked = frozenset() if include_background else background.shas(vault)
    docs = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    roots = copy_roots(docs, duplicate_verdicts(vault))
    out = []
    for sha, d in sorted(docs.items(), key=lambda kv: kv[1].get("filename") or ""):
        match = d.get("near_duplicate_of")
        rid = resolutions.duplicate_id(sha)
        if not match or rid in resolved or sha in marked:
            continue
        link = WIKILINK.match(match)
        other = (link.group("text") or link.group("target")) if link else match
        out.append(_item("duplicates", rid, d.get("filename") or sha[:12],
                         [f"Closely matches {other} — confirm whether they are the same document"],
                         d.get("document_note")))
        root = roots.get(sha)
        if root:    # near copies of one document, answered together (D494)
            out[-1]["copy_of"] = {"sha": root, "title": docs[root].get("title") or docs[root].get("filename") or root[:12]}
    return out


def same_entities(vault: Path, resolved: frozenset[str], include_background: bool = False) -> list[dict]:
    """"Possible same" pairs the merge log holds open (D279), each with both sides' evidence."""
    from watchdog.pipeline import merge_log, verification
    entities = _read_json_or(vault / ".watchdog" / "registry" / "entities.json", {})
    marks = None
    out = []
    for c in merge_log.open_candidates(vault, entities=entities, resolved=resolved,
                                       include_background=include_background):
        if marks is None:
            marks = verification.marks(vault)
        # Each side's facts were recorded with the pair; a fact the reporter disputes is labelled.
        c = {**c, **{k: {**c[k], "facts": [
            {**f, "disputed": (verification.attach(marks.get(f.get("id")), f) or {}).get("status") == "disputed"}
            for f in c[k].get("facts") or [] if isinstance(f, dict)]} for k in ("a", "b")}}
        a, b = c["a"], c["b"]
        word = _SAME_WORD.get(a.get("type"), "entity")
        detail = [c.get("reason") or ""]
        if c.get("model_declined"):
            detail.append("The AI model compared their facts and was not confident they are the same.")
        item = _item("merges", c["id"], f"{a['name']} and {b['name']} — possible same {word}",
                     [d for d in detail if d], (entities.get(a["id"]) or {}).get("note_path"))
        item["pair"] = {
            "tier": c.get("tier"), "rule": c.get("rule"), "model_declined": bool(c.get("model_declined")),
            "evidence": c.get("evidence") or {},
            "a": {**a, "note": (entities.get(a["id"]) or {}).get("note_path"),
                  "doc_count": len((entities.get(a["id"]) or {}).get("appears_in") or [])},
            "b": {**b, "note": (entities.get(b["id"]) or {}).get("note_path"),
                  "doc_count": len((entities.get(b["id"]) or {}).get("appears_in") or [])},
        }
        out.append(item)
    return out


_MIXED_FACTS = 4


def mixed_records(vault: Path, resolved: frozenset[str], include_background: bool = False) -> list[dict]:
    """Records whose own summary was written with the warning that some of the facts seem to be
    about someone else (D494): a merge to check. A summary out of date since a merge or an undo
    says nothing about the record as it now is, so its warning is left out."""
    from watchdog.pipeline import background, citations, hidden, verification
    entities = _read_json_or(vault / ".watchdog" / "registry" / "entities.json", {})
    marked = frozenset() if include_background else background.shas(vault)
    out_of_sight = hidden.hidden_ids(vault)
    out, facts = [], None
    for eid, rec in sorted(entities.items(), key=lambda kv: str((kv[1] or {}).get("name") or "")):
        if eid in out_of_sight or not isinstance(rec, dict):
            continue
        syn = rec.get("synthesis") if isinstance(rec.get("synthesis"), dict) else {}
        why, rid = syn.get("mixed"), resolutions.mixed_id(eid)
        if not isinstance(why, str) or not why.strip() or syn.get("stale") or rid in resolved:
            continue
        docs = rec.get("appears_in") or []
        if background.rests_on_background(docs, marked):
            continue
        if facts is None:
            facts = verification.all_facts(vault)
        ids = [(syn.get("fact_refs") or {}).get(r) for r in citations.short_refs_in(why)]
        named = [facts[i] for i in dict.fromkeys(ids) if i in facts]
        item = _item("merges", rid, f"{rec.get('name') or eid} — may be more than one {_SAME_WORD.get(rec.get('type'), 'entity')}",
                     [citations.strip_short(why)] + [
                         f"{f['fact']} ({f['title']}{', p. ' + str(f['page']) if f.get('page') else ''})"
                         for f in named[:_MIXED_FACTS]],
                     rec.get("note_path"))
        item.update(entity=eid, doc_count=len(docs))
        out.append(item)
    return out


def open_items(vault: Path, kinds=KINDS, include_background: bool = False) -> list[dict]:
    """Every unresolved item of the given kinds, in `KINDS` order. One that rests only on
    documents kept as background is left out unless `include_background` (D488); a watchlist alert
    never is."""
    resolved = resolutions.resolved_ids(vault)
    found = _leads.scan(vault, include_background) if {"contradictions", "leads", "gaps"} & set(kinds) else None
    out: list[dict] = []
    for kind in KINDS:
        if kind not in kinds:
            continue
        if kind == "contradictions":
            out += contradictions(found)
        elif kind == "leads":
            out += _lead_items(found)
        elif kind == "gaps":
            out += _gap_items(found, _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {}))
        elif kind == "alerts":
            out += _alerts(vault, resolved)
        elif kind == "merges":
            out += mixed_records(vault, resolved, include_background)
            out += same_entities(vault, resolved, include_background)
        else:
            out += duplicates(vault, resolved, include_background)
    return out


# A possible duplicate's two outcomes (D328), recorded as the label of its resolution. "These are
# copies" keeps the document flagged as a copy; "Different documents" clears the flag in the app.
# Neither changes the registry, so bringing the item back restores the flag. A duplicate handled
# before D328 (label "review") reads as copies, which is what marking it handled meant then.
COPIES, DIFFERENT = "copies", "different"
LABELS = ("review", COPIES, DIFFERENT)


def duplicate_verdicts(vault: Path) -> dict[str, str]:
    """`{sha256[:12]: "copies" | "different"}` for every handled possible duplicate."""
    out = {}
    for rid, meta in resolutions.load(vault).get("resolved", {}).items():
        if rid.startswith("duplicate:"):
            label = meta.get("label") if isinstance(meta, dict) else None
            out[rid.split(":", 1)[1]] = DIFFERENT if label == DIFFERENT else COPIES
    return out


def copy_roots(docs: dict, verdicts: dict[str, str]) -> dict[str, str]:
    """`{sha: the earliest document it is a near copy of}` for every document pre-processing matched
    to an earlier one (D494), following a copy of a copy to the first. A match the reporter called
    different documents (D328) joins nothing, and neither does one whose document is gone. Only
    `near_duplicate_of` is read, so nothing is stored."""
    by_note = {rec["document_note"].removesuffix(".md"): sha for sha, rec in docs.items()
               if isinstance(rec, dict) and isinstance(rec.get("document_note"), str)}
    by_name: dict[str, list[str]] = {}
    for sha, rec in docs.items():
        if isinstance(rec, dict) and rec.get("filename"):
            by_name.setdefault(rec["filename"], []).append(sha)

    def parent(sha: str) -> str | None:
        link = docs[sha].get("near_duplicate_of")
        if not link or verdicts.get(sha[:12]) == DIFFERENT:
            return None
        linked = WIKILINK.match(link)
        if linked:
            found = by_note.get(linked.group("target").removesuffix(".md"))
        else:       # matched inside its own batch, before the other had a note: only its name is known
            named = [s for s in by_name.get(link, []) if s != sha]
            found = named[0] if len(named) == 1 else None
        return found if found != sha else None

    out = {}
    for sha, rec in docs.items():
        if not isinstance(rec, dict):
            continue
        root, seen = sha, [sha]
        while (up := parent(root)) and up not in seen:
            seen.append(up)
            root = up
        if up:      # two documents that name each other: the first by hash stands for both
            root = min(seen[seen.index(up):])
        if root != sha:
            out[sha] = root
    return out


def count_open_duplicates(vault: Path) -> int:
    return len(duplicates(vault, resolutions.resolved_ids(vault)))


def count_open_same_entities(vault: Path, resolved: frozenset[str] | None = None) -> int:
    """The Merges tab's count: possible-same pairs, and records that may mix two entities."""
    from watchdog.pipeline import merge_log
    if resolved is None:
        resolved = resolutions.resolved_ids(vault)
    return len(merge_log.open_candidates(vault, resolved=resolved)) + len(mixed_records(vault, resolved))

