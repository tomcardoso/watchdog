"""A release's notes: the hand-written file, checked and put above the parts App release generates.

    python scripts/release_notes.py check VERSION
    python scripts/release_notes.py show VERSION [--channel beta] [--unsigned-windows] [--generated FILE]

`check` fails, saying why, unless release-notes/VERSION.md opens with a short account of the release
and then lists its changes (release-notes/README.md, D524). `show` prints the whole page. A beta may
go without a file.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

NOTES = Path(__file__).resolve().parents[1] / "release-notes"
SUMMARY_WORDS = (40, 200)
_LIST_OR_HEADING = re.compile(r"^\s*([-*+] |\d+[.)] |#)", re.M)
_BULLET = re.compile(r"^\s*[-*+] \S", re.M)


def problems(text: str) -> list[str]:
    """What is wrong with a notes file; empty when nothing is."""
    first = _LIST_OR_HEADING.search(text)
    summary = text[:first.start()] if first else text
    words = len(summary.split())
    out = []
    if words == 0:
        out.append("it must open with a short account of the release, before any heading or list")
    elif not SUMMARY_WORDS[0] <= words <= SUMMARY_WORDS[1]:
        out.append(f"its opening account is {words} words; it should be {SUMMARY_WORDS[0]} to {SUMMARY_WORDS[1]}")
    if not _BULLET.search(text):
        out.append("it has no list of changes")
    return out


def check(version: str, folder: Path = NOTES) -> list[str]:
    path = folder / f"{version}.md"
    if not path.is_file():
        return [f"release-notes/{version}.md is missing (release-notes/README.md says what goes in it)"]
    return [f"release-notes/{version}.md: {p}" for p in problems(path.read_text(encoding="utf-8"))]


def page(version: str, channel: str = "stable", generated: str = "", windows_signed: bool = True,
         folder: Path = NOTES) -> str:
    path = folder / f"{version}.md"
    parts = []
    if path.is_file():
        parts.append(path.read_text(encoding="utf-8").strip())
        parts.append("## Download")
    else:
        parts.append(f"Watchdog desktop app {version} ({channel}).")
    parts.append(
        "Download the installer for your computer below: the .dmg for a Mac (arm64 for Apple silicon, x64 for "
        "Intel), the Setup .exe for Windows, the .AppImage for Linux. An installed copy offers later "
        f"{channel} releases itself, under Check for Updates (in the Watchdog menu on a Mac, the Help menu on "
        "Windows and Linux).")
    if channel == "beta":
        parts.append("This is a test release." if windows_signed else
                     "This is a test release. The Windows installer is not signed yet, so Windows shows a warning "
                     "the first time it runs: choose More info, then Run anyway.")
    if generated.strip() and generated.strip() != "null":
        parts.append("<details>\n<summary>Every pull request in this release</summary>\n\n"
                     f"{generated.strip()}\n\n</details>")
    return "\n\n".join(parts) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check", "show"])
    parser.add_argument("version")
    parser.add_argument("--channel", choices=["stable", "beta"], default="stable")
    parser.add_argument("--unsigned-windows", action="store_true")
    parser.add_argument("--generated", type=Path, help="GitHub's own list of merged pull requests")
    args = parser.parse_args(argv)
    if args.command == "check":
        found = check(args.version)
        for p in found:
            print(p, file=sys.stderr)
        return 1 if found else 0
    generated = args.generated.read_text(encoding="utf-8") if args.generated else ""
    sys.stdout.write(page(args.version, args.channel, generated, not args.unsigned_windows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
