---
description: What connects across the whole investigation — the few links and oddities worth a reporter's time, saved to briefings/
---

# /watchdog-surface — What connects across the investigation

Look across the whole investigation for connections and oddities the journalist may have missed, and report the few that matter. **Aim for about five findings, and never more than eight.** Three good ones beat a section for every kind. If nothing stands out, say so plainly: that is a useful answer.

Text after the command narrows the search: a person, a company, a period or a question.

---

## 1. Know what they already have

The account at the start of the conversation gives the investigation's question and what is waiting in Review. Read `context.md` if it exists.

- The items listed there as **worth the reporter's time** are already in front of them. Don't repeat one as a finding. Do say when a finding adds to one, or when two of them turn out to be connected.
- Review sets some contradictions aside: the two sides of a lawsuit, a scanning slip, a repeat. The look-up tools leave them out. Don't bring them back.
- An earlier `briefings/surface-*.md` report lists what was found last time. Leave out what it already says unless something new changes it.

---

## 2. Start from what Watchdog has counted

Call these first. They cost nothing, and they are complete, so don't work the same lists out by hand:

- `mcp__watchdog__connections`: addresses that people and companies share, people with an office in several organizations, and companies alike in two or more ways. Each link carries its document and page.
- `mcp__watchdog__leads`: names that relationships point at with no record of their own, entities in many documents linked to nothing, and open contradictions.
- `mcp__watchdog__find_entities` with `quiet: true`: entities with years between two of their documents.

These are counts, not findings. Most have an ordinary explanation: two parties to a sale are both tied to the property sold, a law firm's address serves many companies, a lawyer sits on several boards, and a gap in the dates is often a gap in the documents gathered.

---

## 3. Judge them

Pick the ones that could matter to the journalist's question, then read before you believe them: the entity's `## Facts` and `## Relationships`, `mcp__watchdog__facts` for a period or an amount, and the source page for anything you will report. For each, ask:

- What is the ordinary explanation, and do the documents support it?
- Did the two things hold at the same time? An address or an office from different years is not shared.
- Does it touch the question the journalist is asking?

Then look for what counting can't show:

- A company formed, dissolved or renamed within weeks of a large transaction that involves it.
- Things done by different people that fall in the same few days.
- Money out of proportion to the people or companies handling it, or paid with no stated purpose.
- A person who appears in one role in some documents and an unexpected one in others.
- Two documents that state the same fact differently, where Review has not caught it. Report it as a **candidate contradiction**, with both sides and their pages. Never write a `[!contradiction]` callout into a note. If the journalist confirms it, call `mcp__watchdog__contradiction_add` with its values.

In a large investigation you will not look at everything. Work from the strongest and the closest to the question, stop when what is left is weaker than what you have, and say in the report what you did not look at.

---

## 4. Write the report

Write to `briefings/surface-<YYYY-MM-DD>.md`, or `surface-<YYYY-MM-DD>-2.md` and so on if a report already has that name; never replace an earlier report:

```markdown
---
date: <ISO 8601>
type: surface-report
---

# What connects — <date>

<Two or three sentences: the most important thing found, and why it matters to the question.>

## <The finding, as a headline: who, and what links them>

<One short paragraph: what the documents show, each claim cited to its page. Who claims it, where it is an allegation. Then the ordinary explanation, if there is one, and what would settle it.>

**Next:** <one concrete step: a record to get, a person to ask, a page to read again>

## What I looked at

<Two or three lines: what was covered, what was not, and anything that looked promising and turned out to be ordinary.>
```

Strongest finding first. No other sections, and no empty ones.

Then tell the journalist in the conversation what you found, in a few sentences, with the report's path outside any code block so the app shows it as a link.

---

## Guidelines

- **Cite everything.** Every finding links to the documents it rests on. Where it rests on a recorded fact, cite the fact's line in its document note: `[[documents/<slug>#^f-<id>|p. N]]`, with the block id copied exactly from the `^f-…` at the end of the fact line. Never invent an id. A fact the journalist marked disputed may be cited, described as disputed. Check the report with `mcp__watchdog__check_citations` (`pages` set to its path) before finishing, and fix anything it reports as not found.
- **Say what the documents show, then what it might mean, and keep the two apart.** "Both companies give the same address" is a fact. "May be run by the same people" is an inference: call it one.
- **A shared address or a shared name is not proof of a relationship.** Never write that people are connected when the documents show only that they have something in common.
