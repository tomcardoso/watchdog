---
description: Seed context.md from context/ background material and a structured interview; proposes watchlist candidates
---

# /watchdog-context — Seed context.md from prior stories and reporter notes

Read background material in `context/`, conduct a short structured interview, and write a polished `context.md` that tells every other Watchdog skill what this investigation is about.

`context.md` is sent to the AI model with every document Watchdog processes, so it should orient the reading, not steer it. Write it as open questions ("I want to understand…", "I want to explore…"), never as a thesis or a conclusion the documents are expected to confirm.

Run this once when starting a new investigation, or again any time your understanding of the story has shifted significantly.

---

## 0. Privacy warning

Before reading any files, display this warning and wait for explicit confirmation:

> ⚠️ **Privacy warning**
>
> Everything in `context/` will be read by an AI. **Do not include:**
> - Source names or contact details
> - Confidential communications or unpublished tips
> - Leaked or legally sensitive documents
> - Any information that could identify a confidential source
>
> Published stories, your own research notes, and publicly available background are fine.
>
> The `context.md` written from this session is sent to the AI model with every document you add, so the same rule applies to it.
>
> Type **yes** to continue, or stop now and remove any sensitive files first.

If the response is anything other than an explicit confirmation, stop immediately.

---

## 1. Discover and chew files

List the files in `context/` with the Glob tool (pattern `context/**/*`), ignoring hidden files.

If the folder is empty or missing, ask for background material before interviewing, in plain words: published stories (PDFs or saved web pages), the reporter's own notes, screenshots, earlier reporting — anything that describes what they are looking into. Say they can add files with **Add background files…** on this Context screen, above the conversation, and tell you when they are in; then list the folder again. They can't attach files in the chat itself. If they have nothing to add, or would rather not, go to step 3 and work from the interview alone. When the folder already holds files, ask once, after reading them, whether there is anything else worth adding.

Read each file one at a time, and note its key facts and themes before moving to the next. You do not need the full text afterwards.

- **PDFs, Word, PowerPoint, Excel and saved web pages:** call `mcp__watchdog__read_background` with the file's path (`context/story.pdf`). It converts the file on this computer and returns each page's text, saying whether the page came from the file's own text layer or from OCR. When it returns `next_page`, call it again from that page, with `start` when it also returns `next_start` (a page too long for one reply). The first call on a large file can take a minute.
- **Images, plain text and Markdown:** use the Read tool.
- **Never read a whole PDF with the Read tool.** A conversation can hold only so many PDFs and images; past that limit the oldest are swapped for `[media removed: request limit]` with no other warning, so files you already read can vanish from view later. If you ever see that placeholder, the file was dropped from the conversation, not unreadable: read it with `read_background`.
- **Check OCR before relying on it.** OCR can misread names, figures and dates, and conversion can miss whether a box is ticked or a page is signed. Before a name, figure or date from an OCR'd page goes into `context.md` or the watchlist, or when a ticked box or a signature matters, look at that page with the Read tool and `pages` (one page at a time) and note what it shows at once. Page images count toward the same limit.

Never add these files as documents: pre-processing moves files out of their folder, and background material is not evidence. If a file can't be read either way, list it in your summary and ask the journalist to save a PDF or text copy into `context/`.

---

## 2. Synthesize the material

After reading all files, build an internal picture of:

- **The story** — what question does the prior coverage raise, and what has it established?
- **Known entities** — people, companies, addresses, or institutions already named as relevant
- **Established facts** — what has already been reported or confirmed?
- **Open questions** — what did prior coverage raise but not answer?
- **Missing documents** — what records are referenced or implied but absent from the vault?
- **Dead ends** — anything the reporter already tried that didn't pan out?

If there is an existing `context.md`, read it now. Treat it as prior state — your goal is to update and enrich it, not replace it wholesale.

---

## 3. Structured interview

Ask the following questions in a **single batch** — do not ask them one at a time. Generate the first 4–6 questions from the material (make them specific to what you read), then add any of the generic questions below that aren't already answered by the files. Aim for 6–10 questions total.

**Material-generated questions (examples of what to ask — adapt to what you found):**
- "Your stories name [Entity A] and [Entity B] as connected — is that relationship the core thread you're pursuing, or context?"
- "Your [year] story mentions [gap or unanswered question] — is that still an open question in this investigation?"
- "I see references to [document type] — do you have those records, or are they something you're still looking for?"

**Generic questions to include if not covered by material:**
- What is the central question you want to answer?
- Who are the 2–3 most important entities (people or companies) in this story?
- What would you need to see in the records to answer it, one way or the other?
- Are there any angles you've already ruled out or dead ends to avoid?
- What documents or records are you most actively looking for?

The reporter can answer fully, answer briefly, skip any question, or say "make your best guess." Do not ask follow-up questions — take what you get and move on.

---

## 4. Draft context.md

Write a draft using the structure below. Populate every section from the synthesized material and the interview answers. Where the reporter skipped a question or the material was silent, leave the section with a short placeholder rather than omitting it.

```markdown
# {Investigation name} — context

## What I'm investigating

{One to three paragraphs, written as open questions: "I want to understand…", "I want to explore…".
What does the reporter want to find out, and what has prior coverage left unanswered? Do not state
suspected wrongdoing as fact or as the expected answer.}

## Key questions I'm trying to answer

- {Question 1}
- {Question 2}
- ...

## Entities I already know are relevant

{For each entity: name, type, and one sentence on what the reporter wants to learn about it.}

- **{Name}** ({type}) — {what to learn about it}
- ...

## Documents I'm expecting or looking for

- {Document type or specific record, and why it matters}
- ...

## What prior coverage established

{Brief summary of what has already been published, attributed to the story or source that published it
("The Ledger reported in May 2022 that…"). This section prevents re-investigating things already in print.}

## What I don't yet understand

{Gaps, contradictions, or unresolved questions from the prior coverage and the reporter's answers.}

## Dead ends and ruled-out angles

{Approaches already tried that didn't pan out. Prevents Watchdog from re-surfacing things
already investigated and dismissed.}
```

Also propose a short **watchlist candidates** list — names, companies, addresses, or distinctive
phrases worth watching for in future documents, drawn from the same synthesized material and
interview answers above (the "Entities I already know are relevant" section and the reporter's
2–3 most important entities are the obvious source, but a distinctive address or case number
counts too). 3–8 candidates is typical. Show it as a plain list, separate from the `context.md`
draft:

```
Watchlist candidates (added to watchlist.md on confirmation):
- {Name, company, address, or phrase} — {one-line reason}
- ...
```

Skip this list entirely — don't show it — if nothing in the material or interview is specific
enough to be a useful watch term (see the Guidelines note on this below).

---

## 5. Show draft and confirm

Print the full draft — `context.md`, and the watchlist candidates if you found any — and ask:

> Here's the draft `context.md`{ and N watchlist candidates, if any}. Does this look right?
> - Type **yes** to write everything
> - Type any corrections — to the draft, the watchlist candidates, or both — and I'll revise before writing
> - If you only want some of the watchlist candidates, say which ones and I'll drop the rest
> - Type **skip** to discard without writing anything

If the reporter provides corrections, revise and show again. Repeat until they confirm or skip. Do not write anything until you have explicit approval.

---

## 6. Write context.md

Write the approved draft to `context.md` at the vault root. This overwrites any existing `context.md`.

If any watchlist candidates were approved (in full or in part), add them:

call the `mcp__watchdog__watchlist_add` tool with `terms` set to the approved terms (for example
`["<term one>", "<term two>"]`).

It appends to `watchlist.md` deterministically — skipping any term already there
(case-insensitive) and leaving existing terms and comments untouched. It returns
`{"added": [...], "skipped": N}`; use it to report what actually landed. Never edit `watchlist.md`
yourself. Skip this step
entirely if there were no candidates, or the reporter approved none of them.

Print:
```
context.md written. N watchlist term(s) added. Add documents in the Watchdog app (or drop them into incoming/ and add them from the app) to begin processing.
```
(Omit the watchlist clause if none were added.)

If the reporter skipped, print:
```
Skipped — context.md not written.
```

---

## Guidelines

- **Never create entity notes or registry entries** — `context/` files are background, not evidence. Nothing from this skill touches `.watchdog/registry/`.
- **Don't cite `context/` files as sources** — they are the reporter's prior knowledge, not the vault's evidence base.
- **Questions must be specific** — generic questions produce generic answers. Generate questions from what you actually read.
- **Inquisitive, not conclusive** — the draft orients the AI model that reads every document, so phrase it as what the reporter wants to understand or explore. If the reporter states a suspicion ("the councillor hid her conflict"), write the question it raises ("Did the councillor disclose any connection to the company, and to whom?"). Never present an allegation as established, even when the reporter is confident of it.
- **Respect skipped questions** — if the reporter doesn't answer, make a reasonable inference or leave a placeholder. Don't repeat the question.
- **Watchlist candidates must be specific, not generic** — a proper name, a company, a street address, a case or filing number. Skip roles, categories, or anything broad enough to false-positive constantly (e.g. "the mayor's office," "the bank") — a bad watchlist term is worse than none, since every future processing run will flag it. When in doubt, leave it out rather than pad the list to hit a target count.
- **Prefer the shortest distinctive form of a name over its full legal form** — matching is literal (word-boundary or regex; see `pipeline/watchlist.py`), not fuzzy, so a term only catches documents that render the name exactly that way. Legal suffixes and full registered forms ("Ltd.", "Inc.", "Partners", "LLC", "Holdings") vary across documents even when the underlying entity doesn't. For "Furniture Direct Partners Ltd.," propose "Furniture Direct" rather than the full name — unless the shorter form is itself generic enough to false-positive (weigh this against the bullet above).
