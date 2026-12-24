"""The record-skills comparison (`benchmarks/record_skills_test.py`), run whole with a stand-in for
the model: no call is made."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

BENCHMARKS_DIR = Path(__file__).resolve().parent.parent / "benchmarks"
if str(BENCHMARKS_DIR) not in sys.path:
    sys.path.insert(0, str(BENCHMARKS_DIR))

import record_skills_test as rst  # noqa: E402

from watchdog import config, model_client, skills_catalog  # noqa: E402


def test_the_short_version_keeps_only_fields_and_red_flags():
    skill = skills_catalog.read_skill("court-documents")
    short = rst.shorten(skill)
    assert [ln for ln in short.splitlines() if ln.startswith("## ")] == ["## Fields to extract", "## Red flags"]
    assert short.startswith("# ") and len(short) < len(skill) / 2


def test_every_document_has_a_skill_that_can_be_shortened():
    assert len(rst.DOCS) == len(set(rst.DOCS.values())) == 10
    for skill in rst.DOCS.values():
        assert len(rst.skill_for("short", skill)) < len(rst.skill_for("matched", skill))


def test_the_plan_covers_every_combination_once_and_never_changes():
    jobs = rst.plan(rst.DOCS)
    assert jobs == rst.plan(rst.DOCS)
    assert len({(j["doc"], j["arm"], j["repeat"]) for j in jobs}) == len(jobs) == 90


def test_the_purse_refuses_a_call_that_could_pass_the_budget_and_remembers(tmp_path):
    purse = rst.Purse(tmp_path / "spend.json", 0.25)
    assert purse.open() and purse.open() and not purse.open()
    purse.add(0.2)
    purse.close()
    purse.close()
    assert not rst.Purse(tmp_path / "spend.json", 0.25).open()


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setattr(rst, "DOCS", {"a.pdf": "court-documents", "b.pdf": "audit-reports"})
    monkeypatch.setenv(rst.KEY_ENV, "not-a-key")
    # `connect` replaces these for good; monkeypatch puts them back afterwards.
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setattr(model_client, "_resolve_backend_auth", model_client._resolve_backend_auth)
    monkeypatch.setattr(rst.tempfile, "tempdir", str(tmp_path))
    (tmp_path / "pages").mkdir()
    (tmp_path / "keys").mkdir()
    for name in rst.DOCS:
        (tmp_path / "pages" / f"{name}.json").write_text(json.dumps({
            "pages": [{"page": 1, "markdown": "The board fined Acme Ltd. $5,000 on May 1, 2020."}],
            "harvest": {"names": []}}))
        (tmp_path / "keys" / f"{name}.yaml").write_text(yaml.safe_dump([
            {"id": "c1", "kind": "core", "page": 1, "text": "Acme was fined $5,000."},
            {"id": "s1", "kind": "skill", "page": 1, "text": "The fine is dated May 1, 2020."}]))
    return tmp_path


def _model(monkeypatch, prompts):
    async def answer(*, task, prompt, **_):
        text = prompt if isinstance(prompt, str) else json.dumps(prompt)
        prompts.append((task, text))
        if task == "judge":
            parsed = {"verdicts": [{"id": "c1", "stated": True}, {"id": "s1", "stated": False}]}
        else:
            parsed = {"entities": [], "morgue_entity_id": None, "scratchpad": "A lead.", "document": {
                "title": "Decision", "document_type": "decision", "summary": "Acme was fined.",
                "key_facts": [{"fact": "The board fined Acme Ltd. $5,000.", "page": 1}]}}
        return SimpleNamespace(parsed=parsed, cost_usd=0.01, model="m", backend="claude-api", usage=None,
                               attempts=1, latency_s=0.1, auth_mode="api-key", pruned=[], rate_limit=None)
    monkeypatch.setattr(model_client, "acomplete_json", answer)


def test_the_whole_comparison(work, monkeypatch):
    prompts = []
    _model(monkeypatch, prompts)
    asyncio.run(rst.run(work, rst.Purse(work / "spend.json", 5)))
    runs = rst.load_runs(work)
    assert len(runs) == 18 and all(r["ok"] for r in runs)
    assert runs[0]["extraction"]["scratchpad"] == "A lead."

    _model(monkeypatch, prompts)
    asyncio.run(rst.judge(work, rst.Purse(work / "spend.json", 5)))
    judged = [p for task, p in prompts if task == "judge"]
    assert len(judged) == 18
    assert not any(word in p for p in judged for word in ("matched", "general-records", "court-documents"))
    assert json.loads((work / "spend.json").read_text())["spent_usd"] == pytest.approx(0.36)

    rst.sample(work)
    rows = json.loads((work / "sample.json").read_text())
    assert len(rows) == 6 and all(set(r) == {"n", "doc", "fact"} for r in rows)
    (work / "sample-marks.json").write_text(json.dumps({str(r["n"]): True for r in rows}))
    text = rst.report(work)
    assert "18 of 18 runs, 18 judged" in text
    assert "| matched | 100% (100% to 100%) | 0% (0% to 0%) | 1.0 | 0.0 | 0 | $0.06 | 0 of 2 |" in text


def test_a_run_stops_at_the_budget_and_picks_up_where_it_left_off(work, monkeypatch, capsys):
    _model(monkeypatch, [])
    asyncio.run(rst.run(work, rst.Purse(work / "spend.json", 0.15)))
    done = len(rst.load_runs(work))
    assert 0 < done < 18 and "STOPPED AT THE BUDGET" in capsys.readouterr().out
    _model(monkeypatch, [])
    asyncio.run(rst.run(work, rst.Purse(work / "spend.json", 5)))
    assert len(rst.load_runs(work)) == 18


def test_nothing_runs_without_every_answer_key(work, monkeypatch):
    prompts = []
    _model(monkeypatch, prompts)
    (work / "keys" / "b.pdf.yaml").unlink()
    with pytest.raises(SystemExit, match="answer key"):
        asyncio.run(rst.run(work, rst.Purse(work / "spend.json", 5)))
    assert not prompts
