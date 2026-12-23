"""The look-ups behind an Ask Claude session's reading tools (D415): naming documents and entities
the way a session writes them, filtering documents for `search`, the `facts` look-up, one page's
source text (`read_page`), and checking an excerpt the session shows the reporter
(`show_excerpt`). Nothing here writes; `session_tools.SessionTools` wraps each in a tool.
"""

from __future__ import annotations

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


def _date_ok(date: str | None, date_from: str | None, date_to: str | None) -> bool:
    """Whether a YYYY, YYYY-MM or YYYY-MM-DD date falls in the range, compared on the parts both
    give (a document dated 2024 is in a range from 2024-06)."""
    d = str(date or "").strip()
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
        undated = sum(1 for d in dated.values() if not d)
        keep = {s for s, d in dated.items() if _date_ok(d, date_from, date_to)}
        if undated:
            note = (f"{undated} document(s) have no date of their own, so a date filter leaves them "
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
    rows.sort(key=lambda f: (str(f.get("date") or f.get("doc_date") or "9999"), f.get("title") or "",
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
