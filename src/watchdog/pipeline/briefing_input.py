"""What the briefing is given besides the new documents, and how a large batch is read (D505).

A briefing used to see its own batch and the titles of what was there before, so it could say what
the new documents contain but never what they change. This module gathers, with no model call:

* `known_before`: the facts already recorded about the people and companies the new documents name,
  the closest to what the new documents say first, each citable like a new one;
* `earlier_briefings`: what the last briefings said and left open;
* `conflict_flags`: each contradiction the run found with the claim on either side;
* `read_with_gaps`: which new documents had pages that could not be read well.

And for a batch too large for one call: `spread` picks facts from across a document rather than its
first pages, and `reading_groups` divides the documents, related ones together, so that each group
is read with all its facts before the briefing is written from the notes (`orchestrate`).

`gap_passages` finds the pages that might answer something a briefing says the documents leave out,
from the full text rather than the extracted facts, which miss some of what a document says.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from watchdog.pipeline import chunking, citations, entity_facts, passages
from watchdog.pipeline.json_io import _read_json_or

# Known-before facts: most of them in all, for one entity, and entities covered.
KNOWN_MAX = 80
KNOWN_PER_ENTITY = 8
KNOWN_ENTITIES = 15
KNOWN_CHARS = 24_000
# What makes an earlier fact worth recalling beside how close it is to the new documents (0 to 1).
_CITED, _VERIFIED, _DATED = 0.4, 0.4, 0.1

GAP_PASSAGES = 5            # pages of source text shown for each thing said to be missing
GAP_CHARS = 700             # of each
_CLUSTER_MAX = 600          # past this many documents, groups follow subject and date only


def fact_line(f: dict, ref: str, source: bool = False) -> str:
    """One fact as a model is shown it: its short ref, date, words, page and warnings, and with
    `source` the document it comes from and what kind of document that is."""
    from watchdog.pipeline.synthesis_bundle import _fact_line, fact_flags
    from watchdog.pipeline.write_vault import _defang
    if source:
        return _fact_line(f, ref, False)
    line = f"[{ref}] " + (f"({f['date']}) " if f.get("date") else "")
    line += _defang(f.get("fact") or "") + (f" (p. {f['page']})" if f.get("page") else "")
    flags = fact_flags(f)
    return line + (f" [{'; '.join(flags)}]" if flags else "")


# ── what was known before ────────────────────────────────────────────────────────────────────

def known_before(index: entity_facts.FactIndex, batch: set[str], hidden: frozenset[str] = frozenset(),
                 limit: int = KNOWN_CHARS) -> list[dict]:
    """The earlier facts that bear on this batch: ``[{"id", "name", "type", "documents", "facts"}]``,
    one entry for each entity the new documents share with earlier ones, the most involved first.
    An entity's facts are ranked by how much of their wording the new documents' facts about it
    use, then by whether a summary, briefing or the story so far cites them, and whether the
    reporter verified them. A fact is given once, under the first entity it belongs to."""
    new: dict[str, list[dict]] = {}
    for sha in batch:
        for f in index.document_facts(sha):
            for eid in f["entities"]:
                new.setdefault(eid, []).append(f)
    shared = []
    for eid, facts in new.items():
        rec = index.entities.get(eid) or {}
        before = [s for s in rec.get("appears_in") or [] if s not in batch and s in index.documents]
        if before and eid not in hidden:
            shared.append((eid, rec, facts, before))
    shared.sort(key=lambda t: (-len(t[2]), t[0]))
    if not shared:
        return []
    cited = citations.cited_blocks(index.vault, index.entities)
    out, seen, said_already, size, total = [], set(), set(), 0, 0
    for eid, rec, facts, before in shared[:KNOWN_ENTITIES]:
        earlier = [f for f in index.facts_for(eid, before) if f["id"] not in seen]
        names = {t for n in [rec.get("name"), *(rec.get("aliases") or [])] for t in passages.tokens(n or "")}
        said = {t for f in facts for t in passages.tokens(f.get("fact") or "")} - names
        words = {f["id"]: set(passages.tokens(f.get("fact") or "")) - names for f in earlier}
        df: dict[str, int] = {}
        for ws in words.values():
            for w in ws:
                df[w] = df.get(w, 0) + 1

        def score(f: dict) -> float:
            ws = words[f["id"]]
            weight = {w: math.log(1 + len(earlier) / df[w]) for w in ws}
            close = sum(v for w, v in weight.items() if w in said) / (sum(weight.values()) or 1)
            status = (f.get("mark") or {}).get("status")
            return (close + _CITED * (citations.block_id(f["id"]) in cited) + _VERIFIED * (status == "verified")
                    + _DATED * bool(f.get("date")))

        kept = []
        for f in sorted(earlier, key=score, reverse=True):
            cost = len(f.get("fact") or "") + 120
            if len(kept) >= KNOWN_PER_ENTITY or total >= KNOWN_MAX or size + cost > limit:
                break
            # Two copies of one document say the same thing twice.
            if (same := " ".join(passages.tokens(f.get("fact") or ""))) in said_already:
                continue
            said_already.add(same)
            kept.append(f)
            seen.add(f["id"])
            size += cost
            total += 1
        if kept:
            out.append({"id": eid, "name": rec.get("name") or eid, "type": rec.get("type"),
                        "documents": len(before), "facts": entity_facts.chronological(kept)})
    return out


def earlier_briefings(vault: Path, limit: int = 2) -> list[dict]:
    """The last briefings' headlines and what each said was still open, newest first."""
    from watchdog.overview import run_briefings
    out = []
    for p in run_briefings(Path(vault))[:limit]:
        side = _read_json_or(Path(vault) / ".watchdog" / "briefings" / f"{p.stem}.json", None)
        if not isinstance(side, dict) or not side.get("status"):
            continue
        row = {"date": p.stem[:10], "headline": side["status"]}
        if opened := [x for x in side.get("open") or [] if isinstance(x, str)]:
            row["left_open"] = opened
        out.append(row)
    return out


# ── contradictions with their claims ─────────────────────────────────────────────────────────

def conflict_facts(index: entity_facts.FactIndex, found: list[dict]) -> dict[tuple[str, str], dict]:
    """The stored fact behind each side of the run's contradictions that names one, by the side's
    note and block id."""
    out = {}
    for c in found:
        for side in c.get("sides") or []:
            if side.get("block") and (sha := index.sha_for_note(side.get("note") or "")):
                hit = next((f for f in index.document_facts(sha)
                            if citations.block_id(f["id"]) == side["block"]), None)
                if hit:
                    out[(side["note"], side["block"])] = hit
    return out


def conflict_flags(found: list[dict], facts: dict[tuple[str, str], dict], refs: dict[str, str]) -> list[dict]:
    """The run's contradictions as the briefing reads them: whom each is about, what is in conflict,
    and what each side says, with its document, page and, when it names a stored fact, its ref."""
    out = []
    for c in found:
        row = {"entity": c["entity_name"], "about": c["label"]}
        says = []
        for side in c.get("sides") or []:
            f = facts.get((side.get("note"), side.get("block")))
            where = side.get("title") or ""
            if side.get("page"):
                where += f", p. {side['page']}"
            says.append((f"[{refs[f['id']]}] " if f and f["id"] in refs else "") + f"{side.get('says')} ({where})")
        row["claims" if says else "sources"] = says or c.get("sources", [])
        out.append(row)
    return out


# ── how well the new documents were read ─────────────────────────────────────────────────────

def read_with_gaps(vault: Path, shas: list[str]) -> list[str]:
    """The new documents that had pages of codes or poor scans, or gave fewer facts than their
    length suggests: those whose facts may leave out something the page says."""
    out = []
    for sha in shas:
        art = _read_json_or(Path(vault) / ".watchdog" / "extracted" / f"{sha}.json", None)
        doc = art.get("document") if isinstance(art, dict) else None
        if isinstance(doc, dict) and any(doc.get(k) for k in ("unreadable_text", "ocr_unsure_pages", "thin_extraction")):
            out.append(sha)
    return out


# ── large batches ────────────────────────────────────────────────────────────────────────────

def spread(items: list, n: int) -> list:
    """`n` of `items` taken evenly from start to end, in order: a long document's facts run in
    page order, so its first few are only its first pages."""
    if n <= 0:
        return []
    if len(items) <= n:
        return list(items)
    if n == 1:
        return [items[0]]
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


def fit_row(row: dict, budget: int) -> tuple[dict, bool]:
    """A document's row cut to `budget` characters by thinning its facts evenly, and whether it was."""
    if chunking.json_size(row) <= budget:
        return row, False
    facts = row.get("key_facts") or []
    n = len(facts)
    while n > 1:
        n = int(n * 0.8)
        cut = {**row, "key_facts": spread(facts, n)}
        if chunking.json_size(cut) <= budget:
            return cut, True
    return {k: v for k, v in row.items() if k != "key_facts"}, True


def reading_groups(rows: list[dict], shas: list[str], index: entity_facts.FactIndex, budget: int) -> list[list[int]]:
    """The batch divided into groups of at most `budget` characters, as lists of positions in
    `rows`. Each group grows by the document that shares most with those already in it, a rare
    name counting for more, so that one lawsuit's filings are read together."""
    size = [chunking.json_size(r) for r in rows]
    # A document's links are looked up once: asked again for every pair, a large batch would crawl.
    named: list[set[str]] = [set() for _ in shas]
    at = {sha: i for i, sha in enumerate(shas)}
    weight: dict[str, float] = {}
    for eid, rec in index.entities.items():
        here = {at[s] for s in rec.get("appears_in") or [] if s in at}
        if len(here) > 1:
            weight[eid] = 1 / math.log(1 + len(here))
            for i in here:
                named[i].add(eid)

    def subject(i: int) -> tuple:
        rec = index.documents.get(shas[i]) or {}
        return (str(rec.get("morgue_path") or "").split("/")[1:2], str(rec.get("date_of_document") or ""), i)
    left = sorted(range(len(rows)), key=subject)
    groups = []
    while left:
        first = left.pop(0)
        group, used, pull = [first], size[first], {}
        joined = first
        while left:
            if len(rows) > _CLUSTER_MAX:
                pick = left[0]
            else:
                for i in left:
                    if both := named[joined] & named[i]:
                        pull[i] = pull.get(i, 0.0) + sum(weight[e] for e in both)
                fits = [i for i in left if used + size[i] <= budget]
                if not fits:
                    break
                pick = max(fits, key=lambda i: pull.get(i, 0.0))
            if used + size[pick] > budget:
                break
            left.remove(pick)
            group.append(pick)
            used += size[pick]
            joined = pick
        groups.append(sorted(group))
    return groups


# ── is it really missing? ────────────────────────────────────────────────────────────────────

_SPACE = re.compile(r"\s+")


def _window(text: str, words: set[str], width: int = GAP_CHARS) -> str:
    """The `width` characters of a page holding the most of `words`."""
    text = _SPACE.sub(" ", re.sub(r"<!--.*?-->", " ", text or "")).strip()
    if len(text) <= width:
        return text
    low = text.lower()
    at = sorted(m.start() for w in words for m in re.finditer(re.escape(w), low))
    best, start = -1, 0
    for p in at:
        lo = max(0, p - width // 5)
        held = len({w for w in words if low.find(w, lo, lo + width) >= 0})
        if held > best:
            best, start = held, lo
    return ("… " if start else "") + text[start:start + width].strip() + " …"


def gap_passages(vault: Path, statement: str, index: entity_facts.FactIndex, limit: int = GAP_PASSAGES) -> list[dict]:
    """The pages most likely to answer `statement`, from every document's full text by its telling
    words and, where the search model is installed, by meaning: ``[{"sha", "page", "text"}]``."""
    from watchdog.pipeline import embed, fulltext
    from watchdog.search import passage_document
    plain = citations.SHORT_RUN_RE.sub("", statement)
    words = {w.lower() for w in re.findall(r"[^\W_]{3,}", plain)} - passages._STOPWORDS
    found: list[dict] = []
    if words:
        for hit in fulltext.search(vault, " ".join(sorted(words)), limit=limit, kinds=["corpus"], any_word=True):
            if hit.get("page") is not None and hit["key"] in index.documents:
                found.append({"sha": hit["key"], "page": hit["page"], "text": _window(hit["text"], words)})
    if embed.embedder_available():
        find = passage_document(index.documents)
        meant = []
        for hit in embed.search(vault, plain, top_n=limit, scope="corpus"):
            sha = find(hit)
            if sha and hit.get("page") is not None:
                meant.append({"sha": sha, "page": hit["page"], "text": _window(hit.get("text") or "", words)})
        # The two searches take turns, so neither crowds the other out.
        found = [x for pair in zip(meant, found) for x in pair] + meant[len(found):] + found[len(meant):]
    out, seen = [], set()
    for p in found:
        if (p["sha"], p["page"]) not in seen:
            seen.add((p["sha"], p["page"]))
            out.append(p)
    return out[:limit]


def gap_prompt_items(items: list[dict], index: entity_facts.FactIndex) -> str:
    """Each statement with its lettered passages, as the gap check reads them."""
    blocks = []
    for n, it in enumerate(items, 1):
        lines = [f"{n}. {citations.strip_short(it['text'])}"]
        for k, p in enumerate(it["passages"]):
            rec = index.documents.get(p["sha"]) or {}
            title = rec.get("title") or rec.get("filename") or p["sha"][:12]
            lines.append(f"   {chr(97 + k)}) {json.dumps(title, ensure_ascii=False)}, page {p['page']}: "
                         f"{json.dumps(p['text'], ensure_ascii=False)}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def gap_answers(items: list[dict], answers, index: entity_facts.FactIndex) -> tuple[set[int], list[str]]:
    """Which of `items` (by position) the documents do answer, and a line for the page giving each
    answer with a link to where it is. Code takes an answer only when it names a passage that
    statement was shown and gives no figure or date the passage lacks."""
    from watchdog.pipeline import support
    from watchdog.pipeline.write_vault import _defang, _defang_links
    settled, lines = set(), []
    for a in answers or []:
        if not isinstance(a, dict) or a.get("answered") is not True:
            continue
        n, letter = a.get("item"), str(a.get("passage") or "").strip().lower()
        text = _SPACE.sub(" ", str(a.get("answer") or "")).strip().rstrip(".")
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(items) or len(letter) != 1:
            continue
        shown = items[n - 1]["passages"]
        k = ord(letter) - 97
        if not 0 <= k < len(shown) or not text or len(text) > 400:
            continue
        p, rec = shown[k], index.documents.get(shown[k]["sha"]) or {}
        about = {"fact": p["text"], "title": rec.get("title"), "doc_date": rec.get("date_of_document")}
        if support.unsupported(text, [about]) or not rec.get("document_note"):
            continue
        settled.add(n - 1)
        title = _defang(rec.get("title") or rec.get("filename") or "").replace("|", "-")
        line = f"{_defang_links(text)} ([[{rec['document_note']}|{title}]], p. {p['page']})."
        if line not in lines:
            lines.append(line)
    return settled, lines
