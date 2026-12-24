"""Tests for the global record-skill catalog (skills_catalog.py)."""

from watchdog import skills_catalog as sc


def test_skill_descriptor_prefers_frontmatter():
    text = "---\ndescription: My custom description\n---\n# Title\n\nSome other first line.\n"
    assert sc._skill_descriptor(text) == "My custom description"


def test_skill_descriptor_falls_back_to_heuristic():
    assert sc._skill_descriptor(
        "# Title\n\nThis skill is loaded by `/ingest` when the document type is a court order.\n"
    ) == "a court order"
    assert sc._skill_descriptor("# Title\n\nCovers police reports.\n") == "Covers police reports"


def _fake_records(monkeypatch, tmp_path, package=("court-documents",), user=()):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    for n in package:
        (pkg / f"{n}.md").write_text(f"---\ndescription: {n} desc\n---\n# {n}\n")
    udir = tmp_path / "user" / "records"
    udir.mkdir(parents=True)
    for n in user:
        (udir / f"{n}.md").write_text(f"---\ndescription: {n} user desc\n---\n# {n}\n")
    monkeypatch.setattr(sc, "_package_records", lambda: pkg)
    monkeypatch.setattr(sc, "USER_SKILLS_DIR", udir)
    return pkg, udir


def test_catalog_merges_package_and_user(monkeypatch, tmp_path):
    _fake_records(monkeypatch, tmp_path, package=("court-documents",), user=("my-beat",))
    assert set(sc.catalog()) == {"court-documents", "my-beat"}


def test_user_skill_overrides_package(monkeypatch, tmp_path):
    _, udir = _fake_records(monkeypatch, tmp_path, package=("court-documents",), user=("court-documents",))
    assert sc.catalog()["court-documents"] == str(udir / "court-documents.md")   # user wins


def test_read_skill_and_index(monkeypatch, tmp_path):
    _fake_records(monkeypatch, tmp_path, package=("court-documents",), user=("my-beat",))
    assert "court-documents desc" in sc.read_skill("court-documents")
    assert sc.read_skill("court-documents.md")                 # accepts a .md suffix
    idx = sc.build_index()
    assert "- `court-documents.md` — court-documents desc" in idx
    assert "- `my-beat.md` — my-beat user desc" in idx


def test_read_skill_unknown_returns_empty(monkeypatch, tmp_path):
    _fake_records(monkeypatch, tmp_path)
    assert sc.read_skill("nonexistent") == ""


def test_record_skills_ask_only_for_relationships_between_entities():
    """D466: a relationship to a statute, vote or payment is dropped, or invents a record."""
    import re
    not_entities = re.compile(
        r"statement|document|event|vote|recommendation|response|finding|transaction|instrument|amendment|charge|outcome"
        r"|decision(?!-)|remedy|award|sanction|stage|bill|legislation|statute|regulation|story|claim|corrections?\b|retraction"
        r"|exemption|grant|paper|flight|incident|fleet|substance|amount|contract|report|complaint|conflict|application"
        r"|certificate|ip address|name server|risk assessment|security interest|framework|courtcase|\border\b", re.I)
    checked = 0
    for name, path in sc.catalog().items():
        text = open(path, encoding="utf-8").read()
        section = re.search(r"(?ms)^## Relationships to extract.*?(?=^---|^## |\Z)", text)
        assert section, name
        rows = re.findall(r"(?m)^\d+\. \*\*(.+?) → (.+?)\*\*", section.group())
        assert rows, name
        for ends in rows:
            checked += 1
            assert not any(not_entities.search(e) for e in ends), (name, ends)
    assert checked > 100


def test_every_bundled_skill_has_advice_for_a_person():
    for name in sc.catalog():
        found = sc.advice(f"{name}.md")
        assert found and found["look_for"] and found["sources"], name
        assert "\n## " not in found["look_for"] and "---" not in found["look_for"].splitlines()


def test_a_skill_without_advice_and_an_unknown_one_have_none(monkeypatch, tmp_path):
    _fake_records(monkeypatch, tmp_path)
    assert sc.advice("court-documents") is None
    assert sc.advice("nonsense") is None and sc.advice(None) is None
