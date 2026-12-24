"""A document that can't be saved is reported, kept and tried again, and stops none of the others;
a batch follows the same rule for a failed document as a run extracting one at a time (D506)."""

import asyncio
import errno
import json

import pytest

from watchdog import model_client
from watchdog.ops import ingest as ops_ingest
from watchdog.pipeline import orchestrate, saving, write_vault

from tests.test_orchestrate import _extraction, _queue_doc
from tests.test_write_vault import make_vault

NAMES = {"sha-a": "a.pdf", "sha-b": "b.pdf", "sha-c": "c.pdf"}


def _answer(parsed):
    return model_client.ModelResult(parsed=parsed, text="", model="m", backend="claude-agent-sdk",
                                    auth_mode="subscription", cost_usd=0.01)


@pytest.fixture
def three(tmp_path, monkeypatch):
    """An investigation with three queued documents and a model that answers for each. Returns the
    folder and the prompts sent, as (task, text)."""
    vault = make_vault(tmp_path)
    for sha, name in NAMES.items():
        _queue_doc(vault, sha=sha, filename=name, text=f"{sha} Acme Corp filed an annual report.")
    calls = []

    async def fake(*, task, prompt, **_):
        text = model_client._flatten_prompt(prompt)
        calls.append((task, text))
        if task == "extract":
            sha = next(s for s in NAMES if f"{s} Acme" in text)
            return _answer(_extraction(sha, NAMES[sha]))
        return _answer({
            "classify": {"skill": "general-records.md"},
            "entity-synthesis": {"entity_syntheses": []},
            "timeline-dedup": {"groups": []},
            "reconcile": {"merges": [], "contradictions": []},
            "briefing": {"headline": "News", "account": [{"heading": None, "text": "Filings."}],
                         "not_shown": [], "next_steps": []},
        }.get(task, {}))
    monkeypatch.setattr(orchestrate.model_client, "acomplete_json", fake)
    return vault, calls


def _break_saving(monkeypatch, *shas, error=None):
    real = write_vault.run

    def run(*, extraction_path, **kw):
        if extraction_path.stem in shas:
            raise error or OSError("Permission denied")
        return real(extraction_path=extraction_path, **kw)
    monkeypatch.setattr(write_vault, "run", run)
    return lambda: monkeypatch.setattr(write_vault, "run", real)


def _saved(vault):
    return set(json.loads((vault / ".watchdog/registry/documents.json").read_text()))


def test_one_failed_save_is_reported_and_the_others_are_saved(three, monkeypatch):
    vault, calls = three
    fix = _break_saving(monkeypatch, "sha-b")

    summary = asyncio.run(orchestrate.run(vault))

    assert _saved(vault) == {"sha-a", "sha-c"}
    assert (summary["extracted"], summary["failed"]) == (2, 1)
    assert summary["not_saved"] == [{"sha256": "sha-b", "filename": "b.pdf", "reason": "Permission denied"}]
    assert ops_ingest.exit_code_for(summary) == 2
    assert "NOT SAVED b.pdf: Permission denied" in saving_log(vault)
    briefing = next(text for task, text in calls if task == "briefing")
    assert "a.pdf" in briefing and "b.pdf" not in briefing
    # Kept, so the next run saves it without extracting it again.
    assert saving._pending_commits(vault) == ["sha-b"]
    assert (vault / ".watchdog/queue/sha-b.json").exists()

    fix()
    calls.clear()
    again = asyncio.run(orchestrate.run(vault))
    assert _saved(vault) == set(NAMES)
    assert not again["not_saved"] and ops_ingest.exit_code_for(again) == 0
    assert "extract" not in [task for task, _ in calls]
    assert "b.pdf" in next(text for task, text in calls if task == "briefing")


def saving_log(vault):
    from watchdog.vault_paths import processing_log
    return processing_log(vault).read_text(encoding="utf-8")


def test_the_summary_says_a_document_was_not_saved(three, monkeypatch, capsys):
    vault, _ = three
    _break_saving(monkeypatch, "sha-b")
    summary = asyncio.run(orchestrate.run(vault))
    capsys.readouterr()

    ops_ingest._print_summary(summary)

    out = capsys.readouterr().out
    assert "not every document was saved" in out
    assert "1 document was extracted but could not be saved" in out
    assert "b.pdf" in out and "Permission denied" in out


def test_no_briefing_is_written_when_nothing_was_saved(three, monkeypatch):
    vault, calls = three
    _break_saving(monkeypatch, *NAMES)

    summary = asyncio.run(orchestrate.run(vault))

    assert summary["extracted"] == 0 and len(summary["not_saved"]) == 3
    assert "briefing" not in [task for task, _ in calls]
    assert saving._pending_commits(vault) == sorted(NAMES)


def test_a_full_disk_stops_the_saving_and_keeps_everything(three, monkeypatch):
    vault, _ = three
    _break_saving(monkeypatch, "sha-a", error=OSError(errno.ENOSPC, "No space left on device"))

    summary = asyncio.run(orchestrate.run(vault))

    assert "No space left" in summary["post_ingest_error"]
    assert ops_ingest.exit_code_for(summary) == 2
    assert saving._pending_commits(vault) == sorted(NAMES)


@pytest.mark.parametrize("damage", ['{"document": {', "[]"])
def test_a_damaged_extraction_does_not_block_the_others(three, damage):
    vault, _ = three
    asyncio.run(orchestrate.run(vault, skip_finalize=True))
    (vault / ".watchdog/extracted/sha-b.json").write_text(damage)

    out = asyncio.run(orchestrate.finalize(vault))

    assert _saved(vault) == {"sha-a", "sha-c"}
    assert [d["filename"] for d in out["not_saved"]] == ["b.pdf"]
    # Its document is still queued, and the next run extracts it afresh.
    summary = asyncio.run(orchestrate.run(vault))
    assert _saved(vault) == set(NAMES) and summary["extracted"] == 1


# ── conflicts found before saving ────────────────────────────────────────────────

def _conflict(**over):
    return {"entity_id": "acme-corp", "label": "Filing year", "a_value": "2023", "a_doc": "a",
            "a_page": 1, "b_value": "2024", "b_doc": "b", "b_page": 1, **over}


def _reconciled(monkeypatch, items):
    async def fake(vault, shas, *a, **k):
        return {"merged": [], "remap": {}, "contradictions": items if shas else [], "error": None}
    monkeypatch.setattr(orchestrate, "_reconcile_pre_commit", fake)


def test_a_conflict_survives_a_stop_after_saving(three, monkeypatch):
    vault, _ = three
    _reconciled(monkeypatch, [_conflict()])
    real = orchestrate._post_ingest

    async def stopped(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(orchestrate, "_post_ingest", stopped)
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(orchestrate.run(vault))
    assert _saved(vault) == set(NAMES)
    assert orchestrate.has_pending_finalization(vault)

    monkeypatch.setattr(orchestrate, "_post_ingest", real)
    out = asyncio.run(orchestrate.finalize(vault))

    assert [c["label"] for c in out["contradictions"]] == ["Filing year"]
    entity = json.loads((vault / ".watchdog/registry/entities.json").read_text())["acme-corp"]
    assert len(entity["contradictions"]) == 1
    assert not saving._contradictions_path(vault).exists()


def test_a_kept_conflict_follows_merges_and_needs_both_documents(three):
    vault, _ = three
    asyncio.run(orchestrate.run(vault))
    saving.keep_contradictions(
        vault, [_conflict(entity_id="acme-inc"), _conflict(b_doc="never-saved")], {"acme-inc": "acme"})

    kept = saving.pending_contradictions(vault, {"acme": "acme-corp"})

    assert [(c["entity_id"], c["b_doc"]) for c in kept] == [("acme-corp", "b")]


# ── a discounted batch follows the same rule ─────────────────────────────────────

@pytest.fixture
def batch(three, monkeypatch):
    vault, _ = three
    sent = []

    async def submit(vault, docs, **_):
        sent.append([d["sha"] for d in docs])
        return "batch_1"
    monkeypatch.setattr(orchestrate.batch_extract, "submit", submit)

    def go():
        return asyncio.run(orchestrate._submit_batch(
            vault, list(NAMES), None, "sonnet", None, None, 5, "haiku", 5, None, api_key="sk-x"))
    return vault, sent, go


def _classify(monkeypatch, error):
    async def resolve(vault, pf, *a, **k):
        if pf["filename"] == "b.pdf":
            raise error
        return "SKILL", "general-records"
    monkeypatch.setattr(orchestrate, "_resolve_skill", resolve)


def test_one_failed_classification_leaves_the_rest_in_the_batch(batch, monkeypatch):
    vault, sent, go = batch
    _classify(monkeypatch, ValueError("unreadable answer"))

    out = go()

    assert sent == [["sha-a", "sha-c"]] and out["batch_pending"]
    assert [(r["sha256"], r["status"]) for r in out["results"]] == [("sha-b", "failed")]
    assert "unreadable answer" in out["results"][0]["reason"]
    assert (vault / ".watchdog/queue/_failed/sha-b.json").exists()


@pytest.mark.parametrize("error, reason", [
    (model_client.RateLimitError("limit reached"), "rate_limit"),
    (model_client.ProviderAuthError("bad key"), "auth_error"),
])
def test_a_limit_or_a_refused_key_submits_nothing_and_keeps_the_queue(batch, monkeypatch, error, reason):
    vault, sent, go = batch
    _classify(monkeypatch, error)

    out = go()

    assert not sent and not out["batch_pending"] and out["stopped"]
    assert str(error) in out[reason]
    assert {p.stem for p in (vault / ".watchdog/queue").glob("*.json")} == set(NAMES)


def test_one_failed_long_document_leaves_the_rest_in_the_batch(batch, monkeypatch):
    vault, sent, go = batch
    _classify(monkeypatch, AssertionError("not classified here"))
    monkeypatch.setattr(orchestrate.section, "run", lambda v, s, **kw: {"sectioned": s == "sha-b"})

    async def broken(*a, **k):
        raise RuntimeError("section 2 failed")
    monkeypatch.setattr(orchestrate, "_extract_document", broken)

    out = go()

    assert sent == [["sha-a", "sha-c"]]
    assert [(r["sha256"], r["status"]) for r in out["results"]] == [("sha-b", "failed")]


def test_a_rate_limited_batch_run_is_reported_as_paused(batch, monkeypatch):
    vault, sent, _ = batch
    _classify(monkeypatch, model_client.RateLimitError("limit reached"))
    monkeypatch.setattr("watchdog.auth.resolve_auth", lambda *a, **k: {"mode": "api-key", "key": "sk-x"})

    summary = asyncio.run(orchestrate.run(vault, extract_backend="claude-batch"))

    assert summary["rate_limited"] and "limit reached" in summary["stop_message"]
    assert not summary["batch_pending"] and ops_ingest.exit_code_for(summary) == 2


def test_one_unusable_answer_does_not_block_collecting_a_batch(three, monkeypatch):
    vault, _ = three
    state = {"batch_id": "b1", "shas": list(NAMES), "model": "claude-sonnet-5-6",
             "skills": dict.fromkeys(NAMES, "general-records"), "effort": None, "backend": "claude-batch"}

    async def status(*a, **k):
        return {"processing_status": "ended", "request_counts": {}}

    async def collect(*a, **k):
        return {}

    async def finish(vault, sha, *a, **k):
        if sha == "sha-b":
            raise KeyError("document")
        return {"sha256": sha, "filename": NAMES[sha], "status": "ok"}
    monkeypatch.setattr(orchestrate.batch_extract, "status", status)
    monkeypatch.setattr(orchestrate.batch_extract, "collect", collect)
    monkeypatch.setattr(orchestrate, "_finish_batch_item", finish)

    out = asyncio.run(orchestrate._resume_batch(vault, state, None, None, "sk-x"))

    assert [r["status"] for r in out["results"]] == ["ok", "failed", "ok"]
    assert not out["batch_pending"]


def test_a_staged_document_shows_why_it_was_not_saved(three, monkeypatch, tmp_path):
    from watchdog.gui.api.vault import _failure_reasons
    vault, _ = three
    _break_saving(monkeypatch, "sha-b")
    asyncio.run(orchestrate.run(vault))

    assert _failure_reasons(vault, ["b.pdf"], "NOT SAVED") == {"b.pdf": "Permission denied"}
    assert _failure_reasons(vault, ["b.pdf"]) == {}


def test_the_reason_names_the_file_without_python_s_error_codes(tmp_path):
    inside = OSError(errno.EACCES, "Permission denied", str(tmp_path / "documents" / "a.md"))
    outside = OSError(errno.EACCES, "Permission denied", "/elsewhere/a.md")
    assert saving._why(inside, tmp_path) == "Permission denied (documents/a.md)"
    assert saving._why(outside, tmp_path) == "Permission denied (/elsewhere/a.md)"
    assert saving._why(OSError(errno.EIO, "Input/output error"), tmp_path) == "Input/output error"
    assert saving._why(OSError("odd"), tmp_path) == "odd"
    assert saving._why(SystemExit("Error: no title"), tmp_path) == "no title"
