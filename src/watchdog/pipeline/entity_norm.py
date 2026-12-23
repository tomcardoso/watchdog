"""
Canonical entity-name normalization.

Shared by both duplicate-reconciliation paths so they collapse the same spelling
variants to the same comparison key:
  * write_vault — reconciling near-duplicate slugs coined by concurrent extraction tasks
  * merge      — folding id drift across sections of one large document
"""

import re
import unicodedata

# Latin letters Unicode does not take apart into a letter and an accent.
_LETTERS = str.maketrans({"ø": "o", "œ": "oe", "æ": "ae", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})
_HYPHENS = "\\-\u2010\u2011\u2012\u2013\u2014\u2212"
_HYPHEN_RE = re.compile(f"[{_HYPHENS}/]")
_INNER_HYPHEN_RE = re.compile(f"(?<=[^\\W\\d_])[{_HYPHENS}](?=[^\\W\\d_])")


def fold_text(text: str) -> str:
    """Case and accents folded: "Hydro-Québec" is "hydro-quebec" (D478). Only a Latin letter's
    accents go: in other scripts a mark can make another letter (Cyrillic й, Japanese が)."""
    out = []
    latin = False
    for c in unicodedata.normalize("NFKD", text or ""):
        if unicodedata.combining(c):
            if latin:
                continue
        else:
            latin = c < "\u0250"
        out.append(c)
    return unicodedata.normalize("NFC", "".join(out)).casefold().translate(_LETTERS)


def normalize_entity_name(name: str) -> str:
    """Collapse a name to a comparison key for duplicate-entity detection.

    Deterministic and conservative: case and accents folded, ``&`` → ``and``, a hyphen, dash or
    slash read as a space, other punctuation stripped, whitespace collapsed. It catches spelling
    and punctuation variants (``Ernst & Young Inc.`` == ``Ernst and Young Inc``, ``Hydro-Québec``
    == ``Hydro Quebec``) but deliberately does **not** catch abbreviation or missing-token
    differences (``chief-justice-gb-morawetz`` ≠ ``chief-justice-morawetz``) — auto-merging
    those carries real false-positive risk.
    """
    s = _HYPHEN_RE.sub(" ", fold_text(name).replace("&", "and"))
    s = re.sub(r"[^\w\s]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def unhyphenated(name: str) -> str | None:
    """`name` with the hyphens inside its words closed up ("Wal-Mart" as "WalMart"), or None when
    it has none: the other way a hyphenated word is written (D478)."""
    joined = _INNER_HYPHEN_RE.sub("", name or "")
    return joined if joined != (name or "") else None


def name_variants(name: str) -> list[str]:
    """The comparison keys a name answers to: `normalize_entity_name`, and that of its spelling
    without hyphens, so "Wal-Mart" meets both "Wal Mart" and "Walmart"."""
    keys = [normalize_entity_name(name)]
    joined = unhyphenated(name)
    if joined:
        keys.append(normalize_entity_name(joined))
    return keys
