# Wrong facts, missing units and section size on Haiku 5.5 (2026-12-24)

Two questions left open by `2026-12-23-post-processing-long-document-classifier-results.md`: how often a stored fact is wrong, and whether sections smaller than 35,000 est tokens find more.

**Setup.** Claude Haiku 5.5 at `high`, three runs per setting, no second read. Documents: corpus-v1 (six public Laurentian University filings) and the U.S. commission report on the Deepwater Horizon spill (398 pages). Settings are compared only with each other. Grading by Claude Opus 5.6, which was not being tested; no person checked it. New spending: $2.90.

## Wrong facts

Facts from randomly chosen pages, setting and run hidden, each read against its source page. Facts repeated word for word across runs were graded once.

| Document | Setting | Distinct facts | Wrong | Overstated or misleading |
|---|---|---|---|---|
| 398-page report, 20 pages | 7 sections | 110 | 1 | 1 |
| | 12 sections | 170 | 1 | 4 |
| | 26 sections | 227 | 0 | 3 |
| corpus-v1, 18 pages | whole documents (all six) | 121 | 2 | 2 |
| | 35,000-token sections (two longest) | 74 | 3 | 1 |

A fact found by two settings counts in both rows; the total is 666 distinct facts, 7 wrong and 11 misleading. The three wrong at 35,000 on corpus-v1 are one claim made in all three runs: that a cash-flow forecast was absent, when it is on the page after the section ended. The other four: two figures swapped between rows of a debt schedule, a sum credited to the wrong party, a witness's testimony misattributed, and a conflict between two counts that measure different things. The 11 misleading ones mostly state something firmer than the page does, such as an option reported as a recommendation. The samples are too small to rank rates this low.

## Missing units

Figures on pages that state amounts in thousands of dollars, counted by code (figures written without "thousand", "million" or the full amount):

| Setting | Unit missing, per run |
|---|---|
| Haiku 5.5 `high`, whole documents | 42 of 63, 38 of 58, 47 of 71 |
| Haiku 5.5 `high`, 35,000-token sections | 54 of 57, 22 of 57, 35 of 59 |
| Sonnet 5.6 (December 23 runs) | 1 to 5 of 49 to 96 |
| Haiku, UNITS paragraph, 35,000-token sections | 0 of 71, 0 of 74, 0 of 80 |
| Haiku, UNITS paragraph, 17,500-token sections | 0 of 105, 0 of 95, 0 of 101 |

The section note was added in the same runs. The false "forecast absent" claim is gone from all six. Remarks such as "not given in these pages" still appear a few times a run.

## Section size

398-page report, 97 key items (matched by code, then corrected by hand):

| Sections (est tokens each) | Key items found | Facts kept | Extraction cost a run |
|---|---|---|---|
| 7 | 63, 66, 66 | 555 to 640 | $0.69 to $0.79 |
| 12 (35,000) | 80, 75, 81 | 862 to 983 | $0.36 to $0.41 |
| 26 (17,500) | 88, 86, 87 | 1,295 to 1,408 | $0.60 to $0.64 |

These runs used the prompts before the two changes above. Near-repeat facts stayed at 5 to 14 a run at every size. In two of the three 26-section runs the digest call, which reads every kept fact, went just over the 100,000-token long-prompt line and cost about 5 cents.

The 70 and 47 page corpus-v1 documents (scored by code, items with a figure):

| Setting | Facts, of 59 | `must_not_miss`, of 28 | Facts kept | Cost a run |
|---|---|---|---|---|
| Whole or in two, old prompt | 38, 45, 44 | 23, 26, 24 | 229 to 252 | |
| 35,000, old prompt | 50, 48, 49 | 26, 24, 24 | 304 to 324 | |
| 35,000, new prompt | 54, 47, 52 | 27, 24, 26 | 303 to 340 | $0.12 to $0.17 |
| 17,500, new prompt | 54, 52, 54 | 27, 27, 26 | 424 to 454 | $0.20 to $0.21 |

## What changed

The UNITS paragraph, the section note, and Haiku's section budget (half of `section_text_tokens`); D499. Documents under 35,000 est tokens still go in one call.

## What it does not show

One long document. No model but Haiku 5.5 at the smaller size. Not tried: sections below 17,500, or splitting documents shorter than about 45 pages. Entity duplicates and the effect of the extra facts on Review and post-processing were not measured.
