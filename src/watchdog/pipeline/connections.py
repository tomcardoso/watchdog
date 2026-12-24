"""Connections counted from the entity registry, for the `connections` session tool (D507).

What Find connections used to ask Claude to count by listing entities: addresses that people and
companies share, people with a role in several organizations, and organizations that share an address
or a person. Counting is code's job; whether any of it matters is Claude's to judge, and the
reporter's.

Every link names the document and page it comes from. Entities the reporter removed (D326) and
relationships found only in background documents (D488) are left out. Read-only, no model call."""

import re
from itertools import combinations
from pathlib import Path

from watchdog.pipeline import identity
from watchdog.pipeline.watchlist import _load_json

# A role that puts a person inside an organization. The word must end the title ("Director of X",
# "Chief Executive Officer at X"): "Director of Procurement at X" is a job, not a directorship.
_OFFICE = re.compile(
    r"\b(director|officer|president|vice-president|chair|chairperson|chairman|chairwoman|secretary|treasurer|"
    r"partner|owner|co-owner|shareholder|trustee|founder|co-founder|principal|member|manager|"
    r"agent|proprietor|beneficiary)\b\s*(?:of|at|for|in|on|with)?$", re.I)
# Ways of being tied to a place that say nothing about sharing it.
_NOT_THERE = re.compile(r"\b(apprais|inspect|declar|assess|survey|review)", re.I)
_BODIES = ("organization", "public-body")
_PARTIES = ("person", "organization")
_LINKS_SHOWN = 6         # documents listed for one link
_PAIRS_SHOWN = 10        # pairs named for one address; the rest are counted


def _links(entities: dict, skip_docs: frozenset[str], removed: frozenset[str], cite) -> dict:
    """{(holder, target): [{relationship, page, document}]}, from forward roles only."""
    out: dict[tuple[str, str], list[dict]] = {}
    for eid, e in entities.items():
        for r in e.get("roles") or []:
            tid = r.get("target_id")
            sha = r.get("source_sha256")
            if r.get("is_reverse") or tid not in entities or tid == eid or {eid, tid} & removed or sha in skip_docs:
                continue
            row = {"relationship": r.get("relationship") or "", **cite(sha, r.get("page"))}
            if r.get("date_range"):
                row["dates"] = r["date_range"]
            if r.get("basis") == "inferred":
                row["inferred"] = True
            rows = out.setdefault((eid, tid), [])
            if row not in rows:
                rows.append(row)
    return out


def find(entities: dict, removed: frozenset[str] = frozenset(), skip_docs: frozenset[str] = frozenset(),
         cite=lambda sha, page: {"document": sha, "page": page}) -> dict[str, list[dict]]:
    """Pure: the three lists, each with its strongest first.

    `shared_addresses`: a place two or more people or companies are tied to, with the pairs among
    them that no relationship links. `several_organizations`: a person holding an office in two or
    more organizations. `similar_organizations`: two organizations that share two or more of an
    address, a person in office or an agent; one thing in common is already in the lists above."""
    entities = {k: v for k, v in entities.items() if isinstance(v, dict)}
    links = _links(entities, skip_docs, removed, cite)
    kind = {eid: str(e.get("type") or "") for eid, e in entities.items()}
    touching = {frozenset(pair) for pair in links}

    def named(eid: str) -> dict:
        e = entities[eid]
        return {"id": eid, "name": e.get("name") or eid, "type": kind[eid], "note": e.get("note_path")}

    # One address written two ways is one place (D388).
    parsed = {eid: identity.parse_address(entities[eid].get("name") or "") for eid, k in kind.items() if k == "place"}
    first: dict[str, str] = {}
    for eid in sorted(parsed):
        first[eid] = next((f for f in dict.fromkeys(first.values()) if identity.same_address(parsed[f], parsed[eid])), eid)

    at: dict[str, dict[str, list[dict]]] = {}
    offices: dict[str, dict[str, list[dict]]] = {}
    for (holder, target), rows in links.items():
        if kind[target] == "place" and kind[holder] in _PARTIES:
            rows = [r for r in rows if not _NOT_THERE.search(r["relationship"])]
            if rows:
                at.setdefault(first[target], {}).setdefault(holder, []).extend(rows)
        elif kind[holder] in _PARTIES and kind[target] in _BODIES:
            rows = [r for r in rows if _OFFICE.search(re.sub(r"\s*\([^)]*\)", "", r["relationship"]).strip())]
            if rows:
                offices.setdefault(holder, {})[target] = rows

    def ties(held: dict[str, list[dict]]) -> list[dict]:
        return [{**named(x), "links": rows[:_LINKS_SHOWN]} for x, rows in
                sorted(held.items(), key=lambda kv: str(entities[kv[0]].get("name") or kv[0]).casefold())]

    addresses = []
    for place, held in at.items():
        if len(held) < 2:
            continue
        apart = [[named(a)["name"], named(b)["name"]] for a, b in combinations(sorted(held), 2)
                 if frozenset((a, b)) not in touching]
        spellings = [entities[p].get("name") for p, f in first.items() if f == place and p != place]
        addresses.append({**named(place), **({"also_written": spellings} if spellings else {}),
                          "tied_to_it": ties(held), "not_otherwise_linked": {"count": len(apart), "pairs": apart[:_PAIRS_SHOWN]}})
    addresses.sort(key=lambda r: (-r["not_otherwise_linked"]["count"], -len(r["tied_to_it"]), r["name"].casefold()))

    people = [{**named(p), "organizations": ties(orgs),
               "public_and_private": len({kind[o] for o in orgs}) > 1}
              for p, orgs in offices.items() if kind[p] == "person" and len(orgs) > 1]
    people.sort(key=lambda r: (-len(r["organizations"]), not r["public_and_private"], r["name"].casefold()))

    shared: dict[tuple[str, str], list[dict]] = {}
    for place, held in at.items():
        for a, b in combinations(sorted(h for h in held if kind[h] == "organization"), 2):
            shared.setdefault((a, b), []).append({"what": "address", **named(place), "links": [held[a][0], held[b][0]]})
    for who, orgs in offices.items():
        for a, b in combinations(sorted(o for o in orgs if kind[o] == "organization"), 2):
            shared.setdefault((a, b), []).append(
                {"what": "person" if kind[who] == "person" else "organization", **named(who),
                 "links": [orgs[a][0], orgs[b][0]]})
    pairs = [{"organizations": [named(a), named(b)], "shares": rows,
              "linked_directly": frozenset((a, b)) in touching}
             for (a, b), rows in shared.items() if len(rows) > 1]
    pairs.sort(key=lambda r: (-len(r["shares"]), r["linked_directly"],
                              [str(o["name"]).casefold() for o in r["organizations"]]))
    return {"shared_addresses": addresses, "several_organizations": people, "similar_organizations": pairs}


def scan(vault: Path) -> dict[str, list[dict]]:
    """`find` over an investigation's registry, each link citing its document's note and page."""
    from watchdog.pipeline import background, hidden
    reg = Path(vault) / ".watchdog" / "registry"
    docs = _load_json(reg / "documents.json")

    def cite(sha, page) -> dict:
        d = docs.get(sha) if sha else None
        d = d if isinstance(d, dict) else {}
        out = {"document": d.get("document_note"), "title": d.get("title")}
        if page:
            out["page"] = page
        return out

    return find(_load_json(reg / "entities.json"), frozenset(hidden.hidden_ids(vault)),
                frozenset(background.shas(vault)), cite)
