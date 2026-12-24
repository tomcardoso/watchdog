"""`review.*` — what is waiting on the journalist: contradictions, leads, watchlist hits,
possible duplicates and possible same entities, plus marking them handled.

The items come from `review.open_items` and the lead sweep from `pipeline/leads.scan`, so the
app and Review always list the same things. Resolving writes the same
`resolutions.json` store. Generated reports carry no checkboxes (D294): the registry alone records
what is handled.
"""

from __future__ import annotations

from watchdog.gui import vaultio
from watchdog.gui.rpc import RpcError, method
from watchdog.gui.vaultio import require_vault

_RID_KINDS = {"lead": "leads", "contradiction": "contradictions", "alert": "alerts",
              "duplicate": "duplicates", "request": "requests", "same": "merges", "merge": "merges",
              "mixed": "merges", "note": "notes"}


def _rid_kind(rid: str) -> str:
    """The queue a handled id belongs to."""
    return _RID_KINDS.get(rid.split(":", 1)[0], "other")


def _rids(rids) -> list[str]:
    if isinstance(rids, str):
        rids = [rids]
    if not isinstance(rids, list) or not all(isinstance(r, str) for r in rids):
        raise RpcError("rids must be a list of resolution ids", code="bad_params")
    clean = [r.strip() for r in rids if r.strip()]
    if not clean:
        raise RpcError("No items were given.", code="bad_params")
    return clean


def _recording(v, count: int, resolved: bool):
    """A version of the vault's history for a Review change (D286): the resolutions store and
    the briefings whose checkboxes it ticks."""
    from watchdog.pipeline import history
    scope = [".watchdog/registry/resolutions.json"]
    if not history.run_in_progress(v):
        scope.append("briefings/")
    return history.recording(v, {"kind": "review", "count": count, "resolved": resolved}, scope)


@method("review.items")
def items(vault: str, kinds: list[str] | None = None, since: str | None = None,
          include_background: bool = False) -> dict:
    """The open items of the given kinds, with the Start here slice (D327). With `since` (the
    time Review was last opened, as `review.opened` returned it), each item a batch added after
    then carries `new: true`. Items resting only on background documents (D488) are left out and
    counted in the answer's `set_aside`, requests included, unless `include_background`. An item
    the sorting pass set aside (D492) carries why as its own `set_aside` and is not in its kind's
    count; `worth` is the reporter's list."""
    from watchdog import triage
    from watchdog.pipeline import background, requests
    from watchdog.review import KINDS, open_items

    v = require_vault(vault)
    wanted = tuple(KINDS) if not kinds else tuple(kinds)
    bad = [k for k in wanted if k not in KINDS]
    if bad:
        raise RpcError(f"Unknown kind: {bad[0]}. Choose from {', '.join(KINDS)}.", code="bad_params")
    if since is not None and not isinstance(since, str):
        raise RpcError("since must be a time", code="bad_params")
    found = open_items(v, wanted, include_background=bool(include_background))
    set_aside = 0
    if background.shas(v):
        shown = {i["rid"] for i in open_items(v, wanted)}
        every = found if include_background else open_items(v, wanted, include_background=True)
        set_aside = (sum(1 for i in every if i["rid"] not in shown)
                     + len(requests.open_requests(v)) - len(requests.review_requests(v)))
    added = triage.added_since(v, since) or set()
    aside = triage.set_aside(v)
    for i in found:
        i["new"] = i["rid"] in added
        i["set_aside"] = (aside.get(i["rid"]) or {}).get("place")
    return {"items": found,
            "counts": {k: sum(1 for i in found if i["kind"] == k and not i["set_aside"]) for k in KINDS if k in wanted},
            "set_aside": set_aside,
            "start_here": triage.start_here(v, [i for i in found if i["kind"] in triage.JUDGEMENT]),
            "worth": triage.worth_your_time(v, found if not kinds and not include_background else None)}


@method("review.place")
def place(vault: str, rids: list[str], where: str) -> dict:
    """Put items on Worth your time ("worth"), or take them off it or back from what was set aside
    ("other") (D492). The reporter's placing stands: no later run changes it."""
    from watchdog.pipeline import history, worth

    v = require_vault(vault)
    ids = _rids(rids)
    if where not in (worth.WORTH, worth.OTHER):
        raise RpcError(f"Unknown place: {where}. Choose from worth, other.", code="bad_params")
    if not all(_rid_kind(r) in worth.KINDS for r in ids):
        raise RpcError("Only contradictions, inferred links, document requests and reading notes can be moved.", code="bad_params")
    try:
        with history.recording(v, {"kind": "review", "count": len(ids), "placed": where},
                               [f".watchdog/registry/{worth.STATE_FILE}"]):
            return {"placed": worth.place(v, ids, where)}
    except ValueError as e:
        raise RpcError(str(e), code="too_new") from None


@method("review.opened")
def opened(vault: str) -> dict:
    """Record that the reporter opened Review now, in the investigation's
    `.watchdog/review-seen.json` (D327). Returns `{opened_at, previous}`: `previous` is what
    Review's "new" labels are measured from."""
    from watchdog import triage
    return triage.mark_opened(require_vault(vault))


@method("review.resolve")
def resolve(vault: str, rids: list[str], label: str = "review") -> dict:
    """Mark items handled. `label` records how (D328): "copies" or "different" for a possible
    duplicate, "review" (the default) for everything else."""
    from watchdog.pipeline import resolutions
    from watchdog.review import LABELS

    v = require_vault(vault)
    ids = _rids(rids)
    if label not in LABELS:
        raise RpcError(f"Unknown label: {label}. Choose from {', '.join(LABELS)}.", code="bad_params")
    if label != "review" and not all(r.startswith("duplicate:") for r in ids):
        raise RpcError("Only a possible duplicate can be marked copies or different.", code="bad_params")
    with _recording(v, len(ids), True):
        added = resolutions.resolve(v, ids, label=label)
    return {"resolved": added}


@method("review.unresolve")
def unresolve(vault: str, rids: list[str]) -> dict:
    from watchdog.pipeline import resolutions

    v = require_vault(vault)
    ids = _rids(rids)
    with _recording(v, len(ids), False):
        removed = resolutions.unresolve(v, ids)
    return {"unresolved": removed}


@method("review.resolved")
def resolved(vault: str) -> dict:
    """What the handled list in Review shows, newest first. A gap in the record handled before Review
    stopped listing them (D521) keeps its mark but is left out: it has no list to go back to."""
    from watchdog.pipeline import resolutions

    v = require_vault(vault)
    out = []
    for rid, meta in resolutions.load(v).get("resolved", {}).items():
        if resolutions.is_gap_id(rid):
            continue
        meta = meta if isinstance(meta, dict) else {}
        out.append({"rid": rid, "label": meta.get("label") or "", "resolved_at": meta.get("at") or None,
                    "kind": _rid_kind(rid)})
    out.sort(key=lambda r: r["rid"])
    out.sort(key=lambda r: r["resolved_at"] or "", reverse=True)
    return {"items": out}


@method("review.leads")
def leads(vault: str) -> dict:
    from watchdog.pipeline import leads as _leads

    found = _leads.scan(require_vault(vault))
    return {**found, "total": _leads.total(found)}


def _watch_recording(v, what: str):
    from watchdog.pipeline import history
    return history.recording(v, {"kind": "edit", "file": "watchlist.md", "what": what}, ["watchlist.md"])


@method("review.watchlist")
def watchlist(vault: str) -> dict:
    """The watchlist's terms, each with how many hits are still open for it (the watchlist-hit
    items in Review), whether it is a `/regex/`, and `shared`: it is watched in every
    investigation (D490)."""
    from watchdog.review import open_items
    from watchdog.pipeline import watchlist as _watchlist

    v = require_vault(vault)
    hits: dict[str, int] = {}
    for item in open_items(v, ("alerts",)):
        hits[item.get("term") or ""] = hits.get(item.get("term") or "", 0) + 1
    return {"terms": [{"term": t["term"], "regex": t["term"].startswith("/") and t["term"].endswith("/")
                       and len(t["term"]) >= 2, "hits": hits.get(t["term"], 0),
                       "shared": t["shared"]}
                      for t in _watchlist.load_terms(v)]}


@method("review.watchlistAdd")
def watchlist_add(vault: str, term: str, shared: bool = False) -> dict:
    """Add one term to `watchlist.md` (the file a session's `watchlist_add` tool appends to), or
    with `shared` to the list for every investigation, which has no history. Blank,
    duplicate and malformed terms are refused with a plain message."""
    from watchdog.pipeline import watchlist as _watchlist

    v = require_vault(vault)
    if not isinstance(term, str):
        raise RpcError("The term must be text.", code="bad_params")
    try:
        clean = _watchlist.check_term(v, term, bool(shared))
    except ValueError as e:
        raise RpcError(str(e), code="bad_params") from None
    if shared:
        added = _watchlist.add_terms(v, [clean], shared=True)
        return {"added": added[0] if added else None}
    with _watch_recording(v, "add"):
        added = _watchlist.add_terms(v, [clean])
    return {"added": added[0] if added else None}


@method("review.watchlistRemove")
def watchlist_remove(vault: str, term: str, shared: bool = False) -> dict:
    from watchdog.pipeline import watchlist as _watchlist

    v = require_vault(vault)
    if not isinstance(term, str) or not term.strip():
        raise RpcError("No term was given.", code="bad_params")
    if shared:
        removed = _watchlist.remove_term(v, term, shared=True)
    else:
        with _watch_recording(v, "remove"):
            removed = _watchlist.remove_term(v, term)
    if not removed:
        raise RpcError("That term isn't on the list.", code="not_found")
    return {"removed": term.strip()}


@method("review.mergeLog")
def merge_log(vault: str, limit: int = 200) -> dict:
    """Recent entries of the merge log (D279), newest first, each with its documents and facts
    resolved for display. `undo_available` says whether `merge_undo` can split the entry back
    exactly now, and `undo_reason` why not when it cannot (D280); `undone` is the undo record.
    `doubt` says why a past merge should be checked, when it rested on a party's role instead of a
    name (D481); such a merge is listed however old it is."""
    from watchdog.pipeline import merge_log as _log
    from watchdog.pipeline import merge_doubts, merge_undo, verification
    from watchdog.pipeline.verification import all_facts

    v = require_vault(vault)
    data = _log.load(v)
    marks = verification.marks(v)
    ents = vaultio.load_entities(v)
    docs = vaultio.load_documents(v)
    facts = None
    out = []
    merges = sorted(data.get("merges", []), key=lambda m: m.get("last_at") or "", reverse=True)
    doubts = merge_doubts.find(v, data, ents)
    shown = merges[:max(1, min(int(limit or 200), 1000))]
    shown += [m for m in merges[len(shown):] if m.get("id") in doubts]
    for m in shown:
        shas: list[str] = []
        fact_ids: list[str] = []
        identifier, shared = None, []
        for occ in m.get("occurrences") or []:
            for sha in occ.get("documents") or ([occ["sha"]] if occ.get("sha") else []):
                if sha not in shas:
                    shas.append(sha)
            fact_ids += [f for f in occ.get("facts") or [] if f not in fact_ids]
            identifier = identifier or occ.get("identifier")
            shared = shared or occ.get("shared") or []
        if fact_ids and facts is None:
            facts = all_facts(v)
        keep = m.get("keep") or {}
        reason = ("This merge log was written by a newer version of Watchdog." if _log.too_new(data)
                  else merge_undo.check(v, m, ents))
        out.append({
            "id": m.get("id"), "keep": {**keep, "exists": keep.get("id") in ents,
                                        "note": (ents.get(keep.get("id")) or {}).get("note_path")},
            "merged": m.get("merged") or {}, "tier": m.get("tier"), "decided_by": m.get("decided_by"),
            "rule": m.get("rule"), "reason": m.get("reason") or "", "model": m.get("model"),
            "reporter": m.get("reporter"), "same_name": bool(m.get("same_name")),
            "at": m.get("last_at"), "first_at": m.get("first_at"),
            "identifier": identifier, "shared": shared,
            "documents": [{"sha": s, "title": (docs.get(s) or {}).get("title")
                           or (docs.get(s) or {}).get("filename") or s[:12]} for s in shas[:50]],
            "document_count": len(shas),
            "facts": [{"id": f, "fact": facts[f]["fact"], "page": facts[f]["page"],
                       "sha": facts[f]["sha256"], "title": facts[f]["title"],
                       "disputed": (verification.attach(marks.get(f), facts[f]) or {}).get("status") == "disputed"}
                      for f in fact_ids[:8] if facts and f in facts],
            "doubt": doubts.get(m.get("id")),
            "undo_available": reason is None,
            "undo_reason": reason,
            "undone": m.get("undone") if isinstance(m.get("undone"), dict) else None,
        })
    return {"merges": out, "total": len(merges), "too_new": _log.too_new(data),
            "undo_available": not _log.too_new(data)}


@method("review.matches")
def matches(vault: str, id: str) -> dict:
    """The open "possible same" pairs one entity is in, for its own page (D521)."""
    from watchdog.review import open_items
    pairs = [i for i in open_items(require_vault(vault), ("merges",)) if i.get("pair")]
    return {"items": [i for i in pairs if id in (i["pair"]["a"].get("id"), i["pair"]["b"].get("id"))]}


@method("review.sameNameGroups")
def same_name_groups(vault: str) -> dict:
    """Open "possible same" pairs that join three or more records of one name, as groups Review
    offers to merge in one go with `merge-entity-group` (D402)."""
    from watchdog.pipeline import merge_log
    return {"groups": merge_log.same_name_groups(require_vault(vault))}


@method("review.mergePreview")
def merge_preview(vault: str, keep: str, merge: str) -> dict:
    """Both entities side by side before `merge-entities`, and whether both carry a Summary
    (the merge keeps one and suggests `/watchdog-entity` to reconcile them)."""
    from watchdog.pipeline import resolutions

    v = require_vault(vault)
    if keep == merge:
        raise RpcError("Choose two different entities to merge.", code="bad_params")
    ents = vaultio.load_entities(v)
    for eid in (keep, merge):
        if not isinstance(ents.get(eid), dict):
            raise RpcError(f"Entity “{eid}” isn't in this investigation.", code="not_found")
    resolved_ids = resolutions.resolved_ids(v)
    rows = {eid: vaultio.entity_row(v, eid, ents[eid], resolved_ids) for eid in (keep, merge)}
    return {"keep": rows[keep], "merge": rows[merge],
            "both_have_summary": rows[keep]["has_summary"] and rows[merge]["has_summary"],
            "type_mismatch": rows[keep]["type"] != rows[merge]["type"]}
