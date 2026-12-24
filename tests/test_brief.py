"""The investigation's brief: what counts as one, and starting it from the reporter's question."""

import pytest

from watchdog import brief
from watchdog.pipeline import orchestrate


def test_the_blank_form_is_not_filled_and_is_not_sent(tmp_path):
    (tmp_path / "context.md").write_text(brief.form("Harbour"), encoding="utf-8")
    assert brief.read(tmp_path) is None and orchestrate._read_brief(tmp_path) is None


@pytest.mark.parametrize("old", [
    "> Fill this in before your first ingest. The more specific you are, the better.\n\n"
    "## Entities I already know are relevant\n\n<!-- People, companies. -->\n\n- \n",
    "", "\n\n", "---\ntype: context\n---\n# Harbour — context\n",
])
def test_older_blank_forms_are_not_filled_either(old):
    assert not brief.is_filled(old)


@pytest.mark.parametrize("text", [
    "Who owns the lot?", "# Who owns the lot?", "- the lot", "> A quoted line of my own",
    "## What I'm investigating\n\nWho owns the lot?", "1. Who owns the lot?",
])
def test_anything_the_reporter_wrote_counts(text, tmp_path):
    (tmp_path / "context.md").write_text(text, encoding="utf-8")
    assert brief.read(tmp_path) == text        # and is sent as written


def test_a_question_starts_the_brief_once(tmp_path):
    assert not brief.start(tmp_path, "Harbour", "  ") and not (tmp_path / "context.md").exists()
    assert brief.start(tmp_path, "Harbour", "How was the contract awarded?\n\nWho owns the companies?")
    text = brief.read(tmp_path)
    assert text.startswith("# Harbour — context") and "Who owns the companies?" in text
    assert "Key questions" not in text and "<!--" not in text
    assert not brief.start(tmp_path, "Harbour", "Something else") and brief.read(tmp_path) == text


def test_a_new_investigation_keeps_the_question_as_its_brief(tmp_path, monkeypatch):
    from watchdog import config, primer, projects
    from watchdog.ops import projects as ops_projects
    monkeypatch.setattr(config, "HOME", tmp_path / ".watchdog")
    vault = ops_projects.create("Harbour", description="How was it awarded?\nWho gained?", parent=tmp_path / "p")
    assert "How was it awarded?\nWho gained?" in brief.read(vault)
    assert projects.load()["harbour"]["description"] == "How was it awarded? Who gained?"
    assert primer.context_questions(vault)[0] == "How was it awarded? Who gained?"
    assert brief.read(ops_projects.create("Empty", parent=tmp_path / "p")) is None
