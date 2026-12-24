# How it works

This page explains what happens to your documents when you add them to Watchdog: what ordinary software does on its own, what an AI model reads and writes, and why it is built this way. It assumes no programming background. If an editor, a lawyer or a source asks how a fact in your notes was produced, you should be able to answer in plain terms.

## Three stages

Every document goes through three stages, in order. **Add documents** runs all three for you; **Activity → Maintenance** has a card for each, so you can run them one at a time.

| Stage | What happens | Who does it |
|---|---|---|
| Pre-processing | Convert the file into readable text, and list the names and figures on each page | Software and small models on your computer: no cost, nothing sent anywhere |
| Processing | Read the text and note the facts | A cloud AI model, one document at a time |
| Post-processing | Cross-check, merge and write up the investigation | Ordinary software and a cloud AI model, across every document you have |

## Pre-processing: turning a document into text

Before anything can be read, it has to become text a computer can search. This stage runs entirely on your computer, and costs nothing.

If a PDF already has selectable text, Watchdog reads it directly. If it does not (a scanned court filing, a photographed ledger, a fax), Watchdog runs optical character recognition, or OCR: the same idea as a scanner turning a photo of a page into text you can copy, just automated. It decides page by page, so a 200-page filing with two scanned exhibits gets OCR on those two pages only. The tool doing this is [Docling](https://github.com/docling-project/docling), an open-source document reader that also recognizes tables and page layout, so a financial statement's rows and columns come through as structured text rather than a jumble. OCR reads each scanned page at the resolution of the scan or screenshot on it, so small print keeps every pixel it has. Watchdog keeps where each line of OCR'd text sits on the page, so the app can highlight a word on the scan itself; the scan is never altered.

Some pages give no text at all: a blank page, a photograph, a page the scanner missed. The document's **Details** tab lists them, along with any scanned pages the OCR engine was unsure of, so you know which pages to look at yourself.

<a id="the-documents-language"></a>Watchdog also works out what language each document is in, from the text of each page: the file's own text, or for a scan, a first reading in English. It uses [py3langid](https://github.com/adbar/py3langid), a small language detector that runs on your computer and recognizes about 100 languages from patterns of letters, so French read with English settings is still recognizably French. A page with too little text to judge, such as a stamp, a signature or a page of figures, counts as whatever most of the document is in, so a bilingual stamp or heading never makes a document count as mixed. Then:

- **Mostly English:** nothing more happens.
- **Mostly one other language:** its scanned pages are read again in that language (plus English, for names and headings), with no question.
- **Mixed,** for example some pages English and some French: when its scanned pages include some in the other language, Watchdog asks before anything is sent whether to read those pages again in their language. This should be rare.

A [sidecar file](using-watchdog.md#sidecar-files) can name the language instead, and then nothing is detected. The document's details say which language it is in and which pages were read in it. How much reading again helps depends on the OCR engine. On a Mac, in our tests, Apple Vision read French, German and Russian scans the same whatever language it was given, but read Chinese only when told to. Tesseract reads a language only with that language's data installed, about 4 MB each; Watchdog never downloads it, and a document's details say when it was missing. RapidOCR, used on Windows and Linux, reads most languages written in the Latin alphabet, as well as Chinese and Japanese, with one model and needs nothing more; for other scripts it would need a separate download, which Watchdog does not make, and the details say so.

An audio or video recording is transcribed instead, by [Whisper](https://github.com/openai/whisper), an open-source speech-recognition model from OpenAI, running on your computer through [faster-whisper](https://github.com/SYSTRAN/faster-whisper): the recording is not uploaded anywhere. Speech recognition is good but not faithful. It cannot tell who is speaking, and it mishears names and numbers it has not met before, so the next stage is told it is reading a machine transcript.

A model reading quickly can skim past a figure in a footnote or a table row. So pre-processing also makes a checklist for the next stage. Ordinary code finds the dollar figures, other numbers, percentages, dates and court file numbers on each page by their shape, and a small model on your computer, [GLiNER](https://github.com/urchade/GLiNER), finds the names of people, organizations and places. This is done once per document and kept with it. On a long document it can take several minutes, so reading the document again, or retrying it after a failure, does not pay that time twice. If GLiNER cannot run, the checklist is made without names and the document is still added.

Pre-processing also fingerprints every document, so a file you (or a colleague) already added is set aside rather than processed twice, and a looser check flags documents that are similar but not identical, such as a redlined revision of a contract.

## Processing: reading like a reporter

This is where an AI model reads each document and takes notes, the way a reporter marks up a printout with a highlighter, except that every note is structured and tied to a page.

**First, the model works out what kind of document it is**: a bankruptcy filing, a municipal contract, a land transfer, a court affidavit. Each type has its own [record skill](#record-skills), a set of instructions for what matters in that kind of record, and the model reads the document with the right one.

**Then it reads the whole document and writes down what matters.** For each material fact (a dollar figure, a date, an allegation, a change of ownership) it records the fact, the page it came from and, when the exact wording matters, a short quotation. It also lists every person, company and place named. This is deliberately close to how a journalist reads primary sources: not summarizing in the abstract, but pulling out the concrete, checkable claims.

<a id="dates"></a>**Dates.** The model writes a fact's date as the document printed it, in whatever language. Ordinary code then turns it into a calendar date using [dateparser](https://github.com/scrapinghub/dateparser), which knows the month names of every language it supports ("12 septembre 2019", "3 maggio 2020", "15 березня 2021", "2021年3月15日"). It is careful in three ways. It places a date only when the year is printed, so "March" or "le 3" is never assumed to mean this year. It keeps only the precision the wording gives, so "mai 2020" goes on the timeline as May 2020, not a made-up day. And it never guesses the order of a date written in figures: 03/04/2021 could be 3 April or 4 March. It reads the order from the document instead, when the document shows it: a printed format such as "DD/MM/YYYY", or another date in it that can be read only one way, such as 25/04/2021. A date settled that way is marked **date inferred** on the timeline. When the document shows no order, or shows both, the date goes on the timeline at 2021 until the step described [under post-processing](#date-pass) settles it. Relative dates ("the following Tuesday") are never read by code. A two-digit year that could belong to either century ("3-Mar-65") goes to that step too. The document's own date is read by the same rules, and shown as printed when they do not settle it.

The model is also handed the checklist pre-processing made of the names and figures on each page it is reading, as a backup: it is not asked to notice a number in a table on page 52, only whether the number it is shown matters. No model on your computer runs before or during this reading; the only local models used in this stage are the search models described [under Search](#search), which index the document once its facts are written. (A document read by an earlier version of Watchdog, before the checklist was kept, has it made at this point instead.)

The model is asked to mark any fact it **inferred** (reasoned to, rather than read) and Watchdog shows that mark beside the fact. The mark is only the model's own hint, so always follow a fact back to its source before you rely on it. [Checking facts](using-watchdog.md#checking-facts) explains how.

### How a passage is found

The model usually records only a page number for a fact. So that you can see the evidence beside the claim, Watchdog then looks for the sentence on that page that best supports it. This is ordinary code, not AI: it breaks the page into sentences, picks out the fact's figures, dates and distinctive words, gives the rarer ones more weight, and keeps the sentence (or pair of sentences) that shares the most. If the model's quotation was confirmed in the source, that is used instead. When nothing on the page is close enough, the app says "No matching passage found" rather than guess. The app calls it the closest passage: it shows where to look, and does not confirm the fact.

## Post-processing: cross-checking and writing up

The real value of an investigation is in what connects across documents. That happens once every document in the batch has been read.

Much of it is plain bookkeeping by ordinary software: gathering every fact about a person or company onto one note, and sorting events into a timeline. The facts on an entity's note are always the documents' own facts, each with its page, never a model's retelling of them.

<a id="same-entity"></a>**How Watchdog decides two names are the same.** A name alone is weak evidence, because two different people can share one. So Watchdog asks what else the two records have in common, and acts on how sure that makes it:

- When both carry the same registration, licence, court file or parcel number, or a person's full name comes with the same role, employer or street address, or two records of a company, public body or place carry the same proper name, ordinary software merges them. While it reads a document, the AI model notes whether each organization's or place's name is its own name ("Government of Northland", "General Holdings Corp.", however ordinary the words) or a description standing in for one ("the Board", "the City"). The same proper name means one thing within an investigation unless you have marked the two records not the same, or they carry different registration numbers, which is a question for you; a description never merges on its name alone. A party's role in a case or a contract ("the Plaintiff", "Defendant by Counterclaim", "the Landlord") is not treated as a name at all, since every lawsuit has a plaintiff of its own. A place known by one word ("Kingston") or by a street with no number ("Main Street") is not merged on its name either, since more than one town can have it; the AI model compares the two records' facts instead. So it does for a name that many places or companies share: "Lot 12", "Human Resources Department", or "100 Main Street" with no town. Accents, hyphens and capitals never make two names different ("Hydro-Québec" and "Hydro Quebec"). Documents added before this note existed are judged by whether the name looks specific enough ("Northgate Civil Works Ltd.", not "the City"). A street address counts as the same when only its writing differs ("1200 Example Ave NW" and "1200 Example Avenue Northwest, Port Calder"), never when the unit, civic number, street or postal code does.
- When two people share a full name and nothing else, or a name is a description standing in for one, an AI model reads both records' facts side by side and merges them only if it is confident.
- When one name is an initialled or shortened form of the other ("J. Smith" and "John Smith"), nothing merges them automatically: you decide, on the Merges tab in Review. The same goes for one name with two different registration numbers, driver's licences or court files, and for one number given to two different names, such as a company before and after it changed its name.

A short name can turn up in dozens of documents, each time recorded on its own, because the name alone cannot say whether they mean one thing. The model reads all the records with that name together, up to 30 at a time, and says which of them are the same and which it cannot tell apart; those it cannot tell apart wait for you in Review. A larger set is read in parts, then the results of the parts are read together. Anything a run could not get to is compared again on the next run, and the run's output says how many.

Every merge is written to a log you can read, and a pair you mark "not the same" is never merged automatically afterwards.

The parts that need judgement go to an AI model. They are of two kinds. **Housekeeping** calls match, check and tidy: everything in the list below up to settling dates, and choosing what is worth your time. **Writing** calls produce prose you read: the summaries and the briefing. The finishing step uses one model for both unless you choose a different one for either kind in Settings (see [the Settings reference](models-and-cost.md#settings-reference)).

- **Recognizing the same entity under different names.** "Calder Valley University" and "CVU" are the same institution, but only a model can say two different-looking names refer to the same one. It is deliberately cautious, since a wrong merge would quietly conflate two different people.
- **Flagging contradictions.** If one document says a company was dissolved in March and another says it filed papers in June, the discrepancy is flagged on the entity, with both sources: not resolved, not hidden. The model compares each new document's facts with the facts already recorded, and the sentences they rest on, never a summary. Older facts are not compared with each other on every run, which keeps each run's cost tied to what it adds; **Re-check contradictions** does that on demand.
- <a id="relationship-wordings"></a>**Grouping relationship wordings.** One document calls a person "lawyer for" a group, another "counsel for" it. Software first treats wordings as the same when they differ only in capitals, punctuation, an article or a plain plural, and never treats a change of word as trivial. A model then decides which of the remaining wordings name exactly the same relationship, and is told to keep apart anything that differs in rank, side, scope or time (a partner and a senior partner, counsel for and counsel against, a director and a former director). The documents' own wordings stay visible beside the one shown.
- <a id="fact-tags"></a>**Filing facts under the entity a document meant.** Each fact is labelled with the entities it is about, by the short labels (ids) the document's own entities were given. Sometimes the model uses a label it never gave to any entity, such as an abbreviation for a company it recorded under its full name. Software points a label that is only a near miss (different spacing, a shorter or longer form) at the entity meant as soon as the document is read. The rest go to a model, first thing in the finishing stage, with a few of the facts that carry the label and the document's entities; it answers which entity the label means, or none. Code checks that the answer is one of the document's own entities. The fact is then filed under that entity, on its page and its timeline, marked **link inferred**. A label nothing matches is dropped as before: the fact stays in the document's record but is filed under no entity. The run's processing log says how many labels named no entity, and how many were dropped.
- <a id="relationship-targets"></a>**Matching relationship targets named only by a label.** The model that reads a document names the other side of a relationship by a short label (an id), and sometimes uses one it never gave to any entity: "northgate" for Northgate Civil Works Ltd., or a label with a stray space. Before anything is saved, software first matches a label that differs from an entity's name, alias or id only in capitals, spacing or punctuation, looking in the same document first and then in the rest of the investigation. The labels left over go to a model with the relationship, the entity that names it, the document's entities and a few similarly named entities from elsewhere; it answers which of them the label means, or none, and is told to answer none when unsure. Code checks that the answer is one of the entities it was shown, not the entity naming it, and of a fitting type (a person is never matched to a company). A relationship the model matched is marked **inferred** beside its target. A label nothing matches stays a lead for you to check.
- <a id="request-sources"></a>**Grouping where requests can be got.** Review groups document requests by the office, registry or company the model said holds them, so one request letter can cover a group. Software groups names that differ only in capitals, punctuation or what follows a comma; it cannot tell that a registry's official name, a description of it and a service that resells its records are one place. When a run adds a request naming a place in a way not seen before, a model is shown every distinct name, including the existing groups, and gives each a short label, the same label for names of the same place. It is told to keep apart different places, such as two courts or a ministry and an agency under it. Code checks each label and groups only names that received the same one, never two that you showed apart. The requests themselves are not changed.
- <a id="date-pass"></a>**Settling the dates code could not.** Before anything is saved, the dates code could not read (a period such as "April to June 2024", a quarter, a date in words, a relative date, or one written in figures that can be read two ways) go to a model with the fact and the document's own date. It answers a date, a start and an end, or nothing. Code checks every answer: it must be a real calendar date, fall within the years the document printed, and, for a date in figures, be one of its two readings. A date the model settled is marked **date inferred** on the timeline, with the printed wording beside it. When the step does not run or finds no answer, a date written in figures keeps its year and the rest stay off the timeline; the fact itself is always kept.
- **Writing summaries.** Once an entity has come up in two or more documents, a model writes a short summary of what is known about it, citing the facts its sentences rest on. It works from the facts, not from its own earlier summary, so a mistake is not carried forward. Facts you have disputed are labelled, and the summary is told not to present them as established. The summary sits above the facts and never replaces them.
- **Writing the briefing.** At the end of every run, a model writes a short account of what the new documents show, what they change about what was already known, what they leave out and up to three things to do next, citing the facts it rests on. It works from the documents' summaries and facts, along with what earlier documents recorded about the same people, companies and places, what recent briefings left open, and both sides of each contradiction the run found. It runs from about 200 words for one document to 450 for a large batch that adds to earlier ones, and is told to say when nothing stands out, to report a claim made in a lawsuit as a claim, and never to suggest getting a document you already have. The list of documents and the counts of what is waiting in Review, at the end, are added by code. When a batch is too large to read at once, a model first reads it in groups of related documents and notes what each group shows, and the briefing is written from those notes. If part of a batch still had to be shortened, or some pages were hard to read, a line at the top says so.
- **Looking for what seems to be missing.** The briefing's model works from extracted facts, so it can call something missing that a page does say. Before the briefing is saved, code searches the full text of every document for each thing it lists as missing and each step it suggests, and a model reads the pages found. When one of them holds the answer, the briefing gives it, with the page, under **Answered elsewhere in the documents** instead. A thing still listed under **Looked for and not found** was searched for this way, which is good evidence but not proof that no document has it.
- **Writing the story so far.** From the second batch on, a model rewrites a standing account of the whole investigation, of at most a page. Software chooses what it reads: up to several hundred facts, favouring those that summaries and briefings cite, that you verified, that match your context or watchlist, or that concern the people and companies in the most documents, and taking some from as many documents as it can. The model never reads the last version or the briefings, only the last version's headings and open questions, so a mistake is not copied from one version to the next. What it says is missing is looked for in the full text first, and its citations are checked, as for a briefing.
- <a id="worth-your-time"></a>**Choosing what is worth your time.** After the briefing, a model reads each open contradiction, inferred link and document request it has not seen before, and the leads noted while reading each new document, with your brief, and puts it in one place: on the short list called Worth your time, with a title and a reason; set aside, because it is two sides of a dispute, a likely typo or a document you seem to have already; or left in its queue. Most are left. When it proposes more than fits a short list, a second call picks among them. Code finds the documents a request might already be, by the words in their titles, and the model may only choose one of those. A place that doesn't fit the kind of item moves nothing, code alone decides what is a repeat, and nothing is deleted or marked handled. An item you have placed yourself is never asked about again.

**Checking citations** is code, not a model. Each citation names a fact by its id; code turns it into a link, drops it from a summary or briefing if it names no stored fact, and labels it if you have disputed the fact or the model inferred it. Code then compares each cited sentence with the facts it cites, and adds a short note to one that gives a figure, a date or a name those facts do not hold. It cannot tell whether a sentence with the right figure says the right thing. Sentences without a citation are allowed, because a summary connects and frames facts; the cited facts remain the record.

**Starting a conversation with Claude** is bookkeeping too: ordinary software builds a short account of the whole investigation from its records and gives it to Claude first.

## Search

Two more small models run on your computer and support Search. The **embedding model** ([bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) by default, run through [fastembed](https://github.com/qdrant/fastembed)) turns every passage and note into a numeric fingerprint of its meaning, which is what lets a search for "offshore trust" find a passage about a "shell arrangement". The **reranker** ([bge-reranker-base](https://huggingface.co/BAAI/bge-reranker-base)) re-orders what search turns up, putting the most relevant results on top. Neither reads anything into what a document means; both just help you find things.

## Record skills

A record skill is a plain Markdown file that encodes what an experienced investigative journalist knows about one type of document: which fields are always there, which patterns are anomalous, what the terminology means, and what investigators typically miss. It is the difference between a first-year reporter reading a bankruptcy filing and a twenty-year veteran, who notices the related-party transfer buried in the creditor list.

Watchdog ships with skills for 33 document types. A quick classification step, on a small, inexpensive model, reads each document's opening pages and picks the closest skill. A document that matches none is read with [general records](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/general-records.md), a framework for any unfamiliar record. **Settings → Record skills** lets you read every skill in full.

You can skip classification by pinning a skill: for one run with **Record skill** in the Add documents options, permanently with **Default skill** under [Processing](models-and-cost.md#processing), or for one document with a [sidecar file](using-watchdog.md#sidecar-files).

Skills are jurisdiction-agnostic by default: universal principles come first, with specific jurisdictions (Canada, US, UK, Australia, EU) treated as examples, not defaults.

#### Financial and corporate

| Skill | Covers |
|-------|--------|
| [`corporate-filings`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/corporate-filings.md) | Registrations, director filings, shareholder registers, beneficial ownership |
| [`financial-statements`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/financial-statements.md) | Audited statements, annual reports (10-K/10-Q), MD&A, auditor opinions, related-party disclosures |
| [`regulatory-filings`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/regulatory-filings.md) | Securities disclosures, insider trading reports, SEDAR+/EDGAR filings |
| [`bankruptcy`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/bankruptcy.md) | Bankruptcy filings, creditor lists, trustee reports, restructuring proceedings |
| [`insurance-filings`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/insurance-filings.md) | Regulatory returns, actuarial reports, reinsurance treaties, market conduct reviews |
| [`tax-documents`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/tax-documents.md) | Charity information returns (T3010, Form 990), nonprofit filings, trust returns |

#### Legal and regulatory

| Skill | Covers |
|-------|--------|
| [`court-documents`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/court-documents.md) | Civil claims, affidavits, judgments, orders, injunctions |
| [`criminal-proceedings`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/criminal-proceedings.md) | Charging documents, bail decisions, trial decisions, sentencing, forfeiture orders |
| [`administrative-tribunals`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/administrative-tribunals.md) | Quasi-judicial bodies: housing and services human rights, competition, privacy, utility regulation |
| [`labour-arbitration`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/labour-arbitration.md) | Grievance awards, labour board decisions, unfair labour practices, collective agreements |
| [`immigration-refugee`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/immigration-refugee.md) | Asylum decisions, detention reviews, deportation orders, judicial reviews |
| [`healthcare-licensing`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/healthcare-licensing.md) | Discipline decisions, fitness to practise, facility inspections (medicine, nursing, pharmacy) |
| [`professional-licensing`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/professional-licensing.md) | Discipline decisions for lawyers, accountants, engineers, financial advisers, real estate agents |
| [`legislation`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/legislation.md) | Statutes, regulations, orders-in-council, bills, policy directives |

#### Government and public records

| Skill | Covers |
|-------|--------|
| [`government-contracts`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/government-contracts.md) | The full procurement lifecycle: RFPs, bids, sole-source justifications, awards, amendments, vendor performance |
| [`audit-reports`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/audit-reports.md) | Auditor general reports, performance audits, inspector general reports |
| [`government-reports`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/government-reports.md) | Royal commissions, public inquiries, committee reports, white papers, consultations |
| [`foi-responses`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/foi-responses.md) | FOI/ATI response packages, exemption indexes, redaction logs |
| [`legislature-transcripts`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/legislature-transcripts.md) | Hansard, committee transcripts, question period, congressional hearings |
| [`lobbying-records`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/lobbying-records.md) | Lobbyist registrations, communication reports, revolving door disclosures |
| [`election-filings`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/election-filings.md) | Campaign finance returns, donor lists, third-party advertising disclosures |
| [`municipal-records`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/municipal-records.md) | Council minutes, zoning decisions, conflict-of-interest declarations |
| [`police-records`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/police-records.md) | Occurrence reports, use-of-force records, public complaint decisions, coroner's inquests |
| [`corrections-records`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/corrections-records.md) | Parole board decisions, probation orders, prison inspection reports, correctional oversight |
| [`environmental-filings`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/environmental-filings.md) | Pollutant release inventories, environmental assessments, compliance orders |

#### Property

| Skill | Covers |
|-------|--------|
| [`real-estate`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/real-estate.md) | Title transfers, mortgages, liens, assessments, land registry and title systems — common law and civil law; caveats, PPSA/RDPRM charges |
| [`vehicle-registrations`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/vehicle-registrations.md) | Motor vehicle and vessel registrations, title transfers, liens, fleet records |

#### Specialized

| Skill | Covers |
|-------|--------|
| [`academic-research`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/academic-research.md) | Grant applications, ethics decisions, conflict-of-interest disclosures, retraction notices |
| [`aircraft-logs`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/aircraft-logs.md) | Aircraft registrations, ADS-B flight tracks, safety investigation reports |
| [`dns-whois`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/dns-whois.md) | WHOIS records, DNS data, IP allocation, SSL certificate transparency logs |
| [`news-clippings`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/news-clippings.md) | News articles, press releases, wire stories, corrections, retractions |
| [`audio-video`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/audio-video.md) | YouTube transcripts, podcast transcripts, earnings calls, press conference recordings |
| [`websites-html`](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/websites-html.md) | Any HTML file or downloaded website page — both its presentation content and its underlying markup (tracking IDs, hidden elements, outbound links) |

## Reading and pinning skills

### Your own skills

You can add your own skills as plain Markdown files, no code required. **Settings → Record skills** shows the folder they go in, with **Show in folder** to open it. A skill of your own overrides a built-in one of the same name, so you can adapt one to your beat by copying and editing it. Start from the [template](https://github.com/tomcardoso/watchdog/blob/main/src/watchdog/skills/records/_template.md), and lead with patterns that apply anywhere, treating specific jurisdictions as examples. To contribute a skill to the project, see the [authoring guide](https://github.com/tomcardoso/watchdog/blob/main/.claude/skills/authoring-record-skills/SKILL.md).

## What leaves your computer

Your investigation is a folder on your computer, and Watchdog has no server of its own. Reading files, transcribing recordings, recognizing text in scans and searching all happen on your computer. Text leaves it when an AI model has to read something, or when something is looked up online:

| When | What is sent | To whom |
|---|---|---|
| Adding documents: processing | The extracted text of each document, the details and notes you typed about it, and the investigation's brief, `context.md`. Never the file itself. | The provider of the model you chose |
| Adding documents: post-processing | Facts, names and short quoted excerpts from the investigation's documents, and the brief | The provider of the model you chose |
| **Ask Claude** | Your questions, the instructions and brief, and whatever Claude reads to answer: pages and passages of documents, facts, entity and document notes, saved pages, files in `context/`, and sometimes a picture of a page | Anthropic, always, whichever model read the documents |
| Claude searches the web | The words searched for | Anthropic, which runs the search |
| Claude reads a web page, or queries public data | The address, which can hold search terms | The website. Anthropic is told the name of a site before Claude opens a page on it |
| You download links, or keep web sources from a conversation | The address, from your own internet connection ([what the site can see](using-watchdog.md#what-the-site-can-see)) | The website |
| You save a page to the Wayback Machine, or turn that on for sources | The page's address | The Internet Archive |
| Setup and updates | A request for the file, and nothing about your investigations | GitHub and the services that host Watchdog's libraries and models |

[Your own notes](using-watchdog.md#history-and-your-notes) are not sent, unless you let Claude read them. With a [model on your own computer](models-and-cost.md#local-and-self-hosted-models), the first two rows stay there; the others don't change. The first time you ask Claude about an investigation that only such a model has read, Watchdog asks before anything is sent.

What a provider may do with the text afterwards differs a good deal from one to the next, and on a Claude plan it depends on a setting in your account: see [What each provider may do with your text](models-and-cost.md#what-each-provider-may-do-with-your-text). Once sent, text can't be called back. That is why Watchdog must only be used on documents that are public or presumptively public, whichever model reads them.

---

**Where next:** [Models and cost](models-and-cost.md) for which model runs each stage and what it costs, or [Using Watchdog](using-watchdog.md) for the day-to-day work. The precise technical reference is [`ARCHITECTURE.md`](https://github.com/tomcardoso/watchdog/blob/main/ARCHITECTURE.md) in the project's repository, and an [illustrated walkthrough](https://claude.ai/code/artifact/d16050d6-3357-411c-9b88-26271a330435) follows one document from dropped file to result.
