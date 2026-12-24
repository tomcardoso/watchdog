"""A long record's stored facts are checked against new ones without sending them all (D507)."""

import json

from watchdog.pipeline import reconcile, related_facts

from tests.test_reconcile import _stage, _touch, make_vault

HUB = "acme-corp"


def _noise(n):
    return [{"fact": f"Acme Corp opened warehouse {i} in Town{i}.", "entities": [HUB, f"town{i}"]}
            for i in range(n)]


def test_a_short_record_is_sent_whole():
    stored = _noise(related_facts.ALL_UP_TO)
    assert related_facts.select([{"fact": "Acme Corp is insolvent."}], stored, HUB) == stored


def test_a_long_record_keeps_what_the_new_facts_are_about_in_its_order():
    stored = _noise(3000)
    alike = [{"fact": "Acme Corp reported revenue of $10 million.", "entities": [HUB]},      # wording
             {"fact": "A payment of $4,350,000 was approved.", "entities": [HUB]},           # figure
             {"fact": "He was still a director.", "entities": [HUB, "bob-lee"]},             # entity
             {"fact": "A dinner took place.", "date": "2021-03-04", "entities": [HUB]}]      # date
    for i, f in enumerate(alike):
        stored.insert(100 + i, f)
    new = [{"fact": "Acme's revenues were $14 million.", "entities": [HUB]},
           {"fact": "It paid 4350000 for the lot.", "entities": [HUB]},
           {"fact": "Bob resigned.", "entities": [HUB, "bob-lee"], "date": "2021-03-04"}]

    kept = related_facts.select(new, stored, HUB)

    assert all(f in kept for f in alike)
    assert len(kept) == related_facts.ALL_UP_TO
    assert [stored.index(f) for f in kept] == sorted(stored.index(f) for f in kept)
    assert stored[-1] in kept          # filled up with the newest


def test_what_is_sent_stops_growing_with_the_record():
    new = [{"fact": f"Acme Corp opened warehouse {i}.", "entities": [HUB]} for i in range(5)]
    assert len(related_facts.select(new, _noise(500), HUB)) \
        == len(related_facts.select(new, _noise(5000), HUB)) == related_facts.ALL_UP_TO


def test_many_new_facts_each_bring_their_closest(monkeypatch):
    monkeypatch.setattr(related_facts, "ALL_UP_TO", 10)
    stored = _noise(100)
    new = [{"fact": f"The warehouse in Town{i} closed.", "entities": [HUB]} for i in range(40)]
    kept = related_facts.select(new, stored, HUB)
    assert all(stored[i] in kept for i in range(40))


def test_the_call_says_how_many_stored_facts_were_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(related_facts, "ALL_UP_TO", 5)
    monkeypatch.setattr(related_facts, "PER_NEW_FACT", 2)
    vault = make_vault(tmp_path)
    (vault / ".watchdog" / "extracted").mkdir(parents=True, exist_ok=True)
    (vault / ".watchdog" / "extracted" / "sha-a.json").write_text(json.dumps({
        "document": {"sha256": "sha-a", "filename": "doc-a.pdf",
                     "key_facts": [*_noise(40), {"fact": "Acme Corp reported $10M revenue.", "entities": [HUB]}]},
        "entities": [{"id": HUB, "name": "Acme Corp", "type": "Company"}]}))
    _stage(vault, "sha-c", "doc-c.pdf", [_touch(HUB, "Acme Corp", "Company", "Acme Corp reported $14M revenue.")])

    acme = next(e for e in reconcile.build_bundle(vault, ["sha-c"])["entities"] if e["entity_id"] == HUB)

    assert "[36 stored facts less like the new ones are not shown]" in acme["stored_facts"]
    assert acme["stored_facts"].count("- [f:") == 5
    assert "$10M revenue" in acme["stored_facts"]
