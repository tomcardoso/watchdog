"""Does this engine read documents? Reads four real files with the installed libraries and models,
the way Add documents does, and fails on anything a reporter would lose.

    <engine python> scripts/reading_check.py [--out FOLDER]

Run it with the Python the app installed (`<userData>/engine/venv/…`): it needs `watchdog` and every
library in the version list, and downloads the local models that aren't on the computer yet. The
app's own tests install none of that, so this is the only check that would notice a library that no
longer loads. The Reading check workflow runs it on an engine built from this commit, and Installer
check on the engine an installed copy of the app built for itself.

It works in a temporary folder with settings of its own, and changes no investigation or setting on
the computer. It calls no AI service. Exits 0 when everything passed and 1 otherwise, after printing
one line for each thing checked; `--out` also gets them as `reading-check.json`, with the text read
from each file.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from importlib import metadata
from pathlib import Path

FILES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "reading"

# For each file: phrases its text must hold, a name the name detector must find in it, and whether
# text recognition must have read it. Phrases are compared without case, punctuation or spacing, so
# a different dash or line break is not a failure, but a wrong figure or word is.
EXPECT: dict[str, dict] = {
    "annual-report-page.pdf": {
        "text": ["Enrolment - Headcount", "Immigration Status", "8,221", "9,025", "8,726"],
        "ocr": False,
    },
    "court-order-scan.pdf": {
        "text": ["Superior Court of Justice", "Justice Morawetz", "Companies' Creditors Arrangement Act",
                 "Laurentian University of Sudbury", "sworn January 30, 2021", "Ernst & Young Inc"],
        "name": "Morawetz",
        "ocr": True,
    },
    "letter.docx": {
        "text": ["Fairhaven Dredging Ltd.", "extended by eighteen months", "Silt disposal", "$216,750"],
        "name": "Margaret Ellison",
        "ocr": False,
    },
    "speech.mp3": {
        "text": ["ask not what your country can do for you", "what you can do for your country"],
        "ocr": False,
    },
}

# The smallest transcription model Watchdog offers: this checks that transcription works, not how well.
SETTINGS = {"transcription_model": "small"}
VERSIONS = ["docling", "torch", "transformers", "gliner", "onnxruntime", "fastembed", "faster-whisper",
            "rapidocr", "ocrmac", "numpy", "huggingface-hub", "claude-agent-sdk"]

SEARCH = """
import json, sys
from watchdog import progress
from watchdog.gui import engine_setup
from watchdog.pipeline import embed
results = engine_setup.download_models()
vec = embed._embed_query("contract for dredging the harbour")
texts = ["The weather was mild all week.", "The board awarded the harbour dredging contract."]
scores = list(embed._get_reranker().rerank("Who dredges the harbour?", texts))
print("RESULT " + json.dumps({"models": results, "errors": engine_setup.ERRORS,
                              "vector": len(vec), "order": scores[1] > scores[0]}))
"""

CLAUDE = """
import subprocess
from watchdog.gui import engine_setup
print("RESULT " + subprocess.run([engine_setup.bundled_claude_path(), "--version"], capture_output=True,
                                 text=True, timeout=120, check=True).stdout.strip())
"""


def plain(text: str) -> str:
    """Letters, digits and separators inside figures only, so layout never decides a comparison."""
    text = re.sub(r"[^\w.,$]+", "", text.casefold())
    return re.sub(r"[.,](?!\d)|(?<!\d)[.,]", "", text)


def check_document(name: str, doc: dict | None) -> list[str]:
    """What is wrong with one file's reading; empty when nothing is."""
    if doc is None:
        return ["it was not read"]
    problems = []
    text = plain(" ".join(p.get("markdown", "") for p in doc.get("pages") or []))
    want = EXPECT[name]
    problems += [f"“{t}” is missing from its text" for t in want["text"] if plain(t) not in text]
    names = (doc.get("harvest") or {}).get("names")
    if names is None:
        problems.append("the name detector did not run")
    elif want.get("name"):
        found = [v for page in names.values() for _kind, v in page]
        if not any(plain(want["name"]) in plain(v) for v in found):
            problems.append(f"the name detector did not find {want['name']} (found: {', '.join(found) or 'nothing'})")
    meta = doc.get("metadata") or {}
    if want["ocr"] and (not meta.get("ocr_used") or meta.get("ocr_engine") in (None, "none", "unknown")):
        problems.append(f"no text recognition is recorded (ocr_engine: {meta.get('ocr_engine')})")
    return problems


def _tail(text: str, lines: int = 25) -> str:
    return "\n".join((text or "").strip().splitlines()[-lines:])


class Check:
    def __init__(self, out: Path | None):
        self.out = out
        self.rows: list[dict] = []

    def row(self, what: str, problems: list[str], detail: str = "") -> bool:
        self.rows.append({"what": what, "ok": not problems, "problems": problems, "detail": detail})
        print(f"{'PASS' if not problems else 'FAIL'}  {what}{f'  ({detail})' if detail else ''}", flush=True)
        for p in problems:
            print(f"      {p}", flush=True)
        return not problems

    def python(self, what: str, code: str, env: dict) -> str | None:
        """Run `code` with this Python; the text after its RESULT mark, or None with a FAIL row."""
        try:
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                               encoding="utf-8", errors="replace", timeout=2400)
        except subprocess.TimeoutExpired:
            self.row(what, ["it did not finish in 40 minutes"])
            return None
        for line in r.stdout.splitlines():
            if line.startswith("RESULT "):
                return line[len("RESULT "):]
        self.row(what, [_tail(r.stderr) or f"exit {r.returncode}"])
        return None


def environment(home: Path) -> dict:
    """This process's environment with a home folder of its own, sharing the computer's downloaded
    models so they aren't fetched twice."""
    real = Path.home()
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "PYTHONUTF8": "1",
           "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    env.setdefault("HF_HOME", str(real / ".cache" / "huggingface"))
    env.setdefault("FASTEMBED_CACHE_PATH", str(real / ".cache" / "fastembed"))
    for k in ("PYTHONPATH", "WATCHDOG_ENGINE_PENDING", "WATCHDOG_ENFORCE_ACCESS"):
        env.pop(k, None)
    return env


def worker(op: str, params: dict, env: dict, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """One operation, run as the app runs it."""
    return subprocess.run([sys.executable, "-m", "watchdog.worker"], input=json.dumps({"op": op, "params": params}) + "\n",
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=env, cwd=cwd, timeout=2400)


def run(out: Path | None) -> bool:
    check = Check(out)
    installed = {}
    for name in VERSIONS:
        try:
            installed[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            pass
    print(f"Watchdog {metadata.version('watchdog-intel')} on {platform.platform()}, Python {platform.python_version()}")
    print("  " + ", ".join(f"{k} {v}" for k, v in installed.items()), flush=True)
    docs: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="wd-reading-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp) / "home"
        (home / ".watchdog").mkdir(parents=True)
        (home / ".watchdog" / "config.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
        env = environment(home)

        answer = check.python("Claude Code starts", CLAUDE, env)
        if answer is not None:
            check.row("Claude Code starts", [], answer)

        answer = check.python("Local models load", SEARCH, env)
        if answer is not None:
            got = json.loads(answer)
            bad = [f"{step}: {got['errors'].get(step, 'no reason given')}" for step, r in got["models"].items() if r != "ok"]
            check.row("Local models load", bad, ", ".join(got["models"]))
            check.row("Search by meaning", ([] if got["vector"] else ["the query was not embedded"])
                      + ([] if got["order"] else ["the reranker put the wrong passage first"]))

        started = time.monotonic()
        r = worker("projects-new", {"name": "Reading check", "dir": tmp}, env)
        vault = Path(tmp) / "reading-check"
        if r.returncode or not vault.is_dir():
            check.row("Create an investigation", [_tail(r.stderr) or f"exit {r.returncode}"])
        else:
            r = worker("chew", {"paths": [str(FILES / n) for n in EXPECT]}, env, vault)
            took = f"{time.monotonic() - started:.0f} s"
            check.row("Read four files", [] if r.returncode == 0 else [_tail(r.stderr) or f"exit {r.returncode}"], took)
            for q in (vault / ".watchdog" / "queue").glob("*.json"):
                d = json.loads(q.read_text(encoding="utf-8"))
                docs[d.get("filename")] = d
            for name in EXPECT:
                meta = (docs.get(name) or {}).get("metadata") or {}
                detail = ", ".join(str(meta[k]) for k in ("ocr_engine", "docling_device") if meta.get(k))
                check.row(f"Read {name}", check_document(name, docs.get(name)), detail)
            if any(not row["ok"] for row in check.rows):
                print("\n--- the reading's own output ---\n" + _tail(r.stdout, 60) + "\n" + _tail(r.stderr, 60))

    ok = all(row["ok"] for row in check.rows)
    print(f"\n{'PASSED' if ok else 'FAILED'}: {sum(row['ok'] for row in check.rows)} of {len(check.rows)} checks passed")
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "reading-check.json").write_text(json.dumps(
            {"passed": ok, "platform": platform.platform(), "versions": installed, "checks": check.rows,
             "text": {n: [p.get("markdown") for p in d.get("pages") or []] for n, d in docs.items()}},
            indent=2, ensure_ascii=False), encoding="utf-8")
    return ok


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=None, help="folder for reading-check.json")
    sys.exit(0 if run(parser.parse_args().out) else 1)
