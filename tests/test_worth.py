"""Worth your time (D492): the checked chore that sorts Review's open items, what code decides for
itself, the reporter's own placing, and what Review shows. Every name is invented."""

import asyncio
import json

import pytest

from watchdog import model_client, triage
from watchdog.pipeline import leads, orchestrate, requests, resolutions, worth

from tests.gui_support import call, call_error
from tests.test_write_vault import make_vault

HELD_SHA = "h" * 64


def _conflict(rid, entity, a, b, facts=("f-1", "f-2")):
    text = (f"> [!contradiction] {rid}\n> - **{a}** — [[documents/claim#^{facts[0]}|Claim]], p. 1\n"
            f"> - **{b}** — [[documents/defence#^{facts[1]}|Defence]], p. 2")
    return {"id": entity, "name": entity.title(), "note_path": f"entities/{entity}",
            "callouts": [{"rid": f"contradiction:{rid}", "summary": rid, "text": text}]}


def _inferred(entity, *claims):
    return {"rid": f"lead:inferred:{entity}", "id": entity, "name": entity.title(),
            "claims": list(claims), "note_path": f"entities/{entity}"}


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = make_vault(tmp_path)
    reg = v / ".watchdog" / "registry"
    reg.mkdir(parents=True, exist_ok=True)
    (reg / "documents.json").write_text(json.dumps({
        HELD_SHA: {"title": "Bill of sale for the tug Marigold", "document_type": "Bill of Sale",
                   "document_note": "documents/bill", "filename": "bill.pdf", "date_of_document": "2021-05-04"},
        "c" * 64: {"title": "Statement of claim", "document_type": "Statement of Claim",
                   "document_note": "documents/claim", "filename": "claim.pdf"}}), encoding="utf-8")
    requests.record(v, [{"type": "Record", "what": "Bill of sale for the tug Marigold", "why_it_matters": "Who paid"},
                        {"type": "Record", "what": "Lease of berth 12", "why_it_matters": "Rent"}],
                    sha256="c" * 64, filename="claim.pdf", document_note="documents/claim")
    found = {"contradictions": [_conflict("price", "acme", "Paid $5", "Paid nothing"),
                                _conflict("price again", "bolt", "Paid $5", "Paid nothing"),
                                _conflict("spelling", "acme", "Jon", "John", ("f-3", "f-4"))],
             "inferred": [_inferred("acme", "Acme may own Bolt")], "unprofiled": [], "isolated": []}
    monkeypatch.setattr(leads, "scan", lambda _v, include_background=False: found)
    return v


def _rid(vault, what):
    return next(r["rid"] for r in requests.open_requests(vault) if r["what"] == what)


def _run(vault, monkeypatch, places, keep=None, out=None, seen=None):
    """`places`: text found in an item → the canned answer; everything else is `other`."""
    async def fake(**kw):
        seen is not None and seen.append((kw["task"], kw["prompt"]))
        body = kw["prompt"].split("ITEMS:\n\n", 1)[1]
        answers = []
        for block in _blocks(body):
            n, text = block
            if kw["task"] == "review-shortlist":
                answers.append({"item": n, "keep": bool(keep and keep(text))})
                continue
            a = next((v for k, v in places.items() if k in text), {"place": "other"})
            answers.append({"item": n, "held": "", "title": "", "why": "", **a})
        return model_client.ModelResult(parsed={"answers": answers}, text="", model="fake-model",
                                        backend="claude-api", auth_mode="api-key",
                                        usage={"input_tokens": 1, "output_tokens": 1}, cost_usd=0.0, latency_s=0.0)
    monkeypatch.setattr(orchestrate, "_call_model", fake)
    out = {} if out is None else out
    asyncio.run(orchestrate._worth_pass(vault, out, None, "haiku", None, None))
    return out


def _blocks(body):
    import re
    parts = re.split(r"(?m)^(\d+)\. ", body)
    return [(int(n), text) for n, text in zip(parts[1::2], parts[2::2])]


LOOK = {"place": "worth", "title": "Did Acme pay for the tug", "why": "It decides who owned it."}


def _place(vault, rid):
    return (worth.load(vault)["items"].get(rid) or {}).get("place")


def test_items_are_sorted_once_and_code_finds_the_repeat(vault, monkeypatch):
    seen = []
    out = _run(vault, monkeypatch, {"price": LOOK, "spelling": {"place": "slip"},
                                    "Marigold": {"place": "have", "held": "a"}}, seen=seen)
    assert out["worth"] == {"new": 1, "set_aside": 3}
    assert _place(vault, "contradiction:price") == "worth"
    assert _place(vault, "contradiction:price again") == "repeat"       # same two facts, by code
    assert _place(vault, "contradiction:spelling") == "slip"
    assert _place(vault, _rid(vault, "Lease of berth 12")) == "other"
    held = worth.load(vault)["items"][_rid(vault, "Bill of sale for the tug Marigold")]
    assert held["place"] == "have" and held["held"] == [HELD_SHA]
    # The model sees which document each side comes from, and the held document it may be.
    (_, prompt), = seen
    assert "Paid $5 — in: Statement of claim · Statement of Claim" in prompt
    assert "held a: Bill of sale for the tug Marigold · Bill of Sale · 2021-05-04" in prompt
    assert "price again" not in prompt
    # Nothing new, no call.
    _run(vault, monkeypatch, {}, seen=seen)
    assert len(seen) == 1


def test_an_item_stays_on_the_list_and_a_changed_one_is_asked_again(vault, monkeypatch):
    lead = "lead:inferred:acme"
    _run(vault, monkeypatch, {"may own Bolt": {**LOOK, "title": "Does Acme own Bolt"}})
    assert _place(vault, lead) == "worth"
    leads.scan(vault)["inferred"][0]["claims"].append("Acme may own Cask")
    seen = []
    _run(vault, monkeypatch, {}, seen=seen)
    assert len(seen) == 1 and "may own Cask" in seen[0][1] and "Does Acme own Bolt" in seen[0][1]
    assert _place(vault, lead) == "worth"                               # `other` never takes one off
    _run(vault, monkeypatch, {}, seen=seen)
    assert len(seen) == 1                                               # nor is it asked every run


def test_too_many_proposals_go_to_a_second_call(vault, monkeypatch):
    monkeypatch.setattr(worth, "LIST_AIM", 1)
    seen = []
    _run(vault, monkeypatch, {"price": LOOK, "Lease": {**LOOK, "title": "Get the lease"}},
         keep=lambda t: "lease" in t, seen=seen)
    assert [t for t, _ in seen] == ["review-worth", "review-shortlist"]
    assert _place(vault, _rid(vault, "Lease of berth 12")) == "worth"
    assert _place(vault, "contradiction:price") == "other"


def test_a_failed_call_moves_nothing_but_the_repeat(vault, monkeypatch):
    async def boom(**kw):
        raise model_client.ModelError("down")
    monkeypatch.setattr(orchestrate, "_call_model", boom)
    asyncio.run(orchestrate._worth_pass(vault, {}, None, "haiku", None, None))
    assert {v["place"] for v in worth.load(vault)["items"].values()} == {"repeat"}
    assert len(worth.pending(worth.candidates(vault), worth.load(vault))) == 5


def test_validate_keeps_a_place_to_its_kind():
    conflict = {"kind": "contradictions", "held": []}
    request = {"kind": "requests", "held": ["s1"]}
    v = lambda item, **a: worth.validate(item, a)   # noqa: E731
    assert v(conflict, place="nonsense") is None
    assert v(conflict, **{**LOOK, "title": "x" * 300}) is None
    assert v(conflict, **{**LOOK, "why": "See [[entities/x]]"}) is None
    assert v(conflict, **{**LOOK, "why": ""}) is None
    assert v(conflict, **LOOK)["title"] == LOOK["title"]
    assert v(request, place="sides")["place"] == "other"
    assert v(request, place="slip")["place"] == "other"
    assert v(request, place="have", held="a")["held"] == ["s1"]
    assert v(request, place="have", held="b")["place"] == "other"       # no such held document
    assert v(conflict, place="have", held="a")["place"] == "other"


def test_a_held_document_must_share_its_telling_words():
    held = worth.Held({"s1": {"title": "Affidavit of Ina Quill", "document_type": "Affidavit"},
                       "s2": {"title": "Affidavit of Tom Reed", "document_type": "Affidavit"},
                       "s3": {"title": "Notice of motion", "document_type": "Notice"}})
    assert held.like("Affidavit of Ina Quill, sworn") == ["s1"]
    assert held.like("Affidavit of Ina Quill", {"s1"}) == []            # it made the request
    assert held.like("Bank statements for 2020") == []
    assert held.like("") == []


def test_the_reporters_placing_stands(vault, monkeypatch):
    v = str(vault)
    lease = _rid(vault, "Lease of berth 12")
    _run(vault, monkeypatch, {"price": LOOK, "spelling": {"place": "slip"}})
    assert call("review.place", vault=v, rids=["contradiction:price", "contradiction:spelling"], where="other") \
        == {"placed": ["contradiction:price", "contradiction:spelling"]}
    assert call("review.place", vault=v, rids=[lease], where="worth") == {"placed": [lease]}
    assert call("review.place", vault=v, rids=[lease], where="worth") == {"placed": []}
    worth.record(vault, worth.candidates(vault), {lease: worth.validate({"kind": "requests", "held": []}, {"place": "other"}),
                                                  "contradiction:price": {"place": "worth", "title": "t", "why": "w", "held": []}})
    assert _place(vault, lease) == "worth" and _place(vault, "contradiction:price") == "other"
    assert call_error("review.place", vault=v, rids=[lease], where="have")["code"] == "bad_params"
    assert call_error("review.place", vault=v, rids=["alert:x"], where="worth")["code"] == "bad_params"


def test_a_merge_does_not_take_an_item_off_the_list(vault, monkeypatch):
    lease, bill = _rid(vault, "Lease of berth 12"), _rid(vault, "Bill of sale for the tug Marigold")
    _run(vault, monkeypatch, {"Lease": LOOK, "may own Bolt": LOOK})
    requests.merge_duplicates(vault, bill, [lease])
    assert _place(vault, bill) == "worth" and _place(vault, lease) is None
    resolutions.remap_entity(vault, "acme", "acme-ltd")
    assert _place(vault, "lead:inferred:acme-ltd") == "worth"


def test_what_the_app_shows(vault, monkeypatch):
    assert triage.worth_your_time(vault) == {"judged": False, "items": []}
    _run(vault, monkeypatch, {"Lease": LOOK, "Marigold": {"place": "have", "held": "a"}})
    lease, bill = _rid(vault, "Lease of berth 12"), _rid(vault, "Bill of sale for the tug Marigold")
    got = triage.worth_your_time(vault)
    assert got["judged"] and [(i["rid"], i["title"], i["reason"], i["kind"]) for i in got["items"]] == \
        [(lease, LOOK["title"], LOOK["why"], "requests")]
    assert triage.set_aside(vault)[bill] == {"place": "have", "held": [HELD_SHA]}
    r = call("vault.requests", vault=str(vault))
    row = next(x for x in r["open"] if x["rid"] == bill)
    assert row["set_aside"] == "have" and row["held"] == [{"sha": HELD_SHA, "title": "Bill of sale for the tug Marigold"}]
    assert sum(g["count"] for g in r["groups"]) == 1                    # what is set aside is not counted
    resolutions.resolve(vault, [lease], label="review")
    assert triage.worth_your_time(vault)["items"] == []


def test_a_file_from_a_newer_version_is_left_alone(vault, monkeypatch):
    worth.path(vault).write_text(json.dumps({"schema_version": 99, "items": {}}), encoding="utf-8")
    seen = []
    _run(vault, monkeypatch, {"price": LOOK}, seen=seen)
    assert seen == [] and worth.load(vault)["items"] == {}
    assert call_error("review.place", vault=str(vault), rids=["contradiction:price"], where="worth")["code"] == "too_new"


def test_the_briefing_names_what_the_batch_put_on_the_list(vault, monkeypatch):
    (vault / "briefings").mkdir(exist_ok=True)
    note = vault / "briefings" / "2026-01-01.md"
    note.write_text("# T\n\nAccount.\n\n## Also in Review\n\n- 1 more\n", encoding="utf-8")
    _run(vault, monkeypatch, {"Lease": LOOK}, out={"briefing": "briefings/2026-01-01.md"})
    assert note.read_text(encoding="utf-8") == (
        "# T\n\nAccount.\n\n## Worth your time\n\n- **Did Acme pay for the tug**: It decides who owned it.\n\n"
        "## Also in Review\n\n- 1 more\n")


def test_what_rests_only_on_background_documents_is_not_judged(vault, monkeypatch):
    from watchdog.pipeline import background
    lease = _rid(vault, "Lease of berth 12")
    assert call("review.place", vault=str(vault), rids=[lease], where="worth") == {"placed": [lease]}
    background.run_mark(vault, ["c" * 64], True)                 # the document that asks for it
    seen = []
    _run(vault, monkeypatch, {}, seen=seen)
    assert "Lease of berth 12" not in seen[0][1]
    assert triage.worth_your_time(vault)["items"] == []
    background.run_mark(vault, ["c" * 64], False)
    assert [i["rid"] for i in triage.worth_your_time(vault)["items"]] == [lease]     # its place was kept


# ── reading notes (D508) ─────────────────────────────────────────────────────────────────

def _note(vault, sha, text):
    d = vault / ".watchdog" / "extracted"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{sha}.json").write_text(json.dumps({"document": {"reading_notes": text}}), encoding="utf-8")


def test_a_documents_notes_can_join_the_list_and_nothing_else(vault, monkeypatch):
    claim, bill = "c" * 64, HELD_SHA
    _note(vault, claim, "- Ask who signed for [[Bolt]].\n- Nobody explains the berth fee.")
    _note(vault, bill, "- Routine form.")
    seen = []
    _run(vault, monkeypatch, {"berth fee": {"place": "worth", "title": "Who set the berth fee", "why": "Money."},
                              "Routine form": {"place": "slip"}}, seen=seen)
    assert "notes: written while reading Statement of claim · Statement of Claim" in seen[0][1]
    state = worth.load(vault)["items"]
    assert state[worth.note_id(claim)]["place"] == "worth" and state[worth.note_id(bill)]["place"] == "other"
    [item] = [i for i in triage.worth_your_time(vault)["items"] if i["kind"] == "notes"]
    assert item["title"] == "Who set the berth fee" and item["sha"] == claim and item["note"] == "documents/claim"
    assert item["detail"][1] == "Nobody explains the berth fee." and "[[" not in item["detail"][0]
    # In no queue and no count: only on the list.
    assert not any(i["rid"].startswith("note:") for i in call("review.items", vault=str(vault))["items"])
    # Not asked about again, and gone from the list once handled.
    seen.clear()
    _run(vault, monkeypatch, {}, seen=seen)
    assert seen == []
    resolutions.resolve(vault, [worth.note_id(claim)])
    assert not [i for i in triage.worth_your_time(vault)["items"] if i["kind"] == "notes"]
    assert next(r["kind"] for r in call("review.resolved", vault=str(vault))["items"]) == "notes"


def test_ask_claude_and_the_document_page_get_the_notes(vault):
    from watchdog import session_lookup
    _note(vault, "c" * 64, "- Ask who signed.\n2) Check [[x]]")
    [row] = session_lookup.find_documents(vault, name="Statement of claim")["documents"]
    assert row["reading_notes"].startswith("- Ask who signed.")
    assert worth.note_lines(row["reading_notes"]) == ["Ask who signed.", "Check [[x]]"]
    doc = call("vault.document", vault=str(vault), sha="c" * 64)
    assert doc["reading_notes"][0] == "Ask who signed." and "[[" not in doc["reading_notes"][1]
