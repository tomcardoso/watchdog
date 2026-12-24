# Watchdog — Architecture

How the pipeline is built, and the rules that govern it (§15). This file describes the current
state; the dated rationale for each decision is in [DECISIONS.md](DECISIONS.md) (D1 to D399 in
[DECISIONS-ARCHIVE.md](DECISIONS-ARCHIVE.md)), cited here as
`Dn`. Keep it current: a change to the pipeline's structure, the code/model split, the
vault/registry layout or an invariant updates this file in the same change (see
[CLAUDE.md](CLAUDE.md)).

---

## What Watchdog is for

A journalist has a pile of public records and wants to know what is in it, whether there is a story,
and what to do next, and to check any of it at the source. The uses, in Tom's order: keeping track of
evolving matters (people, companies, proceedings, situations) and noticing when something is worth a
story; finding stories in a document set; fact checking; mining documents for information; deciding
what to do next. It is meant for medium to large sets that keep growing; plain Claude is better for a
few files and one question. Weigh a new feature against these uses: the record of facts serves the
reporter's understanding and is not the product in itself.

## 1. Design principles

- **Local-first.** Chew (text extraction, OCR, near-duplicate detection) and the search indexes
  run on the user's machine and cost no API tokens. Network calls are the configured model
  provider's API during `dig`/`bark`, plus the opt-in web research, capture and Wayback features
  (§14).
- **Deterministic code writes; the model decides.** File writing, merging, sorting, dedup and
  registry bookkeeping are Python. The model is used only for judgement: classifying, extracting,
  reconciling, synthesizing prose, writing the briefing.
- **Cost is a budget.** Work goes to the cheapest layer that can do it correctly; model work is
  gated, bounded and fed pre-digested input.
- **Parallel extraction, serial writes.** Documents extract concurrently; every vault write
  happens in one serial commit pass (I7).
- **Two runtimes.** The document pipeline (`chew`, `dig`, `bark`) is Python run by the app's
  worker process; its single-shot, schema-bound calls go through a provider-agnostic `model_client`, so each stage can
  run on Claude, OpenAI, DeepSeek, Gemini, OpenRouter or a local model (D37, D94, D139). The
  investigation layer (`/watchdog-query`, `-surface`, `-request`, `-entity`, `-context`) runs inside Claude Code as interactive sessions and is not portable: Claude Code is
  a hard requirement. "Make it backend-portable" applies to pipeline steps only (D18).

---

## 2. Pipeline overview

In the app and the docs the three stages are called pre-processing (`chew`), processing (`dig`) and post-processing (`bark`), and the whole flow is "adding documents"; code, operation names, settings keys and RPC names keep the original words (D275).

```
incoming/ ─▶ chew ─▶ .watchdog/queue/<sha>.json ─▶ dig ─▶ .watchdog/extracted/<sha>.json ─▶ bark ─▶ vault
 (raw docs)  (local)        (page text)          (extract)     (staged extraction)        (commit + finalize)
```

1. **Chew** — local, no cloud model. Text/OCR, large-PDF chunking, near-duplicate
   fingerprinting, the candidate harvest (regex plus local GLiNER, D365). One queue JSON per
   document.
2. **Dig** — the orchestrator (`pipeline/orchestrate.py`) classifies and extracts
   each queued document concurrently and stages the validated result. Touches no vault state.
3. **Bark** — resolves the staged batch (exact-name fold, entity reconciliation),
   commits it to the vault in one serial pass, then runs post-ingest: contradictions, entity
   synthesis, timeline dedup, the briefing.

The entry points are operations (`watchdog/ops/`, D298): `add` runs all three in one go (D251),
`chew`, `dig` and `bark` one at a time, all in `ops/ingest.py`. The app runs them in a worker
process (§14.5); there is no command line (D300). A failed document is set aside in
`queue/_failed/` without sinking the batch.

---

## 3. Chew (preprocessing)

**Code:** `pipeline/preprocess.py`, `pipeline/preprocess_batch.py`, `pipeline/near_dup.py`,
`pipeline/sidecar.py`, `pipeline/file_metadata.py`, `machine_lock.py`.

- **Workers (D430).** Each file thread hands its files to a pre-processing worker
  (`preprocess --serve`, `preprocess_batch.WorkerPool`): a process that reads one file after
  another with Docling's converters kept (`preprocess._cached_converter`), answering one JSON line
  per file on a private copy of stdout. A crash or a timeout kills only that worker and fails only
  its file; a worker is retired after 25 files. Recordings and a large PDF's slices still get a
  process each.
- **One at a time per computer (D420).** Investigations run side by side, each under its own
  locks, but pre-processing sizes its pool to every core and its OCR to the memory there is, so a
  chew (and `reread-language`) with files to read first takes this computer's single
  pre-processing slot (`machine_lock.hold`: an OS lock under `~/.watchdog/locks/`, released by
  the system when its process ends). A second one waits with its investigation's own lock held,
  emits a `waiting` progress event naming the holder's folder, and stops cleanly on Stop.
- **Text.** Direct text where the file has it; Docling with OCR otherwise. Output is per-page
  markdown.
- **Recordings (D273, `pipeline/transcribe.py`).** Audio and video are transcribed locally by
  faster-whisper (int8 on the CPU), decoded by PyAV in streamed 20-minute windows cut at a quiet
  point. A page is a fixed five-minute block numbered by time (a silent block has no page), and
  each line starts with `[hh:mm:ss]`; lines break at sentence ends, so a timestamp never splits a
  sentence for quote checking. `metadata.source_type` is `transcript` and `metadata.media` is a
  versioned block (`format`): kind, duration, each page's time range, detected language, and the
  model and decode settings that produced it. The model is fetched on demand (once per drop, before
  the workers start), recordings transcribe one at a time, and the per-file timeout scales with
  length. The subprocess reports progress on stderr, forwarded by `preprocess_one`.
- **Page-scoped OCR (D189, D192).** Every PDF page is scored by three signals (character ratio,
  word shape, font CMap; two must agree). Letters that are words in no language (a shifted or
  shuffled font) are decisive alone, and on a page that is mostly a picture so are words with
  digits for letters, a poor embedded OCR (D476). A scan with only a stamp typed over it counts as
  having no text layer (D475). Pages without a usable text layer are force-OCR'd; the
  rest keep theirs. An image file is read by the same configured engine (D477). Pages are grouped by verdict into at most two classes, split at `chunk_size`
  (default 40), converted in parallel subprocesses and spliced back by page number.
  A forced-OCR conversion renders its pages at the OCR's own scale rather than Docling's 72 DPI
  default, which OCR would otherwise read enlarged and blurred (D352), and that scale is the
  resolution of the largest image on its pages, between 216 and 600 DPI; forced pages are sliced
  by pixels, at most `chunk_size` pages' worth at 216 DPI per slice (D364).
- **Device (D435).** On a Mac whose PyTorch has the GPU (MPS), Docling's layout model runs on
  it (`preprocess.docling_device`); a conversion that fails naming MPS is redone on the CPU and
  the failing versions are remembered in `~/.watchdog/docling-mps-failed.json`. Everywhere else,
  and for TableFormer, the CPU. Recorded as `metadata.docling_device`. GLiNER (the names
  harvest, run in the chew process) stays on the CPU: on the GPU it measured no faster (D439).
  `harvest._GLINER_ON_GPU` turns the GPU path back on to measure again (calls one at a time, the
  CPU after a failure); recorded as `metadata.names_device`.
- **One reading per Add (D437).** The Add documents dialog reads everything chosen in one `chew`
  job (`waiting` takes the files already in `incoming/` along), so GLiNER and the workers load
  once and `chew_workers` files are read side by side; a job per chosen item paid both per file.
  Where Docling runs on the GPU, its conversions go one at a time (`_docling_on_gpu`, D439) while
  GLiNER for the last file overlaps the next; `names_load` and `names_wait` split GLiNER's time.
- **Exact duplicates are skipped before OCR (D27)** — sha256 against the registry, the queue and
  the current batch. A match goes to `incoming/skipped/`. The `chew` operation returns the files
  that reading set aside (`set_aside`), and Add documents names only those (D450).
- **Near-duplicates (D10).** Word shingles (`shingle_size`) reduced to a MinHash signature,
  compared against committed, queued and same-batch documents in one vectorized index
  (`NearDupIndex`). Matches at or above `dup_threshold` (0.85) are flagged, never discarded. The
  signature is stored in `documents.json`.
- **Sidecars (D121).** A document's `.yml` sidecar is read only here: filtered to an allowlist,
  values length-capped, embedded in the queue JSON, and the file deleted. Every later reader takes
  it from the queue JSON. The app's **Edit details** (D381, `pipeline/details.py`, the
  `set-details` operation) writes the sidecar beside a file waiting in `incoming/`, or, once read,
  every filtered copy: the queue, kept and failed descriptors, the stored extraction (with its
  `source`/`obtained`), the `.yml` beside the original in `morgue/`, then the document note. The
  fields it sets are `sidecar.EDITABLE_KEYS`; a new skill on an extracted document is acted on only
  by Retry extraction.
- **Embedded file metadata.** PDF DocumentInfo, Office properties, EXIF and container tags are
  read from the original file, normalized to a small allowlist and capped at 200 characters
  (untrusted input, I6). Stored as `file_metadata`, separate from `metadata` (how the pipeline
  read the file).
- **Candidate harvest (D123, D223, D365).** Once a file's pages exist, `preprocess_batch` (in its
  own process, so GLiNER loads once per run, not once per file subprocess) calls
  `harvest.harvest_pages`: per page, the regex candidates and GLiNER's names, each deduplicated
  within the page, stored as the queue JSON's `harvest` with a stamp per half. Never fails
  pre-processing: a GLiNER failure stores `names: null`. See §5 for how extraction reads it.
- **Output.** `.watchdog/queue/<sha>.json` (filename, page count, per-page markdown, near-dup
  result, signature, sidecar, metadata, candidate harvest, and `timings`: seconds per step, from
  the file's own process, Docling's stage profiler and the harvest, read by nothing but the run's
  closing **Time by step** line); the original then moves to `.watchdog/staging/<sha>/`. The
  descriptor is written first and names that place relative to the investigation, so a Stop
  between the two leaves the file in `incoming/`, and the next reading only finishes the move.
  `pipeline/originals.py` finds an original at commit, wherever the folder has been moved or
  copied since, and each reading first returns any staged original no record leads to (D503).
- **OCR text positions (D289, `pipeline/text_positions.py`).** For pages read by a full-page OCR
  pass and for images, the Docling conversion keeps its parsed pages (`generate_parsed_pages`)
  and each OCR'd line's box (`textline_cells` with `from_ocr`, top-left origin, page units) is
  saved, carried through sliced conversion and renumbered like the pages, then written by
  `preprocess_batch` to `.watchdog/text-positions/<sha>.json` and never queued. Line granularity
  (RapidOCR and Apple Vision both report lines). No second OCR pass; the original is untouched.
- **Plain text (D473, `pipeline/text_encoding.py`).** `.txt`, `.csv`, `.md` and any unknown file
  that is text are decoded by byte-order mark, UTF-16's zero bytes, strict UTF-8, then cp1252 or
  Mac Roman by which puts accents inside words (`metadata.text_encoding`). `.rtf`, `.eml` and
  `.msg` go to Docling, and a failure there is reported, never replaced by the file's raw codes.
- **Pages that gave nothing (D474).** `metadata.pages_without_text` lists a file's pages with no
  text, and `ocr_unsure_pages` those whose OCR'd lines average under 0.5 confidence. Both are
  carried onto the stored extraction for the document's details; `page_count` is the file's own.
- **What read the text (D372).** The queue descriptor's `metadata` names the OCR engine a
  conversion actually used (`ocr_engine`, read from the OCR model Docling built, so `auto` is
  resolved; `none` for a file's own text; joined with `+` when slices differed), the setting as
  written, the engine's and Docling's versions and the platform. `auto` is Apple Vision on
  macOS and RapidOCR elsewhere (D373); Tesseract is its fallback only where RapidOCR is missing,
  and then only when it finds language data.
- **Each document's language (D383, `pipeline/language.py`).** After conversion, the whole
  document's process (never a slice) detects each page's language with `py3langid` from its text
  (text layer or first OCR reading); a page under 30 words or below 0.9 confidence takes the
  majority. One language with 80% of judged pages decides the document; less is `mixed`. A
  document mostly in another language has every scanned page read again in that language plus
  English (`preprocess.reread`: forced slices with the engine's own codes, `--ocr-lang`); a mixed
  one records its other-language scanned pages as `ask`, which the app's preflight lists
  (`language_questions`) and the `reread-language` operation reads again on the reporter's yes,
  rewriting the queue descriptor, harvest, near-dup check and text positions. A sidecar's
  `language:` replaces detection. `language.ocr_codes` is the only place that knows an engine's
  language support: Apple Vision by its codes, Tesseract only with installed data (never
  downloaded), RapidOCR not at all (its one model reads Latin scripts as they are). Recorded as
  `metadata.language` and carried to `documents.json` at commit.

---

## 4. Run setup, locking and estimates

**Code:** `pipeline/ingest_setup.py`, `pipeline/locks.py`, `ops/ingest.py`.

A run resolves auth, takes the run lock, scans the queue, and runs `orchestrate.run` in-process.

- **Reading beside extraction (D431).** Adding documents normally reads everything, then
  extracts. When the run needs no confirmation (every stage on this computer, or auto-approve
  approves; `ops.ingest.can_overlap`), and it is not the sample, a limit, a forced or retried
  extraction or a batch backend, the app passes `overlap` and `_add_while_reading` reads
  `incoming/` in a thread while `orchestrate.run` takes each document as it is queued, through
  `pipeline/reading_feed.QueueFeed`, and finalizes once reading has ended. A document carrying a
  language question (D383) is held queued for the app to ask about afterwards
  (`held_for_language` in the result). Stop or an error ends reading too (a `threading.Event`
  through `run_ingest` and the machine lock's wait); a run stopped by a limit lets reading finish.
Models, efforts, concurrency and classification come from Settings or the run's options
(`ops.ingest.RunOptions`, resolved by `resolve_plan`); their defaults live in `watchdog/defaults.py`.

- **Locks (D66, D69, D293).** The ingest, finalize, chew and re-check locks are created with
  `O_CREAT|O_EXCL` and record their holder: pid, the process's start time, host name, a hashed
  machine id, a label and `started_at`, which a heartbeat thread re-stamps every two minutes.
  `locks.inspect` judges a lock: written on this computer (same machine id) and its process gone,
  or its pid now started at another time, it is dead and taken over at once; its process verified
  running, it is never taken over. Any lock that can't be checked (another computer on a synced
  folder, a damaged lock that names no computer, a platform that reports no start time) is taken over once
  `started_at` (else the file's mtime) is 15 minutes old (`STALE_SECONDS`). A takeover holds an
  `O_EXCL` claim file and re-reads the lock before replacing it, so two takers can't both win; a
  holder's release and heartbeat leave alone a lock another process now holds. The app's status
  calls clear abandoned locks (`gui/runlocks.py`) and report the holder. The history store's `.lock` and the registry's `.write-lock`
  (`flock`/`msvcrt`) are OS locks, released by the system when their process dies.
- **Estimates (D72, D135, D143, D403).** `ingest.estimate` (the app's estimate before a run) prices
  extraction and post-processing apart (`ingest_setup.run_cost_estimate`): extraction from the
  whole prompts the run plans (`planned_prompts`), post-processing projected from the output
  extraction is expected to write. Each line takes this vault's own dollars per input token from
  that stage's usage rows (by `task`), or, when it has no priced run, what the same model on the same backend cost per input token
  in the reporter's other investigations (the telemetry store, `telemetry_db.stage_runs`, D405),
  or failing that the stage's model at list price. The stand-alone post-processing estimate prices the staged batch through the same pricer
  (`post_stage_cost`). The all-models view still starts from the document-text estimate (chars/4,
  calibrated against this vault's past runs) and prices every catalogue model at list rates, scaled by each model's `tokenizer_ratio`. Subscription auth
  gets token counts, never dollars. For a model priced by prompt length, each document's planned
  extraction calls decide what share of the queue is priced at the long-prompt card (D366); they are
  planned by the same function the run sections with (`section.plan_document`, called from
  `ingest_setup.long_prompt_plan`, D370), measuring the largest record skill since the skill is
  chosen only at extraction.
- **Rate limits (D71, D184).** A `RateLimitError` stops the batch cleanly; unfinished documents
  stay queued and the next `dig` resumes. With `wait` (`RunOptions.wait`) the run sleeps until the
  reported reset and loops, refreshing the lock. The stop message reports the run's observed tokens/min and the provider's
  last reported remaining/limit.
- **Provider outages (D444).** `ProviderUnavailableError` (no connection, HTTP 502, 503 or 529, an
  overload reported partway through a streamed answer) is a `RateLimitError`, so it stops the
  batch and keeps documents queued the same way. With `wait` the run tries again after 1, 2, 5, 10,
  then every 15 minutes, and stops after eight tries in a row with no document finished. A failure
  one request can cause (HTTP 500, a read timeout) stays that document's own. Anthropic's spending
  caps are billing errors, which stop the run and are not waited out.
- **Shared subscription slots (D421).** When extraction runs on a Claude subscription (the Agent
  SDK on the claude.ai login, `orchestrate._shared_subscription_slots`), each document also takes
  one of `concurrency` slots shared by every investigation's run on this computer
  (`machine_lock.ahold`, inside the run's own semaphore), so two runs together send no more than
  one would. A run waiting for a slot emits a `waiting` event (`reason: "subscription"`) once.
  Metered keys share nothing: admission control reads the provider's account-wide headers.
- **Admission control (D185, D449).** A document that has one of the run's slots is held before its
  first call when recent tokens/min, plus every admitted document's reservation
  (`_run.admission_reserved`), plus its own estimate would exceed the budget (`extract_token_budget`,
  else the provider's reported limit, else ungated). The budget is read at every check, since the
  limit is known only once a call has come back. A document counts as its next call (at most one
  section), and reserves as it is admitted, never while it waits. A waiting document is
  force-admitted after a cap. Not engaged on
  `claude-agent-sdk`, which reports no limit.
- **Rate limits (D448).** On the OpenAI-compatible route a 429 that says it clears within
  `_RATE_LIMIT_MAX_WAIT_S` is waited out inside the call, `_RATE_LIMIT_RETRIES` times (the Anthropic
  SDK does the same for `claude-api`); otherwise it is a `RateLimitError` carrying `resets_at`. That,
  or an outage, stops the run without cancelling documents under way: each finishes the calls already
  sent and stops at its next checkpoint (`RunHalted`). Stop, and a refused key or account, still
  cancel them.
- **Auth failures (D242).** A provider auth or billing error stops the run with exit code 1
  instead of quarantining every document.
- **Spending limit (D324).** `orchestrate._spending_stop` compares the investigation's limit
  (`spend.limit`, from `.watchdog/settings.json`) with recorded processing cost since its last
  reset: earlier runs' usage files summed once per run, plus `_run.usage`; subscription calls and
  Ask Claude/Research turns never count (`spend.counts`). It is checked before each document,
  after classification, before each section and the digest (`SpendingLimitReached`, caught in
  `_guarded`, leaving the queue file and section checkpoints), before finalize's reconciliation
  and between its calls, before each post-ingest model stage (`_stage_stop`, which sets `error`
  so the batch stays pending), before a batch submission and before each re-check call. A stop
  never cancels a call in flight; the summary carries `spending_limit` and the run exits 2.

---

## 5. Extraction (`dig`)

**Code:** `pipeline/orchestrate.py`, `pipeline/run_stop.py` (what a failure does to the rest of a run,
the one rule direct and batch extraction both follow, D506), `pipeline/run_state.py` (the run's shared
state and log), `model_client.py`, `model_catalog.py` + `model_catalog.yaml`
(D142), `pipeline/prompts.py` + `prompts/*.md` (D28), `pipeline/schemas.py`,
`pipeline/preflight.py`, `pipeline/postflight.py`.

`run()` reads each queued document's pre-flight once to size it (page text is dropped and re-read
at extraction, and the registry is parsed once for the queue, D248), then extracts documents
concurrently under `extract_concurrency`. Run state lives in one `_RunState` object. Per document:

1. **Pre-flight** — page text, processing facts, and `known_document_types`. It reads no entity
   state: extraction is a pure function of the document (D118).
2. **Classify** — one cheap call over the first `classify_pages` pages, the sidecar and the
   in-memory skill index, returning a record skill (§6). Skipped when a skill is pinned. An unknown
   answer falls back to `general-records`.
3. **Extract** — one call against `EXTRACTION`. Two layers (D26): a fact layer
   (`document.key_facts`, each fact written once, with optional `date`, `entities` and a short
   `quote_locator`, D170) and a graph layer (the entities this document names, with aliases and
   roles). No vault matching and no contradictions — those need the whole batch (§8.5). Optional
   `document_requests` name obtainable documents the text cites (D111). Embedded file metadata is
   rendered as a data block. A model without a private reasoning channel also gets a scratch
   `document.plan` field, filled before `key_facts` (D208).
4. **Verify** (optional, `verify_extraction`, D172) — a second, cheap call over the
   same text asking what material fact is missing. On `claude-api` it re-reads the extraction
   call's prompt cache, so it runs on `extractor_model` at `verifier_effort`. Candidates are merged
   in code (`verify.merge_candidates`): sanitized, and suppressed when they near-duplicate an
   existing fact anywhere in the document (D199). Survivors are ordinary facts tagged
   `added_by: "verify"` in the staged JSON. Not available on batch backends.
5. **Post-flight** — first, in code, drops any placeholder entity ("Unknown", "Unidentified
   corporation") with its tags and relationships and clears a `morgue_entity_id` naming one
   (`pipeline/placeholders.py`, D393); then validates the JSON (a null `morgue_entity_id` is valid:
   the document has no identifiable subject); reads each fact's printed date (`pipeline/dates.py`, D329:
   `dateparser`, all its languages, absolute dates only, a printed year required, only the
   precision the wording gives; a numeric day/month pair with two real readings keeps its year and
   both readings, and so does a two-digit year that could be either century, D471; anything else
   keeps its wording in `date_text` and is marked `date_pending` for finalize's date pass, D330) and
   the document's own date by the same rules but with no pass, an unsettled one staying as printed
   (`date_of_document`, D472); points a fact tag that is a near miss of a defined id at it, and
   on a one-page text (a `.txt`, `.csv` or `.md`) cites page 1 for every fact (#757); resolves each
   `quote_locator` to the full sentence on the
   cited page, correcting `page` when the locator resolves uniquely elsewhere (D75, D177); checks
   each fact's figures against the page text and annotates figures found nowhere or only on
   another page (D112, D200); stamps a source passage on every fact (`pipeline/passages.py`, D270:
   the resolved quote, else the best-matching sentence on the cited page found by code, else
   `unlocated`; no model call); fans the dated `key_facts` out into per-entity timeline events
   (D26); flags a file-metadata creation date that postdates the document's own date (skipped for
   OCR'd scans); flags a skim (`coverage_gap`: a long uncited run of pages, a fact anchored by its
   `page` or else its `passage_page`) and a thin extraction (`thin_extraction`, D367: fewer facts
   than one per `thin_extraction_words_per_fact` words of source text, default 1,000) and
   unreadable source text (`unreadable_text`, D392: pages whose text, outside tables, is codes
   or symbols rather than words or figures; their words count towards neither the thin warning
   nor the empty-extraction guard), all advisory, stored on the record and logged as `WARN`
   lines; stages raw timeline NDJSON; and
   writes the validated extraction to `.watchdog/extracted/<sha>.json` (D126). That artifact is
   kept as an audit record.

**Two "already done" questions (D126).** `already_staged` (an artifact exists: skip
classify/extract) and `already_extracted` (the sha is committed: nothing to do).

**`force` (D131).** A processing run with `force` re-extracts staged documents, overwriting the
artifact. A committed document re-extracted while its queue descriptor is back in the queue is
committed again by the next finalize (`_pending_commits` treats an artifact newer than its queued
descriptor as pending, D367); a failed re-extraction of a committed document leaves its stored
extraction and timeline files alone (`abort.run`).

**Retry extraction (D367).** Zero facts from a substantial text is a post-flight failure (the
empty-extraction guard, D153); a thin extraction is kept and only flagged. At commit, a thin
extraction's queue descriptor is copied to `queue/_kept/<sha>.json` (`ingest_setup.keep_for_retry`);
a later commit that is not thin removes the copy. The `add` operation's `reextract` (RunOptions)
copies the kept descriptor back into the queue and runs a forced extraction limited to those shas
(`only_shas`), then finishes the batch; the app's preflight and estimate count the same documents
from the kept copy (`ingest_setup.reextract_queue`) without writing. A restored descriptor the run
did not re-extract is taken back out. Nothing is retried automatically.

**Large documents (D89, D196, D202, D370, D429, D495, D499).** A document over `section_token_threshold` is split into
overlapping page-range sections, packed greedily by per-page token estimates, and merged
(`merge.merge_extractions`), a fact that two sections read on their shared page and worded
differently kept once (`merge._fold_overlap_repeats`, D486). The first section is extracted alone; every later one then runs at
once with a carry-forward block of the first section's entity map and observations (D429), the
document's own call slot plus as many of the run's slots as are free (`_run.section_slot`: the
run's semaphore and, on a subscription, the shared slots), workers waiting for a slot dropped once
the document's own slot has taken the last section. Threshold and budget default to 0.6 and 0.3 of the extractor's context
window, measured on the document text, then divided by the model's `tokenizer_ratio` (catalogue
value, or the vault's own calibration, D180, D190, D198). A model measured to miss facts in longer
text has the threshold capped by the catalogue's `section_text_tokens` (Haiku 5.5: 35,000 est tokens, D495)
and the budget by half of it (17,500, D499). On a model priced by prompt length
(`long_context_threshold`) the whole prompt is planned under the line, less 5% for estimate error
(D370): `section.plan_calls` counts the fixed part rendered with the real prompt builders for the
document's skill and brief (system prompt and schema included), each page's candidate-checklist
line (regex half counted live, names from the stored harvest or a per-page reserve; GLiNER is not
run to plan), and a carry-forward reserve on later sections. Page text counts there by what it is
made of, not chars/4, so endnotes and tables are not under-planned (`section._text_est`, D495). A document goes whole only if its
whole prompt fits; otherwise each section's text and checklist fit the line less that overhead,
evened out over the fewest sections. Only a single page too large for the line is planned over it,
and logged. After every model call, a prompt the provider reports over the line that was planned
under it is logged as a WARN (`orchestrate._warn_if_over_line`); nothing is retried. Each
section's result is checkpointed (D157) so a retry with the same model, effort, skill, brief and sidecar replays finished sections (D445). A sectioned document's `document.summary` is composed afterwards by one small
extractor-tier call over the merged facts, inferred ones marked (`_compose_digest`, D484), with a deterministic fallback;
whole documents write it inline.

**Output caps and truncation (D19, D104, D197).** The wire `max_tokens` is one per-model envelope
(`_wire_max_tokens`: the catalogue's `max_output_tokens` under 10% headroom). A max-token stop is
read from the provider's stop reason and never accepted. DeepSeek continues a truncated
response by prefilling it (same model, same effort — not escalation, I4). `claude-api` can't,
since Claude 4.6 and later reject a prefill (D441). A cut-off section that can't be continued is
split in half and retried (D175), and a rejected whole-document extraction is force-sectioned and
retried; the worst case is a loud quarantine.

**Prompt caching (D51, D181, D195).** Prompts are built as content blocks: stable instructions,
then the skill (with the cache breakpoint), then per-document data. `claude-api` sends the blocks
as-is; GPT-5.6+ on OpenAI gets explicit cache breakpoints; other OpenAI models get a
`prompt_cache_key`. Everything else receives flattened text.

**Candidate harvest (D123, D223, D365).** `pipeline/harvest.py` collects money, figures,
percentages, dates and court file numbers by regex, plus names from the local GLiNER model, into a
per-page checklist the prompt includes. Pre-processing harvests every page once and stores it
(§3); extraction (`harvest.candidates`) reads the pages its text covers, whole document or one
section, and runs the cross-page repeat cap, the per-page cap and `format_checklist` over just
those. A page missing from the store, a half whose stamp (`regex_stamp`: a code version;
`names_stamp`: model id, labels, threshold, window, overlap) no longer matches, or `names: null`
is harvested live, as before D365. So no local model runs before or during the extraction calls,
except for documents chewed without a matching store; `write_vault`'s search indexing (§11) still
runs the embedding model after extraction.

**Failure.** A document whose extraction or post-flight fails is logged to `processing.log` and moved
to `queue/_failed/` by `abort.run`, keeping section checkpoints so a retry resumes.
The `requeue` operation (Requeue failed documents) puts failed documents back. A file pre-processing
could not read sits in `incoming/failed/`; `unreadable-retry` moves it back into `incoming/` and
the app's main process moves it to the system trash (`gui/src/main/setAside.ts`), both from the
Documents screen (D363). The same Remove empties `incoming/skipped/` (D450).

---

## 6. Classification

A dedicated cheap call before extraction (`classifier_model`, default haiku) picks one record
skill from the in-memory index (`skills_catalog.build_index()`); Python injects that skill into the
extraction prompt.

- **Pinning.** The run's `skill` option or `default_skill` skip classification for the run. A sidecar's `skill:` line
  pins one document and wins over a run-wide pin (D120); it resolves by catalogue name only (D241).
- **Provenance-aware (D84).** The classifier sees the sidecar as data, bounded by a schema that only
  admits a skill name.
- **Universal red flags (D114)** live in `extract_instructions.md`; a skill adds type-specific ones.
- A sectioned document is classified once, before sectioning.

---

## 7. Entity notes

**Code:** `pipeline/entity_facts.py`, `pipeline/entity_notes.py` (D280).

An entity note is a view, rendered whole from stored data every time it is written; nothing in it
except the journalist's Notes is the only copy of anything.

| Section | Source | Written by |
|---|---|---|
| `## Summary` | registry entry's `synthesis` (summary, analysis, model, date, facts shown/total, citation map, citation counts) | synthesis (§8) or a `/watchdog-entity` session; citations rendered as checked links (§8.6); no byline (D284), never a fact |
| `## Facts` | every `key_facts` entry in the committed documents' stored extractions whose tags resolve to the entity | deterministic render: date order (fact date, else document date), document and page link, flags, quote or closest passage, reporter's mark, `^f-<hash>` block id; past 40 facts grouped by document (5 each plus every marked fact; the 40 most recent documents in full, earlier ones one line each) |
| `## Contradictions` | registry ledger, minus handled callouts | reconciliation (§8.5) |
| `## Relationships` | registry roles + stored extractions' roles, grouped by `relationships.View` | deterministic render: one line per counterpart, direction and meaning (canonical label, every source document and page, the documents' wordings when they differ, D291) |
| `## Notes` | the note on disk | the journalist; never touched |

A fact's tag is resolved to a current entity by `FactIndex.resolve`: the tag itself when that
entity lists the document, else the merge log's chain from a merged-away id to a record that lists
it, ignoring undone merges. The commit pass renders the notes of every entity a flush touched,
once, before the registries persist (`RegistryBatch.render_notes`). A reporter's mark re-renders
the fact's entities' notes when the registry lock is free, else queues them in
`registry/notes-stale.json` for the next flush. `entity_notes.rebuild` (the Maintenance job "Rebuild
notes") rewrites every entity and document note from the registries and stored extractions with no
model call; rebuilding the demo after deleting every note gives identical files. Timeline events live in the registry and
`timeline.md`; the note's chronological Facts list replaces its old Timeline section.

**Text typed outside Notes (D453).** Every writer of an entity or document note passes the note on
disk through `own_text.Keeper.finish`. The frontmatter's `note_check` is a hash of the generated
part; when it no longer matches, the lines that differ from the last recorded version are moved to
the end of `## Notes`, under a dated line. A page the reporter made at the note's path is kept whole
the same way.

---

## 8. Entity synthesis

**Code:** `pipeline/synthesis_bundle.py`, `pipeline/finalize_entity.py`.

A run writes a summary for the entities that matter to the investigation (`chosen`, D520), not for
every one that recurs: at most 25 of those named in this batch, first any the reporter asked for
(`synthesis.requested`, or written in a session), then those the brief names or the watchlist
matches, those a document is mainly about, and people and bodies named in a tenth of the documents
(four at least). Apart from the first kind, an entity must be in two documents. The batch is the run's
`result_*.json` set, so a resumed run still re-synthesizes it (D129). Any other is written on request
(`write_one`, the `write-summary` operation, `entity.summaryEstimate`). An existing summary the batch
bears on but the run did not rewrite is marked with the documents it leaves out (`mark_behind`,
`synthesis.behind`), and its note and app page say so. An entity whose `synthesis`
is marked `stale` (written before a merge into it, or an undo of one) is a candidate at every run
until rewritten, even with one document left, and its note and app page carry an "Out of date"
warning until then (`entity_notes.STALE_NOTICES`, D285). `build_bundle` gives the model
the entity's **facts** (D280), never its earlier prose: one line each with a short citation
(`[f:` + the shortest unique prefix of the D271 hash), date, document, page, warnings, the
reporter's Verified mark and `new` for this batch's facts. Disputed facts are included, labelled `disputed by the reporter`, and counted.
An entity past `FACT_MAX` (120) facts or `FACT_BUDGET_CHARS` gets this batch's facts, then verified
ones, then the most recent, and a `selection` line says how many it sees. Calls hold at most 25
entities (D238). The model returns a summary and an optional analysis, asked to cite fact ids where
a sentence rests on a fact (uncited framing is allowed). `apply_bundle` stores them in the
registry's `synthesis` with the model id, counts and the short-to-full citation map, then renders
the note, linking each citation to its fact (§8.6). An entity the model omits keeps
its synthesis. An optional `mixed` line says that some facts seem to be about someone else; it is
stored in `synthesis.mixed` and Review lists the record under Merges (`review.mixed_records`,
`mixed:<entity>`) until it is handled or the summary goes stale (D496). `/watchdog-entity` (`write_entity.py`) replaces only the summary, never the timeline (D461), and stores it the same way
(`by: session`).

---

## 8.5. Reconciliation

**Code:** `pipeline/reconcile.py`, `pipeline/chunking.py`, `pipeline/merge_entities.py`.

One reconcile call (split into context-bounded chunks when large, D237) does two jobs that need
every document's claims side by side. Every post-processing chunk (reconcile, synthesis, briefing,
re-check) is sized by `chunking.json_size`, which counts letters, digits and punctuation
separately rather than dividing length by four, since these bundles are dense with ids, dates and
figures (D394). The chunks of one round, synthesis's chunks and the merged entities' contradiction
check go out side by side (`orchestrate._side_by_side`, at most `_POST_CALL_CONCURRENCY` = 5, the
subscription's 3 on one, D438); a later same-name round waits for the one before it:

- **Entity resolution, by confidence tier (D279).** `pipeline/identity.py` classifies every
  candidate pair from what the extractions record (names and aliases, roles, facts, and a
  type-gated harvest of labelled identifiers from facts about one entity): **high** (same
  identifier; a person's same full name plus a shared role, employer or street address; a
  non-person's same name, when every document that marked it gave it as the record's own name
  (`name_kind: "proper"`, read by the extractor, D401; not a place's one-word or bare-street
  name), or, where any side is unmarked, a name the
  word lists call specific) merges in code; **medium** (a person's same full name alone; a name a
  document used as a stand-in, or an unmarked short or generic name; reordered or similar names)
  goes to the model with both sides' facts and roles; **low** (initialled or partial person names; one name with two different numbers
  of a kind; one number under unlike names, D479) is never merged and becomes a "possible
  same" item; different people's names or a pair the reporter dismissed
  is no pair. Names are compared with accents folded and hyphens as spaces or closed up
  (`entity_norm`, D478); a proper name many things share ("Lot 12", "100 Main Street", D480) is
  medium. A party's role recorded as an alias ("Defendant by Counterclaim") is never a name to match
  on (`role_labels.py`, D481); two records known only by one are medium. Identifiers are kept by kind (business against corporation number, driver's licence
  against another) and normalized to what the register means (D479). A place name that reads as a street address is compared by its parts
  (`parse_address`/`same_address`, D388: unit, civic number, street, type, direction, with the
  town and postal code only able to rule a match out), both as a place's name and as a person's
  shared address. The fold (`_batch_exact_fold`, D127) folds only high matches, finding them
  through `write_vault.NameIndex` (normalized name, plus a place's street key), and gives a
  same-slug match that is not high a fresh slug (`john-smith-2`). `build_bundle` blocks the rest: same
  canonical type, name-token Jaccard ≥ 0.5 (subsets score 1.0, a spelled-out legal form folded to
  its abbreviation), the shared tokens weighing at least one distinctive token's worth once tokens
  common across the type are discounted (IDF-style; identical token sets exempt), for places a
  street address paired only through what identifies an address (a shared house or street number
  with another address, a street-part word with any other place), plus a surname index for
  initialled names and organizations and people given one number (`_identifier_pairs`), at least one side touched this run (or carried from the last run), then routes
  each by tier (D394). **Same-name groups (D325):** records sharing a type and `identity.name_key` are not sent as
  pairs. Every pair inside the set is classified in code: high pairs merge as rule merges, low ones
  become "possible same" items each paired with the set's most-documented record, and records
  joined by a medium pair form a group the model judges in one answer (`NameGroups`): per slice of
  at most 30 members (each member's six facts and eight roles, as for a same-name pair), the sets
  that are one thing, by member number, and the sets it cannot rule out (filed as "possible same").
  Code validates each answer (rejected whole if malformed) and drops a set that would join a
  conflicting identifier or a dismissed pair. A group of several slices gets further rounds (up to
  three): the clusters earlier rounds grew go into every slice as anchors. Every other pair keeps
  the pair path, capped at 2,000. A pair past the cap, or a group not compared in full, is carried:
  staged as the merge log's `carry` and blocked again by the next run; the run's output and log
  give the counts. `apply_merges` applies rule and model merges by what is already committed (D128): a staged-only
  loser is an id rewrite, two committed sides get `merge_entities.run`, a committed side always
  survives, and no chain of merges joins a dismissed pair or two records with different numbers. Merges apply **before** the commit
  pass; merged survivors get one contradiction-only follow-up call over their joined record.
  Every merge and candidate is staged on an extraction's `identity` block and written to
  `registry/merges.json` at commit (§12).
- **Contradiction detection.** For each entity in 2+ documents, `_FactLedger` reads its facts from
  the stored and staged extractions (D280), never a note: `new_facts` (this batch's documents) and
  `stored_facts` (earlier ones), each grouped under a `[[documents/<slug>|<title>]]` heading, each
  fact with its short id, page, warnings and source passage (quote or matched passage, cut to 240
  characters). Disputed facts are included, labelled. The model compares
  new against stored and new against new; a merged survivor's follow-up call treats every fact as
  new. An entity with more than 200 stored facts is sent only those closest to the new ones
  (`related_facts.select`, D522), and is told how many were left out; one still too large for a call
  loses its oldest, never the new ones. `apply_contradictions`
  files each conflict through `contradiction.run`, which validates both document slugs (D81).
  Applied **after** commit, because it needs the committed documents registry. Basis does not gate
  a contradiction (D214).

- **Re-check (D287, `pipeline/recheck.py`).** Stored facts are never compared with each other by a
  run, so the app offers an on-demand re-check of one entity or every entity with two or more facts (a single-document one included). It sends the
  entity's facts as `new_facts` with `stored_facts` empty, through the same prompt and schema; one
  too large for a call is cut in date order into half-call blocks, each block sent as new against
  every later block as stored, the last alone, so every pair is seen once (an entity needing more
  than 45 calls is left out and said so). Small entities share a call. Findings are dropped when
  they cite the same two facts (or, lacking fact links, the same two pages) as a recorded or
  handled contradiction or an earlier finding, then filed by `contradiction.run`. It runs as a job
  under the processing lock, records its calls (`task: reconcile`) in a usage file and one history
  version; the app shows `contradictions.estimate` (calls, tokens, list-price cost on the
  configured model) and asks first.

A reconcile failure defers the whole batch: nothing commits, and the next `bark` retries (I7). A
contradiction failure after commit only leaves those callouts for a later run.

---

## 8.6. Fact citations

**Code:** `pipeline/citations.py` (D283).

A citation is a wikilink to a fact's line in its document note, `[[documents/<slug>#^f-<hash>|p. 4]]`
(the block id is `citations.block_id` of the D271 id; every document note's fact lines carry one).
Code makes and checks every one; no model ever writes a link a reader sees unchecked.

- **Model prose with short refs** (synthesis, the briefing): the model is shown `[f:3a9c]` refs and
  cites them; `render_short` replaces each run of refs with ` (p. 2; p. 4)`, each a link, through
  the stored map (`synthesis.fact_refs`, `.watchdog/briefings/<ts>.json`) and a lookup of the
  current fact — for a summary, only the entity's own current facts. An unknown ref or a fact that
  no longer exists is dropped (the sentence stays) and counted (`synthesis.citations`, the briefing's
  sidecar). A link to a Disputed fact is labelled `, disputed`. Summaries re-render on every note
  write, so their links follow marks and re-processing; a briefing is rendered once, when written.
- **Links already in text** (a `/watchdog-entity` summary; contradiction sides): `annotate_prose`
  drops a dangling link and labels a disputed one; `annotate_callouts` falls back to a plain
  document link and appends ` · *disputed*`. `resolutions._callout_text` ignores fact fragments and
  that label, so a callout's id is unchanged by either.
- **Contradictions**: reconcile may return `a_fact`/`b_fact` (the short refs it was shown);
  `contradiction.fact_block` resolves each only within the named document, by unique prefix.
- **Pages a session writes** (`queries/`, `wiki/`, research memos, also briefings):
  never rewritten. `check_text`/`check_vault` resolve every link and report found, not found and
  disputed; the app calls `vault.citations` for each page it renders and shows a dangling one as
  "source not found", a session's `check_citations` tool and Maintenance → Check citations list
  them all. A session's `search` tool gives each passage and corpus hit the facts on its page with
  their `cite` link, so a session cites what it found.

**Does the fact support the sentence?** (`pipeline/support.py`, D516, code only.) `check_claims`
runs on a summary or briefing as its citations are rendered: a cited sentence with a figure, date
or name that none of its cited facts hold gets `*(check: …)*` after it, and so does one whose every
citation was dropped. Where one other fact the model was shown plainly holds the missing figure,
its citation is added instead. Rounding and a sum or difference of two cited figures pass.
`source_summary` links a document's own summary, written without citations, to that document's
facts; it is computed when the page is read, never stored. `citations.warnings` is the one list of
what to be careful of in a fact (inferred, figure or quote not on the page), used by the citation
card, the Timeline, the fact look-up tool and `facts.csv`; a citation link also says `, inferred`.

Uncited sentences are never flagged: AI-written text may frame and connect what the cited facts
say (the owner's call).

---

## 9. Finalize (`bark`)

**Code:** `orchestrate.finalize`, `orchestrate._post_ingest`, `pipeline/timeline.py`,
`pipeline/requests.py`, `pipeline/leads.py`, `pipeline/watchlist.py`, `pipeline/resolutions.py`.

Order: **fact-tag pass → tiered fold → reconciliation merges → housekeeping → commit → post-ingest.**

**Housekeeping passes (`pipeline/housekeeping.py`, D330).** Small model chores over items code
could not settle, run on the staged extractions before the commit. A chore is a task name, a prompt
showing its items numbered, an answer schema (`{"answers": [{"item": n, …}]}`) and a validator;
`run_chore` makes no call when there are no items, sends at most `max_items` per call, checks the
spending limit between calls (D324), records usage under the chore's task name, and drops a
malformed or rejected answer without failing the rest. One chore per call. A chore's prompts count
towards the finalize estimate (`ingest_setup.housekeeping_estimate`). The first chore is the
**date pass** (`dates.CHORE`, task `date-resolve`, the timeline stage's model): each `date_pending`
fact goes with its printed date, its text and its document's date; `dates.validate` accepts a real
ISO date, or a start and an end (a range), whose years lie within the printed ones (or within a
year of the fact's or document's when none is printed), and holds an ambiguous numeric date to its
two readings. `dates.apply` writes `date`, `date_end` and `date_basis: "inferred"` into the staged
extraction, rebuilds its entities' timeline events and restages its raw timeline files. A failed
call leaves what code read (a year, or no date); it never holds up the commit.

The **fact-tag pass** (`pipeline/fact_tags.py`, task `fact-tags`, the reconciliation model, D333)
runs first, before the fold, so a re-tagged fact is identity evidence and reconciliation input like
any other. A fact tag naming no entity of its own document, after post-flight's near-miss step
(`_resolve_near_miss_tags`, #757), goes to the chore as one item per document and tag, with up to
three facts carrying it and the document's entities (at most 60, most similar first);
`fact_tags.validate` accepts only an id the document defines. `apply` re-tags every fact of the
document carrying that tag (original tags in `extracted_entities`), records the id in
`entities_inferred`, rebuilds the document's `timeline_events`
(`explode_key_facts`) and restages its raw timeline files; an unmatched tag is recorded in
`tags_unmatched` and still dropped by the fan-out. `FactIndex` resolves `entities_inferred` through
the merge log like any tag, and the entity note and app mark such a fact "link inferred". Every run
logs the batch's dangling-tag rate (`FACT TAGS n of m … dropped`).

The **relationship-target pass** (`pipeline/role_targets.py`, task `role-targets`, the reconciliation
model, D332) runs just before the date pass. A role whose `target_id` no entity has (not the
document's, the batch's or the registry's; hidden ones excluded) is first matched by code
(`resolve_exact`): the id, slugified, against each entity's slugified id, name and aliases, the
document's own entities first, then the batch and registry; exactly one match is applied silently.
The rest go to the chore, one item per document and id, with the naming entities and wordings, the
document's entities (at most 60, most similar first) and up to 8 registry entities by word overlap or
initials. `role_targets.validate` accepts only an id the item offered, not the naming entity, whose
type fits the `kind` the model gave and any `target_type` the role carries (organization and public
body count as fitting). `apply` rewrites `target_id`, keeps the first id in `extracted_target_id`
(as a fold does, so `merge_log.carried_items` and undo treat the role like any other) and marks
`target_basis: "inferred"`; a looked-at item left unmatched is marked `target_unmatched`. The mark
rides on the registry's forward and reverse roles and on the relationship view's statements
(`entity_facts` roles carry the extracted id as a seventh field), and shows as "target inferred
from “…”" in entity notes and as inferred in the app.

**Commit pass (`saving._commit_pending`, D126, D239).** Every staged extraction not yet in
`documents.json` (plus any `force_shas`) is replayed through `write_vault.run` in sorted sha order,
so the vault doesn't depend on completion order. `write_vault` canonicalizes entity types to a
closed six-value vocabulary (D105), merges entities, writes entity and document notes, defangs
model- and document-supplied text so it can't forge a wikilink (D241), moves the source to the
morgue, and updates the registries. Registries are held in memory for the pass
(`RegistryBatch`) and persisted atomically — after every document for passes up to 50, every 50
otherwise; a document's queue file is removed only after the flush that recorded it. A
mid-document failure rolls that document back in memory. Search indexes are written after the
registry, keyed for idempotent replay (D67).

**Post-ingest:**

- **Contradictions** (§8.5), then **entity synthesis** (§8).
- **Timeline.** Each document stages raw `{date}_{sha7}.ndjson` files; `timeline.collisions`
  promotes uncontested dates and returns dates with events from several documents (including
  several from one batch, D240). `timeline_dedup.plan` picks the events worth asking about, those
  of different documents sharing an entity, a name or a figure, and puts many dates in a call (D521;
  a crowded date gets its own calls, at most 200 events each, D248). A date with none is merged
  without a call. `select_kept` keeps the originals and unions entity ids onto each survivor (D59).
  A failed call is reported and leaves its dates untouched for the next run (D65). Months mixing
  month- and day-precision events get a precision pass that can only fold a coarse event into a day
  (D63), again only when their events have changed since it last looked (`timeline-months.json`). A range (`date_end`, D330) is filed under its start; two events fold only when
  both ends match, and a range never enters the precision pass. `timeline.rebuild_timeline` is the
  single renderer of `timeline.md`, which shows a range as "Apr–Jun 2024" and a model-settled date
  with its printed wording. The app's Timeline reads the NDJSON itself; its Key events view is code's
  (`triage.key_event`, computed on read by `vaultio.timeline_events`, D489): the facts a briefing or a
  summary cites (`citations.cited_blocks`, D497), and it is the view the Timeline opens on.
- **Briefing** (`_briefing_stage`; its inputs in `pipeline/briefing_input.py`, D518). One call over
  per-document rows (`_briefing_rows`: title, type, date, stored summary,
  entity names, key facts), what earlier documents recorded about the entities the batch shares with
  them (`known_before`: facts, never earlier prose, ranked by closeness to the new facts, citation and
  mark), the last two briefings' headlines and open gaps, the titles already in the vault
  (`_earlier_documents`), near-dup alerts, contradiction flags with both claims and the scratchpads.
  A batch that does not fit is read first in groups of related documents, one `briefing-group` call
  each (`_read_in_groups`), and the briefing is written from their notes; what still does not fit is
  condensed in steps, a document's facts thinned evenly (D238). Before the page is written, a
  `gap-check` call reads the pages full-text and semantic search find for each thing the briefing
  calls missing (`_check_gaps`); an answered one is taken out and its answer given, with the page. The key facts are read from the stored extractions as citable lines
  (`_briefing_cited_facts`: a short ref unique across the batch, date, page, warnings and the
  reporter's mark, Disputed labelled, D283). `_write_briefing` renders the model's `[f:…]`
  citations as links (§8.6) and writes `briefings/<ts>.md` (a counter suffix on collision): the
  model's headline, account, what the documents change, story ideas, what was not found and up to
  three next steps, then, from code, any answers the gap check found, a line at the top when the view
  was partial or pages were hard to read, what the run put on Worth your time (D492), a line per other kind of Review item and each document folded on its summary (D485). It also writes
  a `log.md` entry and
  `.watchdog/briefings/<ts>.json` (the ref map, citation counts, word count, what it leaves open (`open`) and the headline, as `status`). The run's `skip_briefing` option skips the call and those files (D134).
  The session primer (§12) carries the rest of what a session needs.
- **The story so far** (`pipeline/story.py`, D519): `story.md`, one standing account of the whole
  investigation. The last stage of a run that wrote a briefing and whose investigation held earlier
  documents; also on request (`write-story`, `story.estimate`). One call over facts code chooses
  (`choose_facts`: cited, verified, about well-connected entities, sharing words with the brief,
  matching the watchlist, new; each further fact from one document counts for less; 80,000 characters
  at most), the open items on Worth your time, the titles of other documents, and the last version's
  headings and open questions, never its prose. Citations are linked and checked as a briefing's are
  (`support.renderer`) and what it calls missing goes through the gap check. A failure leaves the last
  version, which counts the documents it is behind, and never holds the batch back.
- **Leads, watchlist alerts and document requests.** (Watch terms are the vault's `watchlist.md` plus
  `~/.watchdog/watchlist.md`, the terms for every investigation, joined by `watchlist.load_terms`, D490.)
  Model-free sweeps find them; watchlist hits are also written to a dated briefing file, leads are not (D496);
  `resolutions.json` holds acknowledgments so handled items don't resurface (D68).
  The app's Review (`watchdog/review.py`) lists the open ones, plus near-duplicate documents
  (`documents.json` `near_duplicate_of`, stamped at extraction from chew's MinHash match), and
  writes to the same store (D252). `watchdog/triage.py` (D327) ranks the judgement items
  (contradictions, leads, alerts) into the Overview's and Review's **Start here** slice, a pure
  function of the items and registry-derived inputs (watchlist terms, relationship-graph degree,
  `morgue_entity_id` subjects, documents cited; removed entities left out), and counts the items that
  call for judgement. Of the
  lead signals, Review lists only `inferred` relationships. The two extraction leftovers, `unprofiled`
  and `isolated`, are found by `leads.scan` for Claude's `leads` tool and are no Review kind (D399,
  D525): an entity's page shows the names it mentions that have no page. Marks made on them stay in
  the store, and `triage.without_gaps` drops them from older sidecars at read time. The app shows
  Review as three tabs: Worth your time, Requests and one filtered list of the rest (D525); an
  entity's possible same pairs are also on its own page (`review.matches`). A watchlist
  term's alerts are one Start here item. The tidy-up queues are tables worked in bulk (D328): ticked
  possible same entities are merged by `merge-entity-pairs`, one `merge-entities` merge per pair; a
  possible duplicate is resolved with the label `copies` or `different`, and `different` hides the
  `near_duplicate_of` flag in the app at read time, the registry unchanged. `review.copy_roots` follows
  `near_duplicate_of` to the earliest document, so Documents lists near copies as one and Review
  answers a group of them together (D496), again at read time. After the watchlist sweep, a run records the
  open Review ids in its briefing's sidecar (`review.open`) and the ones the previous briefing's
  record lacked (`review.added`), which the Overview shows as what the batch added; Review's
  last-opened time, per investigation, is `.watchdog/review-seen.json`; the Overview shows one line
  from either, never both (`triage.summary_line`). Document
  requests are content-keyed in `requests.json`; a dedup call (at most 200 per call) folds
  paraphrases, and `requests.md` is re-rendered (D111, D159). Review groups them by the holder their
  free-text `likely_source` names (`requests.source_group`, deterministic, D328), then by the
  mapping in `registry/request_sources.json` (D334): after the dedup, when an open request's source
  key was never `evaluated`, the request-source chore (`pipeline/request_sources.py`, task
  `request-sources`, the request-dedup model, ≤150 sources per call) is shown each source as Review
  would group it now (a key alone, or an active group under its label), new ones first, and answers
  a short label per item; `validate` takes one plain line of at most 80 characters, and `apply`
  makes a group of the items whose labels fold to the same text, dropping one that joins two keys of
  a reporter-split group and superseding an active group it takes in. `worklist(open, mapping)`
  files a mapped key under the group's `src:` id and label, marked `grouped_by: "model"`; a request's
  own `likely_source` is never rewritten, and `requests.md` is unchanged. `split` (the app's
  `vault.requestSourceSplit`, I10) marks a group `split` for good.
- **Worth your time (D492).** Last in post-processing (`orchestrate._worth_pass`, stage
  `review-worth`, the request-dedup model), `pipeline/worth.py` puts each open contradiction,
  inferred link and document request it has not judged in one place: `worth` (the list, with the
  model's title and reason), `sides`, `slip` or `have` (set aside), or `other` (left in its queue).
  Code decides `repeat` (the same two fact ids already compared under another entity), finds the
  documents a request may already be (`Held`: weighted title words; the model picks one of up to
  four or none) and rejects a place that does not fit the item's kind. Past `LIST_AIM` (12) items
  proposed and listed, a second task, `review-shortlist`, chooses which proposals join. An item is
  asked again only when its fingerprint changes (an entity's inferred claims, a request's similar
  documents). One on the list leaves it only when handled, moved by the reporter
  (`review.place`, whose placing no run changes), or found to be a document since added; `remap`
  carries a place through request folds and entity merges. What the model noted while reading a
  document (`document.reading_notes`, D517) is judged with them, one item a document, `worth` or
  `other`; it is in no queue or count. State: `registry/review_worth.json`,
  rebuildable, under its own lock. Nothing is resolved or deleted by it. `triage.worth_your_time`
  orders the list by the Start here signals, and `triage.set_aside` keeps those items out of the
  counts and queues. Until something has been judged, the app shows **Start here** instead.
  Items resting only on background documents (D488) are neither judged nor listed, and keep their
  place for when the mark is taken off. Watchlist alerts are never judged. The items a run adds are named in its briefing.
- A session's `contradiction_add` tool promotes a candidate contradiction found by
  `/watchdog-surface`, once the journalist confirms it, through the same deterministic writer (D82).

A batch is always finalized, never discarded (D242); post-processing with nothing pending reports so.

---

## 9.5. Migrations: bringing an investigation up to date

Most of §9 runs over a batch, so a pipeline change reaches only the documents processed after it.
`pipeline/migrations.py` holds the **migrations** that apply such a change to what an investigation
already stored (D336). `MIGRATIONS` lists them in order, each with an id, a title and description
the app shows, whether it calls a model and on which stage's model, an `estimate` and an `apply`.
Each runs the pipeline's own code on the committed documents' extractions; nothing is
re-extracted, and no step does more to a document than the same step would on a fresh run.

- **The stamp.** `.watchdog/migrations.json` records the ids applied (with the time and the
  Watchdog version). `ops.projects.create` stamps a new investigation, the sample included, with
  every current id; an older one with no committed document is stamped at its first commit
  (`stamp_if_new`). An investigation with pending ids gets a one-time banner on its Overview (until
  dismissed for those ids) and a row in Activity → Maintenance.
- **The run** (`migrate` operation, `migrations.run`). `plan` gives every pending step's items,
  calls and chars/4 tokens, priced per step in the app before it starts. The steps run in order
  under the processing lock, as a run holds it, inside one history version (`kind: "migrate"`),
  with their calls in the usage files. A model step checks the spending limit before it starts;
  its chores and the reconcile rounds check it between calls (D324). A step is stamped only when it
  finished with nothing unanswered, so a stop, a failed call or Stop leaves it and every later step
  pending. Then the notes and the timeline are rebuilt (`entity_notes.rebuild`,
  `timeline.rebuild_timeline`), unless the reporter stopped it.
- **Committed records follow the extraction** (`pipeline/committed.py`). A step changes a
  committed document's extraction; `Tracker` snapshots what it changes and `sync` carries it into
  what the commit had derived: the entity timelines and the timeline files (a record updated in
  place when its date and text are unchanged, else staged raw for the next dedup), a re-pointed
  relationship and its reverse, and, when a corrected page changes a fact's D271 id, the
  reporter's mark (`verification.move_marks`), contradiction fact links and summary short refs.
- **The first migrations.** (1) Free fixes: post-flight's near-miss tag resolution and one-page
  citations (quotes, figure checks and passages found again for the moved facts); the silent id
  tidy changed only warnings, so stored ids are counted, never rewritten. (2) Date ranges missing
  from the timeline (D443), staged again from the committed facts, then broken links to originals
  (D451): a `morgue_path` with no file there is found again by name and SHA-256. (3) Erased dates: a fact
  whose `date` is `""` with no `date_text` (the pre-D329 parser's erasure) has its date read from
  its own text by code when the text names one year and exactly one full date in a window around it
  reads with `dates.read` and no qualifier word bounds it (`dates.find_in_text`); the rest with a
  year go to the date chore as `lost` items checked against the fact's text, marked inferred; each
  looked-at fact records `date_recovery`. (4) Same-name groups: `reconcile.build_group_bundle`
  gives every committed same-name set to `_reconcile_pre_commit` with no batch, so D325's tiers,
  rounds, caps and carry apply and merges go through `merge_entities.run`. (5) The housekeeping
  chores (fact tags, relationship targets, request sources) over every committed document. Before
  (4), the newer matching rules (D478 to D480, `reconcile.build_rules_bundle`): the merges code can
  now make, new "possible same" pairs, and records the model should compare left as the merge log's
  `carry`, so the step calls no model.

## 10. Near-duplicate detection

See §3. Detection only: the journalist decides whether two documents are the same. The dashboard
lists them as "Possible duplicate documents".

---

## 11. Search

**Code:** `pipeline/embed.py`, `pipeline/fulltext.py`, `ops/reindex.py`, `search.py`.

- **Semantic index (D38, D43).** Local fastembed vectors (`embed_model`) for overlapping word
  windows of each page — each window is a citable passage — plus one per note. Built at commit,
  with a contextual prefix (title, type, entities) prepended before embedding. Index files are
  keyed by document sha (D241).
- **Hybrid ranking.** Corpus passages: dense cosine and BM25 fused by reciprocal rank, then
  reranked by a local cross-encoder (`rerank_model`; `none`, or a query's `rerank: false`, disables it). Notes:
  cosine only, shown as a separate section. A derived cache (`.embeddings/_cache/`, numpy only,
  fingerprinted on file names/sizes/mtimes) makes repeat queries fast.
- **Full-text lane (D57).** SQLite FTS5 over morgue pages and every generated note: every exact
  occurrence, unscored. `search.batch` checks a term list (manifest names plus full text, no
  semantic lane); `search.everywhere` runs the same lanes across every registered vault (D72). A failed
  full-text lookup is reported as "not checked", never as no hits.
- **The `reindex` operation (D53)** rebuilds both indexes from the registry and morgue text, with no OCR
  or model calls — the way to change `embed_model`.

---

## 12. Vault & registry layout

```
incoming/                    drop zone for chew; incoming/failed/ and incoming/skipped/ are set aside (D266)
context/                     background material for the context interview (D266)
entities/<type>/<id>.md      entity notes; <type> is the closed vocabulary (D105)
documents/<slug>.md          document notes (slug gains -<sha6> when another document owns it, D241); each fact line ends in its ^f- block id, the target of every fact citation (D283)
morgue/<entity>/<type>/…     originals + a <name>.md full-text sibling (D26), <name>-text.md when that name is taken (D451; `text_path` in documents.json, read through `vault_paths.full_text_path`); same -<sha6> rule
morgue/_no-subject/<type>/…  originals whose extraction named no primary subject (D393); never an entity id
timeline.md                  rendered global timeline
story.md                     the story so far (D519); rewritten whole, never edited
briefings/                   briefings, alerts, research memos
requests.md                  open document requests
verification.md              generated list of the facts a reporter has marked (D271); never hand-edited
merges.md                    generated record of every entity merge and open "possible same" pair (D279)
context.md / log.md          investigation context, run log
index.md / dashboard.base    landing page and Obsidian Bases dashboard (D42)
queries/ wiki/               session-written findings and threads
.embeddings/ .fulltext/      search indexes
.claude/                     Claude Code settings and /watchdog-* commands (D245)
.watchdog/
  queue/<sha>.json           chewed documents; removed after commit
  queue/_failed/<sha>.json   documents whose extraction failed, until requeued
  queue/_kept/<sha>.json     a committed thin extraction's descriptor, for Retry extraction (D367)
  reasoning/<run>/NNNN-<task>.json  each model call's saved reasoning, stop reason and tokens, when `save_reasoning` is on or a benchmark runs (D368); named by the usage record's `reasoning_file`
  staging/<sha>/             chewed originals
  pending-contradictions.json  conflicts found before a commit, until they are applied after it (D506)
  extracted/<sha>.json       staged, validated extractions, with the reading notes (D517); kept, and the source every entity note is rendered from (D280)
  text-positions/<sha>.json  OCR'd lines' boxes per scanned page or image, written by pre-processing and kept (D289); none for pages with their own text layer
  timeline/                  raw and canonical NDJSON events
  timeline-months.json       a mark per month already compared, so an unchanged one is not again (D521)
  tmp/                       per-run scratch (result_<sha>.json, notes_<sha>.md, checkpoints)
  briefings/<ts>.json        a briefing's short-ref → D271 id map, citation counts (D283), its headline as `status` (D285, D485), word count and the open Review ids with those its batch added (D327)
  story.json                 the story's record: headings, open questions, parts drawing on the latest batch, the documents it covers (first 12 characters of each hash) and its short-ref → D271 id map (D519)
  research/                  research worklist (§14)
  backups/<ts>-<op>/         pre-mutation snapshots (merge-entities, undo-merge, a fresh run's wipe of leftovers)
  damaged/<ts>/              record files that could not be read, kept when repair-records replaced them (D452)
  history/                   version history of generated and app-edited files (D286): objects/ (zlib blobs by SHA-256), log.jsonl, index.json, size.json (D288), .lock
  page-notes.json            the reporter's last app-saved Notes per saved page, with the time (D296)
  review-seen.json           when the reporter last opened Review (D327); the app's own state, read by no model input
  migrations.json            the migrations this investigation has had, and the steps its Overview banner was dismissed for (D336); the app's own state, read by no model input
  page-notes-pending/        a session edit's Notes snapshot, between its two hooks (D296)
  settings.json              the investigation's own settings: its chosen key per provider, by id and name, never the key (D290), and its spending limit and last reset (D324); absent until one is set
  processing-state.json      present while a run is in progress
  unreadable.json            why each file in incoming/failed/ could not be read, by name (D360); the app's own state, read by no model input
  .preprocessing-lock        held while files are pre-processed
  registry/
    entities.json documents.json registry.json manifest.json
    resolutions.json requests.json batch-pending.json
    verification.json        the reporter's marks on facts (D271); source of truth for verification.md
    merges.json              the merge log and "possible same" candidates (D279); source of merges.md
    relationships.json       relationship-wording groups from earlier versions, and split marks (D291, D520)
    request_sources.json     groups of request sources named in several ways, split marks and keys already compared (D334); Review's grouping reads it
    review_worth.json        where each open Review item belongs: Worth your time, set aside and why, or its queue (D492)
    hidden.json              entities the reporter removed from the investigation, with who, when, name and type (D326); a view overlay
    background.json          documents the reporter keeps as background, with who and when (D488); a view overlay read by Review
    notes-stale.json         entities (and `doc:<sha>` document notes, D285) whose notes a mark could not refresh, rendered by the next commit flush (D280)
    processing.log           per-document START/OK/WARN/FAILED lines
    usage/usage-<ts>.json    per-call token/cost/latency records (D50, D86, D132)
    usage/sessions/usage-<started>-<id>.json  one Ask Claude session's turns, task `ask` (`research` from versions before D509; D296); never read by the cost estimates
    .processing-lock .write-lock .verification-lock .notes-lock .worth-lock
```

**Writing and damaged records (D452).** `json_io.write_text_atomic` writes notes, timeline files
and extractions: a temporary file beside the target, fsynced unless the file can be rebuilt, then
renamed over it. `write_records` writes the registry and refuses (`RecordsDamaged`) when a file in
`RECORD_FILES` is there but isn't a JSON object. An operation declared with `secrets` or `engine`
checks them all before it starts. The doctor lists a damaged file (`kind: damaged_records`), and the
`repair-records` operation (`pipeline/repair.py`) restores its last readable version from history,
then rebuilds the notes and timeline. A file with no good version is left alone, except
`request_sources.json`, which the next run makes again.

**Processing a document again (D451).** `write_vault.run` first takes out what the document's
earlier commit recorded (`_retract_document`, `requests.retract`, `timeline.replace_document`), then
writes the new extraction. A relationship or event another document also states is restored under
that document, and an entity with nothing left is removed unless its note holds the reporter's
text. The original is never moved a second time.

**Passages and the verification ledger (D270, D271).** Each fact in `.watchdog/extracted/<sha>.json`
carries `passage`, `passage_page`, `passage_method` and `passage_score`, and the document records
`passages_version`; they are stamped in post-flight, so they reach the vault only through the
finalize commit (I7). Facts have no
stored id: `pipeline/verification.py` derives one from the document's SHA-256, the fact's page and
its normalized text. `registry/verification.json` (`schema_version`) holds the marks, each with a
snapshot of the fact it was made on and a history; it has its own lock, `.verification-lock`, so a
mark never waits on a commit pass, and every write regenerates `verification.md` (`format_version`)
at the vault root. The ledger never changes a fact, and the app writes it through `verification.mark` (I10).

**Recordings in the registry (D273).** A recording's `documents.json` entry carries the `media`
block from pre-processing (stamped on the document at extraction): readers use the fields they
know and ignore the rest, whatever its `format`.

**Language in the registry (D383).** A document's `documents.json` entry carries `language`, the
queue descriptor's `metadata.language` (code, source, mixed, pages by language, pages read again,
pages left as asked, notes), stamped at extraction like `media`, since the queue descriptor is
removed at commit. Documents committed before D383 have none.

**Investigation settings (D290).** `.watchdog/settings.json` (`schema_version` 1) holds what belongs
to the investigation rather than the computer, and travels with the folder: `keys`,
`{provider: {id, label}}`, the labelled key each provider bills here, and `spending_limit`,
`{usd, reset_at}` (D324). Every writer reads the whole file and writes it back through
`auth.write_investigation_settings`, atomically, outside the registry lock and history (it is not
pipeline state, and a setting is not a version of the investigation): `auth.choose_key` (the
Billing card, `auth.chooseKey`) and `spend.set_limit`/`spend.reset` (the Spending limit card,
`spend.setLimit`, `spend.reset`).

**Copy for troubleshooting (D323).** The `troubleshooting-copy` operation (`ops/troubleshoot.py`)
zips, into a folder the reporter chose, `.watchdog/registry/`, `extracted/`, `timeline/` and
`briefings/`, `processing-state.json`, `entities/`, `documents/`, `briefings/` and the generated
top-level pages plus `context.md`, with a `manifest.json` (version, platform, known non-secret,
non-path settings from `config.json`, the investigation's key labels). `morgue/`, `incoming/`,
`queue/`, `staging/` and `text-positions/` go in only with `originals`. Everything else is left
out: history, backups, `tmp/`, indexes, `.claude/`, `queries/`, `wiki/`, hidden files below a root,
and symbolic links; nothing under `~/.watchdog` is read but `config.json`. `plan()` is the one list,
read also by `vault.troubleshootingSize`; a new folder in this layout is left out until it is added
there.

**Diagnostics report (D331).** The `diagnostics-report` operation (`ops/diagnostics.py`) writes one
Markdown file of counts and shapes, safe to post publicly; `vault.diagnosticsReport` returns the
same text for the dialog to show in full before saving. It reads `registry/` (`entities.json`,
`documents.json`, `merges.json`, `requests.json`, `processing.log`, `usage/`), the stored
extractions' fact fields (counts only), `review.open_items` and `leads.scan`, and writes only
numbers and words from fixed vocabularies (file types, entity types, tiers, tasks, catalogued
model ids, bundled skill names): a field it does not name is never read, and a value outside a
vocabulary is counted as `other`. The one free text it touches, the processing log's warnings, is
reduced to its kind by `warning_shape`. The file is named by time, never by the investigation.

**Working files (D276).** The locks, run state and run log are named for the app's stages and built
through `vault_paths.py` helpers.

**Folder names (D266).** `vault_paths.py` is the one place the `incoming/` and `context/` names live, with
helpers for every path under them.

**Saved reasoning (D368).** With the `save_reasoning` setting on (off by default), or in any
benchmark run, `orchestrate._call_model` asks `model_client.acomplete_json` for the model's
reasoning (`capture_reasoning`, a context variable the backends read, so nothing sent changes when
it is off) and writes one file per call under `.watchdog/reasoning/<run>/` (`pipeline/reasoning.py`).
Claude (Messages API and Agent SDK) is asked for `thinking.display: "summarized"`, which current
models otherwise return empty, at no extra cost; DeepSeek's `reasoning_content` is kept as it
comes; OpenAI and Gemini Chat Completions return none, so their files hold the call's details
only. Every usage record carries the call's own `stop_reason` whatever the setting. The
`reasoning-export` operation zips one run's files, its usage record and its processing-log lines
into a folder the reporter chose; `reasoning-clear` deletes the folder. The troubleshooting copy
leaves it out.

A processing run started with an estimate keeps it (D404): as the `estimate` key of its usage file, and as a `run_estimates` row in the telemetry store under the run's id, with the registry's entity and document counts at the time, so forecast and billed cost can be compared per stage. Every model call, and every Ask Claude turn (run id `session-<id>`, D296), is also recorded in `~/.watchdog/telemetry.db` (D193): vault path and name,
filename, model, tokens, cost. Each file pre-processing finishes adds a `reads` row (D436, `telemetry_db.record_read`, from `preprocess_batch._chew_files`; not the sample's files): outcome, pages, size, wall time, the per-step `timings` as JSON, Docling's device, the OCR engine and platform, the worker counts, and a `chew_id` grouping one reading; never page text. Off with the `telemetry` setting; deleting an investigation with its folder removes its rows
(D247).

**The reporter's own notes (D513).** `watchdog/private_notes.py` keeps the `## Notes` sections and the
notes on marked facts out of a session unless `claude_reads_notes` is on: a hook before each Read
stops a page at the line before the heading and refuses `verification.md` and `.watchdog/`, Write
and Edit are refused on `queries/` and `wiki/` pages (`save_page` writes them), and `search` and
`find_text` cut the section from what they return.

**Session boundaries (D245, D299, D304).** An app session takes its rules from the app, not from
the vault: `build_options` passes `vault.session_settings()` on the command line (Claude Code ranks
it above the vault's `.claude/settings.json`), with every command hook off (`disableAllHooks`), no
project MCP server (`strict_mcp_config`, `enableAllProjectMcpServers: false`), edits pre-approved
only for the session's own pages (`queries/`, `wiki/`, `briefings/`, `context.md`;
`vault.SESSION_WRITABLE`), `~/.watchdog` denied and reads confined to the
vault. `setting_sources=["project"]` stays only so the vault's `CLAUDE.md` and `/watchdog-*`
commands load. The built-in tools are an allowlist (`chat.SESSION_TOOLS`: Read, Glob, Write,
Edit, NotebookEdit, WebFetch, WebSearch, TodoWrite, Skill) behind a denylist of everything that
runs a command, starts agents, schedules prompts, runs workflows or changes folder
(`DISALLOWED_TOOLS`); `permission_mode` is `default`, so a call not pre-approved reaches the app's
permission card, never Claude Code's own judge. What it needs from Watchdog is a tool of the
in-process MCP server `watchdog` (`watchdog/session_tools.py`): `search` (filters by document, type
and date; an `exact` lane run only for short or quoted wording; a result trimmed to fit one reply,
D414), `find_text` (the lines of the vault's pages holding a word, in place of Grep, D513), `facts`, `read_page`, `view_page` (one page of the original as an image, drawn by `watchdog/page_image.py`
in a subprocess, D416; `read_page` points to it with `view` on a page whose text lost something,
`session_lookup.pages_to_view`, D491) and `show_excerpt` (the look-ups in `watchdog/session_lookup.py`; the
excerpt is checked against the page's stored text and drawn by the app from the original, D415),
which say what a reply leaves out and where to go on: `next_start` for more matching facts or the
rest of a page too long for one reply, `facts_more` for facts not listed (D462),
`find_entities` and `find_documents`, which list the records by name, type, relationship or date a
part at a time so no command reads the registry files (D464; `find_documents` also by a briefing's batch or the day added, with summaries, D507), `check_vault` (the integrity check of
`watchdog/health.py`, D463),
`leads`, `connections` (shared addresses, people in several organizations and organizations alike, counted by `pipeline/connections.py`, D510), `record_advice` (a record skill's two sections written for people, also shown on a document's Summary tab), `check_citations`, `research_seen` and `read_background` (a `context/` file converted by
pre-processing in a subprocess, page by page with its OCR'd pages named, D353) read and are
pre-approved; so is `save_page`, which writes only `queries/` and `wiki/` pages (a `title`
required, the reporter's Notes kept under the page-notes lock, citations checked, D415), as Write
and Edit there are, and `research_queue`, which only adds to the web-research worklist (D460); `timeline`, `write_entity`, `watchlist_add` and
`contradiction_add` write and ask the reporter every time; `wayback_archive` writes nothing but
submits a page to the Wayback Machine with the archive.org keys, which stay in the backend (D341),
and asks too (D345); `fetch_data` writes nothing either, returns a public address's response as sent
(through the research fetcher's public-host and redirect checks, in parts, a 429 or 503 retried) for
querying open-data APIs that WebFetch would summarize, and asks under the web rules of §14 (D434, D509). Each tool set is bound to the session's
vault and takes no folder, project or outside file; the writers call the library function under
the registry lock, refuse a vault without folder access, refuse a line break in any value written
into a line of Markdown (`pipeline/inline_text`), and record a version (`{"kind": "session", "tool":
…}`); a tool's failure, `SystemExit` included, is an error result, and the chat loop outlives any
task's exception. The hooks are Python callbacks registered in `gui/chat.py`: the page-notes pair
below, the edit guard (a file tool may change only `SESSION_WRITABLE`, symlinks resolved, and only
with folder access, and Write never replaces an existing `briefings/` page, D460), and a UserPromptSubmit note of documents still waiting. "Always allow" covers a
tool within one scope (a folder, a web site, an entity, one command), never the whole tool. The
vault's own `.claude/settings.json` carries the same rules without hooks, for Claude Code opened on
the folder outside the app, which gets the instructions and rules but no tools and no hooks; the
`refresh-claude-setup` operation rewrites it with the commands and `CLAUDE.md`, and the app runs
the same refresh (`vault.refresh_claude_setup`, writing only what differs) before a conversation
starts or resumes, where Watchdog has folder access (D354). The limit of all
this: the Anthropic key still reaches the Claude Code process as `ANTHROPIC_API_KEY` in API-key mode,
and nothing the session can start runs a command, so nothing else sees it.

**Leaving a conversation (D501).** A turn never depends on the screen: `chat.leave` marks a session
unwatched and its turn goes on; once idle and unwatched for `IDLE_CLOSE_S` (10 minutes) it closes,
and `chat.get` on an open one watches it again and returns the answer so far and the cards waiting.
Closing one mid-turn interrupts it first, so its cost is reported and recorded. The renderer keeps
every working conversation in `lib/chats.ts`, whichever screen is open, for the sidebar's marks and
the toasts; quitting asks first (`chat.working`, `quitGuard.ts`).

**Saved pages (D508).** `saved_pages.py` lists `queries/` and `wiki/` for the primer and for
Reports, with `newer`: how many documents naming a page's subjects were added since it was written.
Each search calls `refresh_index`, which compares the pages' times and sizes with
`.fulltext/saved-pages.json` and indexes only what changed, so an edit made in Obsidian is found and
older investigations need no migration.

**Session primer (D285).** The app appends `primer.session_text(vault)` (`build`, never
raising) to a session's system prompt when it connects, at the start and on every resume (D299);
the system prompt survives compaction. It holds the questions
in `context.md`, counts and verification progress, the most-mentioned entities with note links,
open contradictions, leads, document requests, possible same entities and disputed facts (with
citation links), the last three briefings with their status lines, and how to cite. It is read from
the registry, the ledger, the merge log and the requests ledger with no model call, built fresh for
every session, and budgeted (`BUDGET_CHARS`, 6,400 characters; lists shrink from five items to
none until it fits). It never fails a session's start, and is not rebuilt after a compaction. It points to `story.md` when
there is one. The app shows it, verbatim, as "What Claude is given" on the story's page in Reports
(`vault.sessionPrimer`).

**Saved-page notes (D296).** The reporter's `## Notes` on a page in `queries/` or `wiki/` is guarded
by `pipeline/page_notes.py` under `.notes-lock`: the app's `vault.saveNotes` writes it with a
compare-and-swap, and the app session's PreToolUse/PostToolUse callbacks (matcher
`Write|Edit|MultiEdit`, `page_notes.run_hook`, D299) snapshot the Notes before a session's file edit
and put back the newer of that snapshot and the app's last save if the edit changed them.

**Version history (D286).** `pipeline/history.py` versions every tracked file: Markdown outside
`morgue/`, `incoming/`, `context/` and hidden folders, plus `entities`, `documents`, `merges`,
`verification`, `resolutions`, `requests`, `relationships` and `hidden` `.json`. Blobs are content-addressed and compressed;
`log.jsonl` (`schema_version` per line) is the source of truth, appended to by every snapshot and
rewritten only by `history.remove` (D288); `index.json` (per path its versions, removal gaps and
last-seen size and mtime, per version its cause and log offset) is rebuilt from it when missing or
behind; `size.json` caches the objects' total for the projects list. Each write point wraps itself in
`history.recording(vault, cause, scope)` under its own lock: finalize (one version per run, the
documents as cause), `merge_entities.run`, `merge_undo.undo`, `entity_notes.rebuild`,
`verification.mark`, the app's `saveNotes`/`writeFile`/Review resolutions, each Ask Claude turn and
each write by a session tool,
and restores. Entering records changes made since the last version (cause `found`); recordings
nest, so a merge inside a run is part of the run's version. While a run holds the vault, a small
edit records only its own files. Restore writes a page back whole, an entity or document note's
Notes section only, and nothing else (generated files and registries are view-only). Removing a
version (D288) rewrites the log without that file's entry (or a whole version's, minus files it
left as they are now) atomically under the store lock, records on the file's next remaining entry
how many versions were removed before it (`gaps`) and nothing else, then deletes every blob no
line names; a file's newest entry is never removed. App-only (I10).

**Merging entities (D54).** The `merge-entities` operation (`keep`, `merge`) unions the losing entity onto
the survivor, remaps every registry and timeline reference, writes a redirect stub, and snapshots
what it changes. The merged id's facts reach the survivor through the merge log (§7), so the log is
written before the registry, put back if the registry can't be written, and the stub, which replaces
the merged note, comes last (D451). It keeps one
`synthesis`, marked `stale: merge`, and suggests `/watchdog-entity` when both had one. Review's **Merge ticked** runs
`merge-entity-pairs`, which calls the same merge once per pair, keeps going past a failed pair and
reports each outcome; a pair whose record an earlier pair merged away is followed to its survivor
(D328). Its **Merge all N records named …** runs `merge-entity-group`: `merge_log.same_name_groups`
joins open pairs whose records share a type and `identity.name_key`, offers a group of three or
more, keeps the record in most documents (then the longer name), and leaves out any record marked
"Not the same" as one already in it; the operation reads those marks again and merges the rest
through `merge-entity-pairs` (D402).

**The merge log (D279).** `registry/merges.json` (`schema_version` 1) records every merge — keep
and merged records, tier, `decided_by` (`rule`, `model` with its id, or `reporter` with the
`reporter_name`), rule, reason, evidence per occurrence (documents, D271 fact ids, matching
identifier, shared attributes), run id and timestamps — and every "possible same" candidate
(`same:<hash>` ids; "Not the same" is a resolution), plus `carry`, the records whose
possible-duplicate comparisons the last run could not finish (D325). A recurring decision adds an
occurrence, not an entry. It is written only in the finalize commit (`RegistryBatch.flush`, before the registries,
idempotently) or by `merge_entities.run`, under the registry lock, and regenerates `merges.md`. Each
entry's `undo` keeps the merged record's extracted id, documents and fact ids, its registry
snapshot and the backup path; the staged extraction keeps each moved entity's `extracted_id` and
each fact's `extracted_entities`. Since D500, `events` keeps which timeline events
named the merged record. Since D280, `undo.version` 2 adds `changes`: per document, the
entity records, facts (with their tags then) and roles that carried the merged id just before the
fold (`merge_log.carried_items`); a recurring decision accumulates them. A same-document section
fold (`merge.py`, D282) is logged with rule `same-document-section` and `undo.available: false`.

**Relationship wordings (D291).** `pipeline/relationships.py`. A document's roles are never
rewritten. `View` gathers every stated relationship (registry forward roles, which cover documents
with no stored extraction, plus every committed extraction's roles, so a relationship stated in four
documents counts four) and groups them per ordered pair by key (`normalize`: case, spacing,
punctuation, `&`, articles, a leading "is"/"are", a plain plural; never a different word) and by the
active groups of `registry/relationships.json` (`schema_version` 1: `groups` with `from`, `to`,
`keys`, `canonical` — always one of the member wordings — `decided_by`, `model`, `reason`, `run`,
`status` active/superseded/split; `evaluated`, per ordered pair, the keys already put to the model).
Ids follow the merge log. The graph (`vault.graph`: one edge per unordered pair listing every
row), entity notes, the entity page and the `export` operation (canonical type plus `wording`) read it.
Groups come from earlier versions, whose finalizer proposed them after each run; no step adds one now (D520), so wordings that differ by a
word are listed apart, and `evaluated` is no longer read. `split` (the app's **Show wordings
separately**, `vault.relationshipSplit`) marks a group `split`, recorded as a history version.

**Undo merge (D281).** `pipeline/merge_undo.py` (the app's job `jobs.undoMerge`) re-tags the
recorded items to the split record (the merged id when free), marks the entry `undone`, rebuilds
both registry entries' documents, aliases, roles and timeline events from the extractions,
re-points and restores third records' roles, retags timeline NDJSON from the facts, marks the pair
"Not the same", and renders the notes. Contradictions, the journalist's Notes and the AI summary
stay with the survivor. `merge_undo.check` refuses, with a reason, section folds,
undone entries, a survivor merged away later, a merged id now taken, or a reprocessed document.

**Background documents (D488).** `pipeline/background.py`; the `mark-background` action
(`ops/documents.py`) writes `registry/background.json` (per sha256 `at`, `by`) under the registry
lock, as one history version. An item every one of whose documents is on the list
(`rests_on_background`) is left out of `leads.find_leads`, `merge_log.open_candidates`,
`review.duplicates`, `requests.review_requests` and Verification's Worth checking, and so of the
Overview counts, Start here, `requests.md` and `merges.md`; `include_background`
brings them back in Review. Watchlist alerts are never set aside, nor is an item whose documents
cannot all be told. Model inputs, Search and every other view ignore the list
(`requests.open_requests`, which the request passes read, is unfiltered).

**Removed entities (D326).** `pipeline/hidden.py`; the `hide-entities` and `unhide-entities`
actions (`ops/entities.py`) write `registry/hidden.json` (`schema_version` 1: per id `at`, `by`,
and the `name` and `type` it had) under the registry lock, as one history version, and nothing
else (I17). Keyed on the id, so a record processing recreates, or one the identity code folds into a
listed survivor, stays hidden. Read-side filters leave a listed id out: `vaultio.visible_entities`
(the Entities list, the Overview's entity total and top entities, the command palette),
`vault.graph` (nodes and every edge touching one), `leads.find_leads` (its own leads, and
unprofiled targets only it names), `merge_log.open_candidates` ("possible same" pairs, Review's
merges and `merges.md`) and the app's Search (entity-note hits; passages and document notes stay).
Every model input (synthesis, briefing, reconcile, the re-check), the entity's own note and page,
other entities' notes and relationships, and exports ignore the list; an Ask Claude session's
leads tool reads `leads.scan`, so it lists what Review lists.
A merge (`merge_entities.run`) keeps the survivor's own state; a listed loser's record moves to the
log entry's `undo.hidden`, and `merge_undo` lists the split record again.

---

## 13. Models, backends and skills

- **Stages.** `classifier_model` (haiku), `extractor_model` (haiku, D315), `finalizer_model` (haiku) —
  the finalizer split into a writing override (synthesis, briefing) and a housekeeping override
  (every other finishing call), `ops.ingest.FINALIZER_GROUPS` (D339, superseding D137's four).
  Efforts: `classifier_effort` (low), `extractor_effort` (high, D140, D315), `finalizer_effort` (unset:
  no effort is sent), `verifier_effort` (low); the classifier and extractor defaults apply only where
  the model supports them. Defaults are in `watchdog/defaults.py`; per-run options override. Haiku 5.5
  at `high` is the extractor default (D315), superseding GPT-5.6 Luna as the documented
  recommendation (D221, D222).
- **Effort and thinking (D36, D161, D206, D310).** A requested effort is checked against the
  catalogue's per-model `effort_levels` and mapped to each provider's control, always sent as
  asked (no level is treated as a model's default); an unsupported level fails loudly. Models
  flagged `thinking: true` get Anthropic's `thinking` parameter explicitly (none today).
- **Backends.** `claude-agent-sdk` (the only subscription path; tools disabled, D145),
  `claude-api` (streaming Messages with structured output), and the OpenAI-compatible `openai`,
  `deepseek`, `gemini`, `local` and `openrouter`, registered in one `_BACKEND_META` table. Gemini
  and OpenAI get wire-enforced JSON schemas (OpenAI's derived to strict form, D151), and a Claude
  request sends the same every-property-required form (D400), its nulls dropped from the answer
  before validation; the others get
  JSON mode plus the schema in the prompt (D98). `local`/`openrouter` take a configured base URL;
  `local` takes an optional `local_context_window` (D139). A failed call retries on the same model
  and effort (I4). Auth and billing failures raise `ProviderAuthError` (D242).
- **Catalogue (D142, D217, D249, D250, D310, D442).** `model_catalog.yaml` single-sources ids, pricing
  (including time-of-day, optionally weekday-only, `price_periods`), context windows, output caps,
  tokenizer ratios and capability flags. It holds each provider's newest models at about
  the level of Claude's Haiku and Sonnet, nothing larger: a superseded or retired model is removed,
  and a saved setting naming it reads as its replacement (`defaults.REPLACED_MODELS`, D442). A price that changes on a calendar date is changed by hand on the day.
- **Cost (D217, D366).** Providers return token counts, not prices, so `model_client` prices every
  call: `_api_cost`/`_batch_cost` (Claude) and `_openai_cost`/`_openai_batch_cost` (every other
  provider) measure the prompt by the provider's own definition and take the rate card
  `model_catalog.rate_card` selects — a model with a `long_context` card bills the whole request at
  it once the prompt is over `long_context_threshold` — then apply `price_multiplier`. The call's
  `cost_usd` is stored with its usage record and read, never re-priced, by Usage and the spending
  limit; the one exception is the D366 migration that repriced calls recorded before the card was
  modelled, keeping the original as `cost_usd_recorded`.
- **Batch backends (D52, D144, D169).** `claude-batch` and `openai-batch` submit the whole queue to
  the provider's Batch API at half price; `dig` submits and exits, and a later `dig` collects
  (`batch-pending.json`, one batch per vault). A pending batch is checked by every run, whatever
  extraction model is chosen now, with its own provider's key, and its documents are held back from
  the run until it is collected or too old to collect (D447). Each document resolves its own skill first.
  Sectioned documents fall back to the provider's live backend.
- **Setup (D95, D235).** How Claude Code signs in and which provider handles ingestion are asked
  separately.
- **Claude billing (D318).** `credentials.json`'s `mode` (subscription or api-key) is how the
  processing steps reach Claude; `session_mode`, when set, is how the app's sessions do (Ask Claude,
  Research, setting the context), else they follow `mode`. `auth.resolve_auth(..., session=True)`
  reads it, and `chat.session_auth_env` passes the result to each session.
  A subscription call is checked against what Claude Code reports (D406, I20): its credential
  source (`apiKeySource`, recorded as `key_source`), its sign-in (`claude auth status --json`'s
  `authMethod`, recorded as `auth_method`, through `auth.subscription_check`), extra usage, and the
  environment (`auth.subscription_env_conflict`).
- **Keys (D290).** `~/.watchdog/credentials.json` (0600, written atomically) holds per provider
  `{default, items: [{id, label, key}]}`, each `key` an encrypted blob from the app's main process
  where the computer has secure storage (D295, D301). `auth.resolve_key(provider, vault)` is the one resolver: the investigation's choice (by id, then by name, so a shared folder finds the same-named key
  on another computer), else the environment variable (which no longer outranks a choice, D408), else the default. A choice that resolves to nothing raises `KeyChoiceError`
  (I16). A run process scopes every lookup to its vault (`auth.use_investigation`, set by
  `_begin_usage_run`), so `model_client`, the batch path and `recheck` need no vault argument;
  `dig`/`bark`/`add` and the re-check check up front (`auth.check_run_keys`); the app's Ask Claude
  and Research sessions pass the resolved Anthropic key as `ANTHROPIC_API_KEY` in API-key mode.
  Each usage record names the paying key by label (`key_label`, from the key actually sent, never
  the key), in the vault's usage files and `telemetry.db`.
- **Record skills (D21).** Global: the package's `skills/records/` plus `~/.watchdog/skills/records/`
  (user skills override by name). Read directly, never copied into a vault.
- **Claude Code commands.** `/watchdog-query`, `-surface`, `-request`, `-entity`, `-context`, copied into each vault by `projects-new`, `refresh-claude-setup` and
  before every conversation (`vault.install_commands`, which also removes a `watchdog-*` command no
  longer shipped, D354; one of the three retired in D509, typed or in an older chat, runs as a query). `/watchdog-query` can call the
  `search` tool as a semantic lane (D44, D299).

**Data sent per call.** Chew makes none of these calls. A stage on the `local` backend sends the
same content to the user's own model server; every other backend sends it to that provider.

| Call | Runs | Sent | Withheld |
|---|---|---|---|
| classify | once per document, unless a skill is pinned | first `classify_pages` pages, skill index, sidecar | the rest of the document; vault data |
| extract | once per document, or per section | page/section text, skill, brief, sidecar, known document types, file metadata | all vault entity state (D118) |
| verify | once per document or section, when enabled | the extraction prompt plus its facts | vault data |
| digest | once per sectioned document | filename, title, type, page count, merged facts, skill, brief, sidecar | raw text |
| reconcile | once per run (chunked when large), plus up to two rounds for large same-name groups | candidate pairs; same-name groups of at most 30 members; each recurring entity's attributed claims and roles | raw text |
| entity-synthesis | per 25 of the entities chosen for a summary, and on request for one | each entity's facts with short citation refs, warnings and marks (not its earlier prose, D280) | timeline, relationships, contradictions |
| fact-tags | when a staged fact carries a tag its document does not define, after post-flight's near-miss step (≤40 per call) | the tag, up to three facts carrying it, the document's entities (the ≤60 nearest each of its tags, listed once per document, D359): ids, names, types, aliases | other documents; raw text; everything else |
| role-targets | when a staged relationship names a target id no entity has and code found no exact match (≤40 per call) | the id, the naming entities and wordings, the document's entities (the ≤60 nearest each of its targets, listed once per document, D359) and up to 8 similarly named registry entities: ids, names, types, aliases | facts; raw text; everything else |
| date-resolve | when staged facts carry a date code could not settle (≤80 per call) | the printed date, the fact's text, the document's date, the two readings of an ambiguous one | everything else |
| timeline-dedup | per ~100 events that share a date and a name or figure, many dates to a call (D521) | dates, event text and page | events with nothing in common; entity histories |
| timeline-precision | per month mixing precisions | that month's events | other months |
| request-dedup | when a run adds a request (≤200 per call) | open request type, wording, likely source | everything else |
| request-sources | when an open request's likely source was never compared (≤150 per call) | each source's name as Review groups it, up to three wordings, its number of requests | the requests' text; everything else |
| review-worth | when Review holds an item never judged, or changed since (≤60 per call) | brief, titles on the list, each item's own words, the documents it comes from by title, type and date, and up to four similar held documents' titles | raw text; everything else |
| review-shortlist | when proposals and the list together pass 12 (≤80 per call) | brief, titles on the list, each proposal's title and reason | everything else |
| briefing | once per run | brief, per-document rows (summary, citable fact lines), up to 80 earlier facts about the same entities, the last two briefings' headlines and gaps, earlier documents' titles, alerts, contradictions with both claims, scratchpads or group notes | raw text; full notes; earlier prose |
| briefing-group | per group of related documents, when a batch is too large for one briefing call | brief, those documents' rows with every fact and reading notes | the other groups |
| story | once per run after the first, and on request | brief, up to 80,000 characters of chosen facts by document, other documents' titles, up to 15 open items, the last version's headings and open questions | the last version's text; briefings; summaries |
| gap-check | once per briefing or story that calls something missing or proposes a step | each such statement and up to five pages' passages of 700 characters found by search | everything else |

---

## 14. Web sources

**Code:** `gui/web_access.py`, `pipeline/research.py`, `pipeline/capture.py`, `ops/research.py`.
**Skill:** `skills/watchdog-query.md`, "Going beyond the vault".

Any Ask Claude conversation can look on the web (D509). It keeps web findings apart in its answer and
offers the sources it relied on with the session tool `research_queue`, which adds them to
`.watchdog/research/queue.tsv`. The strip above the conversation (`WebSources.tsx`) downloads the
ones the reporter keeps into `incoming/` (the `research-fetch` operation); adding them remains the
journalist's step (I5).

- **When it asks (D509).** `web_access` sorts every WebSearch, WebFetch and `fetch_data` call. One
  yes covers searching, and opening an address the conversation was given: typed by the reporter or
  returned by a search. An address Claude composed asks once per site, since its text can carry a
  detail out. A no stands until the reporter's next message. Nothing on the web is pre-approved.

- **The skill curates; Python fetches.** `research.py` validates each URL before connecting
  (http/https, no private or loopback addresses, re-checked on every redirect), caps the body at
  20 MiB, sanitizes HTML, and writes the file with a `.yml` sidecar carrying provenance
  (`retrieved_by`, `source_type`, `relevance`).
- **Rendered capture (D61).** With the optional `[web]` extra, HTML is rendered in headless
  Chromium with the same address check on every subresource, then saved as one self-contained file
  with scripts stripped, assets inlined and a `default-src 'none'` CSP. Without it, the plain fetch
  is sanitized with `nh3`, image addresses included. Sites see an ordinary browser, or Watchdog's
  name with `identify_downloads` (`research.user_agent`, D512).
- **Durability.** The worklist survives a crashed session; processing runs warn when URLs are
  queued but not downloaded, and `research-fetch` finishes the download. Failed rows are
  retained. The worklist is shared by every session, so no session writes the file: `research_queue`,
  the download and the reporter's Remove each change only their own rows, under one lock (D460).
  The session tool `research_seen` returns captured and queued URLs so a recurring investigation doesn't
  re-fetch them.
- **Wayback (optional).** With `wayback_save` and keys set, each source is also submitted to Save
  Page Now; failures never block a download. The two keys are secret settings (D341): stored in
  `credentials.json`'s `secrets`, encrypted like an API key, and handed only to the `research-fetch`
  and `fetch-links` jobs, which make no model call and so get no provider's key.
- **`fetch-links`** downloads a given list of links through the same path, without a session.
- A long look saves its findings as a page in `queries/` (`save_page`), never `context.md`. Memos the
  separate Web research screen wrote stay in `briefings/research-*.md`, and Reports still lists them.

See D45–D48, D509.

---

## 14.5. Desktop app

**Code:** `gui/` (Electron main, preload, React renderer), `watchdog/gui/` (server, `api/*.py`,
`jobs.py`, `chat.py`, `demo.py`), `watchdog/ops/`, `watchdog/worker.py`, `watchdog/progress.py`. **Contract:** `gui/API.md`.

- **One program, one front end (D265, D300).** The app starts `python -m watchdog.gui.server` and speaks
  line-delimited JSON-RPC over its stdio. Reads run in-process; `sys.stdout` is pointed at stderr so
  a library `print()` can't corrupt the protocol.
- **Mutations are operations run by a worker (D298).** Every change the app makes is a registered
  operation (`watchdog/ops/`): a library function whose keyword parameters, with their types, are
  its schema (`jobs.ops`), taking a `Reporter` for its log lines, warnings and progress events. `jobs.start` (long runs: `add`, `chew`, `dig`, `bark`, `reindex`,
  `merge-entities`…) and `action.run` (quick ones: `projects-rename`, `requeue`…) check the
  parameters, then run `python -m watchdog.worker` in the vault with `{op, params}` on stdin
  (and the keys, for the operations that call a model, D295, or archive to the Wayback Machine, D341), `NO_COLOR=1` (for third-party
  libraries) and `WATCHDOG_PROGRESS=1`. The worker's `Reporter` writes log lines and
  `progress` events (chew files, per-document extraction states, finalize stages, and before
  the first of those the `plan` of post-processing's stages, `orchestrate.POST_STAGES`, D413), which the
  server turns into `job.progress` events, then the operation's result. A finished job, output
  included, is saved to `~/.watchdog/jobs/<id>.json` (0600, the newest 50) and read back on the
  next start (D360). An operation never asks a
  question: the app asks before it starts and passes the answer as a parameter. Stop is SIGINT to the worker. The few in-process writes go
  through library functions (`resolutions`, `settings.coerce` and `config.save`, auth state, a note's
  `## Notes` body), plus the app-only version history (D286).
- **Several investigations at once (D422).** Each investigation has its own Add documents flow
  (`AddDialog` mounts one `AddFlow` per investigation it has opened, keyed by folder); the open
  investigation's is shown, the others keep running and raise a toast and a system notification
  when they reach the gate. Tracks for the corner cards are kept per investigation
  (`addTracks`), and cards, Activity, the investigations list and the switcher name or mark the
  investigation a job runs in. Quitting with any job running asks first (`main/quitGuard.ts`)
  and sends each one Stop, waiting up to 15 seconds, before the backend is stopped. What runs
  share on the computer is §3's and §4's slots (D420, D421).
- **The public-records gate** runs in the app after chew and before the model call, from
  `ingest.preflight` (count, models, `auto_approve` verdict, the warning text), then `add` with
  `skip_warning`; without it the operation declines the gate and sends nothing.
- **Claude sessions** (`chat.*`) use the Claude Agent SDK with `cwd` set to the vault, the project
  source loaded for the vault's `CLAUDE.md` and `/watchdog-*` commands, and the app's own settings
  above it (Session boundaries, D304); transcripts are kept under `~/.watchdog/gui/chats/` (owner-only; Claude Code keeps its own copy, which goes when the chat is deleted, D511). Each
  session gets the in-process MCP server `watchdog` (`create_sdk_mcp_server`, its read-only tools
  pre-approved through `allowed_tools`, the writers asked), the primer in its system prompt, its
  hooks as Python callbacks, an allowlist of built-in tools and no shell (D299, D304). A tool runs
  in the backend's thread pool (`asyncio.to_thread`), with the backend's folder-access hook.
- **The window (D417).** The renderer runs sandboxed, with context isolation and no Node
  integration; its only reach outside the page is the preload's bridge, `window.watchdog`
  (`gui/src/preload/index.ts`), which must stay one CommonJS file requiring nothing but `electron`.
- **Files.** The renderer reads vault files only through `wdfile://`, which the main process limits
  to registered vault folders, and which answers byte-range requests (206) so a recording can
  seek. Thumbnails are cached in the app's user-data folder. A recording opens in a player above
  its transcript; its citations read as time ranges (D273).
  Each comes with a policy under which a saved page loads nothing from the internet, and the
  window's own session has no route out (`main/protocol.ts`, D512).
  `shell.openPath` opens only folders and document kinds Watchdog reads, inside an allowed folder,
  and shows anything else in its folder (`openable.ts`, D515).
- **Engine (D267).** The app installs its own Python: a bundled `uv` creates a Python 3.12
  environment under the app's user-data folder (`engine/`) and installs the bundled wheel of the
  same version, then downloads the local models (`gui/src/main/engine.ts`,
  `watchdog/gui/engine_setup.py`). It installs in two phases (D272): phase 1 (Python, the wheel,
  the light libraries from `engine_setup core-requirements`) is what first-run setup waits for;
  phase 2 (the rest of the libraries, then the models) runs in the background and
  resumes at launch. The libraries come from the version list the installer carries for its
  platform (`gui/engine-versions/`, exact versions with hashes, `--require-hashes`, D505), copied to
  `requirements.lock`; a platform without one (macOS 13 on Apple silicon) resolves its own with `uv
  pip compile`. A release whose list differs updates the libraries with the wheel. The model step
  loads each library as well as fetching its files, and reports one that is there but won't load as
  `broken`. The search reranker comes last, and nothing waits for it:
  once the other steps have run (`Engine.reading`) documents can be added, and search keeps its fused
  order (`WATCHDOG_RANKING_PENDING`). Until then the sidecar runs with `WATCHDOG_ENGINE_PENDING=1` and
  `jobs.start`/`action.run` refuse document-adding operations (`engine_not_ready`);
  `engine.setReady` lifts it without a restart (an operation's `engine` flag, `add` or `index`, says
  which are refused). `engine.json` is versioned (`schema`, finished
  `phases`); an unreadable or foreign record rebuilds the environment. `WATCHDOG_PYTHON` or a user's choice overrides it; in
  development the repository's source goes first on `PYTHONPATH`. The app starts Python only
  through module entry points: `python -m watchdog.gui.server` (the sidecar), `python -m
  watchdog.worker` (each operation, D298) and `python -m watchdog.gui.engine_setup`; there is no
  console script (D300). The transcription
  model is an on-demand step (`engine_setup.ON_DEMAND`): never in the first-run download, fetched by
  the first recording or by `setup.downloadModel`, the `download-model` operation as a job (D273).
- **Folder access (D268).** `~/.watchdog/access.json` lists the folders the user has allowed;
  only the main process writes it (`gui/src/main/access.ts`). The backend runs with
  `WATCHDOG_ENFORCE_ACCESS=1`, under which `watchdog/access.py`'s audit hook refuses writes outside
  allowed folders and Watchdog's own exempt locations (plus one file of Obsidian's, its vault list,
  D483), in the sidecar and every worker; the
  sidecar answers `not_granted` for a vault outside the list, and app-run Claude sessions are denied
  edits outside their own pages. They have no shell and run no hook or MCP server from the vault,
  so no command of theirs runs outside these checks (D299, D304; D274's sandbox and shell
  allow-list are gone).
- **API keys (D295).** `~/.watchdog/credentials.json` keeps its structure (providers, key ids,
  names, the default) in the clear and each secret as `{"enc": "safeStorage:v1", "data", "masked"}`,
  encrypted by the main process with Electron `safeStorage` (Keychain, DPAPI, a Linux keyring;
  Linux `basic_text` counts as none, and keys then stay plaintext in the 0600 file, with a warning in
  Settings). Python never decrypts. When a backend starts, before the window can reach it, the main
  process (`gui/src/main/secrets.ts`, `keystore.ts`) sends the decrypted keys with `secrets.provide` on the backend's stdin; the backend keeps them in memory
  (`watchdog/keystore.py`) and hands each job only the key its vault resolves to for each provider
  the job's models use (`jobs.run_providers_for`, from the run's own `resolve_plan`; every provider
  when the plan can't be resolved), as one JSON line on the job's stdin (`WATCHDOG_SECRETS=stdin`), never in an environment variable or argv.
  A pasted key is sealed by the main process (`key_enc`) before the backend stores it; the window
  can't call `secrets.provide`. A process without the key it needs (a key that failed to decrypt, or
  one the app never handed it) raises `KeyLockedError`, a `KeyChoiceError`, so it stops before any call;
  environment variables still override every stored key.
- **Key limits (D347).** Every call a stored key pays for appends `{key: "<provider>:<id>", ts, usd}`
  to `~/.watchdog/key_spend.jsonl` (`watchdog/key_spend.py`), independent of telemetry; a key's limit
  (`config.json` `key_limits`) counts from when it was set or reset. `ops.ingest` refuses to start a run
  on a key over its limit, `orchestrate._key_limit_stop` stops one at the spending checkpoints, and a
  chat refuses a question; the per-investigation limit (D324) applies too.
- **Which key pays (D290, D348).** Per provider, not per step: the investigation's chosen key, else
  the provider's default (`auth.resolve_key`). App sessions on an API key prefer their own Anthropic
  key (`credentials.json` `session_key`, `auth.session_key_id`) over the default; an investigation's
  choice still wins.
- **Find in a document (D289).** Every viewer has a visible find box; one matcher
  (`lib/findText.ts`: case, accents, quote style, dashes and white space ignored, matches mapped
  back to the original characters) serves it and the Text tab. A scanned page with saved positions
  gets an invisible, selectable layer from them (`OcrLayer`, fetched a few pages at a time through
  `vault.textPositions`) in place of pdf.js's; a page with neither a text layer nor positions is
  searched in its extracted text and reported, not highlighted.
- **Version history (D286).** Entity, document, briefing and page views have a History panel
  (`history.file`, `history.diff`, `history.restore`, `history.remove`), Activity has the
  investigation's versions (`history.versions`, `history.remove` of a whole version), Settings →
  Version history shows the store's size and clears it (`history.clear`), and each project card
  its size (`stats.history_bytes`, D288). These call `pipeline/history` in-process.
- **Re-check contradictions (D287).** An entity page's Re-check and Maintenance's whole-investigation
  card call `contradictions.estimate`, then `jobs.recheckContradictions`, which runs the
  `recheck-contradictions` operation as a job (engine-gated, refused while a run holds the vault).
- **Notes (D288).** Entity notes, document notes and saved pages (`queries/`, `wiki/`) share one
  editor (`NotesEditor`, `lib/notesSaver.ts`) that writes only the `## Notes` section through
  `vault.saveNotes`; saves outlive the screen, retry while the commit pass holds the registry lock
  and keep a draft on failure, and quitting closes the window first so an outstanding save reaches
  the backend.
- **Sample investigation and tour (D303).** The `sample-create` operation (`ops/sample.py`) builds
  the fictional Port Calder investigation (`gui/demo.py`, the same story the tests and screenshots
  use) into the investigations folder with the real pipeline and a canned model: no model call,
  key or network. In sample mode the canned model records each call as model and backend `sample`
  at $0, telemetry is off for the build, the settings and access files are left alone, and the
  list entry carries `sample: true` and the folder `.watchdog/sample.json`; a rebuild deletes only
  a folder with that marker. The marker lists every file with a prepared answer by content hash
  (D307): in a folder carrying it, `add`/`dig`/`bark`/`recheck-contradictions` run inside
  `ops.sample.answers` (the canned model in place of `model_client.acomplete_json`, $0, no auth,
  keys or acknowledgement), pre-processing reads the waiting files from their kept text, a queued
  file without an answer is refused before any call, and only an Ask Claude session opens: the
  reporter's own question goes to Claude (D426); setting the context is refused. `sample.tour`
  reads the sample's registries for what each tour step opens. The tour itself is renderer-only (`gui/src/renderer/src/tour/`): steps are a route plus a
  CSS selector to ring, kept in local storage per viewer; it adds no pipeline behaviour.
- **Release and updates (D269, D297, D316).** `electron-builder.config.cjs` and `app-release.yml`
  build signed (when configured) installers from a `v<semver>` tag; `gui/src/main/updater.ts` offers
  updates through a generic feed baked into the build: the repository's latest release for a stable
  build, the rolling `app-beta` pre-release for a beta (D316). See `gui/DISTRIBUTION.md`.

---

## 15. Invariants

The governing rules. Changing one needs a new numbered decision that supersedes it. Mechanically
checkable parts are guarded by named tests in `tests/test_invariants.py`; prompt-relied parts are
noted as such.

- **I1 — Deterministic code writes; the model only reasons.** Anything derivable in Python
  (identity, provenance, slugs, role targets, timeline fan-out) is stamped in code, and the model
  is not asked to restate as prose what it emitted structurally. Exception: `document.summary`, a
  bounded digest grounded in `key_facts` — a prompt instruction, not a checked postcondition.
  A document's own wording is never rewritten: a date the model settles
  keeps its printed wording and is marked inferred (D330).
  *History: D2, D18, D24–D26, D29–D31, D33, D34, D75, D77, D78, D170, D270, D291, D330.*
- **I2 — Local-first preprocessing.** Source documents never leave the machine during chew, and
  chew costs no API tokens. This bounds source-document egress; web research is allowed (§14).
  *History: D1, D45.*
- **I3 — Skills and prompt templates are global package resources**, read directly and never
  copied per vault; prompt templates never appear in the classifier index. *History: D21, D28.*
- **I4 — Configured model and effort only; no automatic escalation.** A failed call retries on
  the same model at the same effort. Continuing a truncated response is not escalation. The
  verification pass's model is fixed to `extractor_model` (it reads that model's cache); its effort
  is configurable. *History: D20, D36, D104, D137, D172, D181, D221, D222.*
- **I5 — Research output re-enters through `incoming/`,** never as a direct vault write.
  *History: D45, D46.*
- **I6 — Anything parsed out of a source document is untrusted input.** XML goes through
  `defusedxml`, never the stdlib parsers; metadata is allowlisted and length-capped; a failing
  reader yields `{}`; document text in a note is defanged. A vault's session reaches only that
  vault: each session tool is bound to it and takes no folder, project or file outside it; a file
  tool may change only the session's own pages; a tool that changes the records asks the reporter;
  an app session has no shell and runs nothing a vault's own settings declare (hooks, MCP servers);
  its sessions are denied `~/.watchdog`; and the reporter's own notes reach it only when they allow
  that. *History: D78, D110, D154, D241, D257, D299, D304, D513.*
- **I7 — The vault mutates only at the finalize commit.** Extraction stages
  `.watchdog/extracted/<sha>.json` and touches no committed state. Every vault write happens in the
  serial, sha-sorted commit pass, after the pre-commit fold and merges — so a reconcile failure
  leaves the batch wholly uncommitted, and `dig` leaves the vault untouched by construction.
  Investigation sessions can't hand-edit pipeline-owned files (the edit hook allows only their own
  pages); they change pipeline state only through deterministic session tools that take the
  registry lock and ask the reporter. Outside a run, only a migration (I19) changes a committed
  extraction, under the processing lock, carrying the change into the records the commit derived.
  *History: D126–D129, D245, D258, D299, D304, D336.*
- **I8 — Transcribe source values as printed.** Dates, figures, file numbers and names are
  extracted as they appear, even when they look wrong; an inconsistency is noted in the fact, not
  corrected. A prompt instruction with no ground truth to check against. (Correcting a fact's
  `page` citation, D177, is not covered: a citation is checkable.) A printed date that code
  rewrites into ISO keeps its wording in `date_text`, and code never supplies a part the wording
  lacks (D329). *History: D167, D177, D329.*
- **I9 — Output is plain text.** An operation's output is lines of plain text, structured progress
  events and a result; nothing writes a terminal escape sequence, and warnings go to stderr.
  *History: D174, D300.* Guarded by `tests/test_invariants.py::test_I9_…`.
- **I10 — The app's mutations go through library operations.** Every vault mutation the desktop app
  makes is a registered operation (`watchdog/ops/`) run by the worker process, or, for a few small
  writes (resolutions, settings, keys, a note's Notes section, version history's restore, removal
  and clear, the investigation's billing key and spending limit, Review's last-opened time and the reporter's placing of its items (D492), the migration banner's dismissal (D336), an Ask Claude session's tools, D299), a library
  function called in-process; either way under folder access (D268), the operation's locks (D293)
  and I7's commit discipline. The app keeps the
  gates (the public-records acknowledgement, confirmations before irreversible operations) by asking
  before it starts an operation and passing the answer as a parameter; an operation never asks.
  The app is the only front end: there is no command line, and nothing imports `watchdog.cli` or
  `watchdog.cmd` (D300). *History: D265, D271, D286, D288, D298, D299, D300, D324, D327.* Guarded by
  `tests/test_app_wording.py`.
- **I11 — Under the app, Watchdog writes only where the user has allowed it.** With
  `WATCHDOG_ENFORCE_ACCESS=1`, file changes under the home folder or mounted volumes outside an
  allowed folder or an exempt location are refused, and only the app's main process ever writes
  the allowed list. Guarded by `tests/test_access.py` and `tests/test_gui_access.py`. *History:
  D268, D274, D299.*
- **I12 — Entity merges are tiered and recorded.** Two entity records are joined only on a
  high-confidence rule, a model judgement of a medium-confidence pair or same-name group (checked
  and applied by code, D325), or a reporter's merge; a
  person is never merged on a name alone, and initialled or partial names are never merged
  automatically. Every merge is written to `registry/merges.json` with who decided and the
  evidence, including a fold inside one document read in sections, and a pair the reporter marked
  "Not the same" (or whose merge was undone), or whose records carry two different numbers of one
  kind, is never merged automatically.
  *History: D127, D279, D281, D282, D325, D479.*
- **I13 — Entity notes are views of stored facts; model prose never replaces a fact.** An entity
  note's facts are rendered by code from the stored extractions on every write, and the note can be
  rebuilt from stored data with no model call. Model prose is stored separately (the registry's
  `synthesis`), shown under the note's Summary heading (no byline since D284), and is never an input to
  synthesis or to the contradiction check, which read facts. *History: D26, D118, D280, D284.* Guarded by
  `tests/test_invariants.py::test_I13_…` and
  `tests/test_gui_demo.py::test_deleted_notes_rebuild_identically_with_no_model`.
- **I14 — A rendered citation always resolves to a stored fact.** Wherever Watchdog shows or writes
  a fact citation as a link — an entity summary, a briefing, a contradiction side, a page
  the app renders — code has resolved it to a fact that exists now; one that does not resolve is
  dropped (generated text) or shown as "source not found" (a page a session wrote, never rewritten).
  A short ref resolves only through the map stored with the text that cited it, and a contradiction
  side only within its named document. A cited sentence whose figure, date or name its facts do not
  hold is marked, never silently kept or removed (D516). Uncited sentences are allowed and never flagged; a Disputed
  fact is cited and labelled, never hidden. *History: D271, D280, D283, D516.* Guarded by
  `tests/test_citations.py`, `tests/test_support.py` and `tests/test_gui_demo.py::test_demo_summaries_cite_facts_and_every_citation_resolves`.
- **I15 — A disputed fact is labelled wherever a fact is shown, and never dropped.** A fact the
  reporter marked Disputed stays in every list, note, timeline, export, search result and session
  primer that would hold it, carrying the label "disputed"; no step filters it out. The synthesis,
  briefing, contradiction-check and same-name identity inputs include it, labelled (D296).
  A mark counts only while it matches the fact's words and page (D271). *History: D280, D283,
  D285, D296.* Guarded by `tests/test_gui_demo.py::test_a_disputed_fact_is_shown_labelled_on_every_surface`.
- **I16 — A model call never bills an account the investigation did not choose.** When an
  investigation names a labelled key for a provider and this computer has no key by that id or name,
  every path that would send that provider's key (processing, post-processing, the batch path, the
  contradiction re-check, Ask Claude and Research in API-key mode) stops before any call and names the
  missing key; none falls back to the default or another key. The same holds when the key is stored
  encrypted by the app and this process can't read it (a key that failed to decrypt): it stops and says why. The investigation's choice also beats the provider's
  environment variable, which pays only where no key was chosen; and a Claude call given a key stops before
  any request if the environment holds anything that outranks the key or sends it elsewhere
  (`auth.KEY_ENV_CONFLICTS`), or Claude Code reports a credential other than that key. *History: D290, D295, D408.* Guarded by `tests/test_invariants.py::test_I16_…`,
  `tests/test_labelled_keys.py` and `tests/test_keystore.py`.
- **I17 — Removing an entity hides it; it never changes what a source says.** An entity the reporter
  removed from the investigation (`registry/hidden.json`) is left out of the views and leads only:
  the Network, the Entities list, Search's entity notes, leads, "possible same" pairs and the
  Overview and Review counts. Removing it writes that list and nothing else: no extraction, fact,
  document note, entity record or note, relationship or timeline event changes, and every model
  input (synthesis, briefing, reconciliation) reads its facts as before. Keeping a document as background (`registry/background.json`)
  follows the same rule for Review alone. *History: D326, D488.* Guarded by
  `tests/test_invariants.py::test_I17_…` and `tests/test_hidden_entities.py`.
- **I18 — A report meant for public posting is built from an allowlist of aggregates.** The
  diagnostics report holds numbers, and words from fixed vocabularies, and nothing a reporter's
  material says: no file name, title, entity name or alias, relationship wording, fact, quote,
  figure, identifier, date or summary. It names the fields it reads rather than filtering the ones
  it does not want, so a field added to a registry later cannot reach it; its only free text, a
  processing-log warning, is reduced to its shape first. *History: D331.* Guarded by
  `tests/test_invariants.py::test_I18_…` and `tests/test_diagnostics.py`.
- **I19 — A change to stored records reaches existing investigations through a migration.** A
  pipeline change that alters what investigations store adds a migration to
  `pipeline/migrations.py` (or its decision says why none is needed). A migration applies only the
  current pipeline's code to stored records, never more than the same step would do on a fresh run;
  is safe to run twice; keeps the reporter's marks; merges only through the logged, undoable path;
  runs under the processing lock as one history version, with the spending limit checked before
  and between model calls; and is recorded as applied only when it finished. A new investigation
  is stamped with every current migration. *History: D336.* Guarded by
  `tests/test_invariants.py::test_I19_…` and `tests/test_migrations.py`.
- **I20 — A call set to use the Claude subscription runs on the login or not at all.** Before every
  Agent SDK call on the subscription, an environment variable that sends Claude Code past the login
  stops it, and so does any sign-in other than a claude.ai account (`claude auth status`'s
  `authMethod`; a Console account's sign-in reports no API key); a key Claude Code reports as its
  credential stops it before the request; extra usage
  reported as paying stops it mid-call. Each raises `MeteredBillingError` (a halting
  `ProviderAuthError`), and the worker refuses every later subscription call. A call stopped on
  extra usage is recorded (`overage: true`), since it may have been charged. Ask Claude and Web
  research stop the turn on the same signals, record it, and refuse the conversation's later turns.
  "Not billed" is shown only when every subscription call recorded `auth_method: claude.ai` and
  `key_source: none`, and none was stopped on extra usage. After such a stop the investigation's
  subscription work waits until the reporter acknowledges it in Usage (`spend.extra_usage_flag`).
  The one exception is the reporter's own choice to let extra usage pay (`allow_extra_usage`): the
  call carries on, is recorded as charged and counts towards the spending limit.
  *History: D406, D407, D408, D410.* Guarded by `tests/test_invariants.py::test_I20_…`,
  `tests/test_model_client.py` and `tests/test_gui_chat.py`.
- **I21 — Nothing in the app's own environment reaches what it runs.** Every program the app starts
  (the backend and through it each job, Claude Code and the model libraries; the Claude sign-in;
  the engine installer's programs) gets an environment built from an allowlist of the operating
  system's, the locale's, the desktop's, the network's and the model folders' variables
  (`gui/src/main/childEnv.ts`), exact names except `LC_*` and `XDG_*`, so no key, token, endpoint
  or provider switch exported in a shell decides who pays or where a key goes. Under the app's
  mark (`WATCHDOG_APP`) the backend and each job also drop every credential or endpoint variable
  themselves (`watchdog.environment.scrub`). *History: D409.* Guarded by
  `gui/src/main/childEnv.test.ts` and `tests/test_billing_route.py`.
- **I22 — Runs in different investigations share only what the computer limits.** Every lock a
  run takes for its data is inside its own investigation, so investigations never wait on each
  other for data; what they share is the computer, and that is given out through
  `machine_lock`'s OS-held slots under `~/.watchdog/locks/` (pre-processing: one at a time;
  extraction on a Claude subscription: `concurrency` documents at a time across every run),
  which a process that ends releases however it ends. *History: D420, D421.* Guarded by
  `tests/test_machine_lock.py`.
- **I23 — Nothing of the reporter's is lost to a write.** A file in an investigation is replaced
  whole or not at all. A record file that can't be read is never written over. An original is moved
  once and never replaced. A name too long for the disk is cut (`file_names.py`, D504), and an entity
  note that can't be written waits for the next commit without stopping the others. Text the reporter
  typed anywhere in a generated note below its frontmatter survives a rewrite, and the app never
  saves over a change it has not shown them. An original waiting to be saved always has a record that
  leads to it, and no path outside the investigation is followed to one. A document that can't be
  saved is reported as failed, with its extraction kept, and what reconciliation found is on disk
  until it is applied (D506). *History: D241, D451, D452, D453, D454, D503, D504, D506.* Guarded by
  `tests/test_file_safety.py`, `tests/test_originals.py` and `tests/test_failed_saves.py`.
- **I24 — Deleting an investigation removes everything Watchdog keeps about it on this computer.**
  Whatever is stored outside the folder and names an investigation or holds its text (chats, job
  output, telemetry rows, page pictures, Claude Code's transcripts) is removed by
  `watchdog/traces.py`, `telemetry_db.purge_vault` or the app's `forgetThumbs`; a new store outside
  the folder is added there in the same change. A model call that is never resumed leaves no
  transcript at all. *History: D261, D511.* Guarded by `tests/test_traces.py`.
