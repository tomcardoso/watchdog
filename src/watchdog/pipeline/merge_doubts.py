"""Past merges that rested on a party's role instead of a name (D481).

Before D481 a role recorded as an alias ("Defendant by Counterclaim") counted as a specific name,
so code joined unrelated parties of different cases on it. Such a merge is found by reading the
merge log, never undone here: the reporter sees it in Review → Merges and undoes it or keeps it.
Nothing is stored, so there is no migration, and a merge kept on purpose is an id in
`resolutions.json` like any other handled item.
"""
from __future__ import annotations

import re
from pathlib import Path

from watchdog.pipeline import merge_log
from watchdog.pipeline.role_labels import is_role_label

# The name a rule's reason says both records share (`identity.classify`, `merge._fold_log`).
_SURFACE = re.compile(r"^The same (?:full |short )?name, (?:“(?P<q>.+?)”|(?P<n>.+?)), "
                      r"(?:specific enough to|which the documents give|in two sections|but )")


def _surface(reason: str) -> str | None:
    m = _SURFACE.match(reason or "")
    return (m.group("q") or m.group("n")) if m else None


def _person_names(artifact: dict | None, eid: str, only: list[int] | None = None) -> list[str]:
    ents = (artifact or {}).get("entities") or []
    rows = [ents[i] for i in only if i < len(ents)] if only is not None else ents
    return [n for e in rows if isinstance(e, dict) and e.get("id") == eid
            for n in [e.get("name"), *(e.get("aliases") or [])] if n]


def _person_label(evidence, entities: dict, m: dict) -> str | None:
    """The role two people were joined on, or None. A person's rule does not say which name
    matched, so the names each side had are read back from the documents the merge moved and the
    survivor's other ones."""
    from watchdog.pipeline.identity import name_key, person_relation
    keep, merged = m["keep"], m["merged"]
    undo = m.get("undo") or {}
    moved = {c.get("sha"): c.get("entities") or [] for c in undo.get("changes") or []}
    theirs = [merged.get("name") or "", *((undo.get("entry") or {}).get("aliases") or [])]
    for sha, rows in moved.items():
        theirs += _person_names(evidence.artifact(sha), keep["id"], rows)
    labels = {name_key(n): n for n in theirs if is_role_label(n)}
    if not labels:
        return None
    ours = [keep.get("name") or ""]
    for sha in (entities.get(keep["id"]) or {}).get("appears_in") or []:
        if sha not in moved:
            ours += _person_names(evidence.artifact(sha), keep["id"])
    held = {name_key(n) for n in ours if is_role_label(n)}
    if any(person_relation(a, b) for a in theirs for b in ours
           if not is_role_label(a) and not is_role_label(b)):
        return None
    return next((n for k, n in labels.items() if k in held), None)


def find(vault: Path, data: dict | None = None, entities: dict | None = None) -> dict[str, str]:
    """Merge id -> why it is in doubt, for every merge still in effect that code made on a role,
    and every later one that filed the same wrongly joined name under the same survivor. Merges
    the reporter chose to keep are left out."""
    from watchdog.pipeline import resolutions
    from watchdog.pipeline.identity import Evidence, name_key
    from watchdog.pipeline.json_io import _read_json_or
    vault = Path(vault)
    data = data if data is not None else merge_log.load(vault)
    if entities is None:
        entities = _read_json_or(vault / ".watchdog" / "registry" / "entities.json", {})
    kept = resolutions.resolved_ids(vault)
    evidence = Evidence(vault, entities)
    live = [m for m in data.get("merges") or [] if isinstance(m, dict) and m.get("id") not in kept
            and isinstance(m.get("keep"), dict) and isinstance(m.get("merged"), dict)]
    out: dict[str, str] = {}
    wrong: dict[tuple[str, str], str] = {}      # (survivor, joined name) -> that name as written
    for m in live:
        if m.get("decided_by") != "rule":
            continue
        label = _surface(m.get("reason") or "")
        if m.get("rule") == "same-name-shared-attribute":
            label = _person_label(evidence, entities, m) if not m.get("undone") else None
        if not label or not is_role_label(label):
            continue
        keep, merged = m["keep"], m["merged"]
        # Two sections of one document, one of which knew the party only by its role.
        if m.get("rule") == "same-document-section" and \
                (is_role_label(merged.get("name") or "") or is_role_label(keep.get("name") or "")):
            continue
        if not is_role_label(merged.get("name") or "") and \
                name_key(merged.get("name") or "") != name_key(keep.get("name") or ""):
            wrong[(keep.get("id"), name_key(merged["name"]))] = merged["name"]
        if not m.get("undone"):
            out[m["id"]] = (f"Joined only because both were called “{label}”, which is a role in a "
                            "case or a contract, not a name.")
    for m in live:
        key = (m["keep"].get("id"), name_key(m["merged"].get("name") or ""))
        if m["id"] not in out and not m.get("undone") and m.get("decided_by") != "reporter" and key in wrong:
            out[m["id"]] = (f"{wrong[key]} was first joined to this record because of a role in a case "
                            "or a contract, and this later document followed.")
    return out
