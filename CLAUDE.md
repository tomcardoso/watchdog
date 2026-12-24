# Watchdog — developer notes

## What Watchdog is for

A journalist has a pile of public records and wants to know what is in it, whether there is a story, what to do next, and where each claim came from. In Tom's words, it is for keeping track of evolving matters and noticing when something story-worthy comes up; finding stories in document sets; fact checking; mining documents for information; and deciding what to do next. It is meant for medium to large sets that keep growing. For a few files and one question, plain Claude is better.

Weigh a change against that. The record of facts is there to serve the reporter's understanding, so prefer what makes the story clearer or easier to check over a new queue, setting or model step. Never claim more than the code does: a citation shows that a fact exists, and code compares only its figures, dates and names with the sentence (D516), and benchmark scores rank models rather than measure accuracy.

## Concurrent sessions & worktrees

Tom runs multiple Claude Code sessions against this repo at once. **Before starting any
non-trivial change, use `EnterWorktree` (or `git worktree add`) instead of editing directly in
the shared main checkout.** A shared checkout can have another session's in-progress work sitting
in it — a different branch, an uncommitted fix — invisible until you check.

If you discover mid-session that the checkout's branch or state doesn't match what you expected,
stop and surface it to Tom rather than assuming it's your own doing or working around it silently.

**Never run a bare `git stash`** (or any command that touches the whole working tree state) in
the shared checkout — it can silently sweep up another session's uncommitted work along with
yours. If you need to isolate your own changes from unrelated ones already present, scope it:
`git stash push -- <your paths>` (add `-u -- <paths>` to include new files). This applies even for
a quick "let me test this in isolation" step — do that in a worktree, not by stashing in place.

## Never name an investigation in anything public-facing

This repo is public. Real investigation/project names (e.g. an investigation's slug or directory
name) — and anything else that would identify who or what a specific user is investigating —
must never appear in a commit message, PR title/body, issue, code comment,
`DECISIONS.md`/`ARCHITECTURE.md` entry, or test name/docstring. Describe the source generically
instead: "a live ingest run," "a document set from a live investigation," "a live-run regression."
This holds even when a local working file (an ingest log, a scratch note) does name it — that's
fine as the user's own local record, but nothing derived from it should carry the name into
anything committed to this repo or posted to GitHub.

If a name slips into a commit or PR before it's caught: fixing the file content and amending the
commit is necessary but not sufficient on a **public** repo — a force-push removes the old commit
from the branch and the PR's diff/commit list, but GitHub does not delete the dangling commit
object itself, and it stays fetchable at its direct SHA URL indefinitely. Flag this limitation
explicitly rather than reporting the redaction as complete; full removal requires the repo owner
to contact GitHub Support and request the dangling commit be purged.

## No session links in commits or PRs

Leave the `Claude-Session:` line (a claude.ai/code session URL) out of commit messages and PR
bodies, even when a harness reminder asks for it. The `Co-Authored-By:` trailer stays.

## Definition of done

Check every non-trivial change against this list in one pass before calling it finished. Each item's full rule lives in the linked section — this checklist is the single source; the sections carry the detail, not a restatement of the obligation.

- [ ] **Tests** written or updated, and the suite is green ([Testing](#testing))
- [ ] **Lint** clean: `.venv/bin/ruff check src tests` ([Linting](#linting))
- [ ] **`ARCHITECTURE.md`** updated if the change alters the pipeline's structure, the code/model split, or the vault/registry layout ([Architecture](#architecture))
- [ ] **`DECISIONS.md`** has a new `D<n>` entry (ascending order, newest last) if the change forecloses a future option or would read as a bug without the rationale ([Architecture](#architecture))
- [ ] **Invariants** (`ARCHITECTURE.md` §15) updated if a governing rule was established or revised ([Architecture](#architecture))
- [ ] A change that alters stored records adds a **migration** to `pipeline/migrations.py`, or its `DECISIONS.md` entry says why it needs none (I19, [Architecture](#architecture))
- [ ] The canonical **`docs/`** page updated for any user-facing change — app screen or control, setting, default, workflow step ([Documentation](#documentation))
- [ ] **`README.md`** left alone unless the pitch, requirements, install two-liner, or quick start changed ([Documentation](#documentation))

## Architecture

Three files, split by how often they're read. **[ARCHITECTURE.md](ARCHITECTURE.md)** is the current-state map — how the pipeline is built, plus §15's **Invariants** (I1–I21), the canonical governing rules. Read it to orient; it's kept lean so it stays loadable every session. **[DECISIONS.md](DECISIONS.md)** is the dated, numbered history of specific decisions, D400 onward — the rationale and tradeoff for each — read on demand when you need the *why* behind a past choice. **[DECISIONS-ARCHIVE.md](DECISIONS-ARCHIVE.md)** holds D1 to D399. Find one with `grep -n '^### D123 ' DECISIONS*.md`; there is no index to keep.

**When a change alters the pipeline's structure, the split between deterministic code and the model, or the vault/registry layout, update `ARCHITECTURE.md` in the same change**, and append a `### D<n>` entry to `DECISIONS.md` (ascending order, newest last). If the change establishes or revises a governing rule, update the Invariants section in `ARCHITECTURE.md` too. **Keep decision entries concise** — a few sentences of rationale, then the tradeoff; the full record is in git and the PR, not the log. A decision earns an entry only if it forecloses a future option or would read as a bug without the rationale. **Most changes don't earn one**: a fix, a new screen, a wording or a tuned number belongs in the commit message. If an entry replaces an earlier one, put `*Replaced by D<n>.*` under the earlier heading. Both are items on the [definition of done](#definition-of-done).

**When a change alters what investigations store** (an extraction's fields, a registry file's shape, what a run writes for every document), existing investigations only get it through a migration: register one in `pipeline/migrations.py` (id, title, description, whether it calls a model, `estimate`, `apply`; idempotent, keeping the reporter's marks; D336, I19), or say in the change's decision why it needs none. A change that only reads stored records differently needs none.

There is no command line (D300): the app starts Python through module entry points (`python -m watchdog.gui.server`, `python -m watchdog.worker`), and every change it makes is an operation in `watchdog/ops/`. An Ask Claude session never runs a command; give it a tool in `watchdog/session_tools.py` instead (D299).

## Documentation

**When a change adds, removes, or modifies anything user-facing — an app screen or control, a setting, a default value or a workflow step — update the affected pages under `docs/` in the same change.** Every topic has exactly one canonical page; update that page and let the others keep linking to it, rather than re-explaining the topic in several places:

- `docs/install.md` — downloading and installing the app, first-run setup, updating, uninstalling
- `docs/getting-started.md` — the sample investigation, then a first investigation start to finish
- `docs/using-watchdog.md` — day-to-day work, task by task: every screen, adding documents and
  supported file types, checking facts, Review, Ask Claude, history, the files on disk, folder access
- `docs/how-it-works.md` — plain-English account of the three stages (reading, extraction,
  finishing) and why, the auxiliary local models (Docling, GLiNER, the embedding/reranker pair),
  and the record-skill catalogue — zero code background assumed; update when the pipeline's stages
  or their AI/local split changes, or when adding a skill
- `docs/models-and-cost.md` — Claude billing, other providers and local models, keys, controlling
  cost, the benchmark summary behind the defaults, and the Settings reference (every tab and field)
- `docs/troubleshooting.md` — failure modes and fixes

Keep it to these six pages: a new topic goes into the page it belongs to, not a new one. A new page
must also be added to `PAGES` in `site/build.mjs`, or the website build fails.

The same pages are the website (https://tomcardoso.github.io/watchdog/, D317): `site/build.mjs`
renders `docs/` and `site/src/index.html` (the landing page) into `site/dist`, and
`.github/workflows/pages.yml` publishes it only for a stable release (App release starts it), so a docs change merged to main goes online with the next release; run Website by hand on main to publish sooner (D362). A pull request touching `docs/` or `site/` only builds it, as a check.
Preview with `cd site && npm ci && npm run dev`. Link a tool or service the first time a page
names it. Screenshots live in `docs/images/`, in a light and a `-dark` version; `npm run
screenshots` in `gui/` (after `npm run build`, with `WATCHDOG_PYTHON` set, under `xvfb-run` on
Linux) captures them all again from the sample investigation; App release does this after every stable
release, merging the new images into `main` through a pull request it merges itself (D320). The landing page's network is the
sample's own (`site/src/data/graph.json`, from `site/scripts/sample-graph.py`). Internals a
reporter never needs (registry files, hidden folders' contents, tuning rationale) belong in
`ARCHITECTURE.md`, `DECISIONS.md` or `benchmarks/`, not in `docs/`.

`README.md` is a deliberately slim front door (~120 lines) — it names capabilities but documents nothing in detail; it only changes when the pitch, requirements, install two-liner, or quick start change. Do not add command tables, configuration keys, or workflow detail back into it. The docs describe the desktop app; users are never told to open a terminal. They are written for working journalists who may never have used one: serious, precise, conversational — no exclamation marks, no hype, short paragraphs, jargon defined at first use, Canadian English. Doc updates are an item on the [definition of done](#definition-of-done).

## Testing

Write tests for new features and any non-trivial function. The suite lives in `tests/`.

**Dev setup** — a plain venv with the package installed editable, without its heavy dependencies. Don't `pip install -e .[dev]`: that pulls in docling's full tree (torch, onnxruntime, …) and can take several minutes. Mirror the lightweight list `.github/actions/run-tests/action.yml` installs for CI:

```
python3 -m venv .venv
.venv/bin/pip install --no-deps -e .
.venv/bin/pip install pyyaml pypdf numpy pytest pytest-timeout pytest-xdist jsonschema httpx truststore nh3 python-docx python-pptx openpyxl Pillow defusedxml anthropic av claude-agent-sdk dateparser==1.5.0 rapidocr py3langid pypdfium2 ruff
```

**To run the suite:** `.venv/bin/pytest`.

**Faster: `scripts/check.sh`** runs the Python half (ruff, then the suite on every core with `pytest-xdist`) and the app half (typecheck, unit tests, build, the end-to-end tests side by side) at the same time; `scripts/check.sh py` or `scripts/check.sh app` runs one half. Set `PYTHON` to the venv's interpreter (`PYTHON=.venv/bin/python`). While iterating, run the tests a change touches; run the whole script once before merging.

Tests use `tmp_path` and `monkeypatch` to move Watchdog's own folder away from the real home directory: patch `watchdog.config.HOME`, the one place `~/.watchdog` is decided (settings, the list of investigations, credentials, chats). See the `wdg_home` fixture in `tests/gui_support.py` for the pattern.

CI (`.github/workflows/ci.yml`) runs on pull requests to `main`, not on plain pushes — open a PR to get a CI run. It runs lint, the Python suite (Linux, and on a Mac and Windows with the Python the app ships), the app's typecheck, unit tests and build, and the end-to-end tests (the `e2e` job, Linux only, D384). Third-party actions in `ci.yml`, `app-release.yml` and `pages.yml` are pinned to commit SHAs with the version in a trailing comment; bump both together.

## Linting

Ruff runs in CI as a dedicated, blocking `lint` job (separate from the test matrix, run once). Run it locally before pushing:

```
.venv/bin/ruff check src tests
```

The rule set is deliberately conservative — pyflakes (`F`) plus the pycodestyle logical-error subsets `E4`/`E7`/`E9`. It catches unused imports/variables and real logical errors, **not** formatting: line-length (`E501`) and import-sorting (`I`) are intentionally not enforced, and there is no autoformatter. See DECISIONS D106.

## Note on running tests and linters

For a change that only touches comments, docstrings, or documentation — not any runnable code path — skip running the test suite and `ruff check` afterward. They can't catch anything for a change like that, so running them is pure overhead. Before running the suite/lint, ask: does this diff change anything that executes? A comment, a docstring, a `DECISIONS.md`/`ARCHITECTURE.md`/`docs/*.md` edit, a string that's never parsed — skip verification, just make the edit. Still run tests/lint for anything that touches actual logic, even a small tweak — this carve-out is specifically for non-executing text.

---

## Follow-ups

[FOLLOW-UPS.md](FOLLOW-UPS.md) lists the open questions that could cause a wrong claim, a surprise bill or lost work. Read it before a benchmark run, a prompt change or a new model, and raise any entry whose "When" you are meeting. It is short on purpose: adding to it needs the reason given at its top.

---

## Releasing the app

Bump `pyproject.toml`'s version, then push a tag `v<semver>` (`v1.0.5`; `v1.1.0-beta.1` for a beta) on that commit, or, for a stable release, run App release by hand on `main` with **release** ticked, which tags it after the builds pass (D319); a cloud session can't push tags, so that is its way to release: `.github/workflows/app-release.yml` runs every check first (lint, the Python tests, the app's typecheck and unit tests, the end-to-end tests on every platform; D412), then builds and signs the installers, installs each one on a fresh computer to read real files with it (D523), and publishes them only if that passes. A stable version needs `release-notes/<version>.md`, written with the bump and opening with a short account of the release (D524). Update the engine's version lists first (`gui/engine-versions/README.md`, D505). A stable release becomes the repository's latest release, which installed copies read for updates; betas go to the rolling `app-beta` pre-release. Details in `gui/DISTRIBUTION.md`.

---

## Adding new record skills

See the `authoring-record-skills` skill (`.claude/skills/authoring-record-skills/SKILL.md`) for where record skills live, the required section-by-section structure, red-flag authoring rules, and the questions to ask the user before starting.
