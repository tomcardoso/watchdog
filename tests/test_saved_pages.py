"""Saved answers and threads, listed for later conversations and covered by search (D503)."""

import datetime
import json
import os
import shutil

import pytest

from tests.demo_support import copy_demo
from watchdog import primer, saved_pages
from watchdog.pipeline import embed, fulltext
from watchdog.session_tools import SessionTools


@pytest.fixture(scope="module")
def demo(demo_build, tmp_path_factory):
    vault, _home = copy_demo(demo_build[0], tmp_path_factory.mktemp("saved-pages") / "copy")
    return vault


@pytest.fixture
def vault(demo, tmp_path):
    return shutil.copytree(demo, tmp_path / "v")


@pytest.fixture
def embedded(monkeypatch):
    """The meaning index's writes, without its model."""
    seen = {}
    monkeypatch.setattr(embed, "add_note", lambda v, path, text: seen.__setitem__(path, text))
    monkeypatch.setattr(embed, "remove_note", lambda v, path: seen.pop(path, None))
    return seen


def _subject(vault):
    ents = json.loads((vault / ".watchdog/registry/entities.json").read_text())
    return next(e for e in ents.values() if len(e.get("appears_in") or []) >= 3)


def _page(ent, title="Who owns the pier", updated=None):
    stamp = f"last_updated: {updated}\n" if updated else ""
    return f"---\ntitle: {title}\nquestion: Who really owns it?\n{stamp}---\n\n## Answer\n\nZanzibarquay, see [[{ent['note_path']}|x]].\n"


def _put(vault, rel, text, when=None):
    f = vault / rel
    f.parent.mkdir(exist_ok=True)
    f.write_text(text, encoding="utf-8")
    if when is not None:
        os.utime(f, (when, when))
    return f


def _one(vault, rel):
    return next(p for p in saved_pages.pages(vault) if p["path"] == rel)


def test_a_page_counts_the_documents_added_about_its_subjects_since(vault):
    ent = _subject(vault)
    _put(vault, "queries/old.md", _page(ent), when=0)
    assert _one(vault, "queries/old.md")["newer"] == len(ent["appears_in"])
    _put(vault, "queries/old.md", _page(ent))
    assert _one(vault, "queries/old.md")["newer"] == 0
    # A note the reporter adds today does not make an answer written long ago current.
    _put(vault, "queries/old.md", _page(ent, updated="2001-01-01"))
    assert _one(vault, "queries/old.md")["newer"] == len(ent["appears_in"])


def test_a_document_the_page_cites_and_a_request_letter_are_not_counted(vault):
    ent = _subject(vault)
    docs = json.loads((vault / ".watchdog/registry/documents.json").read_text())
    cited = docs[ent["appears_in"][0]]["document_note"]
    _put(vault, "wiki/t.md", _page(ent) + f"\n[[{cited}#^f-1|p. 1]]\n", when=0)
    assert _one(vault, "wiki/t.md")["newer"] == len(ent["appears_in"]) - 1
    _put(vault, "queries/request-x.md", _page(ent), when=0)
    letter = _one(vault, "queries/request-x.md")
    assert (letter["kind"], letter["newer"]) == ("request", 0)


def test_the_primer_lists_saved_answers_and_stays_in_budget(vault):
    ent = _subject(vault)
    for i in range(30):
        _put(vault, f"queries/a{i}.md", _page(ent, title=f"Answer {i} " + "long " * 30), when=i)
    _put(vault, "queries/new.md", _page(ent, title="The newest answer"))
    text = primer.build(vault)
    assert "[[queries/new|The newest answer]]" in text
    assert "more in `queries/`" in text
    assert len(text) <= primer.BUDGET_CHARS


def test_search_finds_a_page_however_it_was_changed_and_forgets_a_deleted_one(vault, embedded):
    f = _put(vault, "queries/old.md", _page(_subject(vault)) + "\n## Notes\n\nWhistleblower rang.\n")
    saved_pages.refresh_index(vault)
    hit, = fulltext.search(vault, "Zanzibarquay")
    assert (hit["kind"], hit["title"], hit["path"]) == ("query", "Who owns the pier", "queries/old")
    assert not fulltext.search(vault, "Whistleblower") and "Whistleblower" not in embedded["queries/old"]
    assert embedded["queries/old"].startswith("Who owns the pier\n\nWho really owns it?")
    f.write_text(f.read_text().replace("Zanzibarquay", "Timbuktuwharf"))
    saved_pages.refresh_index(vault)
    assert not fulltext.search(vault, "Zanzibarquay") and fulltext.search(vault, "Timbuktuwharf")
    f.unlink()
    saved_pages.refresh_index(vault)
    assert not fulltext.search(vault, "Timbuktuwharf") and "queries/old" not in embedded


def test_a_page_indexed_before_the_search_models_were_ready_is_embedded_later(vault, embedded):
    _put(vault, "queries/old.md", _page(_subject(vault)))
    saved_pages.refresh_index(vault, meaning=False)
    assert "queries/old" not in embedded and fulltext.search(vault, "Zanzibarquay")
    saved_pages.refresh_index(vault)
    assert "queries/old" in embedded
    embedded.clear()
    saved_pages.refresh_index(vault)
    assert not embedded                 # nothing changed, so nothing is indexed again


def test_an_index_that_fails_does_not_fail_the_search(vault, monkeypatch):
    _put(vault, "queries/old.md", _page(_subject(vault)))
    monkeypatch.setattr(fulltext, "add_note", lambda *a: (_ for _ in ()).throw(OSError("full")))
    saved_pages.refresh_index(vault)


def test_save_page_writes_the_day_itself(vault):
    SessionTools(vault).save_page("queries/a.md", _page(_subject(vault), updated="1999-01-01"))
    text = (vault / "queries/a.md").read_text()
    assert f"last_updated: {datetime.date.today()}" in text and "1999" not in text
    SessionTools(vault).save_page("queries/b.md", "---\ntitle: T\n---\n\nBody\n")
    assert (vault / "queries/b.md").read_text().startswith(f"---\ntitle: T\nlast_updated: {datetime.date.today()}\n---\n")
