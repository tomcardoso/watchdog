"""Deterministic lead sweep: a registry-only pass that surfaces leads without a model call.

Four signals, read from `.watchdog/registry/entities.json`:

  * **Named but never profiled** — a relationship target with no entity record.
  * **Mentioned often but unconnected** — in `_ISOLATED_MIN_DOCS`+ documents, with no relationships.
  * **Unresolved contradictions** — entities carrying contradiction flags.
  * **Inferred relationships** — roles marked `basis: inferred`. An inferred fact, or one carrying
    a figure `figure_verify` couldn't find in the source (D215), is listed in Review →
    Verification under "Worth checking" instead (D322).

`scan` returns the four lists; `write_leads` writes them to `briefings/leads-<date>.md`,
overwriting (current state, not a log). See D40."""

import datetime
import re
from pathlib import Path

from watchdog.pipeline import resolutions
from watchdog.pipeline.background import rests_on_background
from watchdog.pipeline.watchlist import _load_json

_ISOLATED_MIN_DOCS = 3   # appears-in count below which an unconnected entity is just long-tail noise


def _callout_summary(callout: str) -> str:
    """A one-line human summary of a `> [!contradiction]` callout for the report."""
    lines = [re.sub(r"^\s*>\s?", "", ln).strip() for ln in callout.splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        return "contradiction"
    first = re.sub(r"^\[!contradiction\]\s*", "", lines[0]).strip()
    return first or (lines[1] if len(lines) > 1 else "contradiction")


# A callout's citation of a document note, as `contradiction.build_callout` writes it.
DOC_LINK = re.compile(r"\[\[(?P<note>documents/(?P<slug>[^|\]#]+))")


def cited_documents(callout: str, notes: dict[str, str]) -> set[str]:
    """The hashes of the documents a contradiction cites. Empty when any of them is unknown, so
    the contradiction is never taken for one that rests on background documents alone."""
    cited = [notes.get(m.group("note").removesuffix(".md")) for m in DOC_LINK.finditer(callout)]
    return set() if None in cited else set(cited)


def _inferred_claims(ent: dict) -> list[str]:
    """Text for every role on an entity the model marked `basis: inferred` (D34: "a lead to
    verify, not a finding"), in registry order.

    Only relationships: an inferred fact or one with an ungrounded figure (D215) is a document
    fact, which Review → Verification lists under "Worth checking" beside its page (D322). A
    role has no row there, so it stays a lead.

    Forward roles only: the registry stores every relationship twice, once on each end (the copy on
    the target carries `is_reverse`), so listing both made one inferred link two leads (#755).
    """
    claims = []
    for role in ent.get("roles", []):
        if role.get("basis") == "inferred" and not role.get("is_reverse"):
            target = role.get("target_name") or role.get("target_id") or "?"
            claims.append(f"{role.get('relationship', '?')} → {target}")
    return claims


def find_leads(entities_reg: dict, resolved: frozenset[str] = frozenset(),
               hidden: frozenset[str] = frozenset(),
               background: frozenset[str] = frozenset(), notes: dict[str, str] | None = None) -> dict:
    """Pure: derive the four lead lists from an entity-registry dict.

    ``resolved`` is the set of acknowledged resolution ids (#266); any lead — or individual
    contradiction callout — whose id is in it drops out of the active list. Every returned item
    carries its own ``rid`` so the report can print a copyable/checkbox-able marker.

    ``hidden`` is the ids removed from the investigation (D326): such an entity raises no lead of
    its own, its relationships name no unprofiled target, and it is never one itself.

    ``background`` is the documents kept as background (D488): a lead, or a single contradiction,
    that rests on nothing else is left out. ``notes`` maps a document note's stem to its hash, to
    tell which documents a contradiction's callout cites."""
    notes = notes or {}

    def set_aside(docs) -> bool:
        return rests_on_background(docs, background)

    unprofiled: dict[str, dict] = {}
    isolated: list[dict] = []
    contradictions: list[dict] = []
    inferred: list[dict] = []

    for eid, ent in entities_reg.items():
        if eid in hidden:
            continue
        roles = ent.get("roles", [])
        for role in roles:
            tid = role.get("target_id")
            if not tid or tid in entities_reg or tid in hidden:
                continue   # a profiled target (incl. every reverse role) is not a lead
            rec = unprofiled.setdefault(tid, {
                "id": tid, "name": tid, "mentioned_by": set(), "by_ids": set(), "docs": set(),
                "mentions": [],
            })
            # Extraction names a role's target by id only; write_vault fills `target_name` from
            # the target's record and falls back to the id when there is none, so a dangling
            # target usually reads as its bare id. A real name, when any role carries one, wins.
            if role.get("target_name") and role["target_name"] != tid:
                rec["name"] = role["target_name"]
            by = ent.get("name") or eid
            rec["mentioned_by"].add(by)
            rec["by_ids"].add(eid)
            if role.get("source_sha256"):
                rec["docs"].add(role["source_sha256"])
            mention = {"by": by, "relationship": role.get("relationship") or "",
                       "sha": role.get("source_sha256") or None, "page": role.get("page")}
            if mention not in rec["mentions"]:
                rec["mentions"].append(mention)

        if not roles and len(ent.get("appears_in", [])) >= _ISOLATED_MIN_DOCS:
            rid = resolutions.lead_id("isolated", eid)
            if rid not in resolved and not set_aside(ent["appears_in"]):
                isolated.append({"id": eid, "name": ent.get("name") or eid,
                                 "note_path": ent.get("note_path", ""),
                                 "doc_count": len(ent["appears_in"]), "rid": rid})

        if ent.get("contradictions"):
            callouts = [
                {"summary": _callout_summary(c), "text": c, "rid": resolutions.contradiction_id(c)}
                for c in ent["contradictions"]
            ]
            callouts = [c for c in callouts if c["rid"] not in resolved
                        and not set_aside(cited_documents(c["text"], notes))]
            if callouts:
                contradictions.append({"id": eid, "name": ent.get("name") or eid,
                                       "note_path": ent.get("note_path", ""),
                                       "callouts": callouts, "count": len(callouts)})

        claims = _inferred_claims(ent)
        if claims:
            rid = resolutions.lead_id("inferred", eid)
            if rid not in resolved:
                docs = {r["source_sha256"] for r in roles if r.get("basis") == "inferred"
                        and not r.get("is_reverse") and r.get("source_sha256")}
                if not set_aside(docs):
                    inferred.append({"id": eid, "name": ent.get("name") or eid,
                                     "note_path": ent.get("note_path", ""), "claims": claims,
                                     "doc_count": len(docs), "rid": rid})

    unprofiled_list = [
        {"id": v["id"], "name": v["name"], "named": v["name"] != v["id"],
         "mentioned_by": sorted(v["mentioned_by"]), "by_ids": sorted(v["by_ids"]),
         "doc_count": len(v["docs"]),
         "docs": sorted(v["docs"]), "mentions": v["mentions"],
         "rid": resolutions.lead_id("unprofiled", v["id"])}
        for v in unprofiled.values()
    ]
    unprofiled_list = [u for u in unprofiled_list
                       if u["rid"] not in resolved and not set_aside(u["docs"])]
    unprofiled_list.sort(key=lambda x: (-x["doc_count"], x["name"].lower()))
    isolated.sort(key=lambda x: (-x["doc_count"], x["name"].lower()))
    contradictions.sort(key=lambda x: (-x["count"], x["name"].lower()))
    inferred.sort(key=lambda x: (-len(x["claims"]), x["name"].lower()))

    return {"unprofiled": unprofiled_list, "isolated": isolated,
            "contradictions": contradictions, "inferred": inferred}


def total(leads: dict) -> int:
    return sum(len(v) for v in leads.values())


def scan(vault: Path, include_background: bool = False) -> dict:
    """Run the sweep over a vault's entity registry, minus anything already resolved (#266), any
    entity removed from the investigation (D326) and, unless `include_background`, anything that
    rests only on documents kept as background (D488)."""
    from watchdog.pipeline import background, hidden
    reg = vault / ".watchdog" / "registry"
    marked = frozenset() if include_background else background.shas(vault)
    notes = {}
    if marked:
        for sha, d in _load_json(reg / "documents.json").items():
            note = d.get("document_note") if isinstance(d, dict) else None
            if note:
                notes[note.removesuffix(".md")] = sha
    return find_leads(_load_json(reg / "entities.json"), resolutions.resolved_ids(vault),
                      hidden.hidden_ids(vault), marked, notes)


def _format(leads: dict, now: datetime.datetime) -> str:
    lines = [f"# Investigative leads — {now:%Y-%m-%d}\n",
             "*Deterministic whole-vault sweep of the entity registry — no model, "
             "regenerated on each ingest.*\n",
             "*Handled in Watchdog under Review: the first two sections in Gaps, the others in "
             "Contradictions and Leads. This file is a read-only summary.*\n"]

    if leads["unprofiled"]:
        lines.append("\n## Named but never profiled\n")
        lines.append("Relationship targets with page-cited mentions but no entity note of their own.\n")
        for u in leads["unprofiled"]:
            by = ", ".join(u["mentioned_by"])
            docs = f"{u['doc_count']} document{'s' if u['doc_count'] != 1 else ''}"
            lines.append(f"- **{u['name']}** — named by {by} · {docs} <!--wid:{u['rid']}-->")

    if leads["isolated"]:
        lines.append("\n## Mentioned often but unconnected\n")
        lines.append("Entities recurring across documents with no extracted relationships.\n")
        for i in leads["isolated"]:
            lines.append(f"- **{i['name']}** — appears in {i['doc_count']} documents · "
                         f"no relationships <!--wid:{i['rid']}-->")

    if leads["contradictions"]:
        lines.append("\n## Unresolved contradictions\n")
        lines.append("Entities carrying contradiction flags recorded at ingest.\n")
        for c in leads["contradictions"]:
            link = f"[[{c['note_path']}|{c['name']}]]" if c["note_path"] else f"**{c['name']}**"
            n = c["count"]
            lines.append(f"- {link} — {n} flagged conflict{'s' if n != 1 else ''}")
            for callout in c["callouts"]:
                lines.append(f"  - {callout['summary']} <!--wid:{callout['rid']}-->")

    if leads["inferred"]:
        lines.append("\n## Inferred relationships to verify\n")
        lines.append("Relationships the extractor flagged `basis: inferred` — "
                     "a lead to verify, not a finding.\n")
        for i in leads["inferred"]:
            link = f"[[{i['note_path']}|{i['name']}]]" if i["note_path"] else f"**{i['name']}**"
            lines.append(f"- {link} <!--wid:{i['rid']}-->")
            for claim in i["claims"]:
                lines.append(f"  - {claim}")

    return "\n".join(lines) + "\n"


def write_leads(vault: Path, leads: dict) -> str | None:
    """Snapshot the leads to ``briefings/leads-<date>.md`` (overwrite). Returns the relpath,
    or ``None`` when there are no leads (no file written)."""
    if not total(leads):
        return None
    now = datetime.datetime.now()
    relpath = f"briefings/leads-{now:%Y-%m-%d}.md"
    path = vault / relpath
    path.parent.mkdir(exist_ok=True)
    path.write_text(_format(leads, now), encoding="utf-8")
    return relpath
