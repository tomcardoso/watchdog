"""Reading a plain-text file in the encoding it was saved in (D473).

A `.txt` or `.csv` rarely says how it was encoded. Excel saves "CSV" in the Windows encoding
(cp1252) on Windows and in Mac Roman on a Mac, and "Unicode text" in UTF-16; read as UTF-8, the
first two lose every accent and the third becomes noise. `decode` tries, in order: a byte-order
mark, UTF-16 by its zero bytes, strict UTF-8, then the two Western encodings by which one puts
letters inside words and punctuation outside them."""

from __future__ import annotations

import codecs
import re

_BOMS = ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
         (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))
_SAMPLE = 1 << 20           # bytes looked at to choose an encoding
_WESTERN = ("cp1252", "mac_roman")
_LETTERS = frozenset("àâäáãåæçéèêëíìîïñóòôöõøœßúùûüÿÀÂÄÁÃÅÆÇÉÈÊËÍÌÎÏÑÓÒÔÖÕØŒÚÙÛÜŸ")
_MARKS = frozenset("‘’“”«»–—…•·°§¶©®™€£¥¢±×½¼¾¹²³ºª¿¡\u00a0")
# Characters no text file holds; a file full of them is not text.
_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1a\x1c-\x1f\x7f]")


def _utf16_without_bom(data: bytes) -> str | None:
    """`utf-16-le` or `-be` when nearly every other byte is zero, as it is for Latin text."""
    sample = data[:_SAMPLE]
    if len(sample) < 4 or b"\x00" not in sample:
        return None
    even, odd = sample[::2].count(0) / len(sample[::2]), sample[1::2].count(0) / len(sample[1::2])
    if odd > 0.6 and even < 0.1:
        return "utf-16-le"
    if even > 0.6 and odd < 0.1:
        return "utf-16-be"
    return None


def _plausible(text: str) -> float:
    """The share of a decoding's non-ASCII characters that sit where such a character belongs: an
    accented letter against another letter, a quotation mark, dash or symbol not between two."""
    good = total = 0
    for i, c in enumerate(text):
        if c.isascii():
            continue
        total += 1
        before = i > 0 and text[i - 1].isalpha()
        after = i + 1 < len(text) and text[i + 1].isalpha()
        if c in _LETTERS:
            # A capital after a lower-case letter is a misread mark, not a spelling.
            good += (before or after or c in "àÀ") and not (c.isupper() and before and text[i - 1].islower())
        elif c in _MARKS:
            good += c == "’" or not (before and after)
    return good / total if total else 1.0


def is_binary(text: str) -> bool:
    return len(_CONTROL.findall(text[:_SAMPLE])) > 0.01 * max(1, min(len(text), _SAMPLE))


def decode(data: bytes) -> tuple[str, str]:
    """`data` as text, and the encoding it was read in. Never raises: bytes the chosen encoding
    does not have become U+FFFD."""
    for bom, name in _BOMS:
        if data.startswith(bom):
            return data.decode(name, errors="replace"), name.replace("-sig", "")
    if name := _utf16_without_bom(data):
        return data.decode(name, errors="replace"), name
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    lossy = data.decode("utf-8", errors="replace")
    # Mostly valid UTF-8 with a few broken bytes (a file cut mid-character, two files joined).
    if sum(not c.isascii() and c != "\ufffd" for c in lossy) > lossy.count("\ufffd"):
        return lossy, "utf-8"
    scores = {name: _plausible(data[:_SAMPLE].decode(name, errors="replace")) for name in _WESTERN}
    best = max(_WESTERN, key=scores.get)   # a tie goes to cp1252, the commoner one
    if scores[best] < 0.5:
        best = _other_encoding(data) or best
    return data.decode(best, errors="replace"), best


def _other_encoding(data: bytes) -> str | None:
    """A file in neither Western encoding (Cyrillic, Chinese): `charset_normalizer`'s best guess,
    where it is installed (it comes with Docling)."""
    try:
        from charset_normalizer import from_bytes
        found = from_bytes(data[:_SAMPLE]).best()
    except Exception:  # noqa: BLE001 — a guess is optional
        return None
    return found.encoding if found else None
