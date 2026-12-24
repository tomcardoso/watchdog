"""Timeline events are compared with the model only when they could be the same, many dates to a
call, and a failed call is said (D521)."""

import asyncio
import json

import pytest

from watchdog import model_client
from watchdog.pipeline import orchestrate, timeline, timeline_dedup

from tests.test_write_vault import make_vault


def _event(date, text, source, **over):
    return {"date": date, "event": text, "source_sha256": source, "page": 1, "entity_ids": [],
            "basis": "stated", **over}


def _hold(vault, date, *events, new=()):
    """`events` already on the timeline for `date`; `new` waiting, one file per event."""
    td = vault / ".watchdog" / "timeline"
    td.mkdir(parents=True, exist_ok=True)
    if events:
        (td / f"{date}.ndjson").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    for e in new:
        (td / f"{date}_{e['source_sha256']}.ndjson").write_text(json.dumps(e) + "\n", encoding="utf-8")


def _held(vault, date):
    path = vault / ".watchdog" / "timeline" / f"{date}.ndjson"
    return [json.loads(line)["event"] for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def ask(tmp_path, monkeypatch):
    """`(vault, calls, answers)`: `answers[task]` is a parsed answer, an error to raise, or a
    function of the prompt; `calls` records (task, prompt)."""
    vault, calls, answers = make_vault(tmp_path), [], {}

    async def fake(*, task, prompt, **_):
        calls.append((task, prompt))
        got = answers.get(task, {"groups": [], "matches": []})
        got = got(prompt) if callable(got) else got
        if isinstance(got, Exception):
            raise got
        return model_client.ModelResult(parsed=got, text="", model="m", backend="b",
                                        auth_mode="api-key", cost_usd=0.0)
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)
    return vault, calls, answers


def _run(vault):
    out = {}
    asyncio.run(orchestrate._timeline_dedup_pass(vault, out, "haiku", None, None))
    return out


@pytest.mark.parametrize("a, b, same", [
    ("Acme Corp filed for bankruptcy", "A petition was filed by ACME", True),       # a name
    ("Paid $1,250,000 to a supplier", "a transfer of 1250000 was made", True),      # a figure
    ("L'entreprise Société Générale a payé", "payment by societe generale", True),  # accents
    ("the lease was signed", "the lease was signed", True),                         # same wording
    ("Bob Lee resigned", "A hearing was held in Toronto", False),
    ("On March 5, 2020 Bob resigned", "Hearing held March 5, 2020", False),         # only the date
    ("the lease was signed", "a hearing was held", False),
])
def test_only_events_sharing_a_name_or_a_figure_are_compared(a, b, same):
    events = [_event("2020-03-05", a, "s1"), _event("2020-03-05", b, "s2")]
    assert timeline_dedup.worth_comparing(events, 1) == ([0, 1] if same else [])


def test_a_shared_entity_is_enough_and_one_document_is_not_compared_with_itself():
    one = _event("2020-03-05", "he resigned", "s1", entity_ids=["bob-lee"])
    assert timeline_dedup.worth_comparing([one, {**one, "event": "a departure", "source_sha256": "s2"}], 1)
    assert not timeline_dedup.worth_comparing([one, {**one, "event": "a departure"}], 1)


def test_events_already_compared_and_unrelated_ones_are_left_out():
    events = [_event("2020-03-05", t, s) for t, s in
              [("Acme sued", "s1"), ("Acme was sued", "s2"), ("Bob resigned", "s3"), ("Bob left", "s4")]]
    assert timeline_dedup.worth_comparing(events, 3) == [2, 3]


def test_a_date_with_nothing_to_compare_is_merged_without_a_call(ask):
    vault, calls, _ = ask
    _hold(vault, "2020-03-05", _event("2020-03-05", "Bob Lee resigned", "s1"),
          new=[_event("2020-03-05", "A hearing was held in Toronto", "s2")])

    out = _run(vault)

    assert not calls and out["timeline_collisions"] == 1
    assert _held(vault, "2020-03-05") == ["Bob Lee resigned", "A hearing was held in Toronto"]
    assert timeline.collisions(vault) == []


def test_many_dates_go_in_one_call_and_each_is_folded(ask):
    vault, calls, answers = ask
    days = [f"2020-03-{d:02d}" for d in range(1, 31)]
    for day in days:
        _hold(vault, day, _event(day, f"Acme paid {day}", "s1"), new=[_event(day, "Acme made a payment", "s2")])
    answers["timeline-dedup"] = {"groups": [{"keep": 2 * i, "duplicates": [2 * i + 1]} for i in range(30)]}

    _run(vault)

    assert [t for t, _ in calls] == ["timeline-dedup"]
    assert all(_held(vault, day) == [f"Acme paid {day}"] for day in days)


def test_an_answer_never_folds_events_of_two_dates(ask):
    vault, _, answers = ask
    for day in ("2020-03-01", "2020-03-02"):
        _hold(vault, day, _event(day, "Acme paid", "s1"), new=[_event(day, "Acme made a payment", "s2")])
    answers["timeline-dedup"] = {"groups": [{"keep": 0, "duplicates": [2, 3]}, {"keep": 99, "duplicates": [1]}]}

    _run(vault)

    assert _held(vault, "2020-03-01") == _held(vault, "2020-03-02") == ["Acme paid", "Acme made a payment"]


def test_a_failed_call_is_said_and_only_its_dates_wait(ask, monkeypatch, capsys):
    vault, calls, answers = ask
    monkeypatch.setattr(timeline_dedup, "BUNDLE_EVENTS", 2)
    for day in ("2020-03-01", "2020-03-02"):
        _hold(vault, day, _event(day, "Acme paid", "s1"), new=[_event(day, "Acme made a payment", "s2")])
    answers["timeline-dedup"] = lambda p: (
        model_client.ModelError("not valid JSON") if "2020-03-01" in p
        else {"groups": [{"keep": 0, "duplicates": [1]}]})

    _run(vault)

    assert "events on 1 date could not be compared" in capsys.readouterr().out
    from watchdog.vault_paths import processing_log
    log = processing_log(vault).read_text(encoding="utf-8")
    assert "WARN timeline: 1 date not compared: not valid JSON" in log
    assert _held(vault, "2020-03-02") == ["Acme paid"]
    assert [c["date"] for c in timeline.collisions(vault)] == ["2020-03-01"]


def test_a_rate_limit_sends_no_further_calls(ask, monkeypatch):
    vault, calls, answers = ask
    monkeypatch.setattr(timeline_dedup, "BUNDLE_EVENTS", 2)
    monkeypatch.setattr(orchestrate, "_post_call_limit", lambda b: 1)
    for d in range(1, 9):
        day = f"2020-03-0{d}"
        _hold(vault, day, _event(day, "Acme paid", "s1"), new=[_event(day, "Acme made a payment", "s2")])
    _hold(vault, "2020-03", _event("2020-03", "Acme paid in March", "s3"))
    answers["timeline-dedup"] = model_client.RateLimitError("limit reached")

    _run(vault)

    assert len(calls) == 1
    assert len(timeline.collisions(vault)) == 8


def test_a_month_is_compared_again_only_when_its_events_change(ask):
    vault, calls, _ = ask
    _hold(vault, "2020-03", _event("2020-03", "Acme paid in March", "s1"),
          _event("2020-03", "a hearing was held", "s1"))
    _hold(vault, "2020-03-15", _event("2020-03-15", "Acme paid $400", "s2"))

    _run(vault)
    assert [t for t, _ in calls] == ["timeline-precision"]
    assert "Acme paid in March" in calls[0][1] and "a hearing was held" not in calls[0][1]

    _run(vault)
    assert len(calls) == 1

    _hold(vault, "2020-03-20", _event("2020-03-20", "Acme paid again", "s3"))
    _run(vault)
    assert len(calls) == 2


def test_a_folded_month_is_not_compared_again(ask):
    vault, calls, answers = ask
    _hold(vault, "2020-03", _event("2020-03", "a hearing was held", "s1"), _event("2020-03", "Acme paid in March", "s1"))
    _hold(vault, "2020-03-15", _event("2020-03-15", "Acme paid $400", "s2"))
    answers["timeline-precision"] = {"matches": [{"coarse": 0, "precise": 0}]}

    _run(vault)
    _run(vault)

    assert _held(vault, "2020-03") == ["a hearing was held"]
    assert len(calls) == 1


def test_a_run_stopped_while_merging_leaves_no_repeat(ask):
    vault, calls, _ = ask
    same = _event("2020-03-05", "Bob Lee resigned", "s1", entity_ids=["bob"])
    _hold(vault, "2020-03-05", same, new=[{**same, "entity_ids": ["bob", "acme"]}])

    _run(vault)

    assert not calls and _held(vault, "2020-03-05") == ["Bob Lee resigned"]
