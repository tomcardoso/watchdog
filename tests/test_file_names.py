"""Long names never block a document or an investigation (D504)."""

import json

import pytest

from watchdog.pipeline import entity_notes, originals, own_text, write_vault
from watchdog.pipeline.file_names import LIMIT, SLUG_MAX, fit, short_slug
from watchdog.pipeline.json_io import write_text_atomic
from watchdog.pipeline.write_vault import RegistryBatch, slugify


def _size(name):
    return len(name.encode("utf-8"))


def test_a_long_slug_is_cut_and_two_with_one_start_stay_apart():
    a, b = slugify("Montréal " * 40 + "one"), slugify("Montréal " * 40 + "two")
    assert a != b and max(_size(a), _size(b)) <= SLUG_MAX
    assert slugify(a) == a == short_slug(a)
    assert slugify("Acme Corp") == "acme-corp"


def test_fit_keeps_the_ending_and_never_splits_a_letter():
    name = fit("é" * 200, "-2.pdf", room=4)
    assert name.endswith("é-2.pdf") and _size(name) <= LIMIT - 4
    assert fit("order", "-2.pdf") == "order-2.pdf"


def test_a_file_at_the_limit_is_still_replaced_whole(tmp_path):
    path = tmp_path / ("n" * 252 + ".md")
    write_text_atomic(path, "one")
    write_text_atomic(path, "two")
    assert path.read_text() == "two" and [p.name for p in tmp_path.iterdir()] == [path.name]


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    for d in ("incoming", "entities", ".watchdog/queue", ".watchdog/registry", ".watchdog/extracted"):
        (v / d).mkdir(parents=True)
    return v


def _staged(vault, filename, entity_id, entity_name="Acme", sha="a" * 64):
    hidden = originals.staging_dir(vault) / sha
    hidden.mkdir(parents=True)
    (hidden / filename).write_text("original " + sha)
    (vault / ".watchdog" / "queue" / f"{sha}.json").write_text(json.dumps(
        {"pages": [{"page": 1, "markdown": "The text"}]}))
    path = vault / ".watchdog" / "extracted" / f"{sha}.json"
    path.write_text(json.dumps({
        "document": {"sha256": sha, "filename": filename, "title": "T", "page_count": 1,
                     "original_path": originals.staged_path(sha, filename), "sidecar": "source: x\n"},
        "entities": [{"id": entity_id, "name": entity_name, "type": "organization", "aliases": [],
                      "roles": []}],
        "morgue_entity_id": entity_id, "morgue_document_type": "order"}))
    return path


def _registry(vault, name):
    return json.loads((vault / ".watchdog" / "registry" / f"{name}.json").read_text())


@pytest.mark.parametrize("stem", ["n" * 231, "é" * 125])
def test_documents_with_names_near_the_limit_are_saved(vault, stem):
    name = f"{stem}.txt"
    for sha in ("a" * 64, "b" * 64):           # the same name twice: the second gets a code
        write_vault.run(_staged(vault, name, "acme", sha=sha), vault, quiet=True)
    for sha, rec in _registry(vault, "documents").items():
        assert (vault / rec["morgue_path"]).read_text() == "original " + sha
        assert (vault / f"{rec['morgue_path']}.yml").is_file()
        assert (vault / rec["text_path"]).is_file() and (vault / f"{rec['document_note']}.md").is_file()


def test_an_extraction_staged_with_an_overlong_entity_is_saved(vault):
    """What blocked an investigation in 1.3.0: the id is already in the stored extraction."""
    eid = "very-long-body-" * 16
    write_vault.run(_staged(vault, "a.txt", eid.strip("-")), vault, quiet=True)
    (entry,) = _registry(vault, "entities").values()
    assert (vault / f"{entry['note_path']}.md").is_file()


def test_one_note_that_cannot_be_written_does_not_stop_the_batch(vault, monkeypatch, capsys):
    paths = [_staged(vault, "a.txt", "acme", "Acme", "a" * 64),
             _staged(vault, "b.txt", "bravo", "Bravo", "b" * 64)]
    real = own_text.write

    def write(v, path, content):
        if path.stem == "acme":
            raise OSError(5, "Input/output error")
        real(v, path, content)
    with monkeypatch.context() as m:
        m.setattr(own_text, "write", write)
        with RegistryBatch(vault) as batch:
            for p in paths:
                write_vault.run(p, vault, quiet=True, batch=batch)
                batch.committed()
    assert set(_registry(vault, "entities")) == {"acme", "bravo"}
    assert (vault / "entities/organization/bravo.md").is_file()
    assert "the note of Acme could not be written" in capsys.readouterr().err
    entity_notes.refresh(vault, {"bravo"})     # the next write of any note tries it again
    assert (vault / "entities/organization/acme.md").is_file()


def test_a_full_disk_still_stops_the_batch(vault, monkeypatch):
    def full(*a):
        raise OSError(28, "No space left on device")
    path = _staged(vault, "a.txt", "acme")
    monkeypatch.setattr(own_text, "write", full)
    with pytest.raises(OSError):
        write_vault.run(path, vault, quiet=True)
