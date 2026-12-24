"""Rebuild `.embeddings/` and `.fulltext/` from the vault on disk, with no
model calls (D53).

Titles, types and entities come from `documents.json`/`entities.json`; page text comes from the
morgue `<stem>.md` files (D26). The way to change `embed_model` after documents were added."""

import json
import re
import shutil
import sys
from pathlib import Path

from watchdog.ops import op, require_vault
from watchdog.pipeline.json_io import _read_json_or
from watchdog.vault_paths import full_text_path

_PAGE_MARKER = re.compile(r"<!-- PAGE (\d+) -->\n\n")


def _pages_from_morgue_text(text: str) -> list[dict]:
    """Reconstruct `[{"page": N, "markdown": ...}]` from a morgue `<stem>.md` file's
    `<!-- PAGE N -->` markers — the exact join format `write_vault._page_markdown` writes."""
    matches = list(_PAGE_MARKER.finditer(text))
    pages = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        pages.append({"page": int(m.group(1)), "markdown": text[start:end].rstrip()})
    return pages


def _doc_context(sha: str, doc: dict, entities_reg: dict) -> str:
    """Rebuild the same contextual prefix `write_vault._index_corpus_passages` builds at
    ingest time (D43) — title, type, and the entities the document mentions — from the
    registry alone, via each entity's `appears_in`."""
    names = [e["name"] for e in entities_reg.values()
            if sha in (e.get("appears_in") or []) and e.get("name")][:20]
    title = doc.get("title") or doc.get("filename", "")
    dtype = doc.get("document_type") or "document"
    context = f"{title} — {dtype}."
    if names:
        context += " Mentions: " + ", ".join(names) + "."
    return context


def _note_paths(vault: Path) -> list[Path]:
    paths = list((vault / "documents").glob("*.md")) if (vault / "documents").is_dir() else []
    entities_dir = vault / "entities"
    if entities_dir.is_dir():
        for type_dir in entities_dir.iterdir():
            if type_dir.is_dir():
                paths.extend(type_dir.glob("*.md"))
    return paths


def _title_from_note(text: str) -> str:
    """First `# Heading` in the note, falling back to the frontmatter `name:` line."""
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    for line in text.splitlines():
        if line.startswith("name:"):
            return line.split(":", 1)[1].strip()
    return ""


def _fixed_note_specs(vault: Path) -> list[tuple[Path, str, str]]:
    """(path, kind, title) for generated notes outside entities/ and documents/ — timeline,
    briefings, run log, and the human-authored investigation context (#109: the
    full-text index covers everything a journalist might grep for, not just entity/document
    notes)."""
    from watchdog.overview import _BRIEFING_NAME
    specs: list[tuple[Path, str, str]] = []
    if (vault / "timeline.md").exists():
        specs.append((vault / "timeline.md", "timeline", "Timeline"))
    if (vault / "log.md").exists():
        specs.append((vault / "log.md", "log", "Run log"))
    if (vault / "context.md").exists():
        specs.append((vault / "context.md", "context", "Context"))
    if (vault / "briefings").is_dir():
        for md_path in sorted((vault / "briefings").glob("*.md")):
            title = f"Briefing {md_path.stem}"
            if _BRIEFING_NAME.match(md_path.name):
                # A run briefing is headed by its headline (D485); an older one only by its date.
                own = _title_from_note(md_path.read_text(encoding="utf-8", errors="replace"))
                title = own if own and not own.startswith("Briefing —") else title
            specs.append((md_path, "briefing", title))
    return specs


@op("reindex", engine="index")
def reindex(rep, vault: Path) -> dict:
    """Rebuild the semantic and full-text search indexes from what is on disk. No model call."""
    require_vault(vault)
    from watchdog.pipeline import embed, fulltext

    reg_dir = vault / ".watchdog" / "registry"
    documents_reg = {}
    documents_path = reg_dir / "documents.json"
    if documents_path.exists():
        documents_reg = _read_json_or(documents_path, {}, catch=(json.JSONDecodeError,))
    if not documents_reg:
        sys.exit("Error: no documents have been added yet, so there is nothing to index.")

    entities_reg = {}
    entities_path = reg_dir / "entities.json"
    if entities_path.exists():
        entities_reg = _read_json_or(entities_path, {}, catch=(json.JSONDecodeError,))

    # Check the search packages before the old index is deleted below: an installation without
    # them must fail with one plain sentence and leave the existing index alone.
    if not embed.embedder_available():
        sys.exit("Error: the search tools (fastembed) are not installed, so the search index "
                 "cannot be rebuilt. The existing index has not been changed."
                 + " Reinstalling the app restores them.")

    rep.log(f"Rebuilding the search index with {embed._model_name()}.")

    # A full rebuild replaces the index outright, so a note/passage for a document or entity
    # that no longer exists (e.g. after a future merge-entities) doesn't survive alongside it.
    shutil.rmtree(vault / ".embeddings", ignore_errors=True)
    shutil.rmtree(vault / ".fulltext", ignore_errors=True)

    n_docs = n_passages = n_skipped = 0
    for sha, doc in documents_reg.items():
        filename = doc.get("filename") or sha
        morgue_path = doc.get("morgue_path")
        morgue_md = vault / full_text_path(doc) if morgue_path else None
        if not morgue_md or not morgue_md.exists():
            rep.log(f"Skipped {filename}: its converted text is not on disk.")
            n_skipped += 1
            continue
        pages = _pages_from_morgue_text(morgue_md.read_text(encoding="utf-8"))
        if not pages:
            n_skipped += 1
            continue
        context = _doc_context(sha, doc, entities_reg)
        count = embed.add_document(vault, filename, pages, context=context, sha256=sha)
        fulltext.add_document(vault, filename, sha, pages, morgue_path=morgue_path or "")
        n_docs += 1
        n_passages += count
        rep.log(f"{filename}: {count} passages")

    n_notes = 0
    for md_path in _note_paths(vault):
        note_path = md_path.relative_to(vault).with_suffix("").as_posix()
        text = md_path.read_text(encoding="utf-8")
        embed.add_note(vault, note_path, text)
        kind = "document" if note_path.startswith("documents/") else "entity"
        fulltext.add_note(vault, note_path, kind, _title_from_note(text), text)
        n_notes += 1

    for md_path, kind, title in _fixed_note_specs(vault):
        note_path = md_path.relative_to(vault).with_suffix("").as_posix()
        fulltext.add_note(vault, note_path, kind, title, md_path.read_text(encoding="utf-8"))

    from watchdog import saved_pages
    saved_pages.refresh_index(vault)

    skipped_note = f" ({n_skipped} skipped: no converted text)" if n_skipped else ""
    rep.log(f"Indexed {n_docs} document{'s' if n_docs != 1 else ''}, "
            f"{n_passages} passage{'s' if n_passages != 1 else ''} and "
            f"{n_notes} note{'s' if n_notes != 1 else ''}{skipped_note}.")
    return {"documents": n_docs, "passages": n_passages, "notes": n_notes, "skipped": n_skipped}
