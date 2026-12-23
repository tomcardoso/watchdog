"""What crosses investigations (D490): the shared watchlist, similar names in the Every
investigation search, and the search by meaning. Every name below is invented."""

import pytest

from watchdog import search
from watchdog.gui import engine_setup
from watchdog.pipeline import embed, watchlist

from tests.gui_support import call, call_error, register
from tests.test_write_vault import make_vault

pytest_plugins = ["tests.gui_support"]


def _terms(vault):
    return [(t["term"], t["shared"]) for t in watchlist.load_terms(vault)]


def test_a_shared_term_is_watched_in_every_investigation(tmp_path, wdg_home):
    a, b = make_vault(tmp_path / "a"), make_vault(tmp_path / "b")
    watchlist.add_terms(a, ["Pier 9"])
    assert call("review.watchlistAdd", vault=str(a), term="Ida Marsh", shared=True) == {"added": "Ida Marsh"}
    assert _terms(a) == [("Pier 9", False), ("Ida Marsh", True)]
    assert _terms(b) == [("Ida Marsh", True)]
    assert "Ida Marsh" not in ((a / "watchlist.md").read_text())      # not written to the folder
    assert "every investigation" in call_error("review.watchlistAdd", vault=str(b), term="ida marsh")["message"]
    # A term of one investigation can be widened, and is then listed once where it was.
    call("review.watchlistAdd", vault=str(b), term="Pier 9", shared=True)
    assert _terms(a) == [("Pier 9", False), ("Ida Marsh", True)]
    assert _terms(b) == [("Ida Marsh", True), ("Pier 9", True)]
    assert call_error("review.watchlistRemove", vault=str(b), term="Pier 9")["code"] == "not_found"
    call("review.watchlistRemove", vault=str(b), term="PIER 9", shared=True)
    assert _terms(b) == [("Ida Marsh", True)] and ("Pier 9", False) in _terms(a)


def test_a_shared_term_is_scanned_for(rich_vault, wdg_home):
    (rich_vault / "watchlist.md").unlink()
    call("review.watchlistAdd", vault=str(rich_vault), term="Page one of Report", shared=True)
    from watchdog.gui import vaultio
    hits = watchlist.scan(rich_vault, [{"sha256": s, "status": "ok"} for s in vaultio.load_documents(rich_vault)])
    assert hits and {h["term"] for h in hits} == {"Page one of Report"}


@pytest.mark.parametrize("term, name, aliases, found", [
    ("T. Roy", "Thomas Roy", [], "Thomas Roy"),
    ("Tom Roy", "Thomas Roy", [], "Thomas Roy"),
    ("Roy, Thomas", "Thomas J. Roy", [], "Thomas J. Roy"),
    ("Thomas Roy", "T. Roy", [], "T. Roy"),
    ("John Roe", "Jane Roe", ["J. Roe"], None),             # the full name decides, not the initial
    ("Thomas Roy", "Marie Roy", ["Roy"], None),             # a surname alone is not a match
    ("Tom Roy Jr.", "Thomas Roy Sr.", [], None),
    ("Thomas Roy", "Thomas Ray", [], None),
])
def test_similar_people(term, name, aliases, found):
    assert search.similar_name({"type": "person", "name": name, "aliases": aliases}, term) == found


def test_similar_bodies_differ_only_in_their_legal_ending():
    acme = {"type": "organization", "name": "The Acme Holdings Ltd.", "aliases": []}
    assert search.similar_name(acme, "Acme Holdings Limited") == "The Acme Holdings Ltd."
    assert search.similar_name(acme, "Acme Harbour Limited") is None
    assert search.similar_name(acme, "Ltd.") is None


def test_an_exact_name_comes_first_and_is_not_called_similar():
    manifest = {"a": {"type": "person", "name": "T. Roy"}, "b": {"type": "person", "name": "Thomas Roy"}}
    hits = search.manifest_matches(manifest, "Thomas Roy")
    assert [(h["id"], h.get("similar")) for h in hits] == [("b", None), ("a", "T. Roy")]


def test_the_everywhere_search_and_the_list_check_mark_similar_names(rich_vault, wdg_home):
    register(wdg_home, rich_vault, slug="rich", name="Rich Case")
    (v,) = call("search.everywhere", query="Robert Roe")["vaults"]
    assert [(e["id"], e["similar"]) for e in v["entity_hits"]] == [("bob-roe", "Bob Roe")]
    (t,) = call("search.batch", terms=["Robert Roe"], everywhere=True)["terms"]
    assert [h["similar"] for h in t["hits"]] == ["Bob Roe"]


def test_by_meaning_across_investigations(rich_vault, wdg_home, tmp_path, monkeypatch):
    empty = make_vault(tmp_path / "empty")
    register(wdg_home, rich_vault, slug="rich", name="Rich Case")
    register(wdg_home, empty, slug="empty", name="Empty Case")
    monkeypatch.setattr(engine_setup, "engine_ready", lambda: False)
    assert call("search.everywhereMeaning", query="who paid") == {"pending": True, "vaults": [], "skipped": []}
    monkeypatch.setattr(engine_setup, "engine_ready", lambda: True)
    monkeypatch.setattr(embed, "index_stats", lambda v: {"total": 1, "notes": 0, "passages": int(v != empty)})

    def fake(vault, query, top_n, min_score, scope, rerank):
        assert (query, top_n, scope, rerank) == ("who paid", 3, "corpus", False)
        return [{"filename": "report-one.pdf", "page": 2, "text": "Acme paid.", "score": 0.51234}]
    monkeypatch.setattr(embed, "search", fake)
    r = call("search.everywhereMeaning", query=" who paid ")
    (v,) = r["vaults"]
    assert v["slug"] == "rich" and v["passages"][0]["score"] == 0.5123 and v["passages"][0]["sha"]
    assert r["skipped"] == [{"slug": "empty", "reason": "nothing indexed for search yet"}]

    def broken(*a, **k):
        raise OSError("unreadable")
    monkeypatch.setattr(embed, "search", broken)
    assert {s["slug"] for s in call("search.everywhereMeaning", query="x")["skipped"]} == {"empty", "rich"}
    assert call_error("search.everywhereMeaning", query=" ")["code"] == "bad_params"
