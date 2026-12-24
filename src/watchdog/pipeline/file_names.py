"""Names that fit on disk (D502). A file name can hold 255 bytes on the systems Watchdog runs on,
and an accented letter takes two or more. A name made from a document's or an entity's own is cut
to fit, with a short code from the whole name at the end so two long names stay apart."""

from __future__ import annotations

import hashlib

LIMIT = 255
# A note's or an entity's name: well under the limit, since folders, `-2` and `.md` are added to it.
SLUG_MAX = 150


def _cut(text: str, size: int) -> str:
    """The longest start of `text` within `size` bytes, never half a letter."""
    return text.encode("utf-8")[:max(0, size)].decode("utf-8", "ignore")


def short_slug(slug: str, limit: int = SLUG_MAX) -> str:
    """`slug`, or when it is over `limit` bytes its start and an 8-character code of the whole.
    Cutting one already cut changes nothing."""
    if len(slug.encode("utf-8")) <= limit:
        return slug
    code = hashlib.sha256(slug.encode("utf-8")).hexdigest()[:8]
    return f"{_cut(slug, limit - 9).rstrip('-')}-{code}"


def fit(stem: str, ending: str, room: int = 0) -> str:
    """`stem` + `ending`, with the stem cut when the two are over the limit less `room` (bytes
    kept for what is added to the name later, such as a sidecar's `.yml`)."""
    size = LIMIT - room - len(ending.encode("utf-8"))
    return (stem if len(stem.encode("utf-8")) <= size else _cut(stem, size).rstrip(" .-")) + ending
