# Post-processing model, a 398-page document, and the classifier — results (2026-12-23, #432, #626, #531)

Every setting was run three times. A difference counts only where the three-run ranges do not
overlap. Figures compare only with each other, not with earlier runs. Judged items were graded by
Claude Opus 5.6 (not a tested model), one pass, with no person checking. Cost is what the API's
reported token use comes to at catalogue prices.

## 1. Post-processing on Haiku 5.5 and Sonnet 5.6 (#432)

**Setup.** One extraction of the six corpus-v1 documents (Haiku 5.5 at `high`, brief
`corpus-v1.md`) copied six times; each copy post-processed whole, at `medium` effort, by one model.

| | Haiku 5.5 | Sonnet 5.6 |
|---|---|---|
| Cost per run | $0.064, 0.069, 0.066 | $1.14, 1.15, 1.11 |
| of which reconcile / entity summaries / briefing | $0.03 / 0.02 / 0.01 | $0.64 / 0.28 / 0.10 |
| Duplicate pairs merged, of 20 that are the same | 20, 20, 18 | 20, 20, 20 |
| Wrong merges by the model | 0, 0, 0 | 0, 0, 0 |
| Real conflicts found, of 16 | 8, 6, 7 | 12, 14, 14 |
| of which between two facts, of 9 | 7, 5, 7 | 6, 7, 7 |
| of which written out inside one fact, of 7 | 1, 1, 0 | 6, 7, 7 |
| Briefing, blind grade of 5 | 2.5, 3.5, 4 | 4.5, 5, 4 |

- **Merging: no difference that counts.** Haiku missed two true pairs in one run (the monitor by name
  and by role; a caisse by name and by network).
- **Contradictions: Sonnet lists more, for one reason.** The 16 are every distinct conflict either
  model returned that holds up. Seven are ones the extractor had already written out inside a single
  fact ("management says liabilities fell 3.7%, but the statements show a rise"): Sonnet copies those
  to the contradictions list and Haiku almost never does. Between two separate facts the models are level.
- **Neither more effort nor smaller calls closes the gap.** Haiku on the same prompts at `high` found
  4, 5 and 5 of the 16; on the prompts as cut for Sonnet 4, 5 and 6 at `medium` and 5, 5 and 8 at
  `high` ($0.47 for all nine).
- **Writing: Sonnet's is better.** Of 11 pairs of summaries for six much-documented entities, read
  without the model's name, Sonnet's was preferred in all 11: a short summary with the
  detail organized under it, where Haiku lists facts in document order. The styles are easy to tell
  apart, so the blinding is weak. Haiku's briefings were uneven: one led with minor figures.

**Reading:** Haiku 5.5 stays the default for both rows. Housekeeping on Sonnet costs about 20 times as
much and finds nothing new between documents. Writing on Sonnet is a real improvement, at about $0.40
for a batch of this size against $0.02; that is more than the batch's whole extraction on Haiku costs,
so it is an option to choose, not a default.

**What it does not show.** Six documents about one institution hold no homonyms, so this says little
about wrong merges between two people of one name. The 16 conflicts are what the two models found,
not a key written beforehand. Summaries were not checked fact by fact.

## 2. A 398-page document on Haiku 5.5 (#626)

**Setup.** The U.S. commission report on the Deepwater Horizon spill (398 pages, about 305,000 est
tokens; `corpora/long/`), extracted by Haiku 5.5 at `high`, no brief, no second read. A key of 97
facts was written first. Two section sizes: the default of the day (7 sections of about 47,000 est
tokens of text) and a budget of 35,000 (12 sections of about 28,000).

| | 7 sections (default then) | 12 sections |
|---|---|---|
| Key items found, of 97 | 63, 66, 66 | 80, 74, 81 |
| of which in the first / middle / last third of the key | 13–16 / 26–28 / 22–25 | 22–23 / 30–33 / 21–27 |
| Facts kept | 555, 640, 621 | 983, 862, 935 |
| Entities | 207, 287, 284 | 345, 313, 343 |
| Calls billed at the long-prompt rate | 2, 2, 2 | 0, 0, 0 |
| Cost | $0.69, 0.78, 0.79 | $0.41, 0.36, 0.41 |

- **Smaller sections find more.** The ranges are well apart, and the facts are spread evenly instead of
  thinning out in the opening chapters.
- **Two calls a run crossed the 100,000-token line** and were billed at five times the rate, which is
  over half the cost. They were the sections holding the endnotes: planned at about 84,000 tokens, they came
  back at 103,000 and 112,000. The plan counted four characters to a token, and citations and figures
  run far denser. Counted by content (as post-processing chunks have been since D394), the same sections
  come to 104,000 and 109,000. Fixed (D495); on the fixed plan nothing crosses.
- **It holds on shorter documents.** The two longest corpus-v1 documents (70 and 47 pages) were run
  again at 35,000, which cuts them into 3 and 2 sections instead of 2 and 1, against the three Haiku
  `high` runs of the same day at the default size (same brief):

| Two corpus-v1 documents | Default size | 35,000 |
|---|---|---|
| Facts recall, items with a figure, of 59 | 38, 45, 44 | 50, 48, 49 |
| `must_not_miss`, items with a figure, of 28 | 23, 26, 24 | 26, 24, 24 |
| Facts kept | 229, 252, 247 | 316, 304, 324 |
| Cost | about $0.10 to 0.12 | $0.14, 0.14, 0.16 |

**Reading:** Haiku 5.5 is now given at most about 35,000 est tokens of document text a call (D495), a
measured cap on that model alone. A long report gets cheaper and fuller; a document between about
35,000 and 70,000 est tokens gets fuller and costs a few cents more.

**What it does not show.** One long document and two shorter ones, all in English. Only one smaller size was tried, so 35,000
is better than the old size, not known to be the best. Wrong facts were not counted. The second read
was off, and would have closed some of the gap. The corpus-v1 figures come from the automatic scorer, which
reads only items with a figure, and the default-size runs were made earlier the same day on slightly older
code. Whether Sonnet or another provider's model reads less of a long section was not tested.

## 3. The classifier (#531, and #217's question about opening pages)

**Setup.** 57 public documents covering 31 of the record skills (`corpora/classify/`), read in by the
app's own pre-processing from each file's first five pages, and labelled before any run. The app's
own classify call, at its default `low` effort. For seven text and web files the call got the same
text the app would; for a saved web page, `websites-html` also counted as right.

| Model | Opening pages | Right, of 57 | Cost per run |
|---|---|---|---|
| Haiku 5.5 | 5 (the default until now) | 50, 49, 52 | $0.042 |
| Haiku 5.5 | 3 | 56, 55, 55 | $0.034 |
| Haiku 5.5 | 2 | 54, 54, 55 | $0.031 |
| Haiku 5.5 | 1 | 53, 52, 54 | $0.027 |
| Sonnet 5.6 | 2 | 56, 56, 55 | $0.63 |

- **Fewer pages did better.** With five, Haiku drifted to what a document is about: two prison
  inspection reports became `healthcare-licensing`, a court judgment about a union grievance
  `labour-arbitration`, a proxy circular `corporate-filings`, a charity's tax return
  `financial-statements`. With one, it missed documents whose first page is only a cover.
- **Three pages** is at least as good as two and leaves room for a cover page. It is the new default
  (D494).
- **Sonnet is no better** than Haiku at three pages, for about 19 times the cost. Haiku stays.

**What it does not show.** The three-page setting was tried after the other Haiku results were seen.
One or two documents a type cannot rank skills. Nothing here opens with several pages of cover
letters, and only one short set of scans is included. What a wrong skill costs an extraction was not
measured.
