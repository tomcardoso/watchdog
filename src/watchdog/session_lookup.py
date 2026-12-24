"""The look-ups behind an Ask Claude session's reading tools (D415): naming documents and entities
the way a session writes them, filtering documents for `search`, the `facts` look-up, one page's
source text (`read_page`), and checking an excerpt the session shows the reporter
(`show_excerpt`). Nothing here writes; `session_tools.SessionTools` wraps each in a tool.
"""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path

from watchdog.pipeline.json_io import _read_json_or


class LookupError_(ValueError):
    """A name or filter that matches nothing, reported to Claude as the tool's error."""


# Characters of page text and of facts one `read_page` call returns (together within the reply limit
# `session_tools.SEARCH_MAX_CHARS` is sized for), and how many pages it may cover.
PAGE_CHARS = 34_000
PAGE_FACTS_CHARS = 14_000
PAGES_PER_CALL = 5
# Facts one `facts` call lists at most, and the ceiling on its reply.
FACTS_MAX = 200
FACTS_DEFAULT = 60
FACTS_REPLY_CHARS = 50_000

# The same figure rule as the keyword index (`embed._GROUPED_NUMBER_RE`): thousands separated by a
# comma, a no-break space or a thin space, never a plain space, which in a table parts two numbers.
_GROUPED = re.compile(r"(?<![\d.,])\d{1,3}(?:[,\u00a0\u202f]\d{3})+(?!\d)")


def fold(text: str) -> str:
    """Text as a look-up compares it: lower case, white space collapsed, and a figure's thousands
    separators dropped, so "41306825" finds "$41,306,825" (or the figure written with no-break spaces)."""
    text = _GROUPED.sub(lambda m: re.sub(r"\D", "", m.group(0)), text or "")
    return " ".join(text.lower().split())


def _stem(rec: dict) -> str:
    return str(rec.get("document_note") or "").rsplit("/", 1)[-1]


def _names(sha: str, rec: dict) -> list[str]:
    return [n for n in (rec.get("filename"), rec.get("title"), _stem(rec), rec.get("document_note"), sha)
            if isinstance(n, str) and n]


def documents(vault: Path) -> dict[str, dict]:
    reg = _read_json_or(vault / ".watchdog" / "registry" / "documents.json", {})
    return {sha: rec for sha, rec in reg.items() if isinstance(rec, dict)}


def _strip_doc(name: str) -> str:
    name = name.strip()
    m = re.fullmatch(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]", name)   # a pasted wikilink
    name = m.group(1) if m else name
    return name[:-3] if name.lower().endswith(".md") else name


def match_document(docs: dict[str, dict], name: str) -> list[str]:
    """The shas `name` names: an exact file name, title, note or sha (prefix of 8 or more) first,
    else every document whose names contain it."""
    want = _strip_doc(str(name or "")).casefold()
    if not want:
        return []
    exact = [sha for sha, rec in docs.items()
             if any(n.casefold() == want for n in _names(sha, rec)) or (len(want) >= 8 and sha.startswith(want))]
    if exact:
        return exact
    return [sha for sha, rec in docs.items() if any(want in n.casefold() for n in _names(sha, rec))]


def one_document(docs: dict[str, dict], name: str) -> str:
    shas = match_document(docs, name)
    if len(shas) == 1:
        return shas[0]
    if not shas:
        raise LookupError_(f"No document matches {name!r}. Name it by its file name, title or "
                           "document note, as search results and fact citations give them.")
    names = sorted(docs[s].get("title") or docs[s].get("filename") or s for s in shas)
    raise LookupError_(f"{name!r} matches {len(shas)} documents; name one: " + "; ".join(names[:12]))


def _placed(date) -> str:
    from watchdog.pipeline.dates import placed
    return placed(str(date or ""))


def _date_ok(date: str | None, date_from: str | None, date_to: str | None) -> bool:
    """Whether a date falls in the range, compared on the parts both give (a document dated 2024 is
    in a range from 2024-06). A document's date stored as printed is placed first (D472)."""
    d = _placed(date)
    if not re.match(r"^\d{4}", d):
        return False
    for bound, ok in ((date_from, lambda a, b: a >= b), (date_to, lambda a, b: a <= b)):
        b = str(bound or "").strip()
        if b:
            n = min(len(d), len(b))
            if not ok(d[:n], b[:n]):
                return False
    return True


def filter_documents(vault: Path, names: list[str] | None = None, document_type: str | None = None,
                     date_from: str | None = None, date_to: str | None = None,
                     index=None) -> tuple[dict[str, dict] | None, str | None]:
    """The documents a search or look-up is limited to, sha → registry record, and a note on any
    left out for having no date; None when no filter was given."""
    if not (names or document_type or date_from or date_to):
        return None, None
    docs = documents(vault)
    keep = set(docs)
    if names:
        named: set[str] = set()
        for n in names:
            hit = match_document(docs, n)
            if not hit:
                raise LookupError_(f"No document matches {n!r}. Name it by its file name, title or "
                                   "document note.")
            named.update(hit)
        keep &= named
    if document_type:
        want = document_type.casefold().strip()
        keep = {s for s in keep if want in str(docs[s].get("document_type") or "").casefold()}
    note = None
    if date_from or date_to:
        if index is None:
            from watchdog.pipeline.entity_facts import FactIndex
            index = FactIndex(vault)
        dated = {s: (index.document(s) or {}).get("date") or docs[s].get("date_of_document") for s in keep}
        undated = sum(1 for d in dated.values() if not _placed(d))
        keep = {s for s, d in dated.items() if _date_ok(d, date_from, date_to)}
        if undated:
            note = (f"{undated} document(s) have no date Watchdog can place, so a date filter leaves them "
                    "out; search without dates to include them.")
    if not keep:
        raise LookupError_("No document matches those filters.")
    return {s: docs[s] for s in keep}, note


def entity(vault: Path, name: str) -> str:
    """The id of the entity `name` names: its id, or its name or an alias exactly, else the one
    entity whose name contains it."""
    ents = _read_json_or(vault / ".watchdog" / "registry" / "entities.json", {})
    want = str(name or "").strip().casefold()
    if not want:
        raise LookupError_("Give an entity's id or name.")
    if want in ents:
        return want
    names = {eid: [e.get("name") or "", *(e.get("aliases") or [])]
             for eid, e in ents.items() if isinstance(e, dict)}
    exact = [eid for eid, ns in names.items() if any(isinstance(n, str) and n.casefold() == want for n in ns)]
    hits = exact or [eid for eid, ns in names.items() if any(isinstance(n, str) and want in n.casefold() for n in ns)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise LookupError_(f"No entity matches {name!r}.")
    raise LookupError_(f"{name!r} matches {len(hits)} entities; give one id: " +
                       "; ".join(f"{eid} ({ents[eid].get('name')})" for eid in sorted(hits)[:12]))


# Rows one `find_entities` or `find_documents` call lists by default, at most, and in characters.
ROWS_DEFAULT = 100
ROWS_MAX = 300
ROWS_REPLY_CHARS = 45_000
# How long an entity must go unmentioned by any document's date before `find_entities` reports it.
GAP_YEARS = 3


def _pages(rows: list, start: int | None, limit: int | None, what: str) -> dict:
    """The rows from `start`, as many as `limit` and one reply hold, and where to go on (D464)."""
    start = max(0, int(start or 0))
    if start and start >= len(rows):
        raise LookupError_(f"Only {len(rows)} {what} match; `start` is past the last.")
    n = max(1, min(int(limit or ROWS_DEFAULT), ROWS_MAX))
    out, size = [], 0
    for row in rows[start:start + n]:
        size += len(json.dumps(row, ensure_ascii=False, indent=1)) + 20
        if out and size > ROWS_REPLY_CHARS:
            break
        out.append(row)
    result = {"matched": len(rows), "shown": len(out), what: out}
    if start + len(out) < len(rows):
        result["next_start"] = start + len(out)
    return result


# `find_documents`: a listing of more documents than this cuts each summary to `SUMMARY_CHARS`.
SUMMARY_ROWS = 12
SUMMARY_CHARS = 400


def local_day(stamp) -> str | None:
    """The day, on this computer, of a UTC time as the records keep it."""
    try:
        when = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (when.astimezone() if when.tzinfo else when).date().isoformat()


def briefing_documents(vault: Path, name: str) -> set[str]:
    """The documents the batch behind a run briefing added (D507): the ones its page lists, or, when
    it lists none or not all, those added since the briefing before it."""
    from watchdog.overview import run_briefings
    stem = Path(str(name).strip().removesuffix(".md")).name
    runs = run_briefings(vault)
    at = next((i for i, p in enumerate(runs) if p.stem == stem), None)
    if at is None:
        raise LookupError_(f"There is no briefing {name}. Name one as `briefings/<date and time>`.")
    docs = documents(vault)
    by_note = {str(r.get("document_note")): sha for sha, r in docs.items() if r.get("document_note")}
    _, _, listed = runs[at].read_text(encoding="utf-8").partition("\n## Documents added\n")
    listed = listed.partition("\n## ")[0]
    heads = re.findall(r"^> \[!summary\]- \[\[([^|\]]+)", listed, flags=re.M)
    found = {by_note[n] for n in heads if n in by_note}
    if found and not re.search(r"^And \d+ more", listed, flags=re.M):
        return found

    def written(p: Path) -> datetime.datetime:
        return datetime.datetime.strptime(p.stem[:16], "%Y-%m-%d-%H-%M").astimezone()
    until = written(runs[at]) + datetime.timedelta(minutes=1)
    since = written(runs[at + 1]) if at + 1 < len(runs) else None
    for sha, r in docs.items():
        try:
            when = datetime.datetime.fromisoformat(str(r.get("ingested_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if when.tzinfo and when <= until and (since is None or when > since):
            found.add(sha)
    return found


def _name_hit(want: str, names: list) -> bool:
    return any(isinstance(n, str) and want in fold(n) for n in names)


def _quiet_gap(dates: list[str]) -> dict | None:
    """The longest stretch of `GAP_YEARS` or more between two of an entity's documents, by year and
    month as far as each date gives them."""
    def months(d: str) -> int:
        return int(d[:4]) * 12 + (int(d[5:7]) - 1 if re.match(r"^\d{4}-\d{2}", d) else 0)
    best = None
    for a, b in zip(dates, dates[1:]):
        span = months(b) - months(a)
        if span >= GAP_YEARS * 12 and (best is None or span > best[0]):
            best = (span, a, b)
    return {"from": best[1], "to": best[2], "years": round(best[0] / 12, 1)} if best else None


def find_entities(vault: Path, name: str | None = None, entity_type: str | None = None,
                  relationship: str | None = None, min_documents: int | None = None,
                  quiet: bool = False, start: int | None = None, limit: int | None = None) -> dict:
    """The investigation's entities matching every filter, most documents first: id, name, type,
    note, how many documents name it and the first and last of those documents' own dates. Entities
    the reporter removed are left out, as in the app (D326). `quiet` keeps those with a gap of
    `GAP_YEARS` between two documents, longest first."""
    from watchdog.pipeline import hidden
    from watchdog.pipeline.entity_facts import FactIndex
    index = FactIndex(vault)
    removed = hidden.hidden_ids(vault)
    want, rel = fold(name or ""), fold(relationship or "")
    kind = str(entity_type or "").strip().casefold()
    doc_dates = {sha: d for sha in documents(vault)
                 if re.match(r"^\d{4}", d := str((index.document(sha) or {}).get("date") or ""))}
    rows, left_out = [], 0
    for eid, e in index.entities.items():
        if not isinstance(e, dict):
            continue
        aliases = [a for a in e.get("aliases") or [] if isinstance(a, str)]
        if want and not _name_hit(want, [eid, e.get("name"), *aliases]):
            continue
        if kind and str(e.get("type") or "").casefold() != kind:
            continue
        roles = [r for r in e.get("roles") or [] if isinstance(r, dict)]
        hits = [r for r in roles if not r.get("is_reverse") and rel in fold(r.get("relationship") or "")] if rel else []
        if rel and not hits:
            continue
        shas = e.get("appears_in") or []
        if min_documents and len(shas) < int(min_documents):
            continue
        dates = sorted(doc_dates[s] for s in shas if s in doc_dates)
        gap = _quiet_gap(dates)
        if quiet and not gap:
            continue
        if eid in removed:
            left_out += 1
            continue
        row = {"id": eid, "name": e.get("name"), "type": e.get("type"), "note": e.get("note_path"),
               "documents": len(shas), "relationships": len(roles)}
        if aliases:
            row["aliases"] = aliases[:5] + ([f"and {len(aliases) - 5} more"] if len(aliases) > 5 else [])
        if dates:
            row["first_document"], row["last_document"] = dates[0], dates[-1]
        if gap:
            row["quiet"] = gap
        if rel:
            row["matching_relationships"] = [
                {"relationship": r.get("relationship"), "with": r.get("target_name") or r.get("target_id"),
                 "with_id": r.get("target_id")} for r in hits[:20]]
            if len(hits) > 20:
                row["matching_relationships_more"] = len(hits) - 20
        rows.append(row)
    rows.sort(key=lambda r: (-r["quiet"]["years"] if quiet else 0, -r["documents"], str(r["name"]).casefold()))
    out = _pages(rows, start, limit, "entities")
    if left_out:
        out["removed"] = f"{left_out} matching entities the reporter removed from the investigation are left out."
    return out


# With no more documents than this in the answer, each comes with its reading notes.
_NOTES_ROWS = 10


def find_documents(vault: Path, name: str | None = None, document_type: str | None = None,
                   date_from: str | None = None, date_to: str | None = None, entity_name: str | None = None,
                   without_entities: bool = False, start: int | None = None, limit: int | None = None,
                   added_from: str | None = None, added_to: str | None = None, briefing: str | None = None) -> dict:
    """The investigation's documents matching every filter, oldest first by their own date (undated
    last), or by when they were added when that is what is asked for: title, file name, type, date,
    when it was added, pages, note, how many entities each names, and its summary (D507)."""
    from watchdog.pipeline.entity_facts import FactIndex
    index = FactIndex(vault)
    want = fold(name or "")
    kind = str(document_type or "").strip().casefold()
    about = set((index.entities.get(entity(vault, entity_name)) or {}).get("appears_in") or []) if entity_name else None
    batch = briefing_documents(vault, briefing) if briefing else None
    rows, undated, shas = [], 0, {}
    for sha, rec in documents(vault).items():
        if batch is not None and sha not in batch:
            continue
        added = local_day(rec.get("ingested_at"))
        if (added_from or added_to) and not (added and _date_ok(added, added_from, added_to)):
            continue
        if want and not _name_hit(want, _names(sha, rec)):
            continue
        if kind and kind not in str(rec.get("document_type") or "").casefold():
            continue
        if about is not None and sha not in about:
            continue
        found = rec.get("entities_extracted") or []
        if without_entities and found:
            continue
        date = (index.document(sha) or {}).get("date") or None
        if date_from or date_to:
            if not date:
                undated += 1
                continue
            if not _date_ok(date, date_from, date_to):
                continue
        rows.append({"title": rec.get("title"), "filename": rec.get("filename"), "type": rec.get("document_type"),
                     "date": date, "added": added, "pages": rec.get("page_count"),
                     "note": rec.get("document_note"), "entities": len(found),
                     "summary": " ".join(((index.document(sha) or {}).get("summary") or "").split()) or None})
        shas[id(rows[-1])] = sha
    by_added = bool(added_from or added_to)
    rows.sort(key=lambda r: (str((r["added"] if by_added else r["date"]) or "9999"), str(r["title"] or r["filename"]).casefold()))
    if len(rows) > SUMMARY_ROWS:
        for r in rows:
            if r["summary"] and len(r["summary"]) > SUMMARY_CHARS:
                r["summary"] = r["summary"][:SUMMARY_CHARS].rstrip() + "…"
    if len(rows) <= _NOTES_ROWS:
        # What the model that read each one noted to follow up (D517): leads, not facts.
        from watchdog.pipeline.worth import reading_notes
        for r in rows:
            if text := reading_notes(vault, shas[id(r)]):
                r["reading_notes"] = text
    out = _pages(rows, start, limit, "documents")
    if undated:
        out["undated"] = f"{undated} matching document(s) have no date of their own, so the date range leaves them out."
    return out


def _term_re(term: str) -> re.Pattern:
    """A folded word or phrase as it must appear in a folded fact. A figure matches whole: "5000" is
    not in 4125000 or 5000.75, but is in 5000.00."""
    before = r"(?<!\d)(?<!\d\.)" if term[0].isdigit() else ""
    after = r"(?!\d)(?!\.(?!0+(?!\d))\d)" if term[-1].isdigit() else ""
    return re.compile(before + re.escape(term) + after)


def facts(vault: Path, entity_name: str | None = None, contains: str | None = None,
          names: list[str] | None = None, document_type: str | None = None,
          date_from: str | None = None, date_to: str | None = None,
          limit: int | None = None, page: int | None = None, start: int | None = None) -> dict:
    """Facts matching every filter given, oldest first, each with its citation link, from the
    `start`th match (0 first). `page` is a page of the one document named. `contains`
    is words or a figure the fact's text must hold (every word; a quoted phrase as written); the
    date range applies to the fact's date, else its document's."""
    from watchdog.pipeline import citations
    from watchdog.pipeline.entity_facts import FactIndex
    if not (entity_name or contains or names or document_type or date_from or date_to):
        raise LookupError_("Give at least one filter: an entity, words the fact contains, documents, "
                           "a document type or dates.")
    index = FactIndex(vault)
    docs = documents(vault)
    eid = entity(vault, entity_name) if entity_name else None
    allowed, _ = filter_documents(vault, names, document_type, None, None, index=index)
    if page is not None and (not names or len(allowed or {}) != 1):
        raise LookupError_("`page` needs `documents` to name exactly one document.")
    if eid:
        rows = index.facts_for(eid)
    else:
        rows = [f for sha in (allowed or docs) for f in index.document_facts(sha)]
    if allowed is not None:
        rows = [f for f in rows if f.get("sha") in allowed]
    if contains:
        phrases = [fold(p) for p in re.findall(r'"([^"]+)"', contains)]
        words = [fold(w) for w in re.sub(r'"[^"]*"', " ", contains).split()]
        terms = [_term_re(t) for t in phrases + words if t]
        rows = [f for f in rows if all(t.search(fold(f.get("fact") or "")) for t in terms)]
    if page is not None:
        rows = [f for f in rows if page in (f.get("page"), f.get("passage_page"))]
    undated = 0
    if date_from or date_to:
        undated = sum(1 for f in rows if not (f.get("date") or f.get("doc_date")))
        rows = [f for f in rows if _date_ok(f.get("date") or f.get("doc_date"), date_from, date_to)]
    rows.sort(key=lambda f: (_placed(f.get("date") or f.get("doc_date")) or "9999", f.get("title") or "",
                             f.get("index") or 0))
    names_of = {k: (v.get("name") if isinstance(v, dict) else None) for k, v in index.entities.items()}
    n = max(1, min(int(limit or FACTS_DEFAULT), FACTS_MAX))
    start = max(0, int(start or 0))
    if start and start >= len(rows):
        raise LookupError_(f"Only {len(rows)} fact(s) match; `start` is past the last.")
    out, size = [], 0
    for f in rows[start:start + n]:
        item = {"id": f["id"], "cite": citations.link(f) if f.get("note") else None, "fact": f.get("fact"),
                "date": f.get("date") or None, "page": f.get("page"),
                "document": f.get("title"), "document_type": (docs.get(f.get("sha")) or {}).get("document_type"),
                "document_date": f.get("doc_date"),
                "entities": [names_of.get(e) or e for e in f.get("entities") or []],
                "mark": (f.get("mark") or {}).get("status"), "basis": f.get("basis")}
        if warned := [w for w in citations.warnings(f) if w not in (citations.INFERRED, citations.DISPUTED)]:
            item["warnings"] = warned
        size += len(str(item))
        if out and size > FACTS_REPLY_CHARS:
            break
        out.append(item)
    result = {"matched": len(rows), "shown": len(out), "facts": out}
    if eid:
        result["entity"] = {"id": eid, "name": names_of.get(eid)}
    if undated:
        result["undated"] = (f"{undated} more fact(s) match the other filters but have no date, and "
                             "neither does their document, so the date range leaves them out. Look them "
                             "up without dates.")
    if start + len(out) < len(rows):
        result["next_start"] = start + len(out)
        result["more"] = (f"{len(rows) - start - len(out)} more fact(s) match. Call again with `start` "
                          f"{start + len(out)}, or narrow the filters.")
    return result


def page_text(vault: Path, sha: str, first: int, last: int) -> list[dict]:
    """The source text of pages `first` to `last` of a document, as processing read it, from the
    exact-match index (one row per page)."""
    from watchdog.pipeline import fulltext
    if not fulltext._db_path(vault).exists():
        return []
    with fulltext._connection(vault) as conn:
        rows = conn.execute("SELECT page, text FROM fulltext WHERE kind = 'corpus' AND key = ? "
                            "AND page BETWEEN ? AND ? ORDER BY page", (sha, first, last)).fetchall()
    return [{"page": r[0], "text": r[1]} for r in rows]


def next_text_page(vault: Path, sha: str, after: int) -> int | None:
    """The first page past `after` that has text, or None."""
    from watchdog.pipeline import fulltext
    if not fulltext._db_path(vault).exists():
        return None
    with fulltext._connection(vault) as conn:
        row = conn.execute("SELECT min(page) FROM fulltext WHERE kind = 'corpus' AND key = ? AND page > ?",
                           (sha, after)).fetchone()
    return row[0] if row else None


def page_count(vault: Path, sha: str, rec: dict) -> int | None:
    if isinstance(rec.get("page_count"), int):
        return rec["page_count"]
    from watchdog.pipeline import fulltext
    with fulltext._connection(vault) as conn:
        row = conn.execute("SELECT max(page) FROM fulltext WHERE kind = 'corpus' AND key = ?", (sha,)).fetchone()
    return row[0] if row and row[0] else None


def quote_on_page(text: str, quote: str) -> bool:
    """Whether `quote` is on the page, ignoring case, white space, dashes and quotation marks, as
    the app's find box matches (gui/src/renderer/src/lib/findText.ts)."""
    def f(s: str) -> str:
        import unicodedata
        s = unicodedata.normalize("NFKD", s or "").lower()
        s = "".join(c for c in s if not unicodedata.combining(c))
        s = re.sub(r"[\s\-­‐-―−]+", "", s)
        s = re.sub(r"[‘’‚‛′`´ʼ]", "'", s)
        return re.sub(r"[“”„‟″«»]", '"', s)
    q = f(quote)
    return bool(q) and q in f(text)


def page_reading(vault: Path, sha: str, rec: dict) -> dict[int, str]:
    """How processing read each page that wasn't read from the file's own text layer: `OCR`
    (a full-page OCR pass, whose saved line positions mark it, D289), or `unreadable text` (the
    page's text is codes or symbols, D392). A page not listed was read from its text layer."""
    from watchdog.pipeline import text_positions
    out = {p: "OCR" for p in text_positions.available_pages(vault, sha)}
    unreadable = rec.get("unreadable_text") if isinstance(rec.get("unreadable_text"), dict) else {}
    for p in unreadable.get("pages") or []:
        if isinstance(p, int):
            out[p] = "unreadable text"
    return out


# A page nearly all table rows and far longer than its document's usual page is a table whose
# columns ran together: the padding that makes it long is what the lost structure left behind. On the
# benchmark corpus (209 pages) such pages are 13 and 15 times the median, and the longest sound
# table page is 2.2 times (#183).
_TABLE_LINES = 0.5
_TABLE_LENGTH = 2.5


def collapsed_tables(pages: list[dict]) -> set[int]:
    """Pure: the pages (`page_text` rows, a whole document) whose table lost its columns."""
    import statistics
    lengths = [len(p["text"]) for p in pages if (p["text"] or "").strip()]
    if len(lengths) < 3:
        return set()         # too few pages for a usual length
    usual = statistics.median(lengths)
    out = set()
    for p in pages:
        lines = [ln.lstrip() for ln in (p["text"] or "").split("\n") if ln.strip()]
        rows = sum(ln.startswith("|") for ln in lines)
        if lines and rows > _TABLE_LINES * len(lines) and len(p["text"]) > _TABLE_LENGTH * usual:
            out.add(p["page"])
    return out


def pages_to_view(vault: Path, sha: str, rec: dict, last: int) -> dict[int, str]:
    """The document's pages whose text lost something its image still shows, each with why (D491):
    unreadable text (D392), a table whose columns ran together, or a scan the OCR engine was unsure
    of (D474)."""
    ext = _read_json_or(vault / ".watchdog" / "extracted" / f"{sha}.json", {})
    unsure = (ext.get("document") or {}).get("ocr_unsure_pages") if isinstance(ext, dict) else None
    out = {p: "the OCR engine was unsure of much of this page" for p in unsure or [] if isinstance(p, int)}
    for p in collapsed_tables(page_text(vault, sha, 1, last)):
        out[p] = "the table's columns and rows ran together, so a figure may sit beside the wrong label"
    for p, how in page_reading(vault, sha, rec).items():
        if how == "unreadable text":
            out[p] = "the stored text is codes or symbols, not words"
    return out
