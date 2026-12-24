"""Global record-skill catalog.

Record skills (domain extraction knowledge) live in two **global** places, not per
vault:

  - the package's bundled skills (``watchdog/skills/records/*.md``) — the canonical set;
  - the user's custom dir (``~/.watchdog/skills/records/*.md``) — additions / overrides.

The ingest orchestrator reads skills from here and builds the classification index in
memory; nothing is copied into individual vaults (see DECISIONS D21). A user skill
overrides a package skill of the same name.
"""

import importlib.resources
from pathlib import Path

# Set to a folder to use instead of `<config.home()>/skills/records` (tests). None: under
# Watchdog's own folder, decided at call time by `config.home()`.
USER_SKILLS_DIR: Path | None = None


def user_skills_dir() -> Path:
    from watchdog import config
    return USER_SKILLS_DIR if USER_SKILLS_DIR is not None else config.home() / "skills" / "records"

def _split_frontmatter(text: str) -> tuple[dict, str]:
    """Parse a leading ``---`` YAML-ish frontmatter block into a flat {key: value} dict
    plus the remaining body. Only simple ``key: value`` lines are read (no nesting)."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, text
    meta: dict[str, str] = {}
    for ln in lines[1:end]:
        if ":" in ln:
            k, _, v = ln.partition(":")
            meta[k.strip()] = v.strip().strip('"\'')
    return meta, "\n".join(lines[end + 1:])


def _skill_descriptor(text: str) -> str:
    """A skill's one-line index descriptor.

    Prefers an explicit ``description:`` in YAML frontmatter (so a user can set their own);
    otherwise falls back to the first content sentence after the H1 (the authoring template
    opens with a sentence naming the document types covered).
    """
    meta, body = _split_frontmatter(text)
    if meta.get("description"):
        return meta["description"]
    line = next(
        (s for s in (ln.strip() for ln in body.splitlines()) if s and not s.startswith("#")),
        "",
    )
    for prefix in (
        "This skill is loaded by `/ingest` when the document type is ",
        "Loaded by `/ingest` when the document type is ",
    ):
        line = line.removeprefix(prefix)
    return line.rstrip(".")


def _package_records():
    """Traversable for the package's bundled records dir."""
    return importlib.resources.files("watchdog") / "skills" / "records"


def catalog() -> dict[str, str]:
    """Map skill name (no ``.md``) → file path, from package skills + the user custom dir.

    User skills override package skills of the same name. Internal ``_`` files are excluded.
    """
    out: dict[str, str] = {}
    try:
        for f in _package_records().iterdir():
            if f.name.endswith(".md") and not f.name.startswith("_"):
                out[f.name[:-3]] = str(f)
    except (FileNotFoundError, NotADirectoryError, ModuleNotFoundError, OSError):
        pass
    user_dir = user_skills_dir()
    if user_dir.is_dir():
        for f in sorted(user_dir.glob("*.md")):
            if not f.name.startswith("_"):
                out[f.stem] = str(f)
    return dict(sorted(out.items()))


def read_skill(name: str) -> str:
    """Full markdown of a skill by name (with or without ``.md``), or '' if unknown."""
    path = catalog().get(name.removesuffix(".md"))
    return Path(path).read_text(encoding="utf-8") if path else ""


# The two parts of a record skill written for a person rather than for the extractor.
_ADVICE = {"look_for": "what investigators typically miss", "sources": "sources and further reading"}


def advice(name: str | None) -> dict | None:
    """What a skill tells a reporter about its kind of record: ``{"skill", "about",
    "look_for", "sources"}``, the last two as Markdown and either one empty. None when the skill is
    unknown or has neither part, as one of the reporter's own may not."""
    skill = str(name or "").removesuffix(".md")
    text = read_skill(skill) if skill else ""
    if not text:
        return None
    parts: dict[str, list[str]] = {}
    current = None
    for line in _split_frontmatter(text)[1].splitlines():
        if line.startswith("## "):
            title = line[3:].strip().casefold()
            current = next((k for k, v in _ADVICE.items() if title.startswith(v)), None)
        elif current and line.strip() != "---":
            parts.setdefault(current, []).append(line)
    out = {k: "\n".join(parts.get(k, [])).strip() for k in _ADVICE}
    if not any(out.values()):
        return None
    return {"skill": skill, "about": _skill_descriptor(text), **out}


def resolve(value: str) -> str | None:
    """Resolve a skill pin — a catalog name or an explicit file path — to a skill file path,
    or None if neither matches. Shared by the run's `skill`/`default_skill` (ops/ingest.py) and the
    per-document sidecar pin (pipeline/orchestrate.py) so both use one resolution rule."""
    as_path = Path(value).expanduser()
    if as_path.is_file():
        return str(as_path.resolve())
    return catalog().get(value.removesuffix(".md"))


def resolve_name(value: str) -> str | None:
    """Resolve a skill pin by catalog name only — never as a filesystem path. For pins that arrive
    inside a document's own sidecar (orchestrate._sidecar_skill), which is untrusted input (D121):
    a path there would let a sidecar name any readable file — `~/.watchdog/credentials.json`, say —
    and have its contents sent to the model as the "domain skill" (D241)."""
    name = Path(value).name.removesuffix(".md")
    return catalog().get(name) if name == value.removesuffix(".md") else None


def build_index() -> str:
    """The classification index text, generated in memory from the catalog.

    Lists one ``- `name.md` — descriptor`` line per skill; the classifier returns the
    matching ``name.md``.
    """
    lines = [
        "# Record skill index",
        "",
        "One line per domain skill. Match the document to the closest description, then",
        "read that one skill file.",
        "",
    ]
    for name, path in catalog().items():
        try:
            desc = _skill_descriptor(Path(path).read_text(encoding="utf-8"))
        except OSError:
            desc = ""
        lines.append(f"- `{name}.md` — {desc}")
    lines.append("")
    return "\n".join(lines)
