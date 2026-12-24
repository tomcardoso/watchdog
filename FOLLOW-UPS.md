# Follow-ups

Open questions about numbers and prompts that shipped without enough evidence, and that could lead a
reporter to a wrong claim, a surprise bill or lost work. **If you are doing the thing in "When",
raise the entry with Tom.**

Keep this list to about a dozen. Add an entry only when being wrong would cost a reporter one of
those three things; otherwise ship it and revisit if someone complains. Delete an entry in the change
that settles it, and have a benchmark write-up name the entries it answers.

On 2026-12-24 the list was cut from 64 entries (D502). The ones left out were closed as accepted, not
settled. The full wording is in git: `git show 2ae9e0a2:CLAUDE.md`.

## Wrong claims

| Question | When | What to check |
|---|---|---|
| **Are different people or companies ever joined?** The word lists, name rules, address key and number rules in `pipeline/identity.py` (D279, D388, D401, D478–D480), and the model's verdicts on pairs and same-name groups in `prompts/reconcile.md` (D325, D387). All judgement. | A finalizer evaluation, or a real investigation with a few hundred entities | Plant two different people with one name. Look at merges by rule `proper-name`, by address and by a shared number, and at each model merge, against the documents. Count summaries flagged as mixed records (D496) that the reporter answers **Record is right**. |
| **Do we miss contradictions, or bury real ones?** The default model listed 6 to 8 of 16 known conflicts (`benchmarks/2026-12-23-post-processing-long-document-classifier-results.md`). Sorting for Worth your time (D492) has not been measured, nor has checking a long record's closest 200 facts instead of all of them (D522). | A finalizer evaluation, or a change to `reconcile.md`, `review_worth.md` or `review_shortlist.md` | Did each planted conflict get found, and reach the short list? Read everything set aside as `sides` or `slip` for a real conflict, and every "you may already have this" against the document it names. On an entity with several hundred facts, does **Re-check contradictions** find conflicts the runs missed? |
| **Do summaries and briefings say only what their facts support?** Code checks that a cited fact exists and holds the sentence's figures, dates and names (D516), not that it means what the sentence says (I14). The prompts in `synthesis.md`, `briefing.md` and `story.md` (D280, D283, D485, D518, D519) are unscored. | A finalizer evaluation, or a change to one of those prompts | Is the main point right? Is an allegation given as fact, or an absence claimed that a document answers? Does **What this changes** say something the earlier facts bear out, and is **Could be a story** empty when it should be? Does each cited fact support its sentence? Read each `*(check: …)*` note for a false alarm: enough of them and a reader stops noticing. |
| **Does each fact say whose claim it is, and carry its unit?** (D498, D499). Tried only on a few court filings, and on two financial documents with one model. | A benchmark that runs the extractor, on any model but Haiku 5.5 or on other kinds of document | Facts from pleadings that name no claimant; neutral records with a needless "alleges"; figures that gained a unit the page does not state; recall against `benchmarks/FINDINGS.md`. |
| **Are inferred dates right?** Dates read from a document's own day and month order (D397), read back from a fact's text (D336), or settled by a model (D330). | A real investigation with many numeric or non-English dates | Compare a sample marked **date inferred** with their pages. A wrong day inside the printed years passes every check. |
| **Do badly read pages go unnoticed?** The bad-text-layer and unreadable-text checks (D392, D474–D476), the thin-extraction and ended-early signals (D367, D376), and RapidOCR on accented text (D373, D383). Chosen mostly on invented pages. | A real batch of scans or searchable PDFs, the first French scans, or a benchmark with a new kind of document | Every page forced through OCR should have needed it. Every document flagged **Few facts** should be a real collapse, and none should go unflagged. Compare accented letters with the page. |

## Surprise bills

| Question | When | What to check |
|---|---|---|
| **Does the subscription guard hold on a live account?** The extra-usage fields and sign-in kinds read by `model_client`, `auth.subscription_check` and `gui/chat.py` (D406, D407, D410) come from the text of Claude Code 2.1.308, not from an account. | A Claude Agent SDK upgrade, or a live test on a real subscription at its limit | That the field names still exist, and how many calls are charged before the stop. |
| **Is the estimate near the bill?** The first-run constants in `pipeline/ingest_setup.py` (D403). Each run keeps its estimate beside its cost (`run_estimates` in the telemetry store, D404). | A few real pay-as-you-go runs, or a new default model | Forecast against billed cost by stage. The first-run figure should be a ceiling. |
| **Do calls cross a model's long-prompt price line?** Sizing in `pipeline/section.py` (D370, D495) and `chunking.content_est_tokens` (D394), and the copied `tokenizer_ratio`s of GPT-6 Luna, GPT-6.1 Terra, DeepSeek Flash, the Gemini models and Sonnet 5.6 (D442). | A run on a model with such a line, or a change to what a prompt carries | The long-prompt warning in processing.log, and planned against reported tokens. `benchmarks/tokenizer_ratio.py --count` settles the Gemini and Claude ratios for free. |
| **Will Google charge for cache writes on Gemini Helium?** (D442) | **2027-01-12**, when it starts for "all Gemini 4 models" | Re-read Google's pricing and caching pages. If Helium is one, add `cache_write: 1.875e-6` and check that its endpoint reports the tokens written. |
| **Are DeepSeek's peak and off-peak prices right?** Copied from its page, never compared with an invoice (D217, D250). | A real DeepSeek invoice | One that crosses a price window, and one from a weekend. |

## Model choice

| Question | When | What to check |
|---|---|---|
| **Are the defaults still the best value?** Haiku 5.5 at `high` for extraction (D315) and Haiku for the rest (D494). GPT-6.1 Terra and Gemini Helium are unmeasured, and Luna and Gemini at `high` have had one run each. | The next benchmark with a key for them, or a new model in the catalogue | Three runs an arm (D314). Change a default only when the ranges do not overlap. |
