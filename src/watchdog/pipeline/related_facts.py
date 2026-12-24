"""Which of an entity's stored facts new ones are checked against (D507).

An entity named in hundreds of documents holds thousands of facts, and sending them all for every
new document made a small addition cost more to check than to read. `select` keeps those most like
each new fact, so the cost stops growing with the investigation. Two facts that contradict each
other are about the same thing but differ on a date or a figure, so wording counts too."""

from __future__ import annotations

import math
from collections import Counter

from watchdog.pipeline.timeline_dedup import Signs

# An entity with this many stored facts or fewer has them all sent, and a longer record is filled up
# to it. Set high on purpose: of the sample investigation's six planted conflicts hidden among 484
# facts, five were in the 25 closest and one, worded with nothing in common, only in the 84 closest.
ALL_UP_TO = 200
# Stored facts kept for each new one, whatever the total comes to.
PER_NEW_FACT = 25


def _marks(fact: dict, entity: str) -> dict[str, float]:
    """What a fact can have in common with another, each with a weight before its rarity counts."""
    s = Signs({"event": fact.get("fact"), "date": fact.get("date"), "date_end": fact.get("date_end"),
               "entity_ids": fact.get("entities")})
    out = {f"w:{stem(w)}": 1.0 for w in s.words}
    out |= {f"n:{n}": 1.5 for n in s.figures}
    out |= {f"e:{e}": 1.5 for e in s.entities if e != entity}
    if fact.get("date"):
        out[f"d:{fact['date']}"] = 1.0
    return out


def stem(word: str) -> str:
    """A word without its common endings, so "paid" and "pays" differ but "payment" and "payments",
    "resigned" and "resigns" do not."""
    for end in ("ing", "ed", "es", "s"):
        if word.endswith(end) and len(word) - len(end) >= 4:
            return word[:-len(end)]
    return word


def select(new: list[dict], stored: list[dict], entity: str) -> list[dict]:
    """The facts of `stored` to show beside `new`, in their order: all of a short list, and of a
    longer one the closest to each new fact, filled up to `ALL_UP_TO` with the next closest."""
    if len(stored) <= ALL_UP_TO or not new:
        return stored
    held = [_marks(f, entity) for f in stored]
    seen_in = Counter(m for marks in held for m in marks)
    rarity = {m: math.log(len(stored) / n) for m, n in seen_in.items()}
    where: dict[str, list[int]] = {}
    for i, marks in enumerate(held):
        for m in marks:
            where.setdefault(m, []).append(i)

    chosen: set[int] = set()
    best: dict[int, float] = {}
    for f in new:
        score: dict[int, float] = {}
        for m, weight in _marks(f, entity).items():
            for i in where.get(m, ()):
                score[i] = score.get(i, 0.0) + weight * rarity[m]
        # A long fact shares more words with everything, so a match counts by how much of it matched.
        ranked = sorted(((s / math.sqrt(len(held[i])), i) for i, s in score.items() if s > 0), reverse=True)
        chosen.update(i for _s, i in ranked[:PER_NEW_FACT])
        for s, i in ranked:
            best[i] = max(best.get(i, 0.0), s)
    # The newest first among those that share nothing with any new fact.
    rest = sorted((i for i in range(len(stored)) if i not in chosen),
                  key=lambda i: (best.get(i, 0.0), i), reverse=True)
    chosen.update(rest[:max(0, ALL_UP_TO - len(chosen))])
    return [stored[i] for i in sorted(chosen)]
