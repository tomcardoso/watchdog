"""Whether model prose is supported by the facts it rests on, checked by code (D516).

A citation used to show only that a fact exists. Two checks here say more, with no model call:

* `check_claims` reads prose whose sentences cite facts (an entity summary, a briefing, the story
  so far) and marks a sentence that gives a figure, a date or a name its cited facts do not hold,
  or whose every citation was dropped. The mark is written into the text, after the sentence, as
  `*(check: …)*`, so it shows in Obsidian and the app alike.
* `source_summary` works the other way: a document's summary is written without citations, so each
  of its sentences is matched to the document's own facts by the words, figures and dates they
  share, and cites the ones it plainly restates. A figure none of the document's facts hold is
  marked as above.

Neither check can say that a sentence is true: it can have the right figure and the wrong
meaning. A sentence with no citation is left alone (D283). Rounding is allowed for, since the
prompts ask for it, and so is a sum or difference of two cited figures.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from watchdog.pipeline import passages
from watchdog.pipeline.figure_verify import _GROUPED_NUM_RE, _YEAR_RE, _normalize_token

# A sentence ends at . ! or ?, any closing quotation mark or bracket, and any citations that follow.
_CITES = r"(?:[ \t]*\[\s*f:[^\]\n]*\])*"
# One before a small letter is inside a sentence ("Northgate Ltd. was paid").
_END_RE = re.compile(rf"[.!?][\"'”’)\]]*{_CITES}(?=\s*$|\s+[^a-zß-ÿ\s])|\n+")
_BULLET_RE = re.compile(r"^\s*(?:[-*]|\d+\.)\s+")

# Bare counts up to this are words in all but form ("the 3 directors") and are not checked.
_SMALL = 12
_MORE_RE = re.compile(r"(?:more than|over|at least|above|exceed\w*|upwards of|as much as)\s+[$€£]?\s*$", re.I)
_LESS_RE = re.compile(r"(?:less than|under|below|nearly|almost|up to|as many as|just short of)\s+[$€£]?\s*$", re.I)
# A name: two or more capitalized words, with the small words that join them.
_NAME_RE = re.compile(r"\b[A-ZÀ-Þ][\w’'&.-]*(?:\s+(?:of|the|and|de|du|la|le|van|von|for|&)(?=\s+[A-ZÀ-Þ])"
                      r"|\s+[A-ZÀ-Þ][\w’'&.-]*)+")
_NAME_STOP = frozenset("the of and for de du la le van von mr mrs ms dr hon a an in on at by inc ltd "
                       "llc corp co limited incorporated corporation company".split())
_MAX_SHOWN = 3


def sentences(text: str) -> list[str]:
    """`text` cut into sentences, each with the citations and white space that follow it, so
    joining them gives `text` back."""
    out, start = [], 0
    for m in _END_RE.finditer(text or ""):
        if m.group(0)[0] == "." and passages._abbreviation_at(text, m.start()):
            continue
        end = m.end()
        while end < len(text) and text[end] in " \t":
            end += 1
        out.append(text[start:end])
        start = end
    if start < len(text or ""):
        out.append(text[start:])
    return out


# ── figures and dates ────────────────────────────────────────────────────────────────────────

def _decimal(token: str) -> Decimal | None:
    try:
        return Decimal(token)
    except InvalidOperation:
        return None


# What a link shows, without where it goes; and digits that are part of a number for a file, a
# parcel or a road, not a quantity.
_LINK_RE = re.compile(r"\[\[(?:[^\]|\n]*\|)?([^\]\n]*)\]\]")
_CODE_RE = re.compile(r"\b(?=[\w./-]*\d)[A-Za-z]*\d*(?:[-/][A-Za-z0-9]+)+\b")


def _figures(text: str) -> tuple[list[tuple[str, Decimal, str]], set[str], set[str]]:
    """The figures of a sentence as (as written, value, words before it), its dates as ISO days
    and months, and its bare years."""
    dates, rest = passages._date_tokens(text)
    rest = _CODE_RE.sub(lambda m: " " * len(m[0]), rest)
    figures, years = [], set()
    taken: list[tuple[int, int]] = []
    for m in passages._SCALE_RE.finditer(rest):
        value = _decimal(m[1].replace(",", ""))
        if value is not None:
            figures.append((m[0], value.scaleb(passages._SCALE[m[2].lower()]), rest[:m.start()]))
            taken.append(m.span())
    for m in _GROUPED_NUM_RE.finditer(rest):
        if any(a <= m.start() < b for a, b in taken):
            continue
        token = _normalize_token(m[0])
        if _YEAR_RE.match(m[0]):
            years.add(m[0])
            continue
        value = _decimal(token)
        before, after = rest[max(0, m.start() - 24):m.start()], rest[m.end():m.end() + 9]
        if value is None or (before[-1:].isalpha() or after[:1].isalpha()):
            continue            # part of a file number or a name, not a quantity
        plain = not re.search(r"[$€£]\s*$", before) and not re.match(r"\s*(?:%|per ?cent)", after)
        address = plain and re.match(r"\s+[A-ZÀ-Þ][a-zß-ÿ]", rest[m.end():m.end() + 4])
        if plain and value <= _SMALL or address:
            continue
        figures.append((m[0], value, before))
    return figures, dates, years


def _precision(raw: str, value: Decimal) -> Decimal:
    """One unit of the last digit the figure gives: 10,000 for 510,000, 0.1 million for 3.9 million."""
    digits = re.match(r"[\d,.  ]+", raw)
    token = _normalize_token(digits.group(0).strip(" ,.")) if digits else raw
    stated = _decimal(token) or value
    decimals = len(token.split(".")[1]) if "." in token else 0
    unit = Decimal(1).scaleb(-decimals)
    if not decimals:
        zeros = len(token) - len(token.rstrip("0"))
        unit = Decimal(1).scaleb(zeros)
    return unit * (value / stated) if stated else unit


def _held(raw: str, value: Decimal, before: str, known: set[Decimal]) -> bool:
    # What the figure can stand for at the precision it is given: rounded, or cut short.
    unit = _precision(raw, value)
    if any(value - unit / 2 <= k < value + unit for k in known):
        return True
    if _MORE_RE.search(before):
        return any(value <= k < value * 2 for k in known)
    if _LESS_RE.search(before):
        return any(value / 2 < k <= value for k in known)
    return False


def _known_values(texts: list[str]) -> set[Decimal]:
    out: set[Decimal] = set()
    for t in texts:
        found, _dates, years = _figures(t)
        out |= {v for _raw, v, _b in found} | {Decimal(y) for y in years}
        # Small counts and digits inside a file number are facts too, for a sentence that gives them.
        out |= {v for v in map(_decimal, map(_normalize_token, _GROUPED_NUM_RE.findall(t))) if v is not None}
    return out


def _known_dates(facts: list[dict]) -> set[str]:
    """Every day, month and year the facts and their documents give, as ISO prefixes."""
    out: set[str] = set()
    for f in facts:
        found, rest = passages._date_tokens(" ".join(str(f.get(k) or "") for k in ("fact", "date_text", "title")))
        found |= {str(f[k]) for k in ("date", "date_end") if f.get(k)}
        found |= set(re.findall(r"(?<!\d)(?:1[5-9]|20|21)\d\d(?!\d)", rest))
        dated, plain = passages._date_tokens(str(f.get("doc_date") or ""))
        found |= dated | set(re.findall(r"\b\d{4}\b", plain))
        for d in found:
            out |= {d, d[:7], d[:4]}
    return out


# ── names ────────────────────────────────────────────────────────────────────────────────────

def _fold(text: str) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower().replace("’", "'")


def _name_words(name: str) -> set[str]:
    words = (w.strip(".'-&") for w in re.split(r"[\s,/]+", re.sub(r"'s\b", "", _fold(name))))
    return {w for w in words if len(w) > 2 and w not in _NAME_STOP}


def _unknown_names(sentence: str, pool: set[str]) -> list[str]:
    """The full names in `sentence` none of whose words are in `pool`."""
    out = []
    for m in _NAME_RE.finditer(passages._date_tokens(sentence)[1]):
        name = m.group(0).strip(" .,'’")
        words = _name_words(name)
        # A sentence's own first word is capitalized whatever it is.
        if not sentence[:m.start()].strip(" \"“'(*_-"):
            words -= _name_words(name.split()[0])
        if len(words) >= 2 and not words & pool:
            out.append(name)
    return out


def name_pool(facts: list[dict], entities: dict | None = None) -> set[str]:
    """Every word the facts, their documents' titles and types and their entities' names use."""
    texts = []
    for f in facts:
        texts += [f.get("fact"), f.get("title"), f.get("document_type")]
        for eid in f.get("entities") or []:
            rec = (entities or {}).get(eid) or {}
            texts += [rec.get("name"), *(rec.get("aliases") or [])]
    return {w for t in texts if t for w in _name_words(str(t))}


# ── the checks ───────────────────────────────────────────────────────────────────────────────

def unsupported(sentence: str, facts: list[dict]) -> list[str]:
    """The figures and dates `sentence` gives that `facts` do not hold, as written."""
    figures, dates, years = _figures(sentence)
    known = _known_values([str(f.get("fact") or "") for f in facts])
    pairs = sorted(known)[:60]
    sums = {a + b for i, a in enumerate(pairs) for b in pairs[i + 1:]} | {b - a for i, a in enumerate(pairs) for b in pairs[i + 1:]}
    out = [raw for raw, v, before in figures if not _held(raw, v, before, known) and v not in sums]
    have = _known_dates(facts)
    # A full date also yields its month, so only the most exact form of each is checked.
    exact = {d for d in dates if not (len(d) == 7 and any(o != d and o.startswith(d) for o in dates))}
    out += [_spoken(d) for d in sorted(exact) if d not in have]
    out += [y for y in sorted(years) if y not in have and Decimal(y) not in known]
    return list(dict.fromkeys(out))


def _spoken(iso: str) -> str:
    import datetime
    if len(iso) == 10:
        d = datetime.date.fromisoformat(iso)
        return f"{d:%B} {d.day}, {d.year}"
    return f"{datetime.date(int(iso[:4]), int(iso[5:7]), 1):%B %Y}"


def mark(problems: list[str], where: str) -> str:
    """The note a checked sentence ends with."""
    shown = [f"“{p}”" for p in problems[:_MAX_SHOWN]]
    listed = shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"
    return f" *(check: {listed} {'is' if len(shown) == 1 else 'are'} not in {where})*"


NO_SOURCE = " *(check: source not found)*"


def _append(sentence: str, note: str) -> str:
    body = sentence.rstrip()
    return body + note + sentence[len(body):]


def _also(sentence: str, problems: list[str], others: list[tuple[str, dict]]) -> list[str]:
    """Refs of facts the prose was written from that hold what the sentence's own citations do
    not, when they are plainly about the same thing: they share two or more of its other words."""
    want = {t for t in passages.tokens(sentence) if not t.startswith(("#", "@"))}
    added = []
    for problem in problems:
        close = [(len(want & set(passages.tokens(f.get("fact") or ""))), ref) for ref, f in others
                 if not unsupported(problem, [f])]
        shared, ref = max(close, key=lambda c: c[0], default=(0, None))
        if shared >= 2 and ref not in added:
            added.append(ref)
    return added


def check_claims(text: str, refs: dict, lookup, entities: dict | None = None,
                 stats: dict | None = None) -> str:
    """`text`, whose sentences cite facts as `[f:3a9c]`, with a note after each sentence its own
    cited facts do not bear out. `refs` and `lookup` are those of `citations.render_short`, which
    runs next. A figure or date the cited facts lack but another fact in `refs` gives, about the
    same thing, gets that fact's citation instead of a note. `stats` counts `checked`, `flagged`
    and `completed` sentences."""
    from watchdog.pipeline import citations
    refs = {str(k).lower(): v for k, v in (refs or {}).items()}
    # Every fact the prose was written from. A name is introduced once and used again, so names are
    # held against all of them; figures and dates against the sentence's own citations.
    every = [(r, f) for r, fid in refs.items() if (f := lookup(fid))]
    pool = name_pool([f for _r, f in every], entities)

    def count(key: str) -> None:
        if stats is not None:
            stats[key] = stats.get(key, 0) + 1

    out = []
    for para in re.split(r"(\n{2,})", text or ""):
        parts = sentences(para)
        cited = [[f for r in citations.short_refs_in(s) if (fid := refs.get(r)) and (f := lookup(fid))]
                 for s in parts]
        for s, facts in zip(parts, cited):
            if not citations.short_refs_in(s):
                out.append(s)
                continue
            count("checked")
            if not facts:
                count("flagged")
                out.append(_append(s, NO_SOURCE))
                continue
            plain = _LINK_RE.sub(r"\1", citations.SHORT_RUN_RE.sub("", _BULLET_RE.sub("", s)))
            if bad := unsupported(plain, facts):
                if more := _also(plain, bad, [(r, f) for r, f in every if f not in facts]):
                    count("completed")
                    at = list(citations.SHORT_RUN_RE.finditer(s))[-1].end()
                    s = s[:at] + "".join(f"[{r}]" for r in more) + s[at:]
                    facts = facts + [f for r, f in every if r in more]
                    bad = unsupported(plain, facts)
            if bad := bad + _unknown_names(plain, pool):
                count("flagged")
                s = _append(s, mark(bad, "the cited fact" if len(facts) == 1 else "the cited facts"))
            out.append(s)
    return "".join(out)


# ── a document's summary ─────────────────────────────────────────────────────────────────────

_MATCH_MIN = 0.5        # share of a sentence's weight one or more facts must hold between them
_GAIN_MIN = 0.15        # what a further fact must add to be cited too
_CITE_MAX = 4


def renderer(refs: dict, facts: dict, entities: dict, stats: dict):
    """The one way a model's cited prose becomes a page's: a function that takes a passage, stops
    it forging a link, checks each sentence against the facts it cites (`check_claims`) and turns
    its short refs into links. `facts` holds the current facts by D271 id."""
    from watchdog.pipeline import citations
    from watchdog.pipeline.write_vault import _defang_links

    def cited(text) -> str:
        if not isinstance(text, str):
            return ""
        text = check_claims(_defang_links(text), refs, facts.get, entities, stats)
        return citations.render_short(text, refs, facts.get, stats)[0].strip()
    return cited


def source_summary(summary: str, facts: list[dict]) -> str:
    """A document's summary with each sentence citing the facts of that document it restates, as
    links. `facts` are `FactIndex.document_facts` rows. A sentence no fact clearly matches stays
    as written; one giving a figure or date found in none of them is marked."""
    import math

    from watchdog.pipeline import citations
    rows = [(f, set(passages.tokens(f.get("fact") or ""))) for f in facts if f.get("note")]
    if not rows or not (summary or "").strip():
        return summary or ""
    df: dict[str, int] = {}
    for _f, toks in rows:
        for t in toks:
            df[t] = df.get(t, 0) + 1

    def weight(token: str, strong: bool) -> float:
        return math.log(1 + len(rows) / (1 + df.get(token, 0))) * (2.0 if strong else 1.0) + 0.1

    out = []
    for s in sentences(summary):
        plain = s
        want = {t: weight(t, strong) for t, strong in passages.tokens(s).items()}
        total = sum(want.values())
        chosen: list[dict] = []
        held: set[str] = set()
        while total and len(want) >= 3 and len(chosen) < _CITE_MAX:
            best, gain = None, 0.0
            for f, toks in rows:
                g = sum(want[t] for t in want if t in toks and t not in held) / total
                if g > gain and f not in chosen:
                    best, gain = (f, toks), g
            if best is None or gain < (_GAIN_MIN if chosen else 0.25):
                break
            chosen.append(best[0])
            held |= best[1] & set(want)
        if not total or sum(want[t] for t in held) / total < _MATCH_MIN:
            chosen = []
        if links := "; ".join(dict.fromkeys(citations.link(f) for f in chosen)):
            body = s.rstrip()
            words = body.rstrip(".!?")
            s = f"{words} ({links}){body[len(words):]}{s[len(body):]}"
        bad = unsupported(plain, facts)
        out.append(_append(s, mark(bad, "any fact recorded from this document")) if bad else s)
    return "".join(out)
