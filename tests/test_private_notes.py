"""The reporter's own notes stay out of an Ask Claude session (`watchdog/private_notes.py`, D508)."""

import pytest

from watchdog import config, private_notes

PAGE = "# Ada\n\nPublic.\n\n## Notes\n\nCall Quill.\n"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setattr("watchdog.config.HOME", tmp_path / "home")
    v = tmp_path / "v"
    for rel, text in {"entities/person/ada.md": PAGE, "documents/plain.md": "# Plain\n\nQuill the maker.\n",
                      "verification.md": "Quill said so", ".watchdog/state.md": "Quill", "timeline.md": "2020 Quill"}.items():
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_text(text)
    return v


def _allow():
    config.save({**config.load(), "claude_reads_notes": True})


def test_a_read_stops_at_the_notes_heading(vault):
    guard = private_notes.read_guard
    assert guard(vault, "entities/person/ada.md", {}) == (None, {"offset": 1, "limit": 4})
    assert guard(vault, "entities/person/ada.md", {"offset": 3, "limit": 9}) == (None, {"offset": 3, "limit": 2})
    assert guard(vault, "entities/person/ada.md", {"limit": 2}) == (None, None)
    reason, changed = guard(vault, "entities/person/ada.md", {"offset": 5})
    assert reason and changed is None
    assert guard(vault, "documents/plain.md", {}) == (None, None)
    assert guard(vault, "entities/person/none.md", {}) == (None, None)


@pytest.mark.parametrize("rel", ["verification.md", "Verification.md", ".watchdog/state.md", ".Watchdog/x"])
def test_files_that_copy_the_notes_are_refused(vault, rel):
    assert private_notes.read_guard(vault, rel, {})[0]


def test_letter_case_is_ignored(vault):
    assert private_notes.has_notes_section("Entities/Person/ADA.MD")
    assert private_notes.write_guard("Queries/x.md")


def test_saved_pages_are_saved_with_the_tool(vault):
    assert "save_page" in private_notes.write_guard("wiki/angle.md")
    assert private_notes.write_guard("briefings/memo.md") is None
    assert private_notes.write_guard("context.md") is None


def test_the_setting_opens_all_of_it(vault):
    _allow()
    assert private_notes.read_guard(vault, "entities/person/ada.md", {}) == (None, None)
    assert private_notes.read_guard(vault, "verification.md", {}) == (None, None)
    assert private_notes.write_guard("wiki/angle.md") is None
    assert private_notes.find_text(vault, ["Call Quill"])["matches"] == 1


def test_find_text_leaves_the_notes_out(vault):
    out = private_notes.find_text(vault, ["quill"])
    assert [r["page"] for r in out["lines"]] == ["documents/plain.md", "timeline.md"]
    assert out["left_out"]
    assert private_notes.find_text(vault, ["quill"], "entities")["matches"] == 0
    for folder in ("../", ".watchdog", "nowhere"):
        with pytest.raises(ValueError):
            private_notes.find_text(vault, ["quill"], folder)
    with pytest.raises(ValueError):
        private_notes.find_text(vault, [" "])


def test_find_text_says_when_it_lists_only_some(vault, monkeypatch):
    monkeypatch.setattr(private_notes, "FIND_ROWS", 1)
    out = private_notes.find_text(vault, ["quill"])
    assert len(out["lines"]) == 1 and out["matches"] == 2 and out["more"]
    assert out["pages_with_matches"] == 2


def test_search_hits_lose_the_notes(vault):
    def hit(text, kind="entity", path="entities/person/ada"):
        return {"kind": kind, "path": path, "text": text}
    notes, exact = private_notes.filter_search(
        [{"preview": PAGE}, {"preview": "Ada. Public. ## Notes Call Quill."}],
        [hit(PAGE), hit("# Ada\n\nQuill, publicly.\n\n## Notes\n\nCall Quill.\n"),
         hit("Quill in the file. ## Notes of the meeting", "corpus", None), hit("Quill", "note", "verification")],
        ["quill"])
    assert [n["preview"] for n in notes] == ["# Ada\n\nPublic.", "Ada. Public."]
    assert [h["text"] for h in exact] == ["# Ada\n\nQuill, publicly.", "Quill in the file. ## Notes of the meeting"]


def test_a_notes_heading_in_a_code_block_is_not_the_section():
    text = "```\n## Notes\n```\nPublic.\n"
    assert private_notes.without_notes(text) == text


def test_a_page_mentioned_in_a_question_is_not_attached_whole(vault):
    plain = private_notes.plain_mentions
    assert plain("@queries/who.md and @\"wiki/a b.md\"\n@verification.md") == (
        "@ queries/who.md and @ \"wiki/a b.md\"\n@ verification.md")
    assert plain("write to ada@example.org or @ada") == "write to ada@example.org or @ada"
    _allow()
    assert plain("@queries/who.md") == "@queries/who.md"
