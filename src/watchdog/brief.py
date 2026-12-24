"""The investigation's brief, `context.md`: what the reporter is trying to find out.

It goes to the model with every document, so a page that only holds the blank form's headings and
notes counts as no brief: it is not sent, and the app still asks for one.
"""

from __future__ import annotations

import re
from pathlib import Path

NAME = "context.md"
ASK = "<!-- Write it as open questions: what do you want to understand or explore? -->"

# The blank form's own lines, in every version of it. Its first line names the investigation and
# its `>` notes have changed wording, so those two are matched by shape.
_FORM_HEADINGS = {
    "what i'm investigating", "key questions i'm trying to answer",
    "entities i already know are relevant", "documents i'm expecting or looking for",
    "what i don't yet understand",
}
_FORM_NOTES = ("Watchdog sends this page to the AI model", "Write it as open questions rather than",
               "Fill this in before")
_TITLE = re.compile(r"^#\s+.+\s[—–-]\s+context$", re.I)


def is_filled(text: str) -> bool:
    """Whether `text` says anything beyond the blank form."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for line in text.splitlines():
        line = line.strip()
        if not line or re.fullmatch(r"[-*+>]|\d+[.)]", line) or _TITLE.match(line):
            continue
        if line.startswith("#") and line.lstrip("# ").replace("’", "'").lower() in _FORM_HEADINGS:
            continue
        if line.startswith(">") and line.lstrip("> ").startswith(_FORM_NOTES):
            continue
        return True
    return False


def read(vault: Path) -> str | None:
    """The brief as the model is sent it, or None when there is none or only the blank form."""
    try:
        text = (vault / NAME).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return text if is_filled(text) else None


def form(name: str, question: str = "") -> str:
    """The form to fill in, with what the reporter has already said they want to find out."""
    from watchdog.vault import render_template
    return render_template(NAME, name=name, description=question.strip() or ASK)


def start(vault: Path, name: str, question: str) -> bool:
    """Save `question` as the brief of an investigation that has none, without the form's notes
    and empty sections, which the app shows beside it. Leaves an existing brief alone. Returns whether it wrote one."""
    path = vault / NAME
    if not question.strip() or read(vault) is not None:
        return False
    path.write_text(f"# {name} — context\n\n## What I'm investigating\n\n{question.strip()}\n",
                    encoding="utf-8")
    return True
