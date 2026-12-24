"""Which timeline events are worth asking the model about, and how many go in one call (D506).

`plan` compares, for each date several documents share, only the events that have a name or a figure
in common, and puts as many dates in a call as fit. The model says which events restate each other;
`apply` folds them. The calls themselves are `orchestrate._timeline_dedup_pass`'s."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path

from watchdog.pipeline import chunking, timeline
from watchdog.pipeline.json_io import _read_json_or, write_json_atomic, write_text_atomic

# Most events in a call that holds several dates. A crowded date on its own may hold more
# (`orchestrate._DEDUP_MAX_ITEMS`). Judgement: the instructions alone are about the length of 20
# events, so past this there is little left to save.
BUNDLE_EVENTS = 100

# Words that open a sentence or date an event, and so say nothing about whether two are the same.
_COMMON = frozenset("""
the this that these those there their they and for with from into upon after before during when while
les des une dans pour avec sur par aux cette ces son ses elle ils
january february march april may june july august september october november december
jan feb mar apr jun jul aug sep sept oct nov dec
janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre
""".split())
_WORDS = re.compile(r"[^\W_]+(?:[.,][0-9]+)*")


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


class _Signs:
    """What an event can share with another: its entities, its figures, the names in its wording."""

    def __init__(self, event: dict):
        text = str(event.get("event") or "")
        self.source = event.get("source_sha256")
        self.end = timeline.event_end(event)
        self.entities = {e for e in event.get("entity_ids") or [] if isinstance(e, str)}
        self.text = " ".join(_fold(text).split())
        # The date's own numbers are in every event of that date.
        dated = {p.lstrip("0") for p in re.split(r"\D+", f"{event.get('date') or ''} {self.end}") if p}
        self.words, self.names, self.figures = set(), set(), set()
        for raw in _WORDS.findall(text):
            word = _fold(raw)
            if raw[0].isdigit():
                figure = re.sub(r"[.,](?=\d{3}(?!\d))", "", word).lstrip("0")
                if figure and figure not in dated:
                    self.figures.add(figure)
            elif len(word) > 2 and word not in _COMMON:
                self.words.add(word)
                if raw[0].isupper():
                    self.names.add(word)

    def shares(self, other: "_Signs") -> bool:
        """Whether the two could be one event: a name or a figure in common, or the same wording. A
        capitalized word counts as a name wherever the other event has it, capitalized or not."""
        return bool(self.entities & other.entities or self.figures & other.figures
                    or self.names & other.words or other.names & self.words
                    or (self.text and self.text == other.text))


def read(paths: list[Path]) -> list[dict]:
    """The events of a date's files, in order. One document's event held twice (a run stopped
    between writing the merged file and removing the others) is one event."""
    events: list[dict] = []
    seen: dict[tuple, dict] = {}
    for p in paths:
        for line in timeline._read_ndjson_lines(p):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            key = (rec.get("source_sha256"), *timeline.event_key(rec.get("date"), rec.get("event"),
                                                                 timeline.event_end(rec)))
            if key[0] and key in seen:
                ids = seen[key].setdefault("entity_ids", [])
                ids += [e for e in rec.get("entity_ids") or [] if e not in ids]
                continue
            seen[key] = rec
            events.append(rec)
    return events


def worth_comparing(events: list[dict], n_settled: int) -> list[int]:
    """The indices of the events the model should see: every new one that shares something with an
    event of another document, and those it shares it with. The first `n_settled` were compared
    with each other by an earlier run. Events whose ranges end apart are never the same (D330)."""
    signs = [_Signs(e) for e in events]
    out: set[int] = set()
    for i in range(n_settled, len(events)):
        for j in range(i):
            a, b = signs[i], signs[j]
            if a.end == b.end and (a.source is None or a.source != b.source) and a.shares(b):
                out |= {i, j}
    return sorted(out)


def plan(vault: Path, cols: list[dict], budget: int, max_items: int) -> tuple[list[dict], list[list[dict]]]:
    """`(dates, calls)`. A date is ``{"date", "canonical", "raw", "events", "groups", "failed"}``;
    a call is a list of ``{"of": date, "indices": [...]}`` parts, of one date or several."""
    dates, parts = [], []
    for col in cols:
        canonical = vault / col["canonical"]
        settled = len(read([canonical]))
        d = {"date": col["date"], "canonical": canonical, "raw": [vault / r for r in col["raw"]],
             "groups": [], "failed": False}
        d["events"] = read([canonical, *d["raw"]])
        dates.append(d)
        shown = worth_comparing(d["events"], settled)
        if len(shown) > max_items:      # near-identical wording tends to share a call
            shown.sort(key=lambda i: str(d["events"][i].get("event") or "").casefold())
        parts += [{"of": d, "indices": shown[k:k + max_items]} for k in range(0, len(shown), max_items)]

    def size(part: dict) -> int:
        return 40 + sum(chunking.json_size(part["of"]["events"][i].get("event") or "") + 12
                        for i in part["indices"])

    calls: list[list[dict]] = []
    room = n = 0
    for part in parts:
        s = size(part)
        if not calls or s > room or n + len(part["indices"]) > BUNDLE_EVENTS:
            calls.append([])
            room, n = budget, 0
        calls[-1].append(part)
        room -= s
        n += len(part["indices"])
    return dates, calls


def listed(call: list[dict]) -> list[tuple[str, list[dict]]]:
    """A call's events by date, in the order they are numbered."""
    return [(p["of"]["date"], [p["of"]["events"][i] for i in p["indices"]]) for p in call]


def record(call: list[dict], groups) -> None:
    """File a call's answer under its dates. A group is numbered across the whole call; a duplicate
    of another date than the event it is said to repeat is ignored."""
    where = [(part["of"], i) for part in call for i in part["indices"]]

    def at(n):
        return where[n] if isinstance(n, int) and not isinstance(n, bool) and 0 <= n < len(where) else None

    for g in groups if isinstance(groups, list) else []:
        keep = at(g.get("keep")) if isinstance(g, dict) else None
        if keep is None:
            continue
        dups = g.get("duplicates") if isinstance(g.get("duplicates"), list) else []
        found = [at(n) for n in dups]
        keep[0]["groups"].append({"keep": keep[1],
                                  "duplicates": [f[1] for f in found if f and f[0] is keep[0]]})


def apply(dates: list[dict]) -> None:
    """Write each date's surviving events and remove the files merged into it. A date whose call
    failed is left as it stood, so the next run compares it again: writing it out unfolded would
    keep its repeats for good (#250)."""
    for d in dates:
        if d["failed"] or not d["events"]:
            continue
        kept = select_kept(d["events"], d["groups"])
        write_text_atomic(d["canonical"], "\n".join(json.dumps(e, ensure_ascii=False) for e in kept) + "\n")
        for raw in d["raw"]:
            raw.unlink(missing_ok=True)


def select_kept(events: list[dict], groups) -> list[dict]:
    """The events left once the model's `groups` are folded, in their order. Each survivor carries
    the entity ids of the events folded into it (#237). An event the model never placed is kept,
    and so are all of them when the answer is unusable: this must never lose one."""
    if not isinstance(groups, list):
        return events
    n = len(events)
    survivors: dict[int, list[int]] = {}   # keep index -> its duplicate indices
    for g in groups:
        if not isinstance(g, dict):
            continue
        ki = g.get("keep")
        if not timeline._valid_index(ki, n) or ki in survivors:
            continue
        dups = g.get("duplicates")
        # Two events are the same only when both ends of their dates match (D330): a range and a
        # single date filed under the same start, or two ranges ending apart, are never folded.
        end = timeline.event_end(events[ki])
        survivors[ki] = [di for di in dups if timeline._valid_index(di, n) and di != ki
                         and timeline.event_end(events[di]) == end] if isinstance(dups, list) else []
    dropped = {di for dups in survivors.values() for di in dups}

    kept: list[dict] = []
    for i, ev in enumerate(events):
        if i in survivors:
            merged = dict(ev)
            entity_ids = list(merged.get("entity_ids", []))
            for di in survivors[i]:
                for eid in events[di].get("entity_ids", []):
                    if eid not in entity_ids:
                        entity_ids.append(eid)
            if "entity_ids" in merged or entity_ids:
                merged["entity_ids"] = entity_ids
            kept.append(merged)
        elif i not in dropped:
            kept.append(ev)   # model never placed it — keep rather than lose it
    return kept or events


# ── months holding events dated to the month and to a day ─────────────────────────

def _months_path(vault: Path) -> Path:
    return vault / ".watchdog" / "timeline-months.json"


def _month_mark(group: dict) -> str:
    said = sorted(timeline.line_key(e) for e in group["coarse"] + group["precise"])
    return hashlib.sha256("\n".join(said).encode()).hexdigest()[:16]


def months_to_compare(vault: Path) -> list[dict]:
    """`timeline.month_precision_groups`, less the months already compared with these same events.
    A month's `ask` lists the events dated only to the month that share something with a dated one."""
    done = _read_json_or(_months_path(vault), {})
    done = done if isinstance(done, dict) else {}
    out = []
    for group in timeline.month_precision_groups(vault):
        if done.get(group["month"]) == _month_mark(group):
            continue
        precise = [_Signs(e) for e in group["precise"]]
        ask = [i for i, e in enumerate(group["coarse"])
               for s in [_Signs(e)] if any(s.shares(p) for p in precise)]
        out.append({**group, "ask": ask})
    return out


def mark_months(vault: Path, months: list[str]) -> None:
    """Note that `months` were compared as they now stand."""
    if not months:
        return
    done = _read_json_or(_months_path(vault), {})
    done = done if isinstance(done, dict) else {}
    now = {g["month"]: g for g in timeline.month_precision_groups(vault)}
    for m in months:
        if m in now:
            done[m] = _month_mark(now[m])
        else:
            done.pop(m, None)
    write_json_atomic(_months_path(vault), done)
