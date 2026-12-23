---
description: a news article, press clipping, wire story, press release, or similar published or distributed text
---
# Domain knowledge — News stories and clippings

This skill is loaded by Watchdog when the document type is a news article, press clipping, wire story, press release, or similar published or distributed text.

---

## Document types covered

- Newspaper articles (print and online)
- Wire service stories (CP, AP, Reuters, AFP)
- Magazine features and investigative stories
- TV and radio transcript excerpts
- Press releases (government, corporate, NGO)
- Media advisories and backgrounders
- Op-eds and columns (attributed)
- Retracted or corrected stories
- Translated foreign press articles

---

## Fields to extract

| Field | What to look for |
|-------|-----------------|
| **Headline** | Exact headline as published |
| **Publication / outlet** | Name of the news organization |
| **Author(s) / byline** | Reporter or columnist name(s) |
| **Publication date** | Date published or broadcast |
| **Edition / URL** | Print edition section or web URL |
| **Wire service credit** | If redistributed: original wire and dateline |
| **Key claims** | Factual assertions central to the story |
| **Named sources** | Every named individual quoted or cited |
| **Anonymous sources** | Description of unnamed sources (e.g. "a senior official who was not authorized to speak") |
| **Documents cited** | Any documents the story references or is based on |
| **Corrections or retractions** | Whether the story has been corrected or retracted since publication |

---

## Red flags — what to look for

### Source assessment

- **Anonymous sources** — record every anonymous source the article relies on, together with the exact characterization the article gives it (e.g. "a senior official", "someone familiar with the matter", "a source not authorized to speak publicly"). Where the article gives no description at all, note that the source is unnamed and uncharacterized.
- **Single-source claims** — note major factual claims that rest on a single source, named or unnamed, and record what that one source is.
- **On-background government sources** — record when a source is characterized as briefing on background ("a spokesperson for the minister, not authorized to speak publicly"). Capture the exact on-background characterization as stated.

### Story reliability

- **Press releases quoted without attribution or scrutiny** — note when a story reproduces the main claims of a press release without independent verification; record that the claims trace to a press release.
- **Corrections and updates** — record any correction the story carries, the nature of the correction, and whether it affects the story's central claims.
- **Retractions** — record when a story has been retracted. A fully retracted story should not be used as a source of fact; note that the story existed and was later retracted.
- **Publication date relative to events** — record the publication date. A story that predates a key event captures the state of knowledge at that time; one published after may benefit from hindsight or additional sources.

### Claims and context

- **Characterizations vs. facts** — distinguish and record separately what a source said (direct quote), what a reporter characterizes (paraphrase), and what is independently established. All three appear in news stories but carry different evidentiary weight.
- **Government/company denials** — record the exact terms of any denial in the story. A denial that says "we have never done X" is narrower than one that says "X is completely false"; capture the wording, not just the fact of a denial.
- **Translations** — note when a story is a translation and from which language. A translated foreign-language article may have introduced errors or lost nuance.

---

## How to use news clippings in an investigation

A news clipping is not primary evidence. It is:

1. **A lead** — it points toward documents, sources, and events worth pursuing directly.
2. **A timeline anchor** — a published story establishes that certain facts were known at a certain date. This is significant for what came before and after.
3. **A prior representation** — a quote from a company official in a news story is a prior representation that can be compared to later statements or documents.
4. **A source of named parties** — the individuals, companies, and addresses named in the story are extraction targets even if the story itself is not the primary source.

Never treat a news story as establishing a fact for which the story itself is the only source. Always ask: what primary document or firsthand source is this story based on, and can that be obtained directly?

---

## Terminology

| Term | Meaning |
|------|---------|
| **Byline** | The reporter's name as it appears in the published story |
| **Dateline** | The city and date at the start of a wire story, indicating where it was written |
| **Wire service** | A news agency that distributes stories to subscribing outlets (CP, AP, Reuters, AFP) |
| **On the record** | A source who can be identified by name |
| **On background** | A source who can be described by role but not identified by name |
| **Deep background** | A source whose information can be used but who cannot be identified or described |
| **Not for attribution** | Information that can be used but not attributed to the source |
| **Embargo** | A restriction on publishing until a specified time — common for government reports and corporate announcements |
| **Kill** | A decision by the publication not to run a story |
| **Correction** | A published acknowledgment that a specific fact in an earlier story was wrong |
| **Retraction** | A full withdrawal of a story because it was substantially wrong or could not be substantiated |
| **Right of reply** | The practice of giving subjects of a story the opportunity to comment before publication |

---

## Relationships to extract from news clippings

1. **Person → Outlet**: Reporter byline at publication
2. **Person → Organization**: The role the story gives a named source

Record these as facts, tagged with the entities they concern, not as relationships:

- What a named source said, with the quote and date
- Each document the story cites, even if you don't have it
- Any correction or retraction, with its date
- The event or record the story is based on (as the lead for obtaining primary records)

---

## What investigators typically miss

1. **The documents underlying the story** — if a story says "according to documents obtained by [outlet]," seek those documents directly. They may be available through FOI, court records, or the original source.
2. **Prior coverage of the same subject** — a current story is rarely the first. Searching for prior coverage of the same company, individual, or issue often reveals an earlier record of problems.
3. **The reporter as a source** — the reporter who wrote a story may have documents, sources, and context not in the published article. In an investigation, speaking to journalists who have already covered a subject is a research step.
4. **What the story doesn't say** — a press release or corporate announcement article often omits information that would complicate the narrative. The absence of certain facts (e.g., a company's regulatory history) is a gap, not a confirmation of a clean record.
5. **The original vs. the updated version** — online news stories may be updated after initial publication. The original version and the current version may differ significantly; the Internet Archive (Wayback Machine) sometimes preserves versions at specific crawl times.
6. **Foreign-language coverage** — a person or company that appears clean in English-language coverage may have significant coverage in their home-country press. Always search in the relevant language if there is a foreign connection.
7. **Sources with an interest in the outcome** — a source who benefits from the story's publication may be using the reporter. Judging this requires knowing who the source is and what they stand to gain, which the article rarely states outright; weigh the relationship between the source and the claim before treating it as disinterested.
8. **Outlet reputation for the subject area** — a tabloid and a specialist investigative outlet reporting on the same topic carry different reliability profiles. Assessing this requires knowledge of the outlet beyond the clipping itself; factor the outlet type into how much weight the story bears.

---

## Sources and further reading

### Practitioner and public interest

- [NewsGuard](https://www.newsguardtech.com) — Internet trust service that rates news outlets on journalistic criteria; use to quickly assess a publication's reputation for accuracy and accountability before weighting its reporting
- [AllSides Media Bias Ratings](https://www.allsides.com/media-bias/ratings) — Rates the political bias of over 2,400 news sources using multipartisan review panels; useful for understanding an outlet's perspective when assessing coverage of politically charged claims

### Journalism resources

- [Poynter — International Fact-Checking Network (IFCN)](https://www.poynter.org/ifcn/) — Directory of over 170 IFCN-certified fact-checking organizations worldwide; use to identify whether a claim has been fact-checked and by whom
- [First Draft — Verifying Online Information](https://firstdraftnews.org/long-form-article/verifying-online-information/) — Comprehensive guide to verifying digital content including provenance, source, date, location, and motivation checks; includes practical tools and checklists for journalists
