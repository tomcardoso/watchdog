# Watchdog — Decision log

The dated record of architectural decisions, D400 onward, each operating within the **Invariants** in [ARCHITECTURE.md §15](ARCHITECTURE.md#15-invariants). D1 to D399 are in [DECISIONS-ARCHIVE.md](DECISIONS-ARCHIVE.md). An entry is the authority on its *specific* change — the rationale weighed and the tradeoff accepted — not on the general principle (that lives in the Invariants). For the current structure of the system, read ARCHITECTURE.md; read here only when you need the *why* behind a specific past decision. To find one: `grep -n '^### D123 ' DECISIONS*.md`.

**Appending:** add the next `### D<n>` at the **end** (ascending, newest last), taking the next free number when you merge. Keep entries concise — a few sentences of rationale, then the tradeoff. A decision earns an entry only if it forecloses a future option or would read as a bug without the rationale. Most changes don't: a fix, a new screen, a wording or a tuned number belongs in the commit message. When a decision replaces an earlier one, put `*Replaced by D<n>.*` under the earlier heading. When it establishes or revises an invariant, update the Invariants section in ARCHITECTURE.md in the same change.

### D400 — A Claude request asks for every property, null where there is no value

Issue #804: Claude Haiku 5.5 at `high` sometimes returned an extraction with one or two facts, or wrote until the output limit. A replay of one captured request (`benchmarks/2026-11-10-enforced-json-replay-results.md`) traced every failure to one pattern. Claude's enforced output takes an object's properties only in their declared order, so a model that skips an optional property and writes a later one cannot go back to it. Each failed answer began with a fact written without `page`; the model then tried to add it, and the answer ended on a placeholder `quote_locator`, spilled the rest of the facts into that string, or looped. As sent, 7 of 20 answers failed; with `page` required, 0 of 20; with every property required, 0 of 20, and the unused properties came back `null` at the same rates of dates, locators and `inferred` marks.

So `_claude_wire_schema` sends Claude the form OpenAI's strict mode already gets (`_to_strict_schema`, D151), with a nullable `enum` written as `anyOf` because Anthropic rejects it otherwise, on live calls and batch requests alike. The authored schemas, local validation and stored extractions are unchanged: `_denormalize_strict_json` drops the nulls from the answer first, once a continued answer is joined. That function now reads the authored schema and keeps a null on a key the schema requires (`morgue_entity_id`, D393), which the OpenAI path used to drop, failing validation and costing a repair retry on a document with no subject. Nothing stored changes, so no migration is needed.

Tradeoff: measured on one document and one model, with fact counts and field rates but no quality score; it applies to every Claude call and every schema, of which only the extraction schema was replayed (the API accepts all sixteen in this form). An answer is a few hundred to a few thousand output tokens longer for the written nulls. Both required forms carried fewer quote locators than unenforced answers (4 to 6% of facts against 18%), for a reason not found. The ended-early check (D376) and the thin-extraction flag (D367) stay as they are.

### D401 — The extractor says whether a name is the entity's own; the word lists become the fallback

Whether two same-named non-person records were one thing was decided by hand-made English word lists (`_GENERIC`, `_LEGAL`, `is_distinctive`): a name needed two non-generic words, or one with a legal form or among three. The lists judge the wrong thing in both directions. A proper name made of ordinary words ("Government of Northland", "General Holdings Corp.") counted as generic, so in a live investigation one public body named in most documents stayed as many records and filled Review with pairs the model would not settle from boilerplate facts; and the lists cover one language and only the words someone wrote down. What matters is whether the document used the words as a name or as a description standing in for one ("the Board"), and the extractor reads the sentence. Each non-person entity now carries an optional `name_kind`, `"proper"` or `"stand-in"`. When every document that marked the shared name gave it as proper on both sides, `classify` merges in code (`proper-name`, high); a stand-in on either side is never merged on its name (`stand-in-name`, medium, to the model). A different registration number (no pair) and the reporter's "not the same" still keep records apart, and where either side is unmarked the word lists decide as before. A sectioned document keeps the kind of the name it keeps; two sections disagreeing on one name keep `stand-in`. People are unchanged: a person's name still needs something shared (D279), since people's names repeat. A place whose shared name is a bare street ("Main Street", no civic number) or a single word ("Kingston", "Victoria") is left to the word lists, since many towns have the first and towns in different provinces and countries share the second.

Tradeoff: two different companies or bodies with the very same proper name and no registration number recorded are now joined, where the lists kept a generic-sounding one apart; the lists already joined any name they judged specific, so this widens an existing risk rather than adding one. A different address or jurisdiction does not yet keep two such records apart: there is no reliable signal for it (a company's addresses change over time). The prompt sentence is unmeasured (a `CLAUDE.md` follow-up), and adds one optional schema property (SECTION 21 of the 22 `tests/test_schemas.py` allows; since D400 a Claude request sends every property as required, and the API accepts both extraction schemas in that form with this one added). Forward-facing (I19): records extracted before D401 carry no mark and are judged by the lists until their documents are processed again.

### D402 — Review merges every record of one name in one action

In a live investigation a generic name (a public body named in nearly every document) became many records and dozens of "possible same" pairs, each needing its own click. Review's Merges tab now offers **Merge all N records named "…"** when open pairs join three or more records of one type and one `identity.name_key`. It is a group action, not a new merge: `merge-entity-group` merges each record into the kept one through `merge-entity-pairs`, so every merge is the reporter's, logged and undoable on its own, and a failure does not stop the rest. The kept record is chosen as Merge ticked chooses it (most documents, then the longer name), with the id settling a remaining tie. Records are grouped only through open pairs, never by name across the registry, so the action never reaches a record the queue did not offer.

A record marked "Not the same" as the kept record, or as one taken into the group before it, is left out and named, because merging both would join records the reporter said differ; the operation reads the marks again rather than trusting the list the app showed. Two records are one pair, which Merge ticked already handles, so a group needs three that would become one.

Tradeoff: which of two clashing records is left out follows the keep order, not the reporter; they can merge the left-out one by hand. No migration (I19): nothing stored changes shape.

### D403 — The Add documents estimate prices extraction and post-processing apart, from whole prompts

Issue #820. The estimate multiplied chars/4 of the queued documents' text by one blended dollars-per-token rate from the last three usage files. A replay on recorded runs (`benchmarks/2026-11-02-postprocessing-estimate-results.md`) found the one checkable estimate about ten times low, mostly because short documents are dwarfed by the fixed prompt each call carries, and five of six runs were first runs with no dollar figure at all. Post-processing reached the estimate only through the blended rate, though its size does not follow the batch's document tokens.

`ingest_setup.run_cost_estimate` now gives two lines and a total. Extraction is the sum of the run's own planned whole prompts (`planned_prompts`, D370). Post-processing is projected from the output extraction is expected to write: at this investigation's measured post-processing input per extraction output token where an earlier run did both stages, else at `_POST_PER_OUTPUT_TOKEN` (3 to 5) plus the fixed prompts. Each line is priced from that stage's own usage rows (by `task`, so a run that did both stages counts for both), or, with no priced run, at the stage's model's list price with every input token a cache miss, labelled as a likely ceiling. The stand-alone post-processing estimate keeps its token base (the staged results, same-name groups and housekeeping) and is priced by the same function, so it too takes rates from any run's post-processing rows and gives a first-run figure. `cost_estimate` remains for the benchmark preview and as the token base of the all-models comparison, which is unchanged. No migration (I19): nothing stored changes.

Rejected: forecasting reconcile, synthesis and briefing each from their own inputs before extraction. What they read depends on which registered entities the new documents touch, which is unknown until the documents are extracted.

Tradeoff: the first-run constants (`_EXTRACT_OUTPUT_RATIO`, `_POST_OUTPUT_RATIO`, `_POST_PER_OUTPUT_TOKEN`, `_SMALL_PASSES_EST`) are judgement bracketing three runs of the sample investigation, whose answers are prepared, not a model's. A small batch added to a large registry with no earlier run doing both stages is priced as if the registry were empty, so it is low; the sample's two-document run into a 14-document registry read 22 times its extraction output, against 3 to 5 for fresh batches. With history, one unusual earlier run widens the range rather than being averaged away. The all-models comparison still scales the document-text estimate, so its figures and the main line's are not on the same base. The new estimate has not been backtested against real bills: the recorded runs are on one Mac.

### D404 — A run keeps the estimate it was started on

D403's estimate has no term for how post-processing grows with the investigation, and its first-run constants were set by judgement, because no recorded run says what a forecast was and what the registry held when it was made. A processing run now keeps its estimate (`ingest_setup.estimate_record`: each stage's forecast tokens and dollars and where its price came from, the queue's size, and the registry's entity and document counts) as the `estimate` key of its usage file and as a `run_estimates` row in the telemetry store, under the run id its `calls` rows carry. Every real run becomes a point to fit the estimate against, with nothing to run. The row is deleted and moved with the investigation's other rows (D261). When a rate limit splits a run into several passes, only the first carries the estimate, since it covers the whole queue.

In the same change the estimate says "post-processing may cost more than shown" when the investigation already holds documents and no earlier run did both stages, the case D403 prices as if the registry were empty.

No migration (I19): an older usage file has no `estimate` key and nothing reads one as required; the telemetry table is created when the store is next opened.

Tradeoff: the estimate recorded is the one printed as the run starts, so a run on a subscription records tokens with no dollars, and stand-alone post-processing, retries of a rate-limited run and benchmark arms record none. The registry's size is two counts, not its facts, which is what entity synthesis and reconcile actually read; counting facts means reading every stored extraction on each estimate.

### D405 — An investigation with no priced run takes its rates from the telemetry store

The telemetry store (D193) records every model call across every investigation, and nothing in the app read it: estimates took their rates only from one investigation's own usage files, so each new investigation started at list price and D403's judgement constants, whatever the same reporter's other investigations had already measured. When a stage has no priced run in this investigation, `_stage_cost` now prices it at what the same model on the same backend cost per input token in the last five priced runs anywhere (`telemetry_db.stage_runs`, `_other_investigations`), lowest to highest, and extraction's output ratio from those runs sizes the post-processing projection. The estimate says which basis each line has. An investigation's own history still comes first, and list price remains the last resort. Benchmark arms and Ask Claude sessions are not counted; nothing is read with telemetry off.

Tradeoff: another investigation's documents may be nothing like this one's, so the range can be off in either direction, where list price was a ceiling; five runs (`_OTHER_RUNS`) is judgement. The rate is the stage's own calls only, so classification's cost, which an investigation's own history carries in its extraction rate, is left out. The size of post-processing still comes from `_POST_PER_OUTPUT_TOKEN`, not from the store: how much another investigation's registry added says nothing about this one's (#869). A store holding rows for an investigation whose folder was deleted without purging still informs estimates.

### D406 — A call set to use the Claude subscription runs on the login or not at all

A reporter's runs were recorded as `sdk/sub` and "Not billed" while their Anthropic account lost API credits in the same days (#872). The record could not settle it either way: `auth_mode` was the Settings choice, and the processing path never read where Claude Code said its credential came from (`apiKeySource` in its init message), though Ask Claude did. Every Agent SDK call on the subscription now checks three things. Before the call, the environment must name nothing that sends Claude Code past the login (`auth.SUBSCRIPTION_ENV_CONFLICTS`: an API key, a bearer token, another endpoint, a cloud provider), since Claude Code reports those the same way as the login (`none`). At the init message, a reported key (`ANTHROPIC_API_KEY`, `apiKeyHelper`, `/login managed key`) stops the call before its request. During the call, a rate-limit event saying extra usage is paying (`isUsingOverage`, `overageInUse`, or an `overage` limit not refused) stops it there. Each raises `MeteredBillingError`, a `ProviderAuthError`, so the run halts with documents queued, and the worker refuses every later subscription call for the rest of the process (`_metered_stop`), which stops post-processing stages that degrade on a failed call from each spending again. A call that passed records the source (`key_source`), and Usage says "Not billed" only when every subscription call recorded `none` and none was stopped on extra usage. The call stopped on extra usage is the one that may have been charged, so `_call_model` records it (`overage: true`, `failed`, tokens unknown) and Usage lists each such call with its stage, document and time. Ask Claude and Web research follow the same rule: a key Claude Code reports, a conflicting variable, or extra usage paying stops the turn (interrupted), records it, and refuses later turns in that conversation; the app's server is long-lived, so the refusal is per conversation, not per process. Settings names any conflicting variable, as it already did `ANTHROPIC_API_KEY`.

Tradeoff: a call already running when extra usage begins can still be billed, and Claude Code has no switch to refuse extra usage, so the account setting remains the only prevention. The overage fields were read from the bundled Claude Code's message format, not observed on an account at its limit. `ANTHROPIC_BASE_URL` blocks subscription runs even for a proxy that would have used the login. Records from before this change have no `key_source`: they are marked "Billing not confirmed" and cannot be backfilled, since the source was never kept, so no migration (I19). `key_source` is not added to the telemetry store, whose columns are fixed; the vault's usage files carry it. A conversation resumed after it was stopped is allowed one more turn, which stops again at the first sign of extra usage. The amount extra usage charged is never known to Watchdog; the reporter reads it in their Claude account.

### D407 — The subscription needs a claude.ai sign-in, not just no API key

D406 treated Claude Code's `apiKeySource: none` as the subscription. It is not: that source looks only for API keys, so every OAuth sign-in reports `none`, including an Anthropic Console account's sign-in (Claude Code's recommended `/login` route since v2.1.242, which stores no key and bills the Console account). That is a likely cause of #872, and D406 would have labelled it "Not billed". Before subscription work runs, `auth.subscription_check` now runs the bundled program's `claude auth status --json` with the environment the call gets (no model call, cached a minute) and requires `authMethod: claude.ai`; each processing call and each conversation turn records it (`auth_method`), and Usage says "Not billed" only for calls with `auth_method: claude.ai`, `key_source: none` and no extra usage. Settings counts only a claude.ai sign-in as signed in, so the sign-in button stays offered for a Console account, and the app's own sign-in check (`usesSubscription`) no longer accepts a token. Skipping the public-records pause on the subscription also requires the check. Five more variables that bypass the login are in `SUBSCRIPTION_ENV_CONFLICTS` (`CLAUDE_CODE_OAUTH_TOKEN` and its file descriptor, `CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR`, `ANTHROPIC_PROFILE`, `ANTHROPIC_UNIX_SOCKET`).

Tradeoff: `oauth_token` also covers a subscription's own long-lived token (`claude setup-token`), which is now refused; the message says to sign in with the Claude account instead. A status that cannot be read refuses the subscription rather than assuming it. Each check spawns the program, about a second, at most once a minute per process. Whether a keyless Console sign-in is what happened in #872 is not established; the reporter's `claude auth status --json` would settle it.

### D408 — Billing goes only where the reporter chose, in both modes

Three gaps the #872 audit confirmed, after D406 and D407 covered the subscription's sign-in. **A key is checked as the subscription is.** A Claude call given an Anthropic key, on either backend and in Ask Claude and Research, now stops before any request when the environment holds anything that outranks the key or sends it elsewhere (`auth.KEY_ENV_CONFLICTS`: tokens, a profile, a cloud-provider switch, another endpoint or socket; the Anthropic SDK itself reads `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN`), and an Agent SDK call stops at the init message when Claude Code reports a source other than `ANTHROPIC_API_KEY` (`BillingRouteError`, the halting base of `MeteredBillingError`). **An investigation's choice beats the environment.** D290 let a provider's environment variable override every stored key, so a key exported in a shell paid for an investigation that named another, outside any key's spending limit; `resolve_key` now takes the choice first, `secrets_for_run` hands the chosen key over even with the variable set, and the variable pays only where no key was chosen, named with a warning in the billing note. A chosen key that is missing still stops the run rather than falling back to the variable (I16). **A stop on extra usage holds the subscription.** A call recorded with `overage` raises a flag in the investigation's `.watchdog/settings.json` (`spend.flag_extra_usage`), and until the reporter chooses "I've checked this" in Usage, `subscription_check` refuses subscription work there, so each new run cannot be charged for its first few calls before it too stops. Add documents and the re-check now show all of these before a run (`auth.billing_problem`), not only at the first call. The telemetry store gains `key_source`, `auth_method` and `overage`.

Tradeoff: a reporter who set `ANTHROPIC_BASE_URL` or a token on purpose (a proxy, a gateway) can no longer run Claude on a key until it is removed; no exception is offered, since nothing can tell a deliberate gateway from a forgotten one. The flag is per investigation, so another investigation can still run on the subscription and be stopped once in its turn; the account setting remains the only complete prevention. A key-mode Agent SDK call is not checked with `claude auth status`, whose handling of a key passed in the environment was not verified (an unapproved key may be reported differently outside `-p`); the init message's source and the environment check cover it. No migration: nothing stored changes shape (I19).

### D409 — The programs the app starts see only an allowlisted environment

D408 still let a provider's environment variable pay where an investigation chose no key, and refused runs when the shell held a token or endpoint. Both treated the environment the app was launched from as input, though the app's keys live in Settings and a reporter never sets a variable for Watchdog: the app handed its whole environment to the backend (`python.ts`), which passed it on to every job, to Claude Code and to the model libraries, each of which reads keys, tokens, endpoints and cloud-provider switches for itself. Now the app builds every child's environment from an allowlist (`gui/src/main/childEnv.ts`): the operating system's own variables, the locale (`LC_*`) and the desktop's folders (`XDG_*`), an office network's proxy and root certificates, and the folders a reporter can move models to (D358); exact names everywhere else, so a look-alike (`HF_TOKEN`, a `WATCHDOG_` switch exported in a shell) does not pass. Every `WATCHDOG_` variable the backend reads is set by the app after filtering. The backend, the Claude sign-in, the Claude Code path lookup and the engine installer's programs all get it, and it carries `WATCHDOG_APP=1`; under that mark the backend and each job also remove every credential or endpoint variable from their own environment at start (`watchdog.environment.scrub`), a backstop for a name the allowlist let through by mistake. It covers every provider at once (Anthropic and Claude Code, OpenAI, DeepSeek, Gemini, OpenRouter, a local server's key and address, and the cloud platforms Claude Code can bill through), since none is on the list. D408's environment checks stay as a backstop and should never fire in the app; the billing note's warning about an environment key, which can no longer appear there, is removed.

Tradeoff: a variable a reporter set on purpose for Watchdog (a proxy is kept, but an `ANTHROPIC_BASE_URL` gateway, a moved Claude Code config folder, `LD_LIBRARY_PATH`) is now ignored, and a variable the operating system or a library genuinely needs and the list lacks would break something until added; the list was checked against every variable the backend reads and the end-to-end tests. Processes the app does not start (the benchmark scripts) keep the environment and D408's order: a chosen key, then the variable.

### D410 — Extra usage on the subscription is an opt-in, off by default

D406 and D408 stop subscription work at the first call extra usage pays for, which is the safe default but reverses what #471 asked for: letting a run finish past the subscription's limit on the account's extra usage. A reporter can now choose that in Settings (`allow_extra_usage`, a new "Claude subscription" section). On, a call that Claude Code reports extra usage paying for carries on instead of stopping, and is recorded with `overage: true` and the cost Claude Code reported (extra usage is billed at API rates, so that figure is close to the charge); `spend.counts` then counts it towards the investigation's spending limit, the extra-usage gate is not raised (nothing to acknowledge: it was chosen), and Usage shows "Extra usage was charged" with the count and cost. Ask Claude and Research turns carry on and are recorded the same way, but, as before, never count towards an investigation's limit (D318). Auto-approve no longer skips the public-records pause while it is on, since D263 allowed that only for runs with no per-run charge. Stopped and charged calls are told apart by `overage_stopped`, not `failed`: a charged call can fail for another reason (an answer that fails validation) and was still charged.

Tradeoff: the cost is Claude Code's own list-price figure, not the bill, and the account's extra-usage cap, not Watchdog, decides when extra usage ends; a reporter without a spending limit set has only that cap. The setting is global, not per investigation, because extra usage is an account setting. Ask Claude's spend on extra usage is visible in Usage but limited by nothing in Watchdog.

### D411 — A second Claude sign-in joins the one waiting

Pressing **Sign in** while a Claude sign-in was waiting stopped the first `claude auth login` and started another on a new port. A browser tab still finishing the first then landed on `localhost` with nothing listening: the "page will not load" report of #840, though the second attempt signed in. `ClaudeSignIn.signIn` now returns the sign-in already in progress (showing its link again), and the sign-in screen joins one started before it opened; only **Cancel** starts afresh. The 10-minute limit stays, with a time-out message that says to sign in again if the browser finished later. Reading the bundled Claude Code 2.1.308 showed it answers the browser's callback (a redirect to `platform.claude.com`) before saving the login, so the race #870's eight-second exit grace was written for cannot happen; the grace is kept as harmless rather than reverted.

Tradeoff: a reporter who lost the first browser tab must press Cancel before signing in again, and the in-app fallback link cannot complete a sign-in on its own (#876). The cause of the original report is still unconfirmed; this removes one way to produce it.

### D412 — Every check gates the installer builds, in App release's own jobs

The installer builds `needed` only the end-to-end tests, so they were built, signed and notarized while the Python suite was still running, and a failing check threw them away. The release also never ran lint. App release now starts `version`, `test` (ruff, then the suite), `app-checks` (the app's typecheck and unit tests) and `e2e` together, and `app` needs all four; `release` needs `app`, whose success implies the rest. `version` stays free of side effects: the tag is made in `release`, after the builds. The checks are App release's own jobs rather than a `workflow_call` of `ci.yml`, which would also run its four-Python matrix, a production build and a second Linux end-to-end job; splitting it was a larger change to pull-request CI than the release needed. The build jobs no longer repeat the typecheck and unit tests, which `app-checks` has already run. The `screenshots` job runs only after a stable release is published: a test build no longer takes them, so D320's "tried on a branch" path is gone and the job is first exercised by a real release. The Claude Code Review workflow (a label-triggered review) was removed in the same change.

Tradeoff: the check list lives in two places, `ci.yml` for pull requests and `app-release.yml` for releases, and can drift (the ruff pin is repeated). The app's unit tests now run on Linux only before a release, so a break found only on macOS or Windows would reach the build; the end-to-end tests still cover all four platforms. A change to the screenshots job is tested only by a stable release. No stored records change, so no migration.

### D413 — Add documents shows one track for the whole run, counted, not timed

The dialog had two step lists (Choose → Read → Confirm → Add, then Read → Extract → Write → Brief inside Add), and the Read step's bar slid back and forth: each file is read by its own job, which always counted "0 of 1". One track now replaces both: Read, the confirmation as a diamond, Extract, Write up and Brief, each a fixed section filling by its own count (files read, documents extracted, steps done), built by `lib/addTrack.ts` and shown in the dialog and the corner card. Sections are not sized by time, since nothing predicts how long extraction or write-up takes. To count write-up steps, post-processing announces its stages before the first (`progress` event `plan`, `orchestrate.POST_STAGES`); several run only when there is work, so a stage that sends no event is passed and counted as done. Entity synthesis now reports its count after each call.

Tradeoff: `POST_STAGES` must be kept in step with the order `_finalize` and `_post_ingest` emit stages; `test_progress.py` checks a run's stages against it, but only those a mocked run reaches. The track shows no time remaining, and a section can sit still while one long document or step runs. No stored records change, so no migration.

### D414 — The session `search` tool fits its result in one reply; Reports counts what is unread

*2026-12-01.* A long multi-word query made `search` return over 200,000 characters: the exact lane's `text` is a whole page or a whole note, and every hit repeated the facts of its page. Claude Code refuses an MCP result over about 25,000 tokens and saves it to a file the session can't read whole. `session_tools._fit_search` now lists each fact once (under the first hit on its page), cuts an exact hit to an excerpt around the match and a passage to 2,000 characters, and, if the whole is still over `SEARCH_MAX_CHARS` (50,000, about three characters a token), lists fewer facts per hit and then drops the lowest-ranked hits, saying so in `cut`. The app's search screen keeps the full text; only the session's copy is trimmed. Tradeoff: a session sees an excerpt, not the page, and opens the note for more.

Reports' unread count is kept in the app's preferences (`reportsSeen`: per investigation, path → the version opened), not in the investigation, since it is one reader's state; an investigation seen for the first time starts with everything read, so the count is for what arrives from then on. A saved answer with no `title` is listed by its `question`, then its file name in words; the query skill now writes a `title`, and existing pages need no migration since only the listing reads it (I19).

### D415 — Ask Claude's reading tools: facts by filter, a page's source, an excerpt the reporter sees, saving pages

*2026-12-01.* A session read whole notes to compare figures across documents and had no cheap way back to a page's source. Four tools (`session_lookup.py`, `session_tools.py`): `facts` lists recorded facts by entity, words or a figure, documents, document type and dates, each with its citation; `read_page` returns one to five pages' stored text with their facts; `show_excerpt` checks that a quote is on a page's stored text and the app draws that part of the original page, highlighted, in the conversation (`Excerpt.tsx`, found as the viewer's find box finds text, in the PDF's text or the page's OCR lines); `save_page` writes `queries/` and `wiki/` pages with a `title`, keeps the reporter's Notes under the page-notes lock and checks citations, and runs without asking, as Write and Edit on those folders do. The skills and the vault's instructions point at them and say to read the source by the page only when the question needs it.

`search` gained the same document filters (applied before ranking, `embed.search(only=…)`, `fulltext.search(keys=…)`) and an `exact` field: the exact lane runs only for it, quoted phrases or a query of four words or fewer, since every word of a long question had to appear on a page. The keyword index also keeps a figure with thousands separators as one token (`_GROUPED_NUMBER_RE`), so a search for 41,306,825 ranks the pages holding it rather than every page with 22, 897 and 716; a tokenizer version in the cache fingerprint rebuilds the cached index on the next search, so no migration is needed. Tradeoffs: Claude never sees the excerpt's picture (it already has the text; an image would cost tokens on every later turn); a date filter on dates given only as a year counts them in an overlapping range; a filtered search returns no notes.

### D416 — A session can look at a page of the original as an image (`view_page`)

*2026-12-01.* `read_page` returns the text processing stored, so a session could not see what conversion loses: layout that carries meaning, ticked boxes, signatures, stamps, handwriting, charts, or a name misread by OCR. `view_page` returns one page of a PDF or image original as an image (longer side 1,568 pixels, about 1,600 tokens), with how the page was read; `read_page` now marks each page `text layer`, `OCR` (it has saved OCR positions, D289) or `unreadable text` (D392) and points at `view_page` when one isn't the text layer. The page is drawn by `python -m watchdog.page_image` in its own process, as a document is converted, because the file is untrusted and a crash or a huge decode in the PDF library must not take down the backend serving every conversation. It uses pypdfium2, now declared directly (docling already installed it, but only in the large second setup phase).

The tool exists rather than Claude Code's own Read on the morgue PDF because Read sends whole PDFs and drops the oldest past a conversation's media cap without notice (D353). Tradeoffs: a page image stays in the conversation and is paid for on every later turn, so the instructions keep it to cases the text can't answer; Word, web pages and email have no fixed pages and are refused; one page per call.

### D417 — The app's window runs its preload sandboxed

*2026-12-03.* The main window was created with `sandbox: false`, with no reason recorded; it looks inherited from the electron-vite template. The preload needs only `contextBridge`, `ipcRenderer`, `webUtils` and `process.platform`, all of which a sandboxed preload has, and electron-vite builds it as one CommonJS file whose only `require` is `electron`. With the sandbox on, a bug in the renderer or a hostile document that got script running there no longer reaches Node through the preload; it reaches only the bridge (`window.watchdog`). The window now sets `sandbox: true` explicitly rather than relying on Electron's default, so the choice is visible where it is made. Checked on Linux: the end-to-end tests, plus a probe confirming the preload runs sandboxed, the version in About, a real file's path on drop, a PDF drawn and a recording seeking through `wdfile://`. Launched directly as a non-root user, the renderer had no OS sandbox at all with `sandbox: false`; it now runs in nested PID namespaces with a seccomp filter wherever unprivileged user namespaces are allowed. Where they are blocked (Ubuntu 24.04 with AppArmor, for one), the released AppImage's `AppRun`, written by electron-builder, probes `unshare -Ur true` and adds `--no-sandbox`, so the app still opens with the OS sandbox off and the preload still sandboxed, as before this change. Running as root, and the unpackaged app on a system that blocks user namespaces, fail identically before and after; both are left as they are. Playwright's `electron.launch` skips the OS sandbox, so the end-to-end tests cannot cover it.

Tradeoff: the preload can never import a Node module or a second local file; anything it would need moves to the main process behind IPC, or the preload's bundling must inline it. Not yet tried on a signed macOS build or on Windows.

### D418 — Warn before opening an investigation a running Obsidian cannot see yet

*2026-12-14.* Watchdog adds each investigation to Obsidian's vault list (`obsidian.json`), but a running Obsidian appears to read that list only when it starts, so **Open in Obsidian** on an investigation created after Obsidian started ends in "Vault not found" (#843). Obsidian offers no URL action that adds a vault to a running copy, so before opening, the main process (`gui/src/main/obsidian.ts`) compares the investigation's entry time (`ts`) with when Obsidian started (`ps`'s elapsed time, PowerShell's `StartTime` on Windows) and, if Obsidian started more than a minute before the entry was written, tells the reporter to quit and reopen it, with **Open anyway** as an escape. Anything it cannot read (no list, no entry, no start time) means no warning, never a refusal.

Tradeoff: the cause was inferred from the report and forum accounts, not confirmed against a running Obsidian, and whether Obsidian rewrites `obsidian.json` on quit (which would drop an entry written while it ran, so a restart would not help) is unchecked. Untested on a real Mac or Windows install; if Obsidian ever runs under another process name, the check stays silent.

### D419 — Renaming or moving an investigation carries its chats with it

*2026-12-14.* Rename (in **All investigations** and now on the investigation's own page) keeps renaming the folder to match the name, by the owner's choice over a name-only rename. What that left behind is now carried along. Saved Ask Claude chats are found by the folder's path, so a rename or move hid them; `projects-rename` and `projects-move` now point them at the new folder (`chat.relocate_saved`), as they already did the usage records (D261). Claude Code finds a session by its id from any folder (checked on the bundled 2.1.346), so the conversations resume. An open chat runs in the folder, so the app closes the investigation's open chats first (`chat.closeVault`); they are saved and can be resumed. The open investigation is refreshed in place, so its screens no longer point at the old folder. Obsidian's entry for the folder takes the time of the rename as its `ts`, so D418's warning tells the reporter a running Obsidian has not seen the new path. Renaming a folder creates a new one beside it, which an investigation allowed on its own (the access gate) does not cover, so the app asks for access to the folder that holds it before renaming; declining renames nothing.

Tradeoff: a rename interrupts a turn Claude is in the middle of. The broader grant is the price of renaming the folder; a stale grant for the old folder is left in Settings → Folder access, harmless, rather than having the main process rewrite grants without the reporter's say.

### D420 — One investigation pre-processes at a time on a computer

*2026-12-14.* First step of running ingestions in several investigations at once (#891). The engine already kept investigations apart (a worker per operation, every run lock inside its own folder), but pre-processing sizes its worker pool to every core (`_adaptive_workers`), transcription uses every core, and forced OCR needs about 1.1 GB per slice (D352); two at once would each claim the whole computer and load the local models twice. A chew with files to read, and `reread-language`, now take a single slot held by an OS lock under `~/.watchdog/locks/` (`machine_lock.py`), so a crashed worker never leaves it taken. The one that waits keeps its investigation's own lock, says which investigation it waits for (a `waiting` progress event, shown on the job card and the Add documents track), and Stop ends the wait at once. Serialising was chosen over splitting the cores between chews, by the owner's choice: memory, not cores, is the limit, and extraction, the long part, still overlaps another investigation's pre-processing.

Tradeoff: a second investigation's reading can wait as long as the first's takes, even on a computer that could have run both. The holder file a waiting process reads can outlive a crashed holder; it only names who held the slot last, and the lock decides. Not yet tried on Windows, where `msvcrt.locking` stands in for `flock`.

### D421 — Runs on a Claude subscription share one set of extraction slots

*2026-12-14.* Second step of #891. On a Claude subscription every run draws on one account's limit, more than three extractions at once throttled it (D136), and admission control is not engaged there (D185), so two investigations' runs at three each would send six. A document's extraction now also takes one of `concurrency` slots shared by every run on this computer (`machine_lock.ahold`, D420's mechanism with a capacity), held inside the run's own semaphore and only when the extraction backend resolves to the Agent SDK on the claude.ai login. The run that waits says once which investigation holds the slots. Metered keys share nothing, by the owner's choice: a provider's remaining-tokens headers already reflect the whole account, admission control reads them, and a 429 stops or waits as before (D71).

Tradeoff: two subscription runs take as long together as one after the other would in extraction; only their local and post-processing work overlaps. Post-processing calls, Ask Claude and Web research are not counted against the slots, so a subscription can still be busier than the setting. The slots are per computer: a second computer on the same account is not seen. Two runs with different `concurrency` settings check different numbers of slots, so the larger setting is the effective ceiling.

### D422 — One Add documents flow per investigation; quitting with runs going asks first

*2026-12-14.* Last step of #891. The engine kept investigations apart, but the app had one Add documents flow: once it was reading or running in one investigation, opening another showed the first's flow, and files dropped there were held for it. `AddDialog` now keeps one flow per investigation it has opened (`AddFlow`, keyed by folder, so React keeps each one's state), shows the open investigation's, and lets the others carry on. A flow that reaches the gate, or has more files to read, while its investigation is not open raises a toast and a system notification with **Switch to**, rather than opening the dialog over another investigation. The corner card's track is now published outside the dialog, per investigation, so it stays while the dialog is closed (before this it was published from inside the dialog, which unmounts when closed). Quitting stopped every job without a word; with several runs that costs more, so the main process asks first, listing each run by investigation folder, and on yes sends each the graceful Stop and waits up to 15 seconds. There is no cap on how many investigations run at once, by the owner's choice: the computer's slots (D420, D421) bound what matters.

Tradeoff: a flow lives as long as the app's window does: one opened in an investigation stays mounted until the app quits, and is not restored after a restart (the run itself is, through Activity). The quit question names folders, not investigation names, which the main process does not hold. Quitting through the operating system (log out, shut down) may not wait for the answer.

### D423 — The app's build tooling takes patched transitive packages through npm overrides

*2026-12-15.* Dependabot's alerts on `gui/package-lock.json` were all in build-time packages (electron-builder's tree and Electron's downloader) plus Electron itself, which moved from 44.6.0 to 44.12.2 for its certificate alert. electron-builder 26.18.0, the latest, still asks for `tar@^7`, an old `undici`, `cross-spawn`, `fast-uri` and `minimatch@9`/`10`, so `gui/package.json` now has `overrides`: `tar` to `^8.0.2`, `cross-spawn` to `^7.1.1`, `fast-uri` to `^3.1.9`, each `undici` major to its patched minor, and only the `minimatch` copies from 7 to 11.0.7 to `^11.0.8`. The `minimatch` override is keyed by version range on purpose: the copies at 3 and 5 export a function rather than a named export, and forcing them to 11 breaks `@electron/asar` and `jake`. `tar` 8 needs Node 22, which every workflow already uses; a Linux pack and `tar.gz` target built with it. The `glob` alert (at or below 14.0.5) is left: the copy here is 7.2.3, pulled by `@electron/asar` 3 and `rimraf` 2, and the flaw is in `ignore` code that glob 7 does not have; moving to 14 would need asar 4, which electron-builder does not take.

Tradeoff: overrides outlive the reason for them. When electron-builder's own ranges reach the patched versions, drop the matching override, or it will hold a package back from a later major the tooling asks for.

### D424 — Each conversation has a spending limit, enforced by Claude Code's budget

*2026-12-15.* #875. Processing stops at an investigation's limit, but a conversation could spend without bound within a turn. Ask Claude and Web research now have their own limits (`ask_cost_limit_usd`, default US$5; `research_cost_limit_usd`, US$10; 0 for none). A turn is refused once the conversation's recorded cost reaches its limit. During a turn the limit is Claude Code's `max_budget_usd`, set to what is left of the limit when Claude Code starts: per the bundled Claude Code 2.1.308, the budget counts every call the process makes, subagents and web search fees (US$0.01 a search, in its price tables) included, and not a resumed session's earlier spend. That budget is fixed for the life of the process, so a changed limit, or a turn stopped at the budget, starts Claude Code again with the session resumed. The header shows the conversation's cost against its limit and the last answer's cost. By the owner's choice conversations still never count towards an investigation's limit (D318); they do count towards a key's (D347). On the subscription the limit holds only while Allow extra usage is on (D410), the only way a conversation there is charged: Claude Code's budget cannot tell billed from unbilled calls, so with extra usage off a limit would stop conversations that cost nothing, and D406 already stops them when extra usage starts.

Tradeoff: with extra usage on, the limit counts every answer at published rates, so a conversation can stop before extra usage has charged anything. The budget is checked between the messages of a turn, so the step under way finishes and the conversation can pass its limit by that step's cost. The defaults are judgement, not fitted to recorded session costs.

### D425 — The Add documents track says how long is left at the pace so far

*2026-12-15.* #842, first part. D413 left the track unsized by time because nothing predicts a run's length. The track still is not sized by time, but each part under way now says roughly how long it has left, from its own pace: the time since it began (the job's new `stage_since`, or the dialog's own start for reading) scaled by the share still to do. It shows once a tenth of the part, two items and 20 seconds are done, rounded more coarsely the longer it is, and says "at this pace". Read and Extract are timed as a whole; post-processing's steps differ too much to share one pace, so only the step under way is timed, by its own count. A wait for another investigation's slot (D420, D421) restarts the clock. The dialog also says when the documents appear: at the `commit` step of writing up, not as each is extracted.

Tradeoff: pace by count assumes the items are alike. Pre-processing reads the smallest files first and extraction finishes documents in bursts, so the figure tends to run low early and moves as the run goes. A before-start estimate from this computer's recorded timings is the second part of #842. The thresholds are judgement.

### D426 — The reporter's own question in the sample goes to Claude

*2026-12-15.* #839. D307 and D309 kept the sample off every real model, so its Ask Claude offered only prepared conversations, and someone trying Watchdog could not ask what they were curious about. Ask Claude in the sample now also takes the reporter's own question, as a real session with the same tools as any investigation; the prepared questions stay, free, beside it. By the owner's choice the box is always shown: with nothing to run on (`askReady`: a signed-in subscription, or an Anthropic key), asking shows a note with **Set up Claude** instead of sending, and the first question asks once (kept in the renderer's local storage) whether to send it, saying it is paid for like any other. The engine allows only an `ask` session in a sample folder; Web research and setting the context are still refused there, and processing still runs on prepared answers (D307).

Tradeoff: real model output can now enter the sample through the session's write tools (a saved page, the watchlist, an entity's summary), each behind its permission card, so a sample that has been asked in is no longer exactly the prepared fiction; rebuilding it restores it. The one-time confirmation lives in this computer's app storage, so it is asked again after the app's data is cleared.

### D427 — The Add documents estimate gives a time range from this computer's earlier runs

*2026-12-15.* #842, second part. The estimate now says how long extracting and writing up a batch may take, as a range, from the wall-clock span of earlier runs' model calls (`usage.wall_span`, which already reflects the documents at once) divided by the documents each extracted: the lowest and highest of the last five runs with the same extractor model on the same backend, this investigation's first and the telemetry store's otherwise (D405), times the batch's documents (`pipeline/time_estimate.py`). Nothing new is recorded: every call already carries its end time and latency. With no comparable run there is no figure, by design: another model's or computer's pace would be a guess. Reading is not covered, since it runs before the estimate is asked for.

Tradeoff: pace per document assumes documents alike and post-processing that scales with the batch, while post-processing also grows with what the investigation holds; its low end is never below the shortest write-up seen, since the briefing and timeline cost about the same for one document as for ten. Local work between model calls (folding, committing, writing notes) is outside the calls' span, so both figures run a little low. Batch-mode extraction is left out. `MAX_RUNS` and the floor are judgement.

### D429 — A long document's later sections run side by side on the first section's map

*2026-12-15.* Revises D89's serial carry-forward. Sections ran one after another, each carrying the entities of every section before it and the previous section's observations, so a document of N sections took N calls' time: on one reporter's machine section calls averaged five minutes and made up 30% of extraction time, and the last long document was usually what a drop waited on. Now the first section runs alone, and every later one runs at once carrying the first section's entities and observations. A document holds one call slot as before; each further section takes a slot of its own from the run (and the shared subscription slots, D421), so calls in flight never exceed `concurrency`, and a worker still waiting for a slot is dropped once the document's own slot has taken the last section, so documents holding every slot cannot deadlock. Checkpoints replay any finished section, not only a leading run of them, but none without the first.

Tradeoff: a later section no longer sees the entities introduced between the first section and itself, so an entity named first on page 200 and again on page 400 can get two ids, joined only by the merge's name fold (same normalized name and type); one met under a short name later may stay apart. Observations from middle sections no longer reach later ones. Unmeasured: see the standing follow-up. The spending limit is checked before each later section, but those start together, so a run can pass its limit by the sections started at once, as it already could by the documents in flight (D324). A document's sections also compete with other documents for slots, so a drop of many long documents finishes no sooner than before, only its longest document does.

### D430 — Pre-processing reads files in long-lived workers that keep Docling's models loaded

*2026-12-15.* Every file was read by a new Python process, which imported Docling and loaded its layout, table and OCR models before reading a page, and threw them away after. A worker (`preprocess --serve`) now reads one file after another for the chew, one worker per file thread, keeping each kind of converter it has built (at most four: a forced-OCR conversion's scale varies by file). Isolation is kept per worker rather than per file: a worker that crashes, hangs past the file timeout or is cancelled is killed and only its file fails, and the next file starts a fresh worker. A worker is retired after 25 files so a slow leak in a library cannot grow over a long drop. Answers travel on a duplicate of stdout; the process's own stdout is pointed at stderr before anything loads, so a library printing to stdout (TableFormer's logger) cannot corrupt the protocol, which D230 otherwise handled by keeping only a one-file process's last line.

Tradeoff: a worker holds its models' memory for the whole chew, not only while a file converts; with one per file thread that is what a busy chew held already. A file can now be affected by its worker's earlier files (a library left in a bad state), which is what retiring after 25 limits. Recordings keep a process each (they report progress on stderr and run one at a time), and a large PDF's slices still start a process each; moving slices into workers would need a pool reachable from inside the worker, left for later. The 25-file quota is judgement, not measured.

### D431 — Documents are extracted while the rest are read, when nothing needs confirming

*2026-12-15.* Adding documents read every file before sending any, because the public-records pause needs the whole batch's count and the language question (D383) needs every document read. When the pause would not be shown anyway (auto-approve on a subscription, D263, or every stage on this computer, D306), that wait bought nothing, and a large batch spent most of its time with either the computer or the model idle. Such a run now reads in a thread while extraction takes each document as it is queued, in one run with one usage record, and post-processing waits for reading to end. Runs that need a yes keep the old order: the owner chose not to send anything before the reporter has confirmed, and a count from page totals alone was not worth asking on. A document with a language question is read but held, and asked about after the run.

Tradeoff: a run that reads beside extraction prints no cost estimate before it starts (the batch is not all read), the live time left is withheld until reading ends, and a reporter on a paid key, the common case, gets none of this speed-up. Reading and extraction now compete for the computer only through the model calls' own small CPU use. Nothing stored changes, so no migration.

### D433 — Ask Claude may go beyond the vault when the question asks it to

*2026-12-15.* Compared on one real question (who is the party redacted in an access-to-information release), an Ask Claude session and a plain Claude Code session on the same model: Claude Code found it from a public register in two minutes, Ask Claude only after three prompts. Part of the gap was the query skill's opening, "using only information in this vault", and its "do not answer from general knowledge — only from vault content": the session searched the vault and news coverage and never thought to query the public dataset the captured screenshot was drawn from. The skill now answers from the vault first and goes to the web when the question needs what the documents can't hold, keeping the two apart (a web source is cited by address and date, never as a document note or a recorded fact), and carries a short method for identifying a redacted party: list the unredacted fields, find the register behind them, narrow with counts, check the fields not filtered on, report a lead. A session is also told to look at a captured web page, form or redacted page as an image before relying on it, since OCR loses labels and masked lengths.

Tradeoff: an Ask Claude answer can now rest partly on the web, which Web research was the only place for; the web tools still ask the reporter in Ask Claude (D304), and the skill tells the session to put only the documents' unredacted text into a query, since a query leaves the computer. No migration: the skill and the vault's instructions are rewritten when a session starts (D354).

### D434 — Sessions query open-data APIs through a tool that returns the response as sent

*2026-12-15.* The other half of the comparison behind D433. Once pointed at the right public register, the Ask Claude session still could not read it: its only web reader, WebFetch, hands each response to a small model that summarizes it, which declined to return raw JSON and listed four of nine records it was given, and five of seven queries came back rate-limited with nothing to wait and retry. Claude Code did the same work with `curl`, counting matches field by field. A shell stays out (D299), so `fetch_data` is a Watchdog tool: a GET of a public address through the research fetcher (public hosts only, every redirect checked, D45), with query parameters encoded for it, the text returned as sent in parts of 30,000 characters read from the kept response, a 429 or 503 retried after 5, 15 and 30 seconds (or the server's shorter Retry-After), and anything that is not text refused. It asks the reporter per host in Ask Claude, as WebFetch does, and is pre-approved with WebSearch and WebFetch in Web research (D344).

Tradeoff: a session can now pull and read up to 10 MB of raw data per address, which costs tokens a summary would not; the parts keep each reply under the MCP limit, and the skill says to ask for a count first. What it reads is cited in the answer, by address and time; it is not logged to a file or queued as a source, so keeping a register's record still goes through Web research or Add documents.

### D435 — Docling's layout model runs on the Mac's GPU again, falling back to the CPU for good

*2026-12-15.* Revises D229. D229 pinned Docling to the CPU because the layout model built a position embedding in float64, which Apple's GPU backend (MPS) cannot hold, so every PDF failed (#682). Current `transformers` builds it in float32 on MPS. On a Mac whose PyTorch reports MPS, `preprocess.docling_device` now asks Docling for MPS (Docling keeps TableFormer on the CPU itself). A conversion that fails with an error naming MPS is converted again on the CPU in the same process, and the docling, transformers and torch versions are written to `docling-mps-failed.json` in Watchdog's folder, so later files go straight to the CPU until one of those versions changes. Windows and Linux stay on the CPU: their installs carry PyTorch's CPU build (D272), and a CUDA option was judged not worth its 4 GB for now. The device used is recorded as `metadata.docling_device`.

Tradeoff: shipped without a run on a Mac. A stack that still fails pays one failed attempt per computer and version set, not per file. A failure whose message does not name MPS is not retried on the CPU, so a GPU fault that reads like a broken file fails that file; the per-step timings (`timings`) and `docling_device` show whether the GPU is in use and how much it saves. Layout output on MPS may differ from the CPU's in floating-point detail.

### D436 — Each file's reading time is kept in the telemetry store

*2026-12-16.* The per-step reading times and the device Docling ran on (D435) lived only in the run's log, capped at 5,000 lines, and in the queue file, deleted once the document is added. That made it hard to compare reading speed across builds or computers, or to notice a quiet fall back to the CPU. A `reads` table now keeps one row per file read: outcome, pages, size, wall time, the step timings as JSON, device, OCR engine, platform and worker counts, grouped by a `chew_id`. It follows the `telemetry` setting and is purged and relocated with an investigation, like `calls`. The sample's prepared files are not recorded.

Tradeoff: the store now also lists every file read, not only those sent to a model, so it names more of a reporter's documents. Step timings are kept as JSON rather than columns, so a new step needs no schema change but queries use `json_extract`. Nothing in an investigation changes, so no migration.

### D437 — Add documents reads everything in one job

*2026-12-16.* The Add documents dialog started one reading job per chosen file or folder, one after another. Each job started Python, loaded Docling's models and loaded GLiNER again, and read only its own file, so a batch of single files never read two at once. On a live test with eight PDFs (2 to 102 pages) on an Apple-silicon Mac, GLiNER's per-file cost was about 9 seconds even on a 2-page file, and the run took about twice the reading time. The dialog now reads everything in one `chew` job (`waiting` takes `incoming/` along). GLiNER now loads once per reading. Moving it to the GPU was tried and turned off after measuring (D439); `names_device` records where it ran, in the queue file's metadata and the `reads` table.

Tradeoff: the dialog's reading log no longer lists the chosen items one by one, only the files; a failure of the job (not of one file, which is set aside as before) now covers every chosen item. Slices of a large PDF still start fresh processes: they already run side by side, so warm slices would save a few seconds a file for several more resident copies of Docling's models. Nothing stored changes in a way a migration would need: `names_device` is a new metadata key.

### D438 — Post-processing sends the independent calls of one step side by side

*2026-12-16.* A large batch's entity synthesis and reconciliation are split into several calls (#696), and they went out one after another, though each synthesis chunk holds different entities and a reconcile round applies nothing until all its slices have answered. They now go out together, at most five at once (`_POST_CALL_CONCURRENCY`), or the subscription's three where calls draw on a shared Claude subscription (D421); the merged entities' contradiction check does the same. What depends on an earlier answer stays in order: a same-name group's later rounds, the follow-up check after merges, and the stages themselves, since synthesis reads what reconciliation merged and the briefing reads everything before it. A failure stops calls not yet sent, as before; synthesis still keeps the chunks that answered.

Tradeoff: the spending limit is checked as each call starts, so up to five calls already under way can carry a run past it, where one could before (D324). The gain shows only on a batch large enough to need several calls in a step, and is unmeasured. Nothing stored changes, so no migration.

### D439 — On the Mac's GPU, Docling reads one file at a time, and GLiNER stays on the CPU

*2026-12-16.* With D437 a batch's files were read three at a time, each worker's Docling (and its slices) on the GPU beside GLiNER. On a live test (8 PDFs of 2 to 102 pages, an M4 Pro with 24 GB) a 4-page file read in under 8 seconds alone stalled until the 10-minute file limit, holding the batch for the whole of it, and the other files read slower than one at a time. Where Docling runs on the GPU (D435), conversions now go one at a time; the threads stay, so GLiNER for one file overlaps the next file's reading, and a slice-split file still reads its slices side by side. GLiNER's recorded time now names its one-time model load (`names_load`) and its wait for the GPU (`names_wait`), which the live figures had folded in. With those split out, the same eight files showed GLiNER on the GPU doing 2 to 4 seconds of work on the short files and 41 to 48 seconds on the two long ones, against roughly 0 to 2 and 34 seconds on the CPU (each earlier CPU figure less the model's load), so GLiNER stays on the CPU (`harvest._GLINER_ON_GPU`, off). Reading the batch took about 3 minutes, against about 4.5 with a job per file.

Tradeoff: the cause of the stall was not confirmed (no error from the worker, only the time limit); GPU contention is inferred from it happening only once several files shared the GPU. On a Mac with plenty of memory, two at a time might be faster; the `reads` table will show. On the CPU nothing changes.

### D440 — An engine update is not shown as a failure to start

*2026-12-16.* After switching between two versions of the app on one computer (they share `~/.watchdog`, so each finds the engine the other installed), the gate flashed **Watchdog could not start its engine** before opening normally. The quiet update of D272 stops the backend on purpose: `start()` finds no usable engine, then `suspend` reports "Installing the engine…", both as an `error` status. The gate hid the update screen while that ran but still read the `error` as a failure. Which screen the gate shows is now one pure function (`gui/src/renderer/src/lib/gateScreen.ts`, unit-tested): a quiet update keeps the start-up card, now worded "Setting up the engine for this version…" (it also runs when two versions of the app take turns on one computer, not only after an update), a missing engine waits on that card until the engine's status is read (it always leads to setup, an update or a repair, never the failure card), and the backend's status is `starting` from the outset rather than `stopped`, so a window that asks before the app starts it is not shown a failure either. A quiet update now also needs `canInstall`, so an app that cannot install the update shows the update screen rather than a spinner that never ends.

Tradeoff: a backend that exits on its own, or a status of `stopped` after a clean exit, still shows the failure card at once; only the engine's own install path is hidden behind the start-up card, and a failed or cancelled install still brings its screen back.

### D441 — A cut-off Claude answer is split and retried, never continued

*2026-12-22.* Revises D104 for `claude-api`. Its continuation sent the partial answer back as a prefilled assistant turn, which Claude 4.6 and later reject with a 400, so it could not work on any Claude model in the catalogue. The 400 also replaced the truncation: the error was not marked `truncated`, so a cut-off section failed its document instead of being split in half (D175), and the first call's usage and cost were dropped. `claude-api` no longer continues; the truncation is reported as it is on OpenAI and Gemini, and the split takes over. DeepSeek still continues. The starvation check (D179) now also reads Claude's own total, `output_tokens`: it read only `completion_tokens`, which Claude doesn't send, so any cut-off answer with some thinking would have been called starved and retried at a lower effort instead of split.

Anthropic's Resumable Messages beta was considered instead and can't be used: a request with an output format gets a resumption token only directly after a server tool call, and every pipeline call sets a format and uses no server tools. Dropping the format to qualify would bring back malformed JSON (`benchmarks/2026-11-10-enforced-json-replay-results.md`). No migration: nothing stored changes.

Tradeoff: a cut-off answer's output is paid for and thrown away. Shown with stubbed responses only, not a live cut-off call.

### D442 — Haiku- and Sonnet-level models only, each provider's newest; settings naming a replaced model move to its successor

*2026-12-23.* Owner's direction: Watchdog needs nothing above the level of Claude's Haiku and Sonnet, and should default to each provider's latest models. Read from the vendors' pages that day. Claude Sonnet 5.6 replaces 5.5 (same prices); Haiku 5.5 is still the newest Haiku. OpenAI: GPT-6 Luna stays, GPT-6.1 Terra ($1 / $5) joins as the Sonnet-level choice, and GPT-5.6 Luna, kept in D310 for a recommendation D315 has since replaced, goes. Gemini: Helium ($1.50 / $7.50) replaces 3.8 Flash, which costs the same from 1 January, and becomes the model a first Gemini key adopts; 3.5 Flash-Lite is still the newest Flash-Lite. DeepSeek's two ids and prices are unchanged. "Level" is read from each vendor's own positioning and price, not a measurement: GPT-6.2 Sol costs what Sonnet does but is the tier above Terra (D311), and Gemini 4 Neon and Carbon cost more than Sonnet.

A model that leaves the catalogue is replaced in the reporter's saved settings when they are read (`defaults.REPLACED_MODELS`), an exception to D301: `sonnet-5.5` would otherwise stop every run, and a removed OpenAI or Gemini id would run without a price, so no spending limit would count it. `claude-agent-sdk` is floored at 0.2.201, the first release whose bundled Claude Code names Sonnet 5.6.

Tradeoff: none of the three new models has been benchmarked, so the Sonnet and Gemini figures in the docs describe their predecessors. A stage with no effort set thinks less on Sonnet than before (its default is `medium`, 5.5's was `high`) and more on Gemini (`high`, 3.8 Flash's was `medium`). A version-pinned setting no longer holds a model once it is replaced. Usage shows past calls to removed models by raw id, and the long-prompt migration (D366) no longer reprices GPT-5.6 Luna calls in an investigation that has not run it.

### D443 — Folding a month-only event into its day keeps the date ranges, and lost ones are put back

*2026-12-23.* Cross-precision reconciliation (D63) leaves date ranges out of what it compares (D330), but `timeline.apply_precision_matches` then rewrote the month's files from the compared records alone. One match deleted every range filed under that month or starting on any of its days, without a word. It now writes back every line it did not compare as it stood, and touches only the day files a match changed. The free migration `2026-12-timeline-ranges` puts lost ranges back from the committed facts, staged as raw records for the next deduplication.

Tradeoff: the migration treats a range as lost only when no timeline record has the same two ends, so a range lost while another document's identical range survived stays missing. One the model had folded into a single-date event comes back as a near-duplicate line until the next deduplication looks at it.

### D444 — A provider outage or spending cap stops the run; it never fails the documents

*2026-12-23.* Every model error that was not a 429 or an auth failure counted as the document's own: with the connection down, or Anthropic answering 529, each queued document was tried whole, tried again in sections, and moved to `_failed/`. The same happened at a spending cap set in the Claude Console, which arrives as an HTTP 400. `ProviderUnavailableError` now covers an outage (no connection, 502, 503, 529, an `overloaded_error` partway through a streamed answer, and Claude Code's wording for them). It is a subclass of `RateLimitError`, so every place that keeps documents queued for a rate limit keeps them for an outage, with its own waits. Both of Anthropic's caps (the Console's, and the monthly one of the account's tier, a 429) are read as billing errors, since waiting does not clear them. An answer that breaks off partway for a passing reason is asked for again up to twice, because the SDK retries only a request that fails to start.

Tradeoff: HTTP 500, 504, a read timeout and a connection dropped partway through three tries stay the document's own failure, since one request can cause them and must not hold up the queue; an outage that shows only as those still quarantines documents. Retrying a broken-off answer can pay twice for the part already written. The caps are recognized by Anthropic's documented wording, so a change of wording would bring the old behaviour back for them.

### D445 — A long document's saved sections are reused only with the settings that made them

*2026-12-23.* A section's checkpoint (D157) was trusted on its boundaries alone. After a failed or stopped run, a retry on another model, effort, record skill or brief replayed the earlier sections, and the finished document was stamped with the retry's model and skill, so its provenance was wrong. Each checkpoint now keeps what the extraction depended on (`orchestrate._section_basis`: model, effort, whether it was verified, and hashes of the skill, brief and sidecar), and a mismatch extracts the section again.

Tradeoff: editing the brief or the document's details between a stop and a retry now pays for the finished sections again. Checkpoints written by an earlier version carry no settings and are not reused, so one interrupted document may be read again once after updating. No migration: a committed document records only the retry's settings, so past mismatches cannot be told apart.

### D446 — A document's sidecar goes to every section of a long document

*2026-12-23.* The sidecar (source, date obtained and the reporter's notes, D121) was in the whole-document extraction prompt but in none of the section prompts, so notes on a document long enough to be split reached only the closing summary call. The docs promise the notes to the extraction model whatever the length. Every section's prompt now carries it, in the same words and place as the whole-document prompt, and the size reserved for each section counts it.

Tradeoff: the notes are paid for once per section, and a very long note leaves slightly less room for the document in each. An extraction-prompt change, unmeasured, but only for sectioned documents that have a sidecar. No migration: a document already extracted without its notes needs processing again to use them.

### D447 — A pending batch is settled by every run, whatever model is chosen now

*2026-12-23.* A submitted batch was looked for only while a batch model was still the extraction model. After a switch to a live model, a run sent every document in the batch again, at full price, and left the batch uncollected; after a switch to the other provider's batch model, the pending batch was polled with the wrong provider's key. Every run now checks for a pending batch first (`_collect_pending_batch`), with the key of the provider recorded in its state (the app passes that key to the run too), collects it when it is ready, and extracts everything else as usual. A batch that is not ready, or cannot be checked, keeps its documents: they are left out of the run, its count and its estimate, and the run says so. The state now records the label of the key used, never the key, so that message can name the account.

A state older than 29 days, the time Anthropic keeps results, that cannot be collected is given up, and its documents go back to the queue. No migration: a state without `key_label` works as before.

Tradeoff: if the key a batch was submitted with is gone for good, its documents wait up to 29 days. Releasing them sooner would risk paying twice on what may be a temporary failure. The verification pass is not run on documents collected this way, as it never was for a batch.

### D448 — A rate limit lets calls under way finish, and a short one is waited out in the call

*2026-12-23.* One 429 cancelled every extraction in flight. The provider bills those calls whether or not the answer is read, so with five documents at once a limit could throw away four paid answers, and the next run sent them again. A rate limit or an outage (D444) now starts nothing new, as a spending limit does (D324), and leaves calls already sent to finish; a sectioned document stops at its next checkpoint, with its finished sections kept. **Stop** still cancels them. So does a refused key or account: one of its causes is a subscription call moving to paid extra usage the reporter has not allowed (D406), where a call left running could cost more.

The OpenAI-compatible route also raised on the first 429 even when the response said to try again in a second. It now waits, at most 60 seconds at a time and three times, when the provider gives a time (`retry-after-ms`, `retry-after`, Gemini's `retryDelay`, OpenAI's `x-ratelimit-reset-tokens`). With no time given, or a longer one, it stops the run as before, and a longer one is kept as `resets_at` so **Wait out rate limits** sleeps for the right time. No migration: nothing stored changes.

Tradeoff: a run stopped by a rate limit can take a few more minutes to end while a long answer finishes. Header and body formats are from the providers' documentation, not from a live 429.

### D449 — The token budget is read as the run goes, and only admitted documents reserve it

*2026-12-23.* Revises D185. On `auto` the budget is the limit the provider reports with each answer, but it was read once, before the first call, when no answer had come back. So it was always unset, and a run never held a document back unless `extract_token_budget` was set by hand, though the docs and the setting's help said it did. `_admit` now reads it at every check, and a document is checked when it gets one of the run's slots rather than when it is queued, so only the first few start ungated.

Two faults that the unset budget had hidden are fixed with it. Every queued document reserved its tokens before it was admitted, so on a long queue the waiting documents counted one another and all sat out the five-minute cap; a document now reserves only as it is admitted. And a long document reserved its whole length, which could hold everything else until it finished, though it is sent a section at a time; it now counts as one section. No migration: nothing stored changes.

Tradeoff: on an account with a low tokens-per-minute limit a run may now start documents more slowly than before, in place of hitting the limit and stopping. Several sections of one document side by side (D429) count as one, so a rate limit can still be met; D448 handles that. Measured with stubbed calls only.

### D450 — A set-aside file is reported once, by the reading that set it aside

*2026-12-23.* The pause before sending listed everything in `incoming/failed/` and `incoming/skipped/`, which nothing empties on its own, so one duplicate was announced again on every later run. The `chew` operation now returns the files it set aside and the pause names only those. The folders are still listed on the Documents screen, where **Remove** now also covers `incoming/skipped/`, through the system trash as D363 does for unreadable files. Watchdog does not delete a duplicate by itself: the folder also holds files with no readable text, which the reporter may want to check. A different file set aside under a name already there gets a number instead of replacing it, and a duplicate's sidecar goes with it rather than staying in `incoming/`, where the next file of that name would have taken its details.

Tradeoff: Remove clears the whole folder, duplicates and files with no text together. A reading that is stopped names nothing it set aside; the Documents screen does. No migration: files already set aside stay listed there and are no longer announced.

### D451 — A document's original and its text never share a path, and a retry or a merge loses nothing

*2026-12-23.* A Markdown original was replaced in `morgue/` by its own extracted text, since both were `<name>.md`; so was the text of `order.pdf` by that of `order.docx` in one folder. The text now goes to `<name>-text.md` when the plain name is taken, and `documents.json` records it as `text_path`. A document processed again keeps the place its original was filed in: a retry that chose another subject used to record a path the file was not at. The new extraction also replaces what the first gave the registry, timeline and requests instead of adding to it. What another document also states is put back, and an entity nothing supports any longer goes unless the reporter wrote in its note.

In a merge, the merged record's notes are carried to the end of the note, not to the first heading inside them. The merge log is written before the registry, as a commit does it, because the log is what leads the merged record's facts to the survivor. Merging a pair again after an undo replaces the undone entry; left marked undone, it kept those facts off the survivor.

The free migration `2026-12-misplaced-originals` finds originals recorded at a wrong path by name and SHA-256.

Tradeoff: an original stays under its first subject's folder even when a retry names a better one. Earlier damage is only partly repaired: a Markdown original already replaced, notes already dropped by a merge, and leftovers of earlier retries are not brought back or removed.

### D452 — Files are replaced whole, and a damaged record file is never written over

*2026-12-23.* Readers of the registry treat a file they can't parse as empty, so a screen still opens. The next write then saved that emptiness over the file: a cut-off `entities.json` became an investigation with only the latest batch in it. `json_io.write_records`, the one writer of record files, now raises `RecordsDamaged` instead, and an operation that calls a model or reads documents checks before it starts. Settings → Check vaults reports the file, and `repair-records` puts back its last good version from history, keeping the damaged copy in `.watchdog/damaged/`. Every note, timeline file and extraction is written through `write_text_atomic`: a temporary file, confirmed on disk when nothing could rebuild it, then a rename.

Tradeoff: one damaged file stops the whole investigation from changing until it is repaired, where before it carried on with the loss hidden. A repair returns to the last recorded version, so a change made after it is lost. No migration: no stored format changes.

### D453 — Text typed outside a note's Notes section is moved into it

*2026-12-23.* Entity and document notes are rendered whole (D280), so anything a reporter typed above `## Notes` in Obsidian, or under a heading they had renamed, was erased by the next rewrite. Each note now carries `note_check` in its frontmatter, a hash of the part Watchdog wrote. When it no longer matches, the added or changed lines are found against the last version in history and moved to the end of Notes, under a dated line saying so (`pipeline/own_text.py`). Without that version, the lines the new note lacks are kept, which can include old lines of Watchdog's own. A page the reporter made at a path a new entity takes is kept the same way.

Tradeoff: changes to the frontmatter are not carried (Obsidian rewrites it by itself), and a line the reporter deleted comes back. No migration: a note without `note_check` is compared with its history until its next rewrite adds one.

### D454 — The app refuses to save over a change it has not shown, and a move never lands on another investigation

*2026-12-23.* The app saved the text in its editor over whatever the file held by then, so words typed in Obsidian, or a brief Claude had just updated, were replaced without a word. `vault.saveNotes` and `vault.writeFile` now take the text the editor started from and answer `changed`, with the current text, when the file holds something else; the reporter keeps both, theirs or the other. The preload now rejects a failed call with a plain object, because `contextBridge` strips everything but the message from an `Error`: no screen had ever received a failure's `code`, so a save made while a run held the notes failed instead of waiting. Moving an investigation refuses a folder that already holds another one, any existing target and its own subfolder. Renaming to a name with the same slug (a change of capitals) leaves the folder alone.

Tradeoff: the reporter has to choose, since the two texts are not merged automatically. No migration: nothing stored changes.

### D460 — Research sessions add to the download list through a tool; a new memo never replaces one

*2026-12-23.* A web research session kept its sources by rewriting `.watchdog/research/queue.tsv` whole with Write. The file is shared by every session and is not in version history, so a second session that started its own list erased the first one's undownloaded sources without a word, and a download rewrote it from what it had read minutes earlier, dropping anything queued meanwhile. Sessions now use `research_queue`, which adds rows under a lock, skips what is queued or captured, and takes back only what the same conversation added; the download and the reporter's Remove take off only their own rows. `.watchdog/research/` is no longer a path a session may write, and `research_seen` lists queued addresses too. The research memo and the connections report were named by date alone, so a second one that day erased the first: memo names now carry the subject, and the edit guard refuses a Write over any existing `briefings/` page (Edit still changes one). No migration: the file's format is unchanged.

Tradeoff: a resumed conversation can no longer take back what it queued before it was closed, and the app removes a source from the list only once its download has failed, so such a source is downloaded with the rest. A session that wants to rewrite its own memo has to edit it in parts or save another.

### D461 — Refreshing an entity rewrites its summary only, never its timeline

*2026-12-23.* `/watchdog-entity` had a session list the entity's events again and stored that list over the entity's `timeline_events`. The list came from prose, so it lost dates that were ranges, page numbers and sources, kept any source id Claude typed, and an empty list erased the timeline; the permission card said only how many events there would be. The timeline is built by code from the dated facts (D26), so a session has nothing to add to it. `write_entity` now takes a summary alone. The summary keeps its fact links, which the old code broke, and the tool reports links that name no fact, and a summary with none. The earlier analysis keeps the map its short citations need. The free migration `2026-12-entity-timelines` puts back recorded events missing from an entity's timeline.

Tradeoff: events a session added in an earlier refresh stay, since nothing marks them, so a reworded one can sit beside the recorded fact it came from.

### D462 — A session's look-up tools say what they leave out and how to reach it

*2026-12-23.* Several of D414 and D415's limits were silent, so a session could answer from part of the record believing it had all of it. `read_page` listed at most twelve facts of a page; it now lists all of them, and counts any past the reply's room (`facts` takes `page` and `start` to list those). A page over the reply limit, which a text or Word file always is when long, could not be read past its start: `read_page` and `read_background` now return `next_start`. A run of pages without text ended the reading; `next_page` is now the next page that has text. A date range in `facts` dropped facts with no date, and no date on their document, without a word; it now counts them. `contains` matches a figure whole, so 5,000 no longer finds 4,125,000. A search passage carries the document it came from (`doc`, the index file's name), so two documents with one filename keep their own facts and a filter picks the right one; the cached index rebuilds itself on the next search, so no migration is needed.

Tradeoff: part of a figure (41,306 for 41,306,825) no longer matches in `facts`. A page of `read_page` holds a little less text (34,000 characters, from 40,000) to leave room for its facts.

### D463 — The investigation's integrity check is code, and "first seen" means a document's date

*2026-12-23.* `/watchdog-health` had a session compare the registry with every note by hand. It built document paths wrongly (`documents/` twice), so it would have reported every document note missing, and it could not read the registry of a larger investigation at all. `watchdog/health.py` now does the comparison and the session explains the result (the `check_vault` tool). A link to an entity a relationship names but no document profiled is counted apart from dead links: it is a lead, not damage. `/watchdog-surface` read `date_first_seen`, the day a record was added to Watchdog, as an entity's first appearance, so its "timeline anomalies" and "dormant entities" were noise. It now uses the dates of the documents that name the entity (`first_document`, `last_document`, and `quiet` for three years or more between two of them).

Tradeoff: the three-year gap is a judgement, and a gap can be in the investigation rather than in the entity's life; the command says so.

### D464 — Commands look records up through tools, never by reading the registry files

*2026-12-23.* The commands began by reading `manifest.json`, `documents.json` or `entities.json` whole. Claude Code refuses to read a file over 256 KB: `entities.json` passed that at 215 entities and all three did at 2,159, and `leads` returned a list too long for one reply. `find_entities` and `find_documents` list records by filter, a part at a time, and `leads` gives each kind's count and first items, then the rest by `kind`. The commands and the vault's instructions point at them. Entities the reporter removed are left out, as in the app's views (D326), and counted.

Tradeoff: a session that wants the whole list of a large investigation pages through it, at a token cost it can see.

### D465 — Saving a page never drops a session's text silently, and a page of figures needs a source

*2026-12-23.* `save_page` puts the reporter's Notes back over everything after `## Notes`, which runs to the end of the file (D296). A section a session added below that heading was dropped while the tool reported success. Such a section is now moved above the Notes, and any other new text found inside them is reported as left out. A section already in the reporter's own Notes is theirs and stays. The citation check also passed a page that states amounts or dates and cites nothing; `save_page` now asks for a source in that case. A page with any citation still passes, since a sentence without one is allowed (D283), and a records-request draft is exempt.

Tradeoff: the check is per page, so one citation is enough to pass it.

### D466 — A record skill's relationships join two entities; everything else is a fact

*2026-12-23.* About a third of the relationships the record skills asked for pointed at things the extractor has no entity type for: a statement, a vote, a statute, a finding, a contract, a payment. Such a role is dropped, resolved to the wrong record, or makes the model invent an entity to hold it. Each skill now lists relationships between the six entity types only, and names the rest under "Record these as facts". Three skills also asked for comparisons with other documents, which an extraction cannot see (D118): they now capture what the document itself says and log a lead. `lobbying-records` gave the wrong length for the federal ban on former ministerial staff: it is five years (Lobbying Act, s. 10.11). A test holds the relationship lists to entities. Existing investigations are unchanged; no migration, since only a new extraction reads a skill.

Tradeoff: not measured. A role the old lists produced by accident may now be a fact only.

### D470 — The same words on two dates are two facts

*2026-12-23.* When a long document's sections were joined, facts were folded by their wording alone, so a payment described in the same words on three dates kept one date and lost two. The fold now compares the wording and the date, the date as code reads it ("March 1, 2021" and "2021-03-01" are one). A copy with no date still folds onto a dated one, since overlapping sections print the same fact with and without it.

Tradeoff: a model that dates one event differently in two overlapping sections now leaves two facts where it left one; the timeline's own deduplication and the reporter can see both. Facts already dropped are in no stored record, so there is nothing to migrate: only reprocessing the document brings them back.

### D471 — A date with two readings is never settled by a default

*2026-12-23.* Four more wordings were read as a date they do not state. A two-digit year took `dateparser`'s century, so a birth date printed "3-Mar-65" became 2065: a two-digit year that would land in the future is now `date_pending: "century"` with both readings, and the date pass may answer only one of them. "The 1990s" became 1990 and "c. 1990" lost its "circa"; both now go to the pass, which may answer within the decade. An answer to a date printed with a two-digit year must end in those digits. A date in ISO shape that is not on the calendar (2021-02-30) went into the timeline as it was; the fact now keeps the wording and no date, with a warning.

Tradeoff: more dates go to the pass, a small cost. A two-digit year that is not in the future is still read as this century ("3-Mar-21"), which is wrong for an old record; sending every one to the model was judged worse. No migration: a stored date does not say it came from a two-digit year unless its `date_text` does, and re-reading those could undo an answer the reporter has seen.

### D472 — The document's own date is read like a fact's

*2026-12-23.* `date_of_document` was stored exactly as the model gave it, so "March 3, 2021" sorted under M, matched no date filter in a session's look-ups and gave the date pass no year to work from. It now goes through `dates.py` with the facts' rules, using the document's own day and month order for an ambiguous one, with the printed wording kept in `date_of_document_text`. It gets no model pass: one that code cannot settle stays as printed, and the app shows it as printed rather than letting the browser guess. Everything that sorts, filters or compares by it reads it through `dates.placed`.

Tradeoff: an ambiguous date with nothing to settle it is placed at its year only. No migration: documents already stored keep the printed wording, and `placed` reads that the same way wherever it is used.

### D473 — A text file is read in the encoding it was saved in, and codes are never read as text

*2026-12-23.* Every `.txt` and `.csv` was read as UTF-8 with replacement characters, so a CSV saved by Excel lost each accent ("J�r�me") and one saved as Unicode text became noise. `pipeline/text_encoding.py` now decides: a byte-order mark, UTF-16 by its zero bytes, strict UTF-8, then cp1252 or Mac Roman, whichever puts accented letters inside words and punctuation outside them. A file in neither goes to `charset_normalizer`'s guess, which comes with Docling. An `.htm` page was read as raw HTML, and `.rtf` and email files as their own markup, because an unknown suffix is read as text; Docling now converts them, and one it cannot convert is refused with what to do rather than read as codes.

Tradeoff: cp1252 and Mac Roman can only be told apart by how the result reads, so a file with one or two accents can be read wrong. An email's attachments are not read, and the docs say to add them separately. No migration: the text is only read again by adding the original again.

### D474 — Pages that gave no text are counted and named

*2026-12-23.* A page Docling found nothing on was dropped without a word, and a short PDF's page count was that of its last page with text, so a missed page left no trace. The page count is now the file's own, and the pages with no text are recorded and shown on the document's Details tab and in the reading log, as are scanned pages whose OCR'd lines average under 0.5 confidence (Docling's own "poor" grade). They are kept with the extraction, not in the registry, since nothing decides by them.

Tradeoff: they are a line of detail, not a warning, because most are blank pages. A trailing blank page now counts toward the skipped-pages check's length. No migration: documents already read did not record them.

### D475 — A scan with a stamp typed over it is read by OCR

*2026-12-23.* A page with any text layer kept it, so a scan carrying an e-filing stamp or a running header was not forced to full-page OCR and was recorded as not scanned: no text positions, no second reading in its language, and a false warning that the file was made after the date on it. A page whose images cover at least 70% of it and whose text layer has 40 words or fewer is now read like any other scan. The images' areas are added up, since some scanners store strips.

Tradeoff: a full-page photograph with a caption, such as a report's cover, looks the same and is read by OCR too. In the benchmark corpus that is one page of the 204 checked, a back cover with an address. Both numbers are judgement.

### D476 — Two kinds of bad text layer that look like words

*2026-12-23.* The garble signals (D189) read shapes, so two bad layers passed. A font whose codes are shifted gives words in no language ("Wkh frpsdqb"): the language detector has a class for that, and on a page made mostly of whole words its verdict is decisive alone, an exception to two signals agreeing because no real page reads that way. Lists of codes are not judged. A scan's own embedded OCR can be poor ("c0ntractor", "0f"): when a page is mostly a picture and at least 3% of its words, and four, have a digit where a letter belongs, it is read again.

Tradeoff: a poor OCR layer that confuses letters only ("tbe", "aud") still passes. No page of the benchmark corpus is flagged by either check. Thresholds are judgement, on invented text.

### D477 — An image file is read by the configured OCR engine

*2026-12-23.* A photograph or a scanned image was read by Docling's own automatic choice of engine, which ignored the OCR engine setting and D382's fix for upside-down lines; only a second reading in another language used the setting. Images now use the same engine and options as a scanned PDF page, and an engine that is set but not installed stops the file with its message, as it does a PDF.

Tradeoff: someone who set Tesseract for PDFs will see images read by it too. Images already read are not read again.

### D478 — Accents and hyphens never keep one name as two

*2026-12-23.* A name's comparison key kept accents and dropped hyphens, so "Hydro-Québec", "Hydro-Quebec" and "Hydro Québec" were three bodies, and blocking never offered the first and last as a pair. `entity_norm` now folds a Latin letter's accents and reads a hyphen as a space, and a hyphenated name also answers to its closed-up spelling ("Wal-Mart", "Wal Mart", "Walmart"). A person's hyphenated given name equals the same words with a space, but "Jean Roy" is no longer offered as a short form of "Jean-Pierre Roy": a compound name is a name of its own. Marks in other scripts are kept, since they can make another letter (й, が). A hyphenated role stays one word, so a vice-president does not match a president.

Tradeoff: two names that differ only by an accent, such as "Côté" and "Cote", are now one spelling; for people that still only leads to a question. The migration `2026-12-matching-rules` applies this and the next two entries to stored records without a model call: merges code can make, new Review pairs, and the rest carried to the next run.

### D479 — Different numbers are a question for the reporter, and numbers are compared by kind

*2026-12-23.* Two records with one name and two "registration" numbers were kept apart in silence, though the label covered a corporation number and a business number, a driver's licence and a realtor's. Numbers are now kept by kind and normalized: a business number without its program account (RC0001), a corporation number without leading zeros or its check digit, a court file without its office suffix. Numbers of different kinds say nothing about each other. Two different ones of the same kind make the pair a "possible same" item with both numbers shown, never a merge, whatever a group or a third record says. A company's licences and a property's parcels are exempt, since one thing holds several. The reverse was missed too: a company that changed its name was never compared with its old record. Organizations and people given one number under different names now reach Review.

Tradeoff: a trial and its appeal, or two suits with the same parties, are now asked about once each. Looking for a number under another name reads every stored extraction, only when the batch gave a number. A number filed under the wrong record can raise a false question, which is why it never merges.

### D480 — A proper name that many things share does not merge on its own, and a surname is not a title

*2026-12-23.* Revises D401. "Lot 12", "Room 200", "Motion 3", "Human Resources Department" and "100 Main Street" are proper names, and still name a different thing in each lease or town, so code no longer joins two records on one of them, even where the documents marked it proper; the model compares their facts. A short number with a word for what is numbered, a department or committee named for one common subject, and a common or numbered street with no town count. Such an address no longer makes two John Smiths one person either. In people's names, "Q.C.", "Ph.D.", "CPA, CA", "avocat" and offices after a comma are dropped, and so is a leading "Me" or "Juge"; a title at the end is dropped only if it can never be a surname. Before, Amartya Sen and Aaron Judge were read as "Amartya" and "Aaron".

Tradeoff: more pairs go to the model where one investigation really has one Lot 12. The word lists are judgement, in English with a little French.

### D481 — A party's role in a case is never a name to match on, and old merges made on one are shown, not undone

*2026-12-23.* Extraction sometimes records "Defendant by Counterclaim" or "the proposed Garnishee" as another name of a company. `is_distinctive` took it for a specific name, so code joined unrelated parties of different lawsuits, and the survivor kept the label and drew in the next one. People with a shared role or address were joined the same way. `role_labels.is_role_label` recognizes a name made only of party words and their qualifiers, in English and French. Such an alias no longer brings two records together, supports a verdict or reaches the reconcile model; it stays on the record, where it is true of that document. Two records known only by a role are the model's question. Between sections of one document a role joins records only when one of them has no other name and one record holds that role. The extraction prompt now says a role is not an alias.

Merges already made this way are found by reading the merge log (`merge_doubts.find`), with the later ones that filed the same wrongly joined name under the same survivor, and listed in Review → Merges with **Undo merge** and **Keep merged**. They are not undone automatically: two records can share a role and still be one company, and a split leaves the reporter's notes and summary on the survivor. Nothing stored changes, so there is no migration.

Tradeoff: the word list is closed, so an unlisted role can still pass as a name, and a body really called only "The Company" is matched by the model or by hand. A merge the model made after comparing facts is not listed. A company whose joined records are split one by one can come back as two records, which the next run compares as any same-name pair.

### D482 — No backdrop blur in the app

*2026-12-23.* On a Mac, the window sometimes drew one or two frames without its blurred layers while documents were read: the dialog, its scrim, the job card above them and the top bar vanished and came straight back. Moving reading off the GPU and going back to an older Electron did not stop it. Turning off Chromium's GPU drawing (`--disable-gpu`) did, and so did removing every `backdrop-filter`. So the dialog scrim, the top bar, the command palette, the drop overlay, the Documents toolbar and badges, and the network panel use plain, slightly more solid backgrounds, and the scrim is a little darker to keep a dialog standing out.

Tradeoff: no frosted look. Measured on one Mac in two clean runs against a flash in every recent run before, so likely rather than proven; adding a blur back should be checked against a long reading run on a Mac.

### D483 — Obsidian's vault list is writable under folder access, and Open in Obsidian lists a missing investigation

*2026-12-23.* Folder access (D268) refused the engine's write to Obsidian's vault list (`obsidian.json`, in the home folder but in no allowed folder), and `obsidian.register` swallowed the error, so no investigation created under the app since folder access arrived was added to Obsidian: **Open in Obsidian** said "Vault not found" even with Obsidian closed, which D418 had put down to a running Obsidian. Now `access.write_allowed` lets through that one file, never the rest of Obsidian's folder; `register` writes only where Obsidian has run (its folder exists) and logs a failure instead of hiding it; and the app's main process, which folder access does not cover, adds an investigation missing from the list when **Open in Obsidian** is chosen, so the ones made in the meantime, and any made before Obsidian was installed, are listed the first time they are opened. Tests point the list into their own folder, since some had been adding their scratch folders to the developer's real list.

Tradeoff: a write outside the allowed folders, though to one named file whose only content is a list of folders. Whether D418's running-Obsidian explanation holds at all is still unconfirmed; its warning stays.

### D484 — A document opens on its summary, and a long document's summary knows what is inferred

*2026-12-23.* Every document already had a stored summary, but the screen opened on its list of facts, and the Summary tab repeated the summary, the facts and the entities from the note. A document opened on its own now starts with the summary, shown once; one opened at a page, from a citation or a search result, still starts with its facts. A document read in sections has its summary written from its facts alone, and that call was not told which were inferred, so it stated them as findings. They are now marked, the prompt says to word them as inferences or leave them out, and the copied-facts fallback skips them.

Tradeoff: the facts are one click further away when a document is opened from a list. Summaries already stored are not rewritten; they were written without the marks. No migration: nothing stored changes shape.

### D485 — The briefing is a short account with a headline, not seven lists

*2026-12-23.* The briefing's schema asked for what came in, new entities, connections, leads, anomalies, patterns and open questions, so the model filled seven lists and never said what the documents came down to; reporters asked Claude for a summary right after reading it. It now returns a headline (also the briefing's title in Reports and on the Overview), an account with headings the material suggests, what the documents don't say, and at most three next steps, within a length code sets from the batch's size (200 to 350 words). The headings are free because a lawsuit, a group of companies and an unrelated pile need different ones. It is given each document's stored summary, which it never saw before, and the titles already in the investigation, so it stops asking for documents the reporter has. What code knows, code writes: the counts of what went to Review, and each document folded on its own summary.

Tradeoff: entity lists and minor findings no longer appear in a briefing; they are in Entities, Review and each document. The length and the three-step limit are judgement: code caps the steps and records the word count, but does not cut the account. No migration: earlier briefings stay as they were written and are still listed by what their run added.

### D486 — A fact two sections read on their shared page is kept once, even when they word it differently

*2026-12-23.* Consecutive sections of a long document overlap by whole pages, and each call words a shared page's facts its own way, so the merge's exact-text check kept both. The merge now joins two facts when they come from different sections, cite the same page, print the same figures, do not carry two different dates, and one says what the other says by the second read's own test (`verify.is_restatement`). The fuller wording is kept, with both facts' entity tags. Facts from one section are never joined with each other. Measured in `benchmarks/2026-12-23-sonnet-5.6-second-read-sections-results.md`.

Tradeoff: a minor detail that only the shorter wording carried is lost with it, and a repeat reworded past what shared words can show is still kept twice. No migration: the section answers are not stored, so documents already extracted keep what they have until they are extracted again.

### D487 — The second read's notes about its own checking are dropped in code; its prompt and threshold stay

*2026-12-23.* The second read sometimes returned a remark about its own check as a fact ("extracted facts already cover this, so no addition"), and it reached the reporter's records. `verify._sanitize` now drops a candidate that uses those phrases. A rewritten prompt meant to stop such notes, repeats and trivia was tried on the same extractions as the current one, three runs: it cut neither repeats nor trivia, so it was not adopted. `_CONTAINMENT_SUPPRESS` stays at 0.6 (#670): 0.5 would drop four more poor additions in three runs, and useful facts are lost by 0.4.

Tradeoff: the phrase list is closed, so a note worded another way still gets through (one of five did). No migration: notes already stored are few, and a reporter can remove one.

### D488 — A reporter can keep documents as background, and Review sets aside what rests on them alone

*2026-12-23.* A large investigation holds documents kept just in case, and each added its leads, contradictions, requests and gaps to Review beside the ones the story rests on (#844). Ranking them by a guess at relevance could bury the wrong item, so the reporter says which documents are background, several at a time. An item is set aside only when every document it rests on is background; one other document keeps it. Watchlist alerts always stay, since the reporter named the term, and an item whose documents can't all be told stays too. Review says how many items were set aside and shows them on request. As with a removed entity (D326), it is a view over the records: facts, Search and every model input are unchanged.

Tradeoff: the reporter has to mark the documents; nothing is set aside until they do. Taking the mark off brings items back, and the next batch counts them as new (D327). A briefing can still mention a background document. No migration: a missing list means no document is background.

### D489 — The Timeline can be cut to key events by rule, and Everything stays the default

*2026-12-23.* A timeline of every dated fact gets crowded (#845). A Key events view keeps an event when the reporter verified its fact, when it matches the watchlist, or when it ties two of the investigation's main entities together (the most connected and the main subjects, the sets Start here ranks by, D327). The rest are folded into one line per month that opens in place, so nothing is hidden without a count. The rules are plain enough for a reporter to check, which a model's score for each event would not be, and they cost nothing. A background document's event (D488) needs one of the first two reasons.

Tradeoff: an important event about one lesser-known person is folded until the reporter verifies it or watches the name. The rule was set on the sample investigation, where it keeps 39 of 56 events; how much it cuts in a large one is unmeasured. No migration: nothing is stored.

### D490 — Investigations stay separate; what crosses them is a shared watchlist and a looser search

*2026-12-23.* Recognizing a person or company across investigations (#67) could have meant one registry of entities for all of them. That needs an identity that holds between records read independently, and a wrong join would carry one investigation's facts into another. Instead nothing is joined: a watchlist in `~/.watchdog/watchlist.md` is scanned for in every investigation, and the Every investigation search compares names more loosely, by initial, common short form, word order and legal ending, and marks each such hit as only similar. When a record holds a full name, only its full names are compared, so an initial in its aliases doesn't match everyone who shares it. The short forms are used by search alone, never by the identity tiers. A search by meaning across investigations runs on request, without the reranker.

Tradeoff: a misspelled name is not found, and each investigation still has its own record of the same person. The shared list has no history and stays on one computer; a shared term that matches is written into that investigation's alerts, so someone it is shared with can see it. No migration: nothing stored changes shape.

### D491 — `read_page` says which pages to look at, from what code can tell

*2026-12-23.* A session could already look at a page's image (D416), but nothing told it when the stored text had lost something (#183). `read_page` now marks such a page and says what was lost: a table whose columns ran together (more than half its lines are table rows and it is over 2.5 times its document's median length), a scan the OCR engine was unsure of (D474), or unreadable text (D392). On the benchmark corpus the table rule marks 2 of 209 pages, both really collapsed. It is worked out on read, so it covers documents already processed. Processing still sends no page images to a model: whether a vision model should read hard scans is the OCR comparison in #732.

Tradeoff: signatures, stamps and handwriting are not detected, so the reporter has to point to those. A fact extracted from a collapsed table keeps its figure; only a session that reads the page is warned. A collapsed table in a document of one or two pages is missed, having no usual length to compare with. No migration: nothing stored changes.

### D492 — A model sorts Review: a short list worth the reporter's time, and noise set aside with the reason

*2026-12-23.* Review held every contradiction, inferred link and document request alike, so a live investigation had hundreds and its reporter read none. A last post-processing pass now judges each open item once (`pipeline/worth.py`) and puts it on **Worth your time**, sets it aside (opposing parties' versions, a likely slip, a document already held, a repeat) or leaves it in its queue. The test for the list is whether settling the item could change what the reporter believes or does next. There is no fixed cap, because a cap either hides something or pads the list; the prompt raises the bar as it grows, and a second call chooses when a run proposes too many. An item leaves only when it is handled, the reporter moves it, or its document arrives, so newer items never push it off. The reporter's own placing is final. Setting aside is not resolving: every such item is listed with its reason and can be put back, since the model will sometimes be wrong. Watchlist alerts are not judged, because the reporter chose the terms. Leads are now called inferred links, and duplicates, merges and gaps are housekeeping. **Start here** (D327) stays only until an investigation has been sorted.

Migration `2026-12-review-worth` sorts what an investigation already holds, with its cost shown first.

Tradeoff: one or a few more calls a run, and a model now decides what the reporter sees first, so a real conflict taken for two sides of a dispute sits one click deeper. The prompts and thresholds are unmeasured (standing follow-ups).

### D493 — The time a document may take to read grows with its pages

*2026-12-23.* Reading any document in was stopped after 10 minutes, whatever its length, and no setting changed that. A 398-page report with a good text layer reached the limit on a four-core computer and was set aside as failed. A PDF now has 20 seconds a page when that is more than 10 minutes, as a recording already has four times its length (D273). The limit is there to stop a hung process, and each slice of a long PDF keeps its own.

Tradeoff: a hung reading of a very long file takes longer to be given up on. The 20 seconds is judgement, not fitted. No migration: a file that timed out can be tried again.

### D494 — The classifier sees three opening pages, not five; Haiku stays for classifying and finishing

*2026-12-23.* On 57 public documents of 31 types, three runs a setting, Haiku 5.5 picked the right type for 55 or 56 with three opening pages and 49 to 52 with five: later pages pull it toward what a document is about (a prison medical inspection read as healthcare licensing). Sonnet 5.6 did no better than Haiku at three pages (#531). For the finishing steps Sonnet found no more conflicts between documents and merged the same records; it wrote better summaries and briefings, for about 17 times the cost of the whole step, so the writing row is where to raise the model and the default stays (#432). Measured in `benchmarks/2026-12-23-post-processing-long-document-classifier-results.md`.

Tradeoff: a document that opens with three or more pages of covers or letters is classified on those; the setting (Classify pages) can be raised. No migration: a document already classified keeps its type.

### D495 — Haiku 5.5 is given less text per call than it could take, and dense text counts for more

*2026-12-23.* A 398-page report was extracted by Haiku 5.5 three times at each of two section sizes (#626). At about 47,000 est tokens of text a call, the most the long-prompt line allowed, it found 63 to 66 of 97 key facts; at about 28,000, 74 to 81, and the two longest corpus-v1 documents gained as well. So the catalogue has a new field, `section_text_tokens`, the most document text a call carries on a model measured to miss facts in more. Only Haiku 5.5 has it (43,250 real tokens, 35,000 est). It caps both the size at which a document is split and the size of a section; without it D202 and D370 stand. The same runs showed the whole-prompt plan was low on endnotes: chars/4 planned two calls at 84,000 tokens that were billed at 103,000 and 112,000, five times the price. Page text is now counted by content for the line (`chunking.content_est_tokens`, D394), which puts those calls within 3% of what was billed.

Tradeoff: a document between about 35,000 and 70,000 est tokens makes one more call and costs a few cents more, and more section edges mean more facts and entities to join. 35,000 is the one smaller size tried, not a fitted optimum. No migration: a document already extracted keeps its facts and can be re-extracted.

### D496 — Near copies are listed as one document, a summary can flag a wrongly joined record, and no leads file

*2026-12-23.* Three smaller sources of noise found in a live investigation. **Copies:** one form filed many times filled the Documents list, so documents matched by `near_duplicate_of` are listed behind the earliest of them, with **Show copies** to see them all, and Review answers a group at once. The grouping is worked out when read (`review.copy_roots`); nothing is merged or removed, and a match called **Different documents** joins nothing. **Wrong joins:** the synthesis model reads all of a record's facts together, so it is the first step able to see that two people are filed as one, and it was saying so inside summaries, where nobody acts on it. It now answers in `mixed`, and Review → Merges lists the record. It is a flag only: code never splits a record on it. **Leads files:** each run wrote `briefings/leads-<date>.md`, a copy of what Review shows, unread and out of date as soon as an item was handled. It is no longer written; files already there stay.

No migration: grouping reads what is stored, and `mixed` can only come from a model reading a record's facts again, which the next summary does. Rewriting every summary for it would cost more than it finds.

Tradeoff: a near copy that matters (the same form sent to a different person) is one click further away in Documents, and a wrong `mixed` answer is one more item to dismiss. The prompt is unmeasured (standing follow-ups).

### D497 — Facts are lines that open, and the Timeline opens on what the briefings and summaries cite

*2026-12-24.* The document, entity and timeline screens showed everything they held at once, and the reporter had stopped reading them. A fact is now two lines at most (three in the document reader's narrower pane), with its page and every warning or mark on it always in view; its passage, its entities and the check buttons are inside. An entity's page lists 10 facts (5 a document when grouped) and always any the reporter marked, and one with no summary shows its roles in place of an empty box. The Timeline opens on Key events, revising D489, which left it on Everything. A **cited** event is key: one whose fact a briefing or an entity's written summary cites, read from the citations in the text, since `fact_refs` lists every fact the model was shown. Two main names in one event (D489) counts only while no event in the investigation is cited: in one live investigation about a single person it kept nearly as many events as citations did, chosen for who they name and not for what happened.

No migration: all of it is read from what is stored.

Tradeoff: on that investigation 326 of 997 dated events are key, so an event no summary thought to cite is folded by default. The month line says how many are, the reporter's choice of Everything is remembered, and an entity's own timeline opens on Everything.

### D498 — One side's claim is written as that side's claim, in the fact itself

*2026-12-23.* By a rough keyword count on a live investigation, about half the facts taken from statements of claim, and about three-quarters of those from affidavits, carried no sign of who was asserting them, so a disputed allegation read like an established fact everywhere the fact appears on its own: an entity's page, the timeline, a summary, the briefing. The extraction prompt now asks for the claimant inside the fact's sentence, and the court-documents skill asks for what is alleged, the answer to it, what the court found, the outcome and the stage of the case. Summaries keep the attribution. The label is in the text rather than a new field because the text is what travels: every view, export, citation and later prompt shows it with no further change, and a field a view forgot to show would hide exactly the warning it holds. `basis` keeps its meaning (stated or reasoned), which is a different question from whether a claim is contested.

Tried on six real court filings (three pleadings that open or answer a case, a counterclaim and two rulings) with Haiku 5.5, one run each, outside the pipeline: by reading, disputed conduct that the stored facts of the two claims gave as plain fact (seven statements) was attributed every time. What stayed plain was background nobody appears to dispute, mostly the terms of agreements. One summary still gave a pleaded detail as fact.

No migration: rewording stored facts needs a model to read every document again and would change their ids, losing the reporter's marks. Processing a document again does it for that document.

Tradeoff: attributed facts are longer, and a bland procedural fact may pick up a needless "alleges". Nothing checks the wording in code.

### D499 — Figures keep their unit, a section never reports the rest of the document missing, and Haiku's sections are halved

*2026-12-24.* Checking stored facts against their pages found few plain errors (about 1%) but one systematic one: on statements headed "in thousands of dollars", Haiku 5.5 copied the printed digits without the unit about two times in three, so the fact read a thousand times too small once away from its page. The extraction prompt now asks for the unit beside each figure ("$41,250 thousand"), with the digits as printed, which keeps the figure check matching the page. In six runs after the change no figure lost its unit. The section prompt now says the rest of the document is read separately, because a section that ended just before a schedule reported the schedule as missing.

The same check answered what D495 left open, whether smaller sections add wrong facts: they did not. On a 398-page report, sections of 17,500 est tokens found 86 to 88 of 97 key items against 75 to 81 at 35,000. So the section budget is half the catalogue's `section_text_tokens`, the convention every other model already follows, while the size above which a document is split stays 35,000: on two documents of 47 and 70 pages the ranges overlapped, and splitting shorter ones was not tested. Figures in `benchmarks/2026-12-24-wrong-facts-section-size-results.md`.

No migration: a stored fact does not say which scale its page used, so the unit can only come back by processing the document again.

Tradeoff: a long document costs about half as much again to extract on Haiku and keeps about 40 to 50% more facts, which a reporter has to look through.

### D500 — A merge records which timeline events named the merged record

*2026-12-24.* Undoing a merge gave timeline events back by the tags on their facts. An event can also name someone its own fact does not, because a vaguer restatement of it was folded in and its names added; after an undo, such an event stayed with the survivor, so one person's event was left on another's timeline. A merge of two saved records now keeps, on its log entry's `undo.events`, a short key for each event that named the merged record and whether it named the survivor too, and an undo goes by that first.

No migration: the names a merge already replaced can't be recovered. Undoing a merge made earlier works as it did.

### D501 — Claude finishes an answer when the reporter leaves the screen

*2026-12-24.* Leaving Ask Claude closed the conversation, on the reasoning that an open session costs money. An idle one sends nothing; what closing did was throw away a paid answer whenever the reporter opened a document or followed a citation while waiting, and a first question cut off that way could not be reopened. A turn now runs to its end whichever screen is open, the sidebar marks a conversation that is working, has answered or waits on a permission card, and an idle one nobody is looking at closes after ten minutes, since each holds a Claude Code process. "Allow for this conversation" therefore lasts until then. Closing a conversation mid-turn (End session, deleting it, a rename, quitting) interrupts it and waits a few seconds, because Watchdog learns what a turn cost only from its result; before, that spending was never recorded.

Tradeoff: a question the reporter walked away from is paid for in full, up to the conversation's limit, unless they press Stop. No migration: saved conversations are read as before.

### D502 — Follow-ups and decisions are kept short on purpose

*2026-12-24.* The follow-up list had 64 entries and took up most of `CLAUDE.md`, which every coding session loads; benchmarks met the trigger for at least 13 and none was closed. The decision log was 161,000 words with a hand-kept index that had stopped at D402. The list is now a dozen questions in `FOLLOW-UPS.md`, limited to what could cause a wrong claim, a surprise bill or lost work, and the rest are closed as accepted. Decisions before D400 are in `DECISIONS-ARCHIVE.md`, split by number so that a citation in the code always says which file to open. The index is gone, since the headings are searchable.

Tradeoff: about 50 unmeasured choices are no longer tracked anywhere but git, so a problem with one will show up as a complaint and not as a reminder.

### D503 — An original is recorded before it is hidden, by a path inside the investigation

*2026-12-24.* Reading a file moved its original to `.watchdog/staging/` and wrote the queue record seconds later, so a Stop, a crash or a full disk in between left the only copy in a hidden folder nothing looked in, while the run said it was still in `incoming/`. The record is now written first. A file found in `incoming/` with a record but no staged original is one of these, not a duplicate, and the reading finishes its move. The record also held the original's whole path on the computer. After the folder was moved, the document was saved with a link to nothing; processing a copy of the folder took the originals out of the first one. The path is now relative, and `originals.locate` never follows one that leads outside the investigation: it looks in the staging folder, then in `incoming/` for the same bytes. Originals already stranded are returned by the next reading. A sidecar in another encoding, or that is not YAML, no longer stops the reading of every file.

No migration: a record from before this holds a whole path, which `locate` reads by its file name.

Tradeoff: a stop between the two steps shows one document both as waiting to be read and as ready until the next reading. A stranded file's sidecar was already gone, so its details are not brought back.

### D504 — Names are cut to fit the disk, and one entity's note never stops a batch

*2026-12-24.* A file name can hold 255 bytes. D452's temporary file was named after its target plus about 30 characters, so a note name over 225 bytes could no longer be saved: a long file name failed its own document on every run, each time paying for post-processing again, and a long entity name stopped every document of its batch and of the ones after. Temporary files now have a short name of their own. `slugify`, which every note and entity id goes through, cuts a name over 150 bytes and ends it with a code from the whole name, so two long names stay apart and the same one always gives the same id. An original keeps its own name unless there is no room beside it for its sidecar. An entity note that can't be written is reported and queued for the next commit, since all it holds is stored; a full disk still stops the batch.

No migration: a record saved under a longer name keeps it, and an extraction staged with one gets a shorter note name when it is saved.

Tradeoff: an entity stored under a name of more than 150 bytes and met again under the cut one is joined by its name, not its id.

### D505 — A release carries the exact library versions it was tested with

*2026-12-24.* The app used to work out library versions on each reporter's computer, so a new install got whatever was newest that day. On 17 December PyTorch 2.16 removed a function GLiNER needs, and every install lost name detection without saying so, until a new GLiNER on 24 December happened to fix it. Each installer now carries a list for its platform with one version of every library and the hashes of its files (`gui/engine-versions/`), and installs nothing else; the Reading check builds that engine on all four platforms and reads a PDF, a scan, a Word file and a recording before the list is merged. The lists skip versions less than a week old, except Anthropic's libraries and PyTorch. Setup also loads each library, not only its files, and says which one is broken.

An Intel Mac gets its own, older set: PyTorch's last build for it needs NumPy 1, and the newest GLiNER and OpenCV don't run on that. macOS 13 on Apple silicon has no ready-made build of the document reader, so it keeps the old way.

Tradeoff: a fix to a library, security ones included, reaches reporters only with a Watchdog release, so the lists have to be updated for each one. An update that changes the lists downloads more than the app itself. No migration: nothing in an investigation changes.

### D506 — A failed save is a failed document, and one rule decides what a failure stops

*2026-12-24.* A document that was extracted but could not be written was logged as a warning only: the run counted it as extracted, ended "Done" and described it in the briefing. It is now counted as failed, listed with its reason at the end of the run and in Documents, and left out of the briefing. Its extraction stays, so the next run saves it without paying again. A damaged stored extraction no longer stops the others from being saved. A full disk still stops the saving, since every document after it would fail.

Conflicts between documents are found before saving and written after it. A stop in between lost them for good, because saved facts are not compared with each other again. They are now kept in `.watchdog/pending-contradictions.json` until written.

Extracting one document at a time and submitting a discounted batch each had their own handling of a failure, and one bad document stopped a whole batch. Both now use `run_stop.Stops`: a document's own failure sets that document aside, and a limit, an outage or a refused key stops the run and submits nothing. The state, stopping and saving parts of `orchestrate.py` are now modules of their own; post-processing stays there for now.

No migration: the new file exists only between a save and the steps after it.

### D507 — A conversation can be about one page, and knows what was added when

*2026-12-24.* A reporter's first question after a batch was "what's in the ones I just added?", and nothing led to it: Claude had no date added, no summaries in its document list, and had to work back from a briefing. `find_documents` now gives both, and lists a briefing's batch (read from the page's own list of documents, else from the days they were added). A question asked from a briefing, a document or an entity carries that page in its first words, `About “title” (path): `, rather than in a hidden field, so the saved conversation, the resumed one and Claude all read the same thing. The document button no longer sends "What does this show?" by itself: the document's summary answers that for nothing.

Three smaller corrections. A pasted list or table keeps its line breaks in the first question. The `leads` tool leaves out contradictions Review set aside (D492), and says how many, so they don't return in a Find connections report. And the rule to say whose claim it is (D498) is in the investigation's instructions, so it reaches every conversation, including over facts recorded before that rule existed.

Tradeoff: the prefix is visible text a reporter could type by accident; it needs curly quotes and a path to match. The allegation rule is unmeasured. No migration: the list is read from what is stored, and the instructions refresh when a conversation starts (D354).

### D508 — Saved answers are found by later conversations

*2026-12-24.* A page saved from a conversation was outside both search indexes and the primer, so the next conversation worked the same question out again, or contradicted the page without knowing it existed. The primer now lists saved answers and threads by title, search covers them, and the query command starts from them. A page counts the documents added since it was written that name an entity it links to, because an old answer read as current is worse than none. `save_page` writes the day itself: a model's idea of today's date can't be relied on for that count.

The indexes are refreshed by the search that needs them, not by whatever wrote the page: a reporter edits these files in Obsidian too, and pages saved before this change have to be found.

No migration: nothing stored changes, and the first search indexes the pages already there.

Tradeoff: a page about someone named in most documents nearly always shows newer documents, and the first search after a page changes is slightly slower.

### D509 — Looking on the web is part of asking, and asks once

Web research had its own screen, command, limit and rules. Reporters had to choose between two boxes before they knew which one their question needed, and Ask Claude had to refuse work the other could do. Now there is one conversation. It asks once before it looks on the web, keeps what it found there apart from the documents, and offers the sources it relied on to be kept. Kept sources still come in as documents (I5).

One yes covers searching and opening addresses the conversation was given. An address Claude writes itself asks once for each site, because the address can carry a detail out of the investigation. Don't widen that yes to cover composed addresses, and don't approve web tools in advance.

The commands to answer a question, write a thread page and research became one (`/watchdog-query`), and the integrity check became **Check the records** in Maintenance, in code and free. The US$10 research limit is gone: US$5 covers any conversation, since the separate figure had no conversation left to apply to. Old research conversations and memos stay readable, so nothing stored changes and no migration is needed.

Tradeoff: how well one command decides when the documents are enough and when to offer the web has not been measured in a paid session.

### D510 — Code counts connections, Claude judges them

Find connections asked Claude to list every address and officer by hand, then report under a heading for every kind of finding, so it repeated what Review had set aside and buried the good ones. `pipeline/connections.py` now counts shared addresses, people with an office in several organizations, and organizations alike in two or more ways, each link with its page. The command starts from those counts and reports about five findings, eight at most. A connection is never shown to the reporter as a finding on the count alone: most have an ordinary explanation, and only reading tells them apart.

Tradeoff: the counts rest on relationships the documents state and the extractor recorded. An address that appears only in a fact's text is not counted.

### D511 — Deleting an investigation deletes what is kept about it outside its folder

*2026-12-24.* The dialog said everything went, but only the folder, the usage rows and Obsidian's entry did. Ask Claude's conversations, the output of finished jobs and the app's pictures of first pages stayed, and so did a second copy of every conversation, and of every document read on a Claude subscription, that Claude Code writes to its own folder. `watchdog/traces.py` now removes them all, and the dialog says what Watchdog cannot remove: backups, exports and what a provider keeps. Processing's calls no longer leave a transcript, since nothing resumes them. A conversation still needs its own to be resumed, so it goes when the conversation or the investigation does. Transcripts are matched by the folder recorded inside each, because Claude Code's folder names are ambiguous. **Check vaults** lists what earlier deletions left behind and removes it when asked; nothing is swept up on its own, since a folder that is missing may only have been moved.

Ask Claude sessions also now switch off Claude Code's usage and error reports, as processing already did (#491), and saved conversations are readable only by their owner.

Tradeoff: conversations the reporter had in Claude Code itself, in that folder, are deleted too, as they are about the same documents; the docs say so. The page pictures are a cache, now cleared after 60 days, so an old one is drawn again. No migration: nothing in an investigation changes.

### D512 — Looking into a site doesn't announce itself to the site

*2026-12-24.* Three ways the subject of an investigation could learn of it. **Downloads** named Watchdog, with a link to its project page, in every site's log; they now give an ordinary browser's identity, with the version of the app's own Chromium so it stays current, and a setting (`identify_downloads`) names Watchdog for a reporter who prefers to be open about it. The Internet Archive, a service the reporter signs in to, is still told. **Saved pages** opened in the document screen fetched their images and styles from the original site, because the window's content policy does not reach into a frame. Every file the app shows now carries a policy that loads nothing from outside, the window itself has no route to the internet, and a page saved without the capture browser no longer holds its images' addresses. Opening one in a browser asks first. **Images in AI-written text** become plain links, since Obsidian loads an outside image as soon as a note is open.

Tradeoff: a site that would rather know it is being read by a program is not told by default; Watchdog still downloads only what the reporter queued, one page at a time, and stops when refused. Reading a page with Claude's own web tool still announces Claude, which Watchdog does not control. The docs say the visit comes from the reporter's own connection in every case. No migration: images in notes already written stay until the note is next rebuilt, and saved pages are covered by the frame's policy.

### D513 — Claude is not shown the reporter's own notes unless they allow it

*2026-12-24.* The app called the Your notes section the reporter's alone, but only against writing: a session could read it, and one command told Claude to. A note is where a reporter writes a source's name, so it now stays on the computer unless `claude_reads_notes` is turned on. Code holds the line (`private_notes.py`), not the session's instructions, since a document can try to steer a session. A Read of a page ends before `## Notes`; `verification.md` and `.watchdog/`, which hold copies, can't be read; Watchdog's search drops the section, and a match found only there.

A page named as `@path` in a question is no longer attached whole; Claude reads it instead. Two of Claude Code's own tools had to give way. Grep can't be told to skip a section, so `find_text` replaces it. Write and Edit no longer change `queries/` and `wiki/` pages: Claude Code reports later changes to a file it wrote itself back to the model, so notes typed after a session's own edit went along with its next question. `save_page`, which every command already used, is the only way now.

No migration: nothing stored changes, and each investigation's instructions are refreshed when a conversation starts (D354).

Tradeoff: Claude can't use a reporter's notes as a guide to what matters until the setting is on, and doesn't say when a search matched only there. Claude Code opened on the folder outside the app has no such guard, which the docs say. A conversation that read notes before this change still holds them.

### D514 — The first question after a local-only run asks before it is sent, and each provider's terms are shown where it is chosen

*2026-12-24.* A run on a model on this computer skips the public-records pause (D306), so a reporter could reach Ask Claude without ever having been told that text leaves. `chat.start` now refuses with `first_cloud_use` when every recorded model call went to a self-hosted model and no conversation is saved for the investigation, until the app passes the reporter's yes. The engine decides, from the usage records, so every way of starting a conversation is covered; nothing new is stored. The public-records rule stays the same for local models.

What providers may do with text differs more than the app let on, above all on a Claude plan, where an account setting allows training. A line with a link and the date it was checked now stands where a key is added or a sign-in happens (`gui/src/renderer/src/lib/providerTerms.ts`), and in one table in the docs. Auto-approve still skips the pause only on a subscription, because it exists to avoid unannounced charges; its wording now says that this is about cost, not privacy.

Tradeoff: the terms are a dated copy that will go stale. The date is shown so a reader can tell, and there is no automatic check. Deleting every saved conversation makes Watchdog ask again. No migration: nothing stored changes.

### D515 — The packaged app can't be started as a script runner, and opens only documents and folders it knows

*2026-12-24.* Electron ships with switches that let another program start the app as a plain script runner or attach Node's debugger, under the app's name and with its folder permissions and access to stored keys. The packaged app now closes them (`electronFuses` in `electron-builder.config.cjs`), and checks its own code file against the signed copy. The window could also ask the computer to open any path; the main process now opens only folders and the kinds of document Watchdog reads, inside an allowed folder, and shows anything else in its folder instead (`openable.ts`).

Tradeoff: nothing may start the packaged app through `ELECTRON_RUN_AS_NODE` or pass it `NODE_OPTIONS`; development and the end-to-end tests run an unpackaged Electron, which keeps both. Playwright's Electron launcher needs that debugger, so the installer check drives the packaged app through Chromium's debugging port instead. Integrity checking works on macOS and Windows only. No migration: nothing stored changes.

### D516 — Code checks that a cited fact holds what the sentence says

*2026-12-24.* A citation proved only that a fact exists (D283). A summary could cite a real fact beside a figure, a date or a name found nowhere in it, and look as well sourced as any other, while the facts below it carried every warning. Code now compares each cited sentence of a summary or briefing with its cited facts and writes a short note after one that says more than they do. A note, not a removal: the sentence may rest on a fact it failed to cite, and only a reader can tell. A second model as the checker was rejected: it costs a call per summary and can be wrong in the same way, while a figure is either in the fact or not. Document summaries, which carry no citations, are linked to the document's facts by matching their words and figures when the page is opened. Warnings on a fact (inferred, figure or quotation not matched) come from one function and show wherever the fact does, and "matched passage" is now "closest passage", since matching never meant confirming.

No migration: summaries are checked each time a note is written or read, and briefings already written are the reporter's record of that run and stay as they are.

Tradeoff: the check sees figures, dates and names only. A sentence can pass and still misstate what a figure means, and the docs say so. Some notes will be false alarms, on a name written two ways or a total of three figures.

### D517 — What the model noted while reading a document is kept with it

*2026-12-24.* Extraction has always asked for leads and open questions as well as facts, and the record skills lean on it ("log a lead to…"). Those notes went to a temporary file, passed through the briefing once and were deleted. The briefing has room for three next steps, so in a large batch nearly all of them vanished, though the model that read the whole document with its record skill is the one best placed to leave them. They are now stored as `document.reading_notes`, shown under the document's summary, returned to Ask Claude with a short list of documents, and offered to the pass behind Worth your time as one item a document. They are in no queue and no count: a list of every lead from every document is what reporters had stopped reading (D492). They are labelled as suggestions, never cited, and never an input to a summary.

No migration: notes from documents already processed were deleted, and only reading a document again would bring them back.

Tradeoff: the sorting pass reads up to 1,500 characters more for each new document, and it can pick one lead from a document's notes, not two.

### D518 — The briefing compares new documents with what was known, and looks before saying something is missing

*2026-12-24.* The briefing saw its own batch and the titles of the rest, so it could describe new documents but not say what they changed. It is now also given earlier facts about the entities the batch shares with earlier documents, chosen by code. Facts and not earlier briefings or summaries, for the reason synthesis reads none (I13): a mistake in prose would be repeated until it looked established. Only the last two headlines and open gaps are passed, as direction.

It also claimed absences from extracted facts, which leave part of a document out. Each one is now searched for in the full text, and a second call reads what is found. A failed check leaves the briefing as written.

A batch too large for one call used to lose facts, the first few per document being kept, which for a long document meant its first pages. Related documents are now read together in groups with every fact, and the briefing is written from the notes.

Tradeoff: one more call per run, and one per group for a large batch. A person known only under another name is not recognized as already known until the records are merged. No migration: past briefings stay as written.

### D519 — One standing account of the investigation, rewritten from facts

*2026-12-24.* Nothing said where a whole investigation stood: a briefing covers its batch, and Current state was a list of counts. `story.md` is now that account, at the top of the Overview, and Current state is gone. Each version is written from facts code chooses, never from the last version or the briefings, for the reason in I13; only headings and open questions carry over, so a matter keeps its name. It is one file rewritten whole, with earlier versions in the history, because a reporter coming back wants one page and not a series.

It is the last stage of a run and optional to it: a failure is logged and leaves the old version, since the batch is already saved and briefed. The first batch gets none, its briefing being the whole account.

Tradeoff: one more call a run (two with its gap check), of about 25,000 tokens in a large investigation, and a selection of facts, so a matter it leaves out may still be in the documents. No migration: the next run writes it, and the Overview offers to write it sooner.

### D520 — A run summarizes only the entities that matter, and no longer groups relationship wordings

*2026-12-24.* Every entity named in two documents was summarized again whenever a batch named it. In a large investigation that is hundreds of summaries a run, most of them never opened. Code now picks up to 25 (`synthesis_bundle.chosen`), and the reporter can ask for any other, one at a time with the cost shown. One they asked for is kept up to date, since asking says it matters. A summary a merge or an undo made wrong is still always rewritten. The others say which documents they leave out, so that an old summary is never taken for a current one.

The step that asked a model which relationship wordings mean the same (D291) is gone. It added a call to most runs to tidy a list, and a wrong group hides a distinction a reporter may care about. Wordings that differ only in capitals, punctuation, an article or a plural still share a line. How often the step grouped anything in a real investigation was not measured.

Tradeoff: someone who turns out to matter may have no summary until asked for, and a pair described in several ways takes several lines. Groups already recorded are still shown and can still be split. No migration: existing summaries and groups stay.

### D521 — The timeline asks only about events that could be the same, many dates to a call

*2026-12-24.* Every date named by two documents was one model call, most of it fixed instructions: 500 made-up documents shared about 3,100 dates. An event is now compared only with events of other documents that share an entity, a name in its wording or a figure (the date itself doesn't count), and about 100 events go in a call, whichever dates they fall on. The model names only the events that have a restatement. A group reaching across two dates is ignored. Months that hold both month-dated and day-dated events were compared again on every run; one whose events are unchanged no longer is. These calls keep to the subscription's limit, and a failed one is reported instead of passing in silence.

No migration: each investigation's months are compared once more, then marked.

Tradeoff: two accounts of one event with no name or figure in common both stay on the timeline. How the model does with many dates in one call has not been measured; the instructions still say to keep both when unsure, so the likely cost is a repeat, not a lost event.

### D522 — Of a long record, new facts are checked against the 200 closest stored ones

*2026-12-24.* Every stored fact of a recurring entity went back to the model whenever a document named it, so checking ten documents against a large investigation could cost more than reading them, and the cost grew with every document added. An entity with more than 200 stored facts now has the closest ones sent: up to 25 for each new fact, by shared words, figures, dates and entities, rare ones counting most, filled up to 200 with the next closest. The model is told how many are missing. **Re-check contradictions** still compares every fact.

Sending only facts that share a date, figure or name, as first proposed, would lose real conflicts: two facts that contradict each other often share none. Of six planted in the sample investigation and mixed with 484 facts, five had their other half among the 25 closest. The sixth, a disclosure one document claims and another says was never made, was only in the closest 84. That is why the limit is 200 and not lower.

No migration: nothing stored changes.

Tradeoff: a conflict beyond the 200 closest is found only by a re-check. What this saves on a real investigation is not known; it needs an entity with more than 200 facts to save anything.

### D523 — Nothing is published until its installers have been installed and have read real files

*2026-12-24.* A release was tested from source, with the document libraries missing, so no check ever saw the program a reporter downloads. App release now installs each installer it built on a fresh Mac (Apple silicon and Intel), Windows and Linux computer, waits for setup, and reads a PDF, a scan, a Word file and a recording with the installed engine. A warning during setup counts as a failure, because a reporter would be missing that piece. A test build runs the same check, which makes it the pass or fail for a release candidate.

Tradeoff: a release takes about half an hour longer, and a failed download or a missing Mac runner can hold it up until the job is run again. The check calls no AI service, so it says nothing about extraction.

### D524 — Every stable release opens with a short written account

*2026-12-24.* A list of pull requests doesn't tell a reporter what a release means for them. The account and the list live in `release-notes/<version>.md`, written with the version bump; the tests and App release refuse a stable version without them. They are a file because a release's page can't always be edited after it is published.

Tradeoff: a release can't be cut without somebody writing a paragraph.

### D525 — Review is a short list and one list of the rest, and no longer lists the pipeline's own gaps

*2026-12-24.* Review had eight queues in two groups, and the Overview totalled all of them beside the briefing. Most of the items were the pipeline's upkeep, which a reporter cannot finish and need not. Review is now Worth your time, Requests, and All open items: one list with a filter. The Overview shows the short list and no totals.

The gaps kind (D399) is gone: a name the documents mention but nothing was written about, and an entity with no relationships. In a large investigation there were hundreds, and marking one handled told nobody anything. An entity's page marks the names that have no page and searches the documents for them, and Claude's `leads` tool still finds both. A possible same pair now also shows on the pages of its two entities, where a reporter can tell whether they are one.

Tradeoff: nothing lists every unwritten name in one place except by asking Claude. No migration: only reading changes. Marks already made on gaps stay in the store and are not listed under Handled.

### D526 — Maintenance shows five actions, one of them a single repair

*2026-12-24.* Maintenance had sixteen cards named after stages of the pipeline, and a reporter with a missing note had to know whether to rebuild the notes, the timeline or the index. It now shows what someone might do for a reason of their own: bring the investigation up to date, retry, re-check, repair and export. Single stages and the troubleshooting tools are under a closed Advanced section, and the stages are called reading, extraction and finishing wherever the reporter meets them. The code keeps `chew`, `dig` and `bark`.

`repair-investigation` replaces `rebuild-notes` and `refresh-claude-setup`, and takes in the timeline, the index and damaged record files. It is the one engine operation allowed to start on damaged records (D452), and when one can't be put back it leaves the notes alone, since notes written from missing records would lose facts. `reindex` and `rebuild-timeline` stay for Search, a merge and the Timeline screen.

Tradeoff: putting back one deleted note also rebuilds the search index, which takes minutes in a large investigation. No migration: nothing stored changes.

### D527 — Settings lists what a reporter has a reason to change, and leaves out what nobody does

*2026-12-24.* Settings listed 45 fields in fourteen sections, with the key of each beside it. It now shows fourteen in five sections, with twenty more on one Advanced page. Eleven are left out (`settings.UNLISTED`): chunk sizes, timeouts, section budgets and the like, which nobody has needed to change and which the Add documents options or the code already set where it matters.

Nothing is removed from the code: an unlisted setting is still read, and one with a value of its own on this computer is shown under Advanced until it is reset. Dropping the value silently would change results for whoever set it, and hiding it would leave them unable to tell why. A new setting must be put in one of the lists, and the plain sections are held to fifteen (`tests/test_settings.py`).

Tradeoff: tuning an unlisted setting for the first time now means editing `config.json`. No migration: `config.json` is unchanged.
