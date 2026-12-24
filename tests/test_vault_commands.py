"""The Claude commands installed into each investigation (`vault.install_commands`).

Record (domain) skills are global now — see tests/test_skills_catalog.py.
"""

from watchdog.vault import install_commands as install_skills


def test_install_skills_installs_command_skills(tmp_path):
    install_skills(tmp_path)
    installed = {p.name for p in tmp_path.glob("*.md")}
    assert "watchdog-query.md" in installed          # a Claude Code command skill landed


def test_install_skills_does_not_copy_records(tmp_path):
    install_skills(tmp_path)
    # Domain/record skills live globally now and are not seeded into the vault.
    assert not (tmp_path / "records").exists()


def test_the_commands_are_the_ones_left(tmp_path):
    """D508: asking covers the web and saved pages; the integrity check is a Maintenance button."""
    install_skills(tmp_path)
    assert {p.stem for p in tmp_path.glob("*.md")} == {
        "watchdog-query", "watchdog-surface", "watchdog-request", "watchdog-entity", "watchdog-context"}


def test_no_text_for_claude_names_a_command_that_is_gone(tmp_path):
    from watchdog.vault import TEMPLATES_DIR
    install_skills(tmp_path)
    texts = {p.name: p.read_text() for p in tmp_path.glob("*.md")} | {"CLAUDE.md": (TEMPLATES_DIR / "CLAUDE.md").read_text()}
    for name, text in texts.items():
        for gone in ("/watchdog-wiki", "/watchdog-health", "/watchdog-research"):
            assert gone not in text, (name, gone)


def test_the_query_command_says_what_may_not_leave_the_computer(tmp_path):
    install_skills(tmp_path)
    text = (tmp_path / "watchdog-query.md").read_text()
    assert "What you type leaves this computer" in text and "From the web" in text
    assert "mcp__watchdog__research_queue" in text and "allowed-tools" not in text


def test_installed_skills_have_frontmatter_descriptions(tmp_path):
    install_skills(tmp_path)
    for skill in tmp_path.glob("watchdog-*.md"):
        text = skill.read_text()
        assert text.startswith("---\n"), f"{skill.name} has no frontmatter"
        assert "description:" in text.split("---")[1], f"{skill.name} frontmatter lacks description"


def test_no_skill_references_the_retired_ingest_skill(tmp_path):
    # /watchdog-ingest was replaced by the Python orchestrator; skills must not
    # point journalists at it.
    install_skills(tmp_path)
    for skill in tmp_path.glob("watchdog-*.md"):
        assert "/watchdog-ingest" not in skill.read_text(), skill.name


def test_request_skill_keeps_jurisdiction_and_filing_with_the_journalist(tmp_path):
    # D338: the draft names no law, fee or deadline the journalist has not given, never files,
    # flags non-public detail, and saves to a session-writable folder.
    install_skills(tmp_path)
    text = (tmp_path / "watchdog-request.md").read_text()
    assert "[name of the access law]" in text
    assert "Never supply from memory" in text
    assert "Do not file, send or submit anything" in text
    assert "Mind what a request reveals" in text
    assert "queries/request-<slug>.md" in text
    assert "requests.md" in text
