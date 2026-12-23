"""Search results as the app's search screen and an Ask Claude session's `search` tool read them:
the semantic and exact lanes shaped into one JSON object, each hit with the facts recorded on its
page (D283), and the name-and-text lookups across one investigation's or every investigation's
records.
"""

from __future__ import annotations

import json
from pathlib import Path

from watchdog.pipeline.json_io import _read_json_or
from watchdog.projects import check_health


# Facts listed beside one search hit, so a session can cite what it found (D283); `facts_more` counts
# the rest of the page's (D462).
FACTS_PER_HIT = 12


def page_facts(vault: Path):
    """A function (sha, page) -> the facts of that page of that document, each with its citation
    link. Facts whose matched passage is on the page count too."""
    from watchdog.pipeline import citations, entity_facts
    index = entity_facts.FactIndex(vault)

    def facts(sha: str | None, page) -> list[dict]:
        if not sha or not isinstance(page, int):
            return []
        out = []
        for f in index.document_facts(sha):
            if page in (f.get("page"), f.get("passage_page")) and f.get("note"):
                out.append({"id": f["id"], "cite": citations.link(f), "fact": f.get("fact"),
                            "page": f.get("page"), "mark": (f.get("mark") or {}).get("status")})
        return out
    return facts, index


def passage_document(documents: dict):
    """A function from a passage to its document's sha: by the index file it came from, else by its
    filename when only one document has that name, else None."""
    by_doc: dict = {}
    by_name: dict = {}
    for sha, d in documents.items():
        if isinstance(d, dict):
            by_doc[sha[:16]] = sha
            by_name.setdefault(d.get("filename"), []).append(sha)

    def find(passage: dict) -> str | None:
        if passage.get("doc") in by_doc:
            return by_doc[passage["doc"]]
        shas = by_name.get(passage.get("filename")) or []
        return shas[0] if len(shas) == 1 else None
    return find


def build_json(query: str, passages: list[dict], notes: list[dict],
                       exact: list[dict] | None = None, vault: Path | None = None) -> dict:
    """Shape search results as JSON for the session's `search` tool (D299) and the app's search
    screen. Each passage carries the citable span (`text`) + its page; `score` is the
    cosine similarity (ordering already reflects fusion + rerank). ``exact`` is the full-text
    (FTS5) lane (#109) — every hit for the exact term/phrase, no relevance score.

    This JSON shape is a contract with the `watchdog-query` skill
    (src/watchdog/skills/watchdog-query.md), which tells Claude what each field means: a field
    rename or removal here must change the skill with it (#499).

    With `vault`, each passage and each exact match in a document's text also carries `facts`:
    the facts recorded on that page, each with its D271 `id`, the `cite` link to paste into a
    page (`[[documents/<slug>#^f-<hash>|p. 4]]`), its text, page and the reporter's mark (D283);
    `facts_more` when the page has more than are listed; and `note`, the document's note."""
    facts_on, index = page_facts(vault) if vault is not None else (None, None)
    find = passage_document(index.documents) if index is not None else None

    def with_facts(item: dict, sha: str | None) -> dict:
        if facts_on is not None:
            facts = facts_on(sha, item.get("page"))
            item["facts"] = facts[:FACTS_PER_HIT]
            if len(facts) > FACTS_PER_HIT:
                item["facts_more"] = len(facts) - FACTS_PER_HIT
            rec = index.documents.get(sha) if sha else None
            if isinstance(rec, dict) and rec.get("document_note"):
                item["note"] = rec["document_note"]
        return item

    return {
        "query": query,
        "passages": [
            with_facts({"filename": r.get("filename"), "page": r.get("page"),
                        "text": r.get("text"), "score": round(float(r["score"]), 4)},
                       find(r) if find else None)
            for r in passages
        ],
        "notes": [
            {"note_path": r.get("note_path"), "preview": r.get("preview"),
             "score": round(float(r["score"]), 4)}
            for r in notes
        ],
        "exact": [
            with_facts({"kind": r.get("kind"), "title": r.get("title"), "path": r.get("path"),
                        "page": r.get("page"), "text": r.get("text")},
                       r.get("key") if r.get("kind") == "corpus" else None)
            if r.get("kind") == "corpus" else
            {"kind": r.get("kind"), "title": r.get("title"), "path": r.get("path"),
             "page": r.get("page"), "text": r.get("text")}
            for r in (exact or [])
        ],
    }


# Everyday short forms of given names, as groups that can stand for each other in a search (D490).
# Only a search uses them, to offer a name for the reporter to judge: they never join two records.
_SHORT_FORMS = [frozenset(g.split()) for g in """
alexander alexandre alex
alexandra alex
andrew andy drew
anthony tony
benjamin ben
catherine katherine kathryn cathy kathy kate katie
charles charlie chuck
christopher chris
christine christina chris
daniel dan danny
david dave
deborah debra deb debbie
donald don
edward ed eddie ted
elizabeth liz beth betty
francis frank
frederick fred
gerald gerry jerry
gregory greg
james jim jimmy jamie
jeffrey geoffrey jeff geoff
jennifer jen jenny
john jack johnny
jonathan jon
joseph joe
joshua josh
kenneth ken
lawrence laurence larry
margaret maggie peggy meg
matthew matt
michael mike
nicholas nicolas nick
patricia pat patty tricia
patrick pat
peter pete
philip phillip phil
raymond ray
rebecca becky
richard rick dick rich
robert bob rob bobby
ronald ron
samantha sam
samuel sam
stephen steven steve
susan sue suzanne
theodore ted
thomas tom tommy
timothy tim
victoria vicky
vincent vince
walter walt
william bill will billy
""".strip().splitlines()]


def _similar_person(term: str, name: str) -> bool:
    """Whether two spellings could be one person: the same surname, and given names that agree in
    full, as an initial, or as a short form. A surname alone never counts, nor do two different
    generational suffixes."""
    from watchdog.pipeline.identity import person_parts, person_relation
    (ga, sa, xa), (gb, sb, xb) = person_parts(term), person_parts(name)
    if not ga or not gb or not sa:
        return False
    if person_relation(term, name):
        return True
    return sa == sb and not (xa and xb and xa != xb) and any(
        ga[0] in g and gb[0] in g for g in _SHORT_FORMS)


def similar_name(entry: dict, term: str) -> str | None:
    """The spelling of entity `entry` that `term` resembles without containing the same text, or
    None (D490). A person by `_similar_person`; when the record holds a full name, only its full
    names are compared, so "John Roe" does not meet Jane Roe through her alias "J. Roe". Anything
    else when the words are the same once accents, punctuation, "the" and the legal ending are
    set aside ("Acme Holdings Ltd." and "Acme Holdings Limited")."""
    from watchdog.pipeline import identity
    from watchdog.pipeline.role_labels import is_role_label
    names = [n for n in [entry.get("name"), *(entry.get("aliases") or [])]
             if isinstance(n, str) and n.strip() and not is_role_label(n)]
    if entry.get("type") == "person":
        full = [n for n in names if identity.is_full_person_name(n)]
        return next((n for n in full or names if _similar_person(term, n)), None)
    want = identity.core_words(term)
    return next((n for n in names if want and identity.core_words(n) == want), None)


def manifest_matches(manifest: dict, term: str) -> list[dict]:
    """Entities whose name or any alias contains `term` (case-insensitive substring), then those
    with only a similar name, each of which carries the spelling as `similar` (D490)."""
    t = term.lower()
    hits, similar = [], []
    for eid, entry in manifest.items():
        names = [entry.get("name", ""), *entry.get("aliases", [])]
        if any(t in n.lower() for n in names if n):
            hits.append({"id": eid, "name": entry.get("name"), "type": entry.get("type"),
                        "note_path": entry.get("note_path")})
        elif spelling := similar_name(entry, term):
            similar.append({"id": eid, "name": entry.get("name"), "type": entry.get("type"),
                            "note_path": entry.get("note_path"), "similar": spelling})
    return hits + similar


def batch_report(vault: Path, terms: list[str], limit: int) -> tuple[list[dict], int]:
    """One entry per term — `{term, entities, hits, error}` — from the vault's manifest (name and
    alias matches) and its full-text index, plus how many exact-match lookups failed. A failed
    lookup carries its `error` and must never be read as "no hits". Shared with the desktop app."""
    from watchdog.pipeline import fulltext
    manifest_path = vault / ".watchdog" / "registry" / "manifest.json"
    manifest = {}
    if manifest_path.exists():
        manifest = _read_json_or(manifest_path, {}, catch=(json.JSONDecodeError,))

    report = []
    failures = 0
    for term in terms:
        entities = manifest_matches(manifest, term)
        try:
            hits, error = fulltext.search(vault, term, limit=limit), None
        except Exception as e:
            hits, error = [], str(e)
            failures += 1
        report.append({"term": term, "entities": entities, "hits": hits, "error": error})
    return report, failures


def everywhere_report(all_projects: dict, terms: list[str], limit: int) -> tuple[list[dict], list[tuple[str, str]]]:
    """Every active (non-archived) investigation's manifest and full-text matches for `terms`:
    `(results, skipped)`, where each result is `{slug, name, path, entities, hits, error}` in
    project-name order and `skipped` lists `(slug, problem)` for investigations whose folder is
    missing or isn't a vault. Shared with the desktop app."""
    from watchdog.pipeline import fulltext

    active = {k: v for k, v in all_projects.items() if not v.get("archived")}
    results = []
    skipped = []
    for slug, info in sorted(active.items(), key=lambda x: x[1]["name"]):
        problem = check_health(info)
        if problem:
            skipped.append((slug, problem))
            continue
        vault = Path(info["path"])

        manifest_path = vault / ".watchdog" / "registry" / "manifest.json"
        manifest = {}
        if manifest_path.exists():
            manifest = _read_json_or(manifest_path, {}, catch=(json.JSONDecodeError,))

        entities_by_id = {}
        hits = []
        error = None
        for term in terms:
            for e in manifest_matches(manifest, term):
                if e["id"] not in entities_by_id or "similar" not in e:
                    entities_by_id[e["id"]] = e
            try:
                hits.extend(fulltext.search(vault, term, limit=limit))
            except Exception as e:
                error = str(e)

        results.append({"slug": slug, "name": info["name"], "path": info["path"],
                        "entities": list(entities_by_id.values()), "hits": hits, "error": error})
    return results, skipped

