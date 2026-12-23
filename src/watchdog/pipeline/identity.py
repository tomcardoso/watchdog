"""When two entity records are the same real-world thing: the confidence tiers (D279).

Every automatic join of two entity records goes through `classify`, which returns a tier:

* **high** — merged by code and logged: the same strong identifier (a registration, licence,
  court-file or parcel number) on both, a person's same full name *plus* a shared role, employer or
  street address, or a non-person's same name when that name is specific enough to pick out one
  thing ("Northgate Civil Works Ltd.", "City of Port Calder").
* **medium** — the reconcile model judges it with both records' facts side by side: a person's same
  full name with nothing else in common, an organization's short or generic name ("the City",
  "Council"), the same words in another order, or (for anything but a person) similar names.
* **low** — never merged automatically; a "possible same" item in Review: one person's name is an
  initialled or partial form of the other's ("J. Smith" / "John Smith"), or both are the same
  short name ("Mr. Pike"); or the evidence disagrees: the same name with two different numbers of
  one kind, or the same number under two unlike names (D479).

`None` means the pair is not a candidate at all: different types, different people's names, or a
pair the reporter marked "Not the same".

Everything here is deterministic Python over what the extraction already recorded (I1): names,
aliases, roles and facts. Identifiers have no field in the extraction schema yet, so a small,
type-gated harvest reads labelled numbers out of facts that are about exactly one entity
(`harvest_identifiers`).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import NamedTuple

from watchdog.pipeline.entity_norm import fold_text as _fold, name_variants, normalize_entity_name
from watchdog.pipeline.entity_type import canonical_type
from watchdog.pipeline.role_labels import is_role_label

# ── names ─────────────────────────────────────────────────────────────────────────────────────

# Titles and offices dropped from either end of a person's name before comparing: "Mayor Robert
# Delacroix" is Robert Delacroix, "Cllr. D. Whitcombe" is D. Whitcombe. A bare "M." is *not* here:
# in English documents it is far more often an initial than "Monsieur".
_TITLES = frozenset("""
mr mrs ms miss mx dr doctor prof professor sir dame lord lady madam madame mme mlle hon honourable
honorable rt right the justice judge chief associate master mayor deputy councillor councilor cllr
coun alderman reeve senator sen minister premier president commissioner auditor clerk registrar
city integrity general sgt sergeant cst constable det detective insp inspector supt superintendent
capt captain lt col rev reverend father fr sister rabbi imam pastor mp mpp mla mna kc qc esq phd md
cpa jd llb cfa peng maitre mtre juge
""".split())
# What may follow a person's name with no comma ("John Smith QC"): letters that are never a
# surname. A title that also is one ("Sen", "Judge", "Justice", "Pastor") is left as the surname.
_POSTNOMINALS = frozenset("kc qc esq phd md cpa jd llb llm cfa peng mba frcpc rn mpp mla mna".split())
# After a comma a word is a title, an office or a profession, never the surname, unless a given
# name follows ("Judge, Aaron" keeps its meaning since "aaron" is in no list).
_AFTER_COMMA = _TITLES | _POSTNOMINALS | frozenset("""
ca cga cma fcpa fca bcl ba ma msc bsc beng meng ceo cfo coo cto president chair chairman chairwoman
chairperson chief executive financial operating officer director treasurer secretary manager vice
partner owner founder counsel lawyer solicitor barrister and avocat avocate notaire notary
""".split())
_GENERATIONAL = frozenset({"jr", "sr", "ii", "iii", "iv"})

# Words that say what kind of body or place something is rather than which one. A name made only of
# these ("the City", "Council", "City Hall", "the Court") cannot identify one thing on its own.
_GENERIC = frozenset("""
city town village township county region regional district municipality municipal province
provincial state federal national government council committee board commission authority agency
department dept ministry office bureau service services court tribunal registry police crown public
general central hall street road avenue building centre center company corporation group holdings
partners associates firm bank trust fund union association society foundation university college
school hospital clinic church project program programme plan lands land property site lot parcel
unit estate inquiry review hearing case matter proceeding application appeal investigation audit
report contract agreement bond charge account vessel staff management administration executive team
division branch section secretariat applicant applicants respondent respondents plaintiff defendant
""".split())
# A legal-form suffix makes a single distinctive word a registered name ("Acme Ltd.").
_LEGAL = frozenset("""
inc incorporated ltd limited llc llp lp corp corporation ulc plc gmbh ag sa sarl pty ltee co
""".split())
# Things known by a number within something larger ("Lot 12", "Room 200", "Motion 3"): the number
# says which one only once the larger thing is known (D480).
_NUMBERED = frozenset("""
room building ward phase exhibit highway route motion item schedule floor suite apartment apt block
section appendix tab count step stage district zone gate bay door warehouse garage tower plan file
volume part chapter page level area sector precinct division invoice cheque check order
""".split())
# A number this long is one of a series nobody else numbers ("Plan 65R-12345", "File 2021-00418").
_LONG_NUMBER = 5
# Subjects every organization has a department or committee for.
_SUBJECTS = frozenset("""
human resources finance financial legal planning works audit communications development information
technology environment environmental health safety standing executive special operations procurement
purchasing engineering transportation parks recreation infrastructure budget governance ethics
nominating compensation personnel policy economic social housing licensing building bylaw
""".split())
# The inside of a body rather than a body: with only such subjects, each town or company has one.
_INNER_BODIES = frozenset("""
department dept division branch section unit office team committee subcommittee secretariat
directorate group council board
""".split())
# Street names found in most towns: with no town, the address could be in any of them.
_COMMON_STREETS = frozenset("""
main king queen front church park victoria mill water station centre center college university elm
maple oak pine cedar first second third fourth fifth sixth seventh eighth ninth tenth high market
bridge george john william albert wellington principale notre-dame
""".split())
_STOPWORDS = frozenset({"the", "of", "and", "a", "an", "de", "du", "la", "le", "for"})


def _words(text: str) -> list[str]:
    """A name's words, a hyphenated one kept whole ("marie-claude")."""
    text = re.sub(r"['’]", "", re.sub(r"[\u2010-\u2014]", "-", text))
    return [t for t in (w.strip("-") for w in re.sub(r"[^\w\s-]|_", " ", text).split()) if t]


def _is_postnominal(segment: str) -> bool:
    """A comma-separated part of a name that holds only titles or offices: "Q.C.", "CPA", "avocat"."""
    words = _words(segment.replace(".", ""))
    return bool(words) and set(words) <= _AFTER_COMMA


def person_parts(name: str) -> tuple[tuple[str, ...], str, str]:
    """(given names, surname, generational suffix) of a person's name, titles dropped.

    "Smith, John" is read as John Smith; "R.T. Okafor" has given names ("r", "t"); a hyphenated
    name is one token, hyphen kept. Letters and offices after a comma are dropped ("John Smith,
    Q.C.", "Jean Roy, avocat"), and a title at the end only when it cannot be the surname, so
    Amartya Sen and Aaron Judge keep theirs (D480)."""
    raw = re.sub(r"\(([^)]*)\)", lambda m: "" if _is_postnominal(m.group(1)) else m.group(), _fold(name))
    segments = [p.strip() for p in raw.split(",") if p.strip()]
    segments = segments[:1] + [p for p in segments[1:] if not _is_postnominal(p)]
    raw = ", ".join(segments)
    if raw.count(",") == 1:
        last, first = (p.strip() for p in raw.split(","))
        if last and _words(first) and not set(_words(first)) <= _GENERATIONAL:
            raw = f"{first} {last}"
    # "John Smith Ph.D.": dotted letters at the end are one abbreviation when that is a title.
    raw = re.sub(r"\s((?:[a-z]+\.)+[a-z]*\.?)$",
                 lambda m: "" if m.group(1).replace(".", "") in _POSTNOMINALS else m.group(), raw)
    tokens = _words(raw)
    # "Me Jean Roy", a Quebec lawyer: only in front of a whole name.
    while tokens and (tokens[0] in _TITLES or tokens[0] == "me" and len(tokens) > 2):
        tokens.pop(0)
    suffix = ""
    while tokens and (tokens[-1] in _POSTNOMINALS or tokens[-1] in _GENERATIONAL):
        if tokens[-1] in _GENERATIONAL and not suffix:
            suffix = tokens[-1]
        tokens.pop()
    if not tokens:
        return (), "", suffix
    return tuple(tokens[:-1]), tokens[-1], suffix


def is_full_person_name(name: str) -> bool:
    """A first name and a surname, neither an initial ("John Smith", "John A. Smith")."""
    given, surname, _ = person_parts(name)
    return bool(given) and max(map(len, given[0].split("-"))) > 1 and len(surname) > 1


def _given_matches(a: str, b: str) -> bool:
    """One given name is the other, or an initial of it: "j" or "j-p" for "jean-pierre", "p" for
    "pierre". "Jean" is not "Jean-Pierre": a compound name is a name of its own."""
    if a == b or a[0] == b[0] and 1 in (len(a), len(b)):
        return True
    pa, pb = a.split("-"), b.split("-")
    return len(pa) == len(pb) > 1 and all(_given_matches(x, y) for x, y in zip(pa, pb))


def _given_compatible(short: tuple[str, ...], long: tuple[str, ...]) -> bool:
    """Every given name of `short` matches one of `long`'s, in order — equal, or an initial of it."""
    i = 0
    for tok in short:
        while i < len(long) and not _given_matches(tok, long[i]):
            i += 1
        if i == len(long):
            return False
        i += 1
    return True


def person_relation(a: str, b: str) -> str | None:
    """How two spellings of a person's name relate: ``"same-full"`` (the same full name),
    ``"same-partial"`` (the same short or initialled name), ``"partial"`` (one is an initialled or
    shortened form of the other), or None (different people's names)."""
    ga, sa, xa = person_parts(a)
    gb, sb, xb = person_parts(b)
    # The same words with and without hyphens ("Marie-Claude Bibeau" / "Marie Claude Bibeau").
    same_words = [w for t in (*ga, sa) for w in t.split("-")] == [w for t in (*gb, sb) for w in t.split("-")]
    if not sa or (sa != sb and not same_words):
        return None
    if xa and xb and xa != xb:
        return None
    if ga == gb or same_words:
        if xa != xb:
            return "partial"           # "John Smith" / "John Smith Jr.": maybe father and son
        return "same-full" if is_full_person_name(a) else "same-partial"
    short, long = (ga, gb) if len(ga) <= len(gb) else (gb, ga)
    return "partial" if _given_compatible(short, long) else None


def name_key(name: str) -> str:
    """A non-person name's comparison key: `normalize_entity_name` with a leading "the" dropped."""
    key = normalize_entity_name(name)
    return key[4:] if key.startswith("the ") else key


def name_keys(name: str) -> list[str]:
    """Every key the name answers to (`entity_norm.name_variants`), a leading "the" dropped."""
    return [k[4:] if k.startswith("the ") else k for k in name_variants(name)]


def _name_tokens(name: str) -> list[str]:
    return [t for t in normalize_entity_name(name).split() if t not in _STOPWORDS]


def core_words(name: str) -> list[str]:
    """A non-person name's words without stopwords or its legal ending, for a search that offers
    similar names (D490). Never used to join records: "Acme Ltd." and "Acme Inc." can differ."""
    return [t for t in _name_tokens(name) if t not in _LEGAL]


def is_distinctive(name: str) -> bool:
    """Whether a non-person name is specific enough to identify one thing: two words that are not
    generic ("Northgate Civil Works", "Port Calder City Council"), one such word with a legal-form
    suffix ("Acme Ltd.") or within a name of three or more words ("Office of the City Auditor"),
    or a number with another word ("Pier 9", "14 Dockside Road"). "The City", "Council", "City
    Hall" and "Acme Holdings" are not, nor is a name many places share (`_shared_by_many`) or a
    party's role ("Defendant by Counterclaim", D481)."""
    if is_role_label(name) or _shared_by_many(name):
        return False
    # Split on hyphens too: "Toronto-Dominion Bank" is two distinctive words, not one.
    tokens = [t for t in re.split(r"[^\w]+|_", _fold(name).replace("&", " and ")) if t
              and t not in _STOPWORDS]
    digits = [t for t in tokens if any(c.isdigit() for c in t)]
    words = [t for t in tokens if t not in _GENERIC and t not in _LEGAL and len(t) > 1
             and t not in digits]
    if len(words) >= 2:
        return True
    if words and (any(t in _LEGAL for t in tokens) or len(tokens) >= 3):
        return True
    return bool(digits) and len(tokens) >= 2


def _shared_by_many(name: str) -> bool:
    """A name that is proper and still belongs to many things, so it never joins two records on
    its own, even where the documents gave it as the thing's own name (D480): a short number with
    only a word for what is numbered ("Lot 12", "Room 200"), a department or committee named for
    one common subject ("Human Resources Department"), or a street address on a common or numbered
    street with no town ("100 Main Street", "20 5th Avenue"). A direction makes a numbered street
    specific enough ("1200 5 Ave NW")."""
    tokens = [t for t in re.split(r"[^\w]+|_", _fold(name).replace("&", " and ")) if t
              and t not in _STOPWORDS]
    digits = [t for t in tokens if any(c.isdigit() for c in t)]
    words = [t for t in tokens if t not in digits and len(t) > 1]
    if not words:
        return False
    if digits:
        if all(w in _GENERIC or w in _NUMBERED for w in words) and \
                max(sum(c.isdigit() for c in t) for t in digits) < _LONG_NUMBER:
            return True
        address = parse_address(name)
        if address and not address.locality and not address.postal:
            _, _, street, _, direction = address.street.split("|")
            return street in _COMMON_STREETS or (street.isdigit() and not direction)
        return False
    subjects = [w for w in words if w in _SUBJECTS and w != "resources"]
    return (len(subjects) == 1 and any(w in _INNER_BODIES for w in words)
            and all(w in _INNER_BODIES or w in _SUBJECTS or w in _GENERIC for w in words))


# ── street addresses ──────────────────────────────────────────────────────────────────────────

# One street address is often written several ways across documents: "Ave" or "Avenue", "NW" or
# "Northwest", "310-1200" or "Suite 310, 1200", with or without the town and postal code. A place
# record whose name reads as a street address is compared through `parse_address` (D388), which
# folds those spellings and keeps apart anything that names another address: a different unit,
# civic number, street, street type or direction, a conflicting postal code, or a different town.
_STREET_TYPES = {
    "avenue": "avenue", "ave": "avenue", "av": "avenue",
    "street": "street", "st": "street",
    "road": "road", "rd": "road",
    "drive": "drive", "dr": "drive",
    "boulevard": "boulevard", "blvd": "boulevard", "boul": "boulevard",
    "crescent": "crescent", "cres": "crescent", "cresc": "crescent",
    "court": "court", "ct": "court",
    "place": "place", "pl": "place",
    "lane": "lane", "ln": "lane",
    "highway": "highway", "hwy": "highway",
    "route": "route", "rte": "route",
    "rue": "rue",
    "chemin": "chemin", "ch": "chemin",
    "way": "way",
    "trail": "trail", "trl": "trail",
    "terrace": "terrace", "terr": "terrace", "tce": "terrace",
    "parkway": "parkway", "pkwy": "parkway",
    "circle": "circle", "cir": "circle",
    "square": "square", "sq": "square",
}
# Types that come before the street's name in French ("1200, rue Example"): a number before one of
# these is never a numbered street.
_FRENCH_LEAD = frozenset({"rue", "chemin", "boulevard"})
_DIRECTIONS = {
    "north": "n", "n": "n", "nord": "n",
    "south": "s", "s": "s", "sud": "s",
    "east": "e", "e": "e", "est": "e",
    "west": "w", "w": "w", "ouest": "w", "o": "w",
    "northwest": "nw", "nw": "nw", "northeast": "ne", "ne": "ne",
    "southwest": "sw", "sw": "sw", "southeast": "se", "se": "se",
}
# A direction spelled out inside a street's name ("North Shore Road") reads as its abbreviation.
_NAME_DIRECTIONS = {k: v for k, v in _DIRECTIONS.items() if len(k) > 1}
_NAME_WORDS = {"st": "saint", "ste": "sainte"}
# A unit is a number or a single letter ("Suite 310", "Unit B", "#3"), so "Ste-Catherine" is not one.
_UNIT = re.compile(r"(?:\b(?:suite|ste|unit|apt|apartment|app|appartement|bureau|room|rm)\b\.?\s*#?"
                   r"|#)\s*(\d[0-9a-z]*|[a-z]\d*)\b")
# A Canadian postal code; a digit position read by OCR as O, I or L is put back (D388).
_POSTAL_CA = re.compile(r"\b([a-z])([0-9oil])([a-z])[\s-]?([0-9oil])([a-z])([0-9oil])\b")
_ZIP = re.compile(r"\b(\d{5})(?:-(\d{4}))?\s*$")
_COUNTRY = frozenset({"canada", "usa", "us"})


class Address(NamedTuple):
    """A place name read as a street address. `street` is the comparison key (unit, civic number,
    street name, type and direction); `locality` the words after it, a trailing region code or
    country dropped; `postal` a postal code or ZIP as `(code, extension)`, or None."""

    street: str
    locality: tuple[str, ...]
    postal: tuple[str, str] | None


def _postal(text: str) -> tuple[str, tuple | None]:
    """`text` without its last postal code or ZIP, and that code."""
    found = None
    for m in _POSTAL_CA.finditer(text):
        found = m
    if found:
        g = list(found.groups())
        if sum(c.isdigit() for c in (g[1], g[3], g[5])) >= 2:
            digit = {"o": "0", "i": "1", "l": "1"}
            code = "".join(digit.get(c, c) if i % 2 else c for i, c in enumerate(g))
            return text[:found.start()] + " " + text[found.end():], (code, "")
    m = _ZIP.search(text)
    if m and re.search(r"[a-z]\W*$", text[:m.start()]):     # after a town or state, not a civic number
        return text[:m.start()], (m.group(1), m.group(2) or "")
    return text, None


def parse_address(name: str) -> Address | None:
    """`name` read as a street address, or None when it does not read as one: it must start with
    a civic number (after any unit) and name a street type. Conservative by design: anything left
    over that it cannot place (a stray number) makes it None, never a looser key."""
    text = _fold(name).replace("&", " and ")
    text, postal = _postal(text)
    units = {m.group(1) for m in _UNIT.finditer(text)}
    text = _UNIT.sub(" , ", text)
    if len(units) > 1:
        return None
    segments = [re.sub(r"[^\w]+|_", " ", s).split() for s in text.split(",")]
    tokens: list[str] = []
    for seg in segments:
        tokens += seg + [","]
    nums: list[str] = []
    i = 0
    while i < len(tokens) and (tokens[i] == "," or any(c.isdigit() for c in tokens[i])):
        if tokens[i] != ",":
            # A civic or street number never starts with 0: a "0" token after a number is the rest
            # of that number, split by OCR ("12 05" is 1205).
            if nums and tokens[i].startswith("0") and tokens[i].isdigit():
                nums[-1] += tokens[i]
            else:
                nums.append(tokens[i])
        i += 1
    if not nums or len(nums) > 3:
        return None
    rest = tokens[i:]
    cut = rest.index(",") if "," in rest else len(rest)
    seg, after = rest[:cut], [t for t in rest[cut:] if t != ","]
    canon = [_STREET_TYPES.get(t) for t in seg]
    if not seg or not any(canon):
        return None
    if canon[0] and len(nums) >= 2 and seg[0] not in _FRENCH_LEAD and canon[0] not in _FRENCH_LEAD:
        # A numbered street: "1234 56 Ave NW" is civic 1234 on 56 Avenue.
        street_name, stype, j = [nums.pop()], canon[0], 1
    else:
        last = max((k for k in range(1, len(seg)) if canon[k]), default=None)
        if canon[0] and (canon[0] in _FRENCH_LEAD or last is None):
            # French order, the type first: "rue Example Ouest".
            k = len(seg)
            while k > 2 and seg[k - 1] in _DIRECTIONS:
                k -= 1
            street_name, stype, j = seg[1:k], canon[0], k
        elif last is not None:
            street_name, stype, j = seg[:last], canon[last], last + 1
        else:
            return None
        street_name = [_NAME_WORDS.get(t, _NAME_DIRECTIONS.get(t, t)) for t in street_name]
    if len(nums) > 2 or not street_name:
        return None
    direction = ""
    while j < len(seg) and seg[j] in _DIRECTIONS:
        direction += _DIRECTIONS[seg[j]]
        j += 1
    locality = seg[j:] + after
    while locality and (locality[-1] in _COUNTRY or (len(locality[-1]) == 2 and locality[-1].isalpha())):
        locality.pop()
    if any(c.isdigit() for t in locality for c in t):
        return None
    unit = nums[0] if len(nums) == 2 else ""
    if units:
        (u,) = units
        if unit and unit != u:
            return None
        unit = u
    civic = nums[-1]
    street = "|".join((unit, civic, " ".join(street_name), stype, direction))
    return Address(street, tuple(locality), postal)


def same_address(a: Address | None, b: Address | None) -> bool:
    """Whether two parsed addresses are one: the same street key, postal codes that agree where
    both have one (a ZIP+4 against its five-digit ZIP agrees), and towns where one is the start of
    the other ("Port Calder" / "Port Calder, Westshire") or either is missing."""
    if a is None or b is None or a.street != b.street:
        return False
    pa, pb = a.postal, b.postal
    if pa and pb and (pa[0] != pb[0] or (pa[1] and pb[1] and pa[1] != pb[1])):
        return False
    la, lb = a.locality, b.locality
    n = min(len(la), len(lb))
    return la[:n] == lb[:n]


def address_key(name: str, etype: str) -> str | None:
    """A place record's street key, for indexing records by address (`write_vault.NameIndex`):
    two records with one address share it. Equal keys are a lookup, not a verdict: `classify`
    still checks postal codes and towns with `same_address`."""
    if canonical_type(etype) != "place":
        return None
    parsed = parse_address(name)
    return parsed.street if parsed else None


# ── identifiers ───────────────────────────────────────────────────────────────────────────────

# Labelled identifiers only: a bare number in a fact is far too often an amount or a date. Each
# scheme lists the entity types it can identify, so a parcel number in a fact about a company is
# never taken to be the company's.
_ID_VALUE = r"([A-Z]{0,4}[\s-]?\d[\dA-Z\-]{2,}[\dA-Z])\b"
# A company registry's label: a registry word, up to two qualifying words from a closed list, then
# the number's own word ("Corporation No.", "Company Access Number", "Company Registration
# Number", "Business Identification Number (BIN)", "Entity ID", "Corporation Key"), D388. The
# qualifiers are a closed list so "company phone number" or "business account number" never
# reads as a registration.
_REG_WORD = r"(?:incorporation|corporation|corporate|company|registration|registry|business|entity)"
_REG_QUALIFIER = (r"(?:access|registration|registry|identification|identifier|incorporation|"
                  r"corporation|corporate|company|business|entity|filing)")
_ID_TERM = r"(?:(?:number|num|no|id|key|identifier)\b\.?|#)(?:\s*\([A-Z]{2,5}\))?"
# A year or a date after a label is a date the sentence mentions, never an identifier.
_DATE_LIKE = re.compile(r"(?:19|20)\d\d|(?:19|20)\d\d-\d\d?-\d\d?|\d\d?-\d\d?-(?:19|20)?\d\d")
# A Canadian business number, with or without its program account ("12345 6789 RT0001").
_BN = r"(\d(?:[ -]?\d){8}(?:[ -]?R[A-Z][ -]?\d{4})?)(?![\dA-Z])"
# Registrations that are not the company's own: a vehicle's, a trademark's.
_NOT_ITS_OWN = r"(?<!vehicle )(?<!aircraft )(?<!trademark )(?<!vessel )(?<!lobbyist )"
_BUSINESS_LABEL = (r"(?:business(?:\s+(?:identification|registration))?\s+" + _ID_TERM
                   + r"|\b(?:GST|HST|GST/HST|charit(?:y|able))(?:\s+registration)?\s+" + _ID_TERM + ")")
_SCHEMES: list[tuple[str, str, frozenset[str], re.Pattern]] = [
    ("business", "business number", frozenset({"organization"}), re.compile(
        r"\b" + _BUSINESS_LABEL + r"\s*:?\s*(?:(?:is|was)\s+)?" + _BN, re.IGNORECASE)),
    ("registration", "registration number", frozenset({"organization"}), re.compile(
        _NOT_ITS_OWN + r"\b" + _REG_WORD + r"(?:'s)?(?:\s+" + _REG_QUALIFIER + r"){0,2}\s+" + _ID_TERM
        # "number is 5551234": the verb is not a letter prefix of the number.
        + r"\s*:?\s*(?:(?:is|was)\s+)?" + _ID_VALUE, re.IGNORECASE)),
    ("licence", "licence number", frozenset({"person", "organization"}), re.compile(
        r"\blicen[cs]e\s+(?:no\.?|number|#)\s*:?\s*" + _ID_VALUE, re.IGNORECASE)),
    ("court-file", "court file number", frozenset({"proceeding"}), re.compile(
        r"\b(?:court\s+)?(?:file|docket)\s+(?:no\.?|number|#)?\s*:?\s*" + _ID_VALUE, re.IGNORECASE)),
    ("parcel", "parcel identifier", frozenset({"place", "asset"}), re.compile(
        r"\b(?:PID|PIN|parcel\s+(?:identifier|number|no\.?)|roll\s+(?:number|no\.?))\s*:?\s*"
        + _ID_VALUE, re.IGNORECASE)),
]
_SCHEME_LABELS = {s: label for s, label, _, _ in _SCHEMES}
# What kind of licence or parcel number a label names, read from the word before it: a driver's
# licence and a realtor's are two numbers for one person, not two people (D479).
_LICENCE_KIND = re.compile(r"([a-z]+)(?:['’]?s)?\s*$", re.IGNORECASE)
_NOT_A_KIND = frozenset("the a an his her their its this that under with has had held holds of and new "
                        "old same valid current was is".split())
# Numbers one thing holds several of at once, so two different ones say nothing: a company's
# licences, a property's parcels.
_MANY_PER_THING = frozenset({("licence", "organization"), ("parcel", "place"), ("parcel", "asset")})
# A court file number written into a proceeding's own name ("Court File JR-2022-0481").
_DOCKET_IN_NAME = re.compile(r"\b[A-Z]{1,4}-\d{2,4}-\d{2,}(?:-[A-Z0-9]+)*\b")


def _id_value(raw: str, scheme: str = "") -> str:
    """A number as it is compared: spaces and hyphens gone, and what one register prints and
    another leaves off (D479): a business number's program account (RC0001), a federal
    corporation number's check digit, leading zeros, an Ontario court file's office suffix."""
    text = raw.strip().upper()
    if scheme == "court-file":
        text = re.sub(r"^([A-Z]{1,4}-\d{2,4}-\d{4,})-(?:0000|00[A-Z]{2})$", r"\1", text)
    if scheme == "registration":
        text = re.sub(r"^(\d{6,7})-\d$", r"\1", text)
    text = re.sub(r"[\s\-]", "", text)
    if scheme in ("business", "registration"):
        text = re.sub(r"^(\d{9})R[A-Z]\d{4}$", r"\1", text)
        if text.isdigit():
            text = text.lstrip("0") or text
    return text


def scheme_label(scheme: str) -> str:
    return _SCHEME_LABELS.get(scheme.split(":")[0], scheme)


def _kinded(scheme: str, before: str, matched: str) -> str:
    """`scheme` with the kind its label names ("licence:driver", "parcel:pin"), or as it is."""
    if scheme == "licence":
        m = _LICENCE_KIND.search(before)
        kind = _fold(m.group(1)).rstrip("s") if m else ""
        return f"licence:{kind}" if kind and kind not in _NOT_A_KIND else scheme
    if scheme == "parcel":
        return "parcel:" + re.split(r"[^a-z]", matched.lower())[0]
    return scheme


def harvest_identifiers(etype: str, names: list[str], facts: list[dict]) -> dict[str, set[str]]:
    """Identifiers for one entity: labelled numbers in the facts about it alone, and a court file
    number in a proceeding's own name. `facts` are key facts already narrowed to this entity; a
    fact tagged to several entities is skipped, since its number could belong to any of them."""
    etype = canonical_type(etype)
    out: dict[str, set[str]] = {}
    for fact in facts:
        if len(fact.get("entities") or []) != 1:
            continue
        text = fact.get("fact") or ""
        taken: list[tuple[int, int]] = []       # a business number is not also a registration
        for scheme, _, types, pattern in _SCHEMES:
            if etype in types:
                for m in pattern.finditer(text):
                    if _DATE_LIKE.fullmatch(m.group(1).strip()) or \
                            any(a < m.end(1) and m.start(1) < b for a, b in taken):
                        continue
                    taken.append(m.span(1))
                    out.setdefault(_kinded(scheme, text[:m.start()], m.group()), set()).add(
                        _id_value(m.group(1), scheme))
    if etype == "proceeding":
        for name in names:
            for m in _DOCKET_IN_NAME.finditer(name or ""):
                out.setdefault("court-file", set()).add(_id_value(m.group(), "court-file"))
    return out


def numbers_by_entity(artifact: dict, types: dict[str, str]) -> dict[str, dict[str, set[str]]]:
    """The identifiers each entity of one extraction is given in its own facts, by entity id.
    `types` holds the ids to read, each with its type."""
    facts: dict[str, list[dict]] = {}
    for fact in (artifact.get("document") or {}).get("key_facts") or []:
        tags = fact.get("entities") or []
        if len(tags) == 1 and tags[0] in types:
            facts.setdefault(tags[0], []).append(fact)
    out = {eid: harvest_identifiers(types[eid], [], own) for eid, own in facts.items()}
    return {eid: found for eid, found in out.items() if found}


def shared_identifier(a: dict[str, set[str]], b: dict[str, set[str]]) -> tuple[str, str] | None:
    """A number both hold, as (scheme, value): of the same kind, or of one family where a document
    did not say which ("licence number" against "driver's licence number")."""
    for sa in sorted(a):
        for sb in sorted(b):
            family = sa.split(":")[0]
            if family == sb.split(":")[0] and (sa == sb or sa == family or sb == family):
                if both := sorted(a[sa] & b[sb]):
                    return family, both[0]
    return None


def different_identifier(etype: str, a: dict[str, set[str]], b: dict[str, set[str]]) -> tuple | None:
    """Two numbers of the same kind that differ, as (scheme, a's, b's), for a kind of which one
    thing normally has one (`_MANY_PER_THING`)."""
    for scheme in sorted(set(a) & set(b)):
        if (scheme.split(":")[0], etype) not in _MANY_PER_THING and not a[scheme] & b[scheme]:
            return scheme, min(a[scheme]), min(b[scheme])
    return None


# ── profiles: what the documents say about one entity record ──────────────────────────────────

# Relationship words that carry no identifying signal, and residence words that are too weak to
# tell two people apart (two John Smiths can both live in Port Calder).
_REL_STOP = frozenset({"of", "at", "the", "for", "to", "with", "by", "on", "in", "a", "an", "as",
                       "and", "from", "is", "was", "former", "formerly", "previous", "current"})
_REL_WEAK = frozenset({"resident", "resides", "lives", "living", "located", "based", "born",
                       "citizen", "native"})
FACT_CAP = 6
# Documents read for one registered entity's facts and identifiers (`Evidence.registry_profile`).
PROFILE_DOCS = 60


def _rel_tokens(relationship: str) -> frozenset[str]:
    # A hyphenated role is one word: a vice-president is not a president.
    joined = re.sub(r"(?<=\w)-(?=\w)", "", relationship or "")
    return frozenset(t for t in normalize_entity_name(joined).split()
                     if t not in _REL_STOP and t not in _REL_WEAK)


class Profile:
    """One entity record as the documents describe it: names, relations, facts and identifiers."""

    def __init__(self, eid: str, name: str, etype: str):
        self.id = eid
        self.name = name
        self.type = canonical_type(etype)
        self.surfaces: list[str] = [name]
        self.relations: dict[str, dict] = {}     # target id -> {"names", "types", "rels"}
        self.facts: list[dict] = []              # {"id", "fact", "page", "sha", "title", "date", "mark"}
        self.documents: list[str] = []
        self.identifiers: dict[str, set[str]] = {}
        # name_key -> the kinds documents gave that name: "proper" or "stand-in" (D401).
        self.name_kinds: dict[str, set[str]] = {}

    def mark_name(self, name: str, kind) -> None:
        """Record what a document said `name` is: its own name or a stand-in for one (D401)."""
        if name and kind in NAME_KINDS:
            self.name_kinds.setdefault(name_key(name), set()).add(kind)

    def add_surface(self, name: str) -> None:
        """Another name for this record. A party's role in a document is not one (D481)."""
        if name and not is_role_label(name) and name.lower() not in {s.lower() for s in self.surfaces}:
            self.surfaces.append(name)

    def add_relation(self, target_id: str, relationship: str, target_name: str, target_type: str) -> None:
        if not target_id or target_id == self.id:
            return
        r = self.relations.setdefault(target_id, {"name": target_name or target_id,
                                                  "type": canonical_type(target_type or ""),
                                                  "rels": {}})
        if target_name and r["name"] == target_id:
            r["name"] = target_name
        if target_type and r["type"] == canonical_type(""):
            r["type"] = canonical_type(target_type)
        if relationship:
            r["rels"].setdefault(relationship, _rel_tokens(relationship))

    def absorb(self, other: "Profile") -> None:
        """Fold `other` in — the record after a merge, for the next comparison in the same pass."""
        for s in other.surfaces:
            self.add_surface(s)
        for tid, r in other.relations.items():
            mine = self.relations.setdefault(tid, {"name": r["name"], "type": r["type"], "rels": {}})
            for rel, toks in r["rels"].items():
                mine["rels"].setdefault(rel, toks)
        for key, kinds in other.name_kinds.items():
            self.name_kinds.setdefault(key, set()).update(kinds)
        known = {f["id"] for f in self.facts}
        self.facts += [f for f in other.facts if f["id"] not in known]
        self.documents += [d for d in other.documents if d not in self.documents]
        for scheme, values in other.identifiers.items():
            self.identifiers.setdefault(scheme, set()).update(values)

    def roles_digest(self, limit: int = 8) -> list[dict]:
        out = []
        for tid, r in self.relations.items():
            for rel in r["rels"]:
                out.append({"relationship": rel, "target": r["name"]})
        return out[:limit]

    def facts_digest(self, limit: int = FACT_CAP) -> list[dict]:
        """The facts a same-name comparison shows, each with the reporter's mark as `flags` (the
        labels synthesis and the contradiction check use, so a Disputed fact reads "disputed by
        the reporter", I15)."""
        from watchdog.pipeline.synthesis_bundle import fact_flags
        out = []
        for f in self.facts[:limit]:
            d = {"document": f["title"], "date": f["date"], "page": f["page"], "fact": f["fact"][:300]}
            flags = fact_flags({"mark": f.get("mark")})
            if flags:
                d["flags"] = flags
            out.append(d)
        return out


def _street_address(name: str) -> bool:
    """A street address that places a person: one that names its town or could hardly be
    another's (D480)."""
    return bool(re.search(r"\d", name or "")) and is_distinctive(name)


def shared_attributes(a: Profile, b: Profile) -> list[dict]:
    """Relations both records hold to the same third entity that say something about who they are:
    the same role or employer (a relationship word in common), or the same street address."""
    out = []
    for tid in sorted(set(a.relations) & set(b.relations)):
        if tid in (a.id, b.id):
            continue
        ra, rb = a.relations[tid], b.relations[tid]
        common = [rel for rel, toks in ra["rels"].items()
                  if any(toks & t for t in rb["rels"].values())]
        if common:
            out.append({"relationship": common[0], "target_id": tid, "target_name": ra["name"]})
        elif ra["type"] == "place" and _street_address(ra["name"]):
            rel = next(iter(ra["rels"]), "linked to")
            out.append({"relationship": rel, "target_id": tid, "target_name": ra["name"]})
    # The same street address held as two place records ("1200 Example Ave" / "1200 Example
    # Avenue, Port Calder") is still one address (D388).
    places_b = [(tid, parse_address(r["name"])) for tid, r in b.relations.items()
                if r["type"] == "place" and tid not in a.relations and tid not in (a.id, b.id)]
    for tid, ra in a.relations.items():
        if ra["type"] != "place" or tid in b.relations or tid in (a.id, b.id):
            continue
        addr = parse_address(ra["name"])
        # Either spelling may be the one that names the town.
        if addr and any(same_address(addr, x) and (_street_address(ra["name"])
                                                   or _street_address(b.relations[t]["name"]))
                        for t, x in places_b):
            rel = next(iter(ra["rels"]), "linked to")
            out.append({"relationship": rel, "target_id": tid, "target_name": ra["name"]})
    return out


# ── the tiers ─────────────────────────────────────────────────────────────────────────────────

def pair_id(a: str, b: str) -> str:
    """The Review id of a "possible same" pair, stable whichever side is named first."""
    lo, hi = sorted((a, b))
    return "same:" + hashlib.sha1(f"{lo}|{hi}".encode("utf-8")).hexdigest()[:12]


def _verdict(tier, rule, reason, *, same_name=False, surface=None, identifier=None, shared=None):
    return {"tier": tier, "rule": rule, "reason": reason, "same_name": same_name,
            "evidence": {"surface": surface, "identifier": identifier, "shared": shared or []}}


_TYPE_WORD = {"person": "person", "organization": "organization", "public-body": "public body",
              "place": "place", "asset": "asset", "proceeding": "proceeding"}


def classify(a: Profile, b: Profile, dismissed: frozenset[str] | set[str] = frozenset()) -> dict | None:
    """The tier for joining records `a` and `b`, or None when they are not a candidate pair."""
    if a.type != b.type or a.id == b.id and a is b:
        return None
    if a.id != b.id and pair_id(a.id, b.id) in dismissed:
        return None
    held = shared_identifier(a.identifiers, b.identifiers)
    differ = None if held else different_identifier(a.type, a.identifiers, b.identifiers)
    word = _TYPE_WORD.get(a.type, "entity")

    if a.type == "person":
        best, surface = None, None
        rank = {"same-full": 3, "partial": 1, "same-partial": 1}
        for sa in a.surfaces:
            for sb in b.surfaces:
                if is_role_label(sa) or is_role_label(sb):
                    continue
                rel = person_relation(sa, sb)
                if rel and rank[rel] > rank.get(best or "", 0):
                    best, surface = rel, (sa if rel != "partial" else f"{sa} / {sb}")
        if best is None and is_role_label(a.name) and name_key(a.name) == name_key(b.name):
            best, surface = "same", a.name
        if best is None and not held:
            return None
    else:
        best, surface = None, None
        keys_b = {k for s in b.surfaces for k in name_keys(s)}
        for sa in a.surfaces:
            if keys_b & set(name_keys(sa)):
                if best != "same" or (not is_distinctive(surface) and is_distinctive(sa)):
                    best, surface = "same", sa
        if best is None and a.type == "place":
            # One street address written two ways ("1200 Example Ave NW" / "1200 Example Avenue
            # Northwest, Port Calder"), D388.
            addrs_b = [parse_address(s) for s in b.surfaces]
            surface = next((sa for sa in a.surfaces
                            if any(same_address(parse_address(sa), x) for x in addrs_b)), None)
            best = "same" if surface else None
        if best is None:
            toks_b = {frozenset(_name_tokens(s)) for s in b.surfaces}
            for sa in a.surfaces:
                if frozenset(_name_tokens(sa)) in toks_b and _name_tokens(sa):
                    best, surface = "same-tokens", sa
                    break
        best = best or "similar"

    if held:
        scheme, value = held
        both = f"Both records carry the same {scheme_label(scheme)}, {value}"
        identifier = {"scheme": scheme, "value": value}
        if best is None or (best == "similar" and not _share_a_word(a, b)):
            # A renamed company or a married name, or a number filed under the wrong record.
            return _verdict("low", "same-identifier-other-name",
                            f"{both}, under different names.", identifier=identifier)
        return _verdict("high", "same-identifier", f"{both}.",
                        same_name=best in ("same-full", "same"), surface=surface, identifier=identifier)
    if differ:
        if best not in ("same-full", "same"):
            return None          # names that only resemble each other, and different numbers
        scheme, va, vb = differ
        return _verdict("low", DIFFERENT_IDENTIFIER,
                        f"The same name, {surface}, but a different {scheme_label(scheme)}: "
                        f"{va} and {vb}.", same_name=True, surface=surface)

    if best == "same" and is_role_label(surface):
        # Two records known only by a role: each case has a plaintiff of its own (D481).
        return _verdict("medium", "stand-in-name",
                        f"The same name, {surface}, but it is a role in a case or a contract, so it "
                        f"may mean a different {word} in each.", same_name=True, surface=surface)

    if a.type == "person":
        if best == "same-full":
            shared = shared_attributes(a, b)
            if shared:
                s = shared[0]
                return _verdict("high", "same-name-shared-attribute",
                                f"Same full name, and both are recorded as {s['relationship']} "
                                f"{s['target_name']}.", same_name=True, surface=surface, shared=shared)
            return _verdict("medium", "same-name",
                            "Same full name, and nothing else in common in the documents.",
                            same_name=True, surface=surface)
        if best == "same-partial":
            return _verdict("low", "same-partial-name",
                            f"The same short name, {surface}, is not enough to tell one person from another.",
                            same_name=True, surface=surface)
        return _verdict("low", "partial-name",
                        "One name is an initialled or shortened form of the other.", surface=surface)

    if best == "same":
        # What the documents said the shared name is (D401). Read by the model that saw the name
        # in its sentence, so it replaces the word lists where every document gave it: a stand-in
        # ("the Board") never joins on its name, and a proper name joins unless many things share
        # it ("Lot 12", D480), or a different identifier or the reporter's "not the same" says
        # otherwise (both checked above).
        kind = _shared_name_kind(a, b)
        if kind == "stand-in":
            return _verdict("medium", "stand-in-name",
                            f"The same name, {surface}, but the documents use it in place of a "
                            f"name, so it may mean a different {word} in each.",
                            same_name=True, surface=surface)
        proper = next((s for s in a.surfaces if "proper" in a.name_kinds.get(name_key(s), ())
                       and "proper" in b.name_kinds.get(name_key(s), ())), None)
        if kind == "proper" and not _shared_by_many(proper):
            return _verdict("high", "proper-name",
                            f"The same name, {proper}, which the documents give as the {word}'s "
                            f"own name.", same_name=True, surface=proper)
        if is_distinctive(surface):
            return _verdict("high", "distinctive-name",
                            f"The same name, {surface}, specific enough to identify one {word}.",
                            same_name=True, surface=surface)
        return _verdict("medium", "generic-name",
                        f"The same name, {surface}, but too general to identify one {word} on its own.",
                        same_name=True, surface=surface)
    if best == "same-tokens":
        return _verdict("medium", "reordered-name", "The same words in a different order.",
                        same_name=True, surface=surface)
    return _verdict("medium", "similar-name", "Similar names.", surface=surface)


DIFFERENT_IDENTIFIER = "different-identifier"


def _share_a_word(a: Profile, b: Profile) -> bool:
    """Whether any two of the records' names share a word that is not generic."""
    def words(p: Profile) -> set[str]:
        return {t for s in p.surfaces for t in _name_tokens(s) if t not in _GENERIC and t not in _LEGAL}
    return bool(words(a) & words(b))


NAME_KINDS = ("proper", "stand-in")


def _shared_name_kind(a: Profile, b: Profile) -> str | None:
    """What the documents said the name two non-person records share is (D401): "stand-in" when
    any document gave a shared name as one, "proper" when every shared name some document marked
    was marked proper on both sides, else None, and the word lists decide as before (a record
    from before D401 carries no mark). A place whose shared name is a bare street ("Main Street",
    no civic number) or a single word ("Kingston") is left to the word lists: many towns have
    the first and share the second."""
    shared = set(a.name_kinds) & set(b.name_kinds) & {name_key(s) for s in a.surfaces} \
        & {name_key(s) for s in b.surfaces}
    if not shared:
        return None
    kinds = [a.name_kinds[k] | b.name_kinds[k] for k in shared]
    if any("stand-in" in k for k in kinds):
        return "stand-in"
    proper = [k for k in shared if "proper" in a.name_kinds[k] and "proper" in b.name_kinds[k]]
    if not proper:
        return None
    if a.type == "place" and all(_bare_street(k) or _one_word(k) for k in proper):
        return None
    return "proper"


def _one_word(key: str) -> bool:
    """A place name of one word ("Kingston", "Victoria"): a proper name, and still shared by towns
    in different provinces and countries, so it does not join two places on its own."""
    return len([w for w in re.split(r"[^\w]+", key) if w]) == 1


def _bare_street(key: str) -> bool:
    """A name made of a street and its type with no number ("main street"): shared by many towns."""
    words = re.split(r"[^\w]+", key)
    return any(w in _STREET_TYPES for w in words) and not any(c.isdigit() for c in key)


# ── reading the evidence from the vault ───────────────────────────────────────────────────────

class Evidence:
    """Builds `Profile`s from the staged and committed extractions (`.watchdog/extracted/`), the
    registry, and the merge log's id history, reading each extraction at most once.

    `staged` maps a sha to an extraction already in memory (the batch being folded), which wins
    over the file on disk so edits the fold has made are seen."""

    def __init__(self, vault: Path | None, registry: dict | None = None,
                 staged: dict[str, dict] | None = None):
        self.vault = Path(vault) if vault is not None else None
        self.registry = registry if registry is not None else {}
        self.staged = staged if staged is not None else {}
        self._cache: dict[str, dict | None] = {}
        self._former: dict[str, set[str]] | None = None
        self._dismissed: frozenset[str] | None = None
        self._marks: dict | None = None

    def marks(self) -> dict:
        """The reporter's current marks by fact id, so a Disputed fact reaches the model labelled
        (I15)."""
        if self._marks is None:
            from watchdog.pipeline import verification
            self._marks = verification.marks(self.vault) if self.vault is not None else {}
        return self._marks

    def artifact(self, sha: str) -> dict | None:
        if sha in self.staged:
            return self.staged[sha]
        if sha not in self._cache:
            data = None
            if self.vault is not None:
                try:
                    data = json.loads((self.vault / ".watchdog" / "extracted" / f"{sha}.json")
                                      .read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = None
            if len(self._cache) >= 512:     # bounded: a hub entity can span thousands of documents
                self._cache.clear()
            self._cache[sha] = data if isinstance(data, dict) else None
        return self._cache[sha]

    def former_ids(self, eid: str) -> set[str]:
        """`eid` and every id merged into it, so facts tagged under an old id still count."""
        if self._former is None:
            from watchdog.pipeline import merge_log
            self._former = merge_log.former_ids(self.vault) if self.vault is not None else {}
        return {eid} | self._former.get(eid, set())

    def dismissed(self) -> frozenset[str]:
        """Pairs the reporter marked "Not the same"."""
        if self._dismissed is None:
            if self.vault is None:
                self._dismissed = frozenset()
            else:
                from watchdog.pipeline import resolutions
                self._dismissed = frozenset(r for r in resolutions.resolved_ids(self.vault)
                                            if r.startswith("same:"))
        return self._dismissed

    def profile(self, eid: str, name: str, etype: str, shas, *, entry: dict | None = None,
                aliases=(), ids: set[str] | None = None) -> Profile:
        """The record `eid` as told by documents `shas` (and the registry `entry`, when given).
        `ids` are the tags that mean this record in those documents (default: `eid` and every id
        merged into it)."""
        from watchdog.pipeline.verification import attach, fact_ids
        p = Profile(eid, name, etype)
        marks = self.marks()
        for alias in aliases:
            p.add_surface(alias)
        ids = set(ids) if ids else self.former_ids(eid)
        own_facts: list[dict] = []
        if entry:
            for alias in entry.get("aliases") or []:
                p.add_surface(alias)
            for role in entry.get("roles") or []:
                target = self.registry.get(role.get("target_id")) or {}
                p.add_relation(role.get("target_id"), role.get("relationship", ""),
                               role.get("target_name") or target.get("name", ""),
                               role.get("target_type") or target.get("type", ""))
        for sha in shas:
            art = self.artifact(sha)
            if not art:
                continue
            ents = art.get("entities") or []
            by_id = {e.get("id"): e for e in ents}
            hit = False
            for e in ents:
                if e.get("id") in ids:
                    hit = True
                    p.add_surface(e.get("name", ""))
                    p.mark_name(e.get("name", ""), e.get("name_kind"))
                    for alias in e.get("aliases") or []:
                        p.add_surface(alias)
                    for role in e.get("roles") or []:
                        t = by_id.get(role.get("target_id")) or self.registry.get(role.get("target_id")) or {}
                        p.add_relation(role.get("target_id"), role.get("relationship", ""),
                                       t.get("name") or role.get("target_name", ""),
                                       t.get("type") or role.get("target_type", ""))
                else:
                    for role in e.get("roles") or []:
                        if role.get("target_id") in ids:
                            p.add_relation(e.get("id"), role.get("relationship", ""),
                                           e.get("name", ""), e.get("type", ""))
            doc = art.get("document") or {}
            facts = doc.get("key_facts") or []
            fids = fact_ids(sha, facts)
            for fid, fact in zip(fids, facts):
                if set(fact.get("entities") or []) & ids:
                    hit = True
                    own_facts.append(fact)
                    p.facts.append({"id": fid, "fact": fact.get("fact") or "", "page": fact.get("page"),
                                    "sha": sha, "title": doc.get("title") or doc.get("filename") or sha[:12],
                                    "date": doc.get("date_of_document"),
                                    "mark": attach(marks.get(fid), fact)})
            if hit and sha not in p.documents:
                p.documents.append(sha)
        p.identifiers = harvest_identifiers(etype, p.surfaces, own_facts)
        return p

    def registry_profile(self, eid: str, entry: dict, exclude: set[str] = frozenset()) -> Profile:
        """A registered entity's profile. Its relationships come whole from the registry entry;
        facts and identifiers from its latest `PROFILE_DOCS` documents only, so a record named in
        thousands of documents is not re-read in full on every run."""
        shas = [s for s in entry.get("appears_in") or [] if s not in exclude][-PROFILE_DOCS:]
        return self.profile(eid, entry.get("name", ""), entry.get("type", ""), shas, entry=entry)


def evidence_record(verdict: dict, merged: Profile, sha: str | None = None) -> dict:
    """The evidence a log entry keeps for one occurrence: the matching identifier or shared
    attribute, and the merged record's facts (ids, D271) in the document(s) concerned."""
    facts = [f for f in merged.facts if sha is None or f["sha"] == sha][:5]
    ev = verdict.get("evidence") or {}
    return {"sha": sha, "documents": [sha] if sha else list(merged.documents),
            "facts": [f["id"] for f in facts],
            "identifier": ev.get("identifier"), "shared": ev.get("shared") or []}
