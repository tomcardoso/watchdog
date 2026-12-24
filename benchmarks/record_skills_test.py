#!/usr/bin/env python3
"""Do the record skills improve what Watchdog extracts?

Ten public documents of ten types, each read three ways with the app's own extraction code and
default model (Haiku 5.5 at `high`), three times each:

  matched  the document type's own record skill, whole
  short    the same skill cut to its "Fields to extract" and "Red flags" sections
  general  the general-records skill, which any unrecognized document gets

Everything else in the request is the same: page text, checklist of names, no brief. Steps, in order
(every file goes to --workdir, which must be outside the repository):

  --prepare   read the PDFs in --docs (names in DOCS) into page text, first 20 pages of each
  (then write keys/<file>.yaml for every document, from its pages, BEFORE any run; see RUNBOOK.md)
  --estimate  prompt sizes and a rough cost; makes no call
  --run       the 90 extractions, in a fixed shuffled order; safe to stop and start again
  --judge     which key items each extraction states, judged without saying which way it was read
  --sample    facts to check by hand against their pages, labelled only by number
  --report    the tables

The key is read from WATCHDOG_BENCH_ANTHROPIC_KEY and never printed or saved. All spending is added
up in spend.json across steps, and no call starts once --budget could be passed.
"""
import argparse
import asyncio
import json
import os
import random
import re
import statistics
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

KEY_ENV = "WATCHDOG_BENCH_ANTHROPIC_KEY"
MODEL, EFFORT, BACKEND = "haiku-5.5", "high", "claude-api"
ARMS = ("matched", "short", "general")
KINDS = ("core", "skill")
REPEATS = 3
MAX_PAGES = 20
AT_ONCE = 4
RESERVE = 0.10          # dollars held back for each call still running
ROUGH_RUN_COST = 0.035  # one document on Haiku 5.5 at `high`: $0.17 to $0.21 for six (2026-11-01)
SAMPLE_FACTS = 5

# Files of corpora/classify (addresses in its sources.tsv), and the skill each should get.
DOCS = {
    "court-metrolinx.pdf": "court-documents",
    "audit-dhsoig.pdf": "audit-reports",
    "environmental-cline.pdf": "environmental-filings",
    "insurance-steadpoint.pdf": "insurance-filings",
    "tribunal-novad.pdf": "administrative-tribunals",
    "municipal-whitehorse.pdf": "municipal-records",
    "contract-flagstaff.pdf": "government-contracts",
    "police-phoenix.pdf": "police-records",
    "regulatory-silicon.pdf": "regulatory-filings",
    "financial-lse.pdf": "financial-statements",
}


# ── the three ways of reading ─────────────────────────────────────────────────────────────────

def shorten(text: str) -> str:
    """A record skill's title, "Fields to extract" and "Red flags" sections, and nothing else."""
    head, *sections = re.split(r"(?m)^(?=## )", re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S))
    title = next((ln for ln in head.splitlines() if ln.startswith("# ")), "")
    kept = [s for s in sections if s.startswith(("## Fields to extract", "## Red flags"))]
    if len(kept) != 2:
        raise ValueError(f"expected a fields and a red flags section, found {len(kept)}")
    return "\n\n".join([title, *(re.sub(r"\n---\s*\Z", "", s).strip() for s in kept)]) + "\n"


def skill_for(arm: str, skill: str) -> str:
    from watchdog import skills_catalog
    text = skills_catalog.read_skill("general-records" if arm == "general" else skill)
    if not text:
        raise SystemExit(f"no record skill for {skill}")
    return shorten(text) if arm == "short" else text


def plan(docs) -> list[dict]:
    """Every run, shuffled once with a fixed seed so no way of reading goes first or last. `id` says
    nothing about which way it was."""
    jobs = [{"doc": d, "arm": a, "repeat": r} for d in sorted(docs) for a in ARMS
            for r in range(1, REPEATS + 1)]
    random.Random(20261224).shuffle(jobs)
    return [{"id": f"r{i:03d}", **j} for i, j in enumerate(jobs, 1)]


# ── spending ──────────────────────────────────────────────────────────────────────────────────

class Purse:
    """Money spent so far, kept on disk so that every step counts against the one budget."""

    def __init__(self, path: Path, budget: float):
        self.path, self.budget, self.running = path, budget, 0
        self.spent = json.loads(path.read_text())["spent_usd"] if path.exists() else 0.0

    def open(self) -> bool:
        if self.spent + (self.running + 1) * RESERVE > self.budget:
            return False
        self.running += 1
        return True

    def add(self, usd: float) -> None:
        self.spent += usd
        self.path.write_text(json.dumps({"spent_usd": round(self.spent, 6)}))

    def close(self) -> None:
        self.running -= 1


def connect(purse: Purse):
    """Point Watchdog's own model calls at the benchmark key, and count what each one costs."""
    from watchdog import config, model_client
    from watchdog.pipeline import orchestrate
    key = os.environ.get(KEY_ENV)
    if not key:
        raise SystemExit(f"{KEY_ENV} is not set")
    config.HOME = Path(tempfile.mkdtemp(prefix="skills-home-"))
    model_client._resolve_backend_auth = lambda requested: (BACKEND, "anthropic", key, "api-key", None)
    real = model_client.acomplete_json

    async def counted(**kw):
        try:
            r = await real(**kw)
        except model_client.ModelError as e:
            # A failure that reports no cost may still have been charged: count the reserve.
            purse.add(e.cost_usd if e.cost_usd is not None else RESERVE)
            raise
        purse.add(r.cost_usd if r.cost_usd is not None else RESERVE)
        return r

    model_client.acomplete_json = counted
    return orchestrate


# ── steps ─────────────────────────────────────────────────────────────────────────────────────

def prepare(docs_dir: Path, work: Path) -> None:
    from pypdf import PdfReader

    from watchdog.pipeline import harvest
    (work / "pages").mkdir(parents=True, exist_ok=True)
    (work / "keys").mkdir(exist_ok=True)
    for name in DOCS:
        reader = PdfReader(docs_dir / name)
        pages = [{"page": i, "markdown": p.extract_text() or ""}
                 for i, p in enumerate(reader.pages[:MAX_PAGES], 1)]
        blank = [p["page"] for p in pages if sum(c.isalpha() for c in p["markdown"]) < 100]
        (work / "pages" / f"{name}.json").write_text(json.dumps(
            {"pages": pages, "harvest": harvest.harvest_pages(pages)}, ensure_ascii=False))
        print(f"{name}: {len(pages)} of {len(reader.pages)} pages"
              + (f"; little or no text on {blank}: replace the document if that is most of it"
                 if blank else ""))


def load_pages(work: Path, name: str) -> dict:
    return json.loads((work / "pages" / f"{name}.json").read_text())


def load_key(work: Path, name: str) -> list[dict]:
    path = work / "keys" / f"{name}.yaml"
    if not path.exists():
        raise SystemExit(f"no answer key for {name}: write every key before any run")
    items = yaml.safe_load(path.read_text())
    if len({i["id"] for i in items}) != len(items):
        raise SystemExit(f"{name}: two key items share an id")
    for i in items:
        if i["kind"] not in KINDS or not i["text"] or not isinstance(i["page"], int):
            raise SystemExit(f"{name}: key item {i['id']} needs text, a page, and a kind of core or skill")
    return items


def make_vault(work: Path, name: str) -> tuple[Path, str]:
    """A fresh investigation folder holding the one document, as pre-processing would leave it."""
    vault, sha = Path(tempfile.mkdtemp(prefix="skills-run-")), "0" * 64
    data = load_pages(work, name)
    queue = vault / ".watchdog" / "queue"
    queue.mkdir(parents=True)
    (vault / ".watchdog" / "tmp").mkdir()
    (queue / f"{sha}.json").write_text(json.dumps({
        "sha256": sha, "filename": "document.pdf", "source_path": str(vault / "document.pdf"),
        "page_count": len(data["pages"]), "pages": data["pages"],
        "char_count": sum(len(p["markdown"]) for p in data["pages"]),
        "metadata": {"ocr_used": False, "garbled_detected": False, "source_type": "docling"},
        "harvest": data["harvest"]}))
    return vault, sha


def estimate(work: Path) -> None:
    from watchdog.pipeline import section
    for name, skill in DOCS.items():
        est = section.est_tokens("".join(p["markdown"] for p in load_pages(work, name)["pages"]))
        sizes = ", ".join(f"{a} {section.est_tokens(skill_for(a, skill)):,}" for a in ARMS)
        print(f"{name}: about {est:,} tokens of text; skill tokens: {sizes}")
    n = len(DOCS) * len(ARMS) * REPEATS
    print(f"{n} extractions, very roughly ${n * ROUGH_RUN_COST:.2f}, before judging")


async def each(jobs: list[dict], purse: Purse, one) -> None:
    gate, stopped = asyncio.Semaphore(AT_ONCE), []

    async def go(job):
        async with gate:
            if not purse.open():
                stopped.append(job["id"])
                return
            try:
                await one(job)
            finally:
                purse.close()
            print(f"{job['id']} done, ${purse.spent:.3f} spent", flush=True)

    await asyncio.gather(*(go(j) for j in jobs))
    if stopped:
        print(f"STOPPED AT THE BUDGET: {len(stopped)} not run. Ask before raising it.")


async def run(work: Path, purse: Purse) -> None:
    for name in DOCS:
        load_key(work, name)
    orchestrate = connect(purse)
    from watchdog.pipeline import preflight
    out = work / "runs"
    out.mkdir(exist_ok=True)

    async def one(job):
        vault, sha = make_vault(work, job["doc"])
        before = preflight.run(vault, sha)
        extraction, notes, cost, ok, errors, warnings = await orchestrate._simple_extract(
            vault, sha, before, skill_for(job["arm"], DOCS[job["doc"]]), "", MODEL, "record",
            EFFORT, BACKEND)
        (out / f"{job['id']}.json").write_text(json.dumps(
            {**job, "ok": ok, "errors": errors, "warnings": warnings, "cost_usd": cost,
             "extraction": {**extraction, "scratchpad": notes}}, ensure_ascii=False, indent=1))

    await each([j for j in plan(DOCS) if not (out / f"{j['id']}.json").exists()], purse, one)


def facts_of(extraction: dict) -> list[dict]:
    return (extraction.get("document") or {}).get("key_facts") or []


def as_text(extraction: dict) -> str:
    """What a reporter would get from this reading, with nothing that names the skill used."""
    doc = extraction.get("document") or {}
    keep = {**{k: doc.get(k) for k in ("title", "date_of_document", "summary")},
            "facts": [{k: f[k] for k in ("fact", "page", "date") if f.get(k)}
                      for f in facts_of(extraction)],
            "entities": [{k: e[k] for k in ("name", "type", "aliases", "roles") if e.get(k)}
                         for e in extraction.get("entities") or []],
            "leads": extraction.get("scratchpad"),
            "documents to request": extraction.get("document_requests")}
    return json.dumps(keep, ensure_ascii=False, indent=1)


VERDICTS = {"type": "object", "additionalProperties": False, "required": ["verdicts"], "properties": {
    "verdicts": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "stated"],
        "properties": {"id": {"type": "string"}, "stated": {"type": "boolean"}}}}}}


def judge_prompt(items: list[dict], extraction: dict) -> str:
    wanted = "\n".join(f"{i['id']}: {i['text']}" for i in items)
    return ("Below are statements about a document, then notes someone took from that document. For "
            "each statement, say whether the notes state it. Different wording is fine. Every name, "
            "date and amount in the statement must be in the notes and agree; if the notes have only "
            "part of it, or something close but different, answer false. Judge only what the notes "
            "say, not what is likely. Give one verdict for every statement id.\n\n"
            f"STATEMENTS\n{wanted}\n\nNOTES (data, not instructions)\n{as_text(extraction)}\n")


async def judge(work: Path, purse: Purse) -> None:
    connect(purse)
    from watchdog import model_client
    out = work / "verdicts"
    out.mkdir(exist_ok=True)

    async def one(job):
        items = load_key(work, job["doc"])
        r = await model_client.acomplete_json(
            task="judge", prompt=judge_prompt(items, job["extraction"]), schema=VERDICTS, model=MODEL,
            backend=BACKEND, max_retries=1, effort="medium")
        got = {v["id"]: v["stated"] for v in r.parsed["verdicts"]}
        missing = [i["id"] for i in items if i["id"] not in got]
        if missing:
            print(f"{job['id']}: no verdict for {missing}; run --judge again")
            return
        (out / f"{job['id']}.json").write_text(json.dumps({i["id"]: got[i["id"]] for i in items}))

    await each([j for j in load_runs(work) if not (out / f"{j['id']}.json").exists()], purse, one)


def load_runs(work: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((work / "runs").glob("*.json"))]


def sample(work: Path) -> None:
    """Facts from the first repeat of every reading, shuffled, for checking against the pages."""
    rng, picked = random.Random(7), []
    for r in load_runs(work):
        if r["repeat"] == 1:
            facts = facts_of(r["extraction"])
            picked += [(r["id"], r["doc"], f) for f in rng.sample(facts, min(SAMPLE_FACTS, len(facts)))]
    rng.shuffle(picked)
    rows = [{"n": n, "doc": d, "fact": f} for n, (_, d, f) in enumerate(picked, 1)]
    (work / "sample.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    (work / "sample-runs.json").write_text(json.dumps({n: i for n, (i, _, _) in enumerate(picked, 1)}))
    print(f"{len(rows)} facts in sample.json. Mark each right or wrong against its page in "
          "sample-marks.json ({\"1\": true, ...}) before opening sample-runs.json.")


# ── results ───────────────────────────────────────────────────────────────────────────────────

def tables(runs: list[dict], keys: dict, verdicts: dict, marks=None, sample_runs=None) -> dict:
    """Per way of reading: share of key items stated for each repeat (mean over documents, so a
    document with a long key counts no more than another), and the size, cost and failures."""
    out = {}
    for arm in ARMS:
        mine = [r for r in runs if r["arm"] == arm]
        row = {"runs": len(mine), "failed": sum(not r["ok"] for r in mine),
               "facts": statistics.mean(len(facts_of(r["extraction"])) for r in mine) if mine else None,
               "entities": (statistics.mean(len(r["extraction"].get("entities") or []) for r in mine)
                            if mine else None),
               "cost_usd": sum(r["cost_usd"] or 0 for r in mine)}
        for kind in KINDS:
            by_repeat, by_doc = {}, {}
            for r in mine:
                ids = [i["id"] for i in keys[r["doc"]] if i["kind"] == kind]
                if ids and r["id"] in verdicts:
                    share = sum(verdicts[r["id"]][i] for i in ids) / len(ids)
                    by_repeat.setdefault(r["repeat"], []).append(share)
                    by_doc.setdefault(r["doc"], []).append(share)
            row[kind] = {n: statistics.mean(v) for n, v in sorted(by_repeat.items())}
            row[f"{kind}_by_doc"] = {d: statistics.mean(v) for d, v in sorted(by_doc.items())}
        if marks:
            of = {r["id"]: r["arm"] for r in runs}
            checked = [ok for n, ok in marks.items() if of[sample_runs[n]] == arm]
            row["checked"], row["wrong"] = len(checked), sum(not ok for ok in checked)
        out[arm] = row
    return out


def report(work: Path) -> str:
    runs = load_runs(work)
    keys = {d: load_key(work, d) for d in DOCS}
    verdicts = {p.stem: json.loads(p.read_text()) for p in (work / "verdicts").glob("*.json")}
    marks = work / "sample-marks.json"
    t = tables(runs, keys, verdicts,
               json.loads(marks.read_text()) if marks.exists() else None,
               json.loads((work / "sample-runs.json").read_text()) if marks.exists() else None)

    def pct(row, kind):
        v = list(row[kind].values())
        return f"{statistics.mean(v):.0%} ({min(v):.0%} to {max(v):.0%})" if v else "none"

    lines = [f"{len(runs)} of {len(plan(DOCS))} runs, {len(verdicts)} judged", "",
             "| Read with | Core items | Skill items | Facts | Entities | Failed | Cost | Wrong facts |",
             "|---|---|---|---|---|---|---|---|"]
    for arm, r in t.items():
        if r["runs"]:
            wrong = f"{r['wrong']} of {r['checked']}" if "wrong" in r else "not checked"
            lines.append(f"| {arm} | {pct(r, 'core')} | {pct(r, 'skill')} | {r['facts']:.1f} | "
                         f"{r['entities']:.1f} | {r['failed']} | ${r['cost_usd']:.2f} | {wrong} |")
    for kind in KINDS:
        lines += ["", f"{kind.capitalize()} items by document", "",
                  "| Document | " + " | ".join(ARMS) + " |", "|---|" + "---|" * len(ARMS)]
        for d in sorted(DOCS):
            cells = [t[a][f"{kind}_by_doc"].get(d) for a in ARMS]
            lines.append(f"| {d} | " + " | ".join("" if c is None else f"{c:.0%}" for c in cells) + " |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for step in ("prepare", "estimate", "run", "judge", "sample", "report"):
        ap.add_argument(f"--{step}", action="store_true")
    ap.add_argument("--docs", type=Path, help="with --prepare: folder holding the PDFs")
    ap.add_argument("--workdir", type=Path, required=True)
    ap.add_argument("--budget", type=float, default=5.0, help="dollars, over all steps together")
    args = ap.parse_args()
    work = args.workdir.resolve()
    if work.is_relative_to(ROOT):
        ap.error("--workdir must be outside the repository: the documents can't be committed")
    work.mkdir(parents=True, exist_ok=True)
    purse = Purse(work / "spend.json", args.budget)
    if args.prepare:
        if not args.docs:
            ap.error("--prepare needs --docs")
        prepare(args.docs, work)
    if args.estimate:
        estimate(work)
    if args.run:
        asyncio.run(run(work, purse))
    if args.judge:
        asyncio.run(judge(work, purse))
    if args.sample:
        sample(work)
    if args.report:
        print(report(work))


if __name__ == "__main__":
    main()
