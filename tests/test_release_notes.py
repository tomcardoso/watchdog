"""Release notes open with a short account and then list the changes (scripts/release_notes.py)."""

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("release_notes", ROOT / "scripts" / "release_notes.py")
release_notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_notes)

ACCOUNT = " ".join(["Watchdog now keeps a running account of an investigation."] * 6)
GOOD = f"{ACCOUNT}\n\n## Reading\n\n- Scans are read again.\n"


def test_this_version_has_its_notes():
    """The pull request that bumps the version writes them; 1.3.0 is the last release without."""
    version = re.search(r'^version = "(.+)"$', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1]
    if version != "1.3.0":
        assert release_notes.check(version) == []


def test_an_account_and_a_list_are_both_needed():
    assert release_notes.problems(GOOD) == []
    assert "must open with" in release_notes.problems("## Reading\n\n- Scans.\n")[0]
    assert "must open with" in release_notes.problems(f"- Scans.\n\n{ACCOUNT}\n")[0]
    assert "2 words" in release_notes.problems("Many fixes.\n\n- Scans.\n")[0]
    assert release_notes.problems(ACCOUNT) == ["it has no list of changes"]


def test_a_missing_file_is_named(tmp_path):
    assert "9.9.9.md is missing" in release_notes.check("9.9.9", tmp_path)[0]


def test_the_page_opens_with_the_account_then_downloads_then_pull_requests(tmp_path):
    (tmp_path / "9.9.9.md").write_text(GOOD, encoding="utf-8")
    page = release_notes.page("9.9.9", generated="* A change by @x", folder=tmp_path)
    assert page.startswith(ACCOUNT)
    assert page.index("- Scans") < page.index("## Download") < page.index("* A change by @x")


def test_a_beta_without_a_file_still_gets_a_page(tmp_path):
    page = release_notes.page("9.9.9-beta.1", "beta", windows_signed=False, folder=tmp_path)
    assert page.startswith("Watchdog desktop app 9.9.9-beta.1 (beta).") and "Run anyway" in page
