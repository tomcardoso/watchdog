# Using Watchdog

This page covers the day-to-day work of an investigation, task by task: adding documents, checking what Watchdog found, working through what it flagged, asking questions and keeping your investigations in order. Read [Getting started](getting-started.md) first if you have not added your first documents yet.

> **Public records only.** The app sends the text of your documents to the AI model you chose. Before it sends anything, it shows a warning with the number of documents and where they go: the provider (Anthropic, OpenAI, DeepSeek, Google or OpenRouter) or, for a [self-hosted model](models-and-cost.md#local-and-self-hosted-models), its server's address. Use Watchdog only for documents that are public or presumptively public.

## Finding your way around

The sidebar groups the screens. **Overview**, **Documents**, **Entities**, **Timeline** and **Network** are under Investigation; **Context**, **Watchlist**, **Review**, **Search**, **Ask Claude** and **Reports** under Work; **Activity** and **Settings** below them. The investigation's name sits at the top: click it to switch to another investigation, see all of them, or create one. The app's version is at the bottom.

Press **⌘K** (Ctrl+K on Windows and Linux) anywhere to jump to an entity, a document or a screen by typing part of its name, or to start a search or a question. Type a question about Watchdog itself, such as "verify a fact" or "spending limit", and it also lists the sections of this guide that answer it. **View** has a shortcut for each Investigation screen, from Overview to Network (⌘1 to ⌘5, or Ctrl+1 to Ctrl+5), and **Ctrl+Tab** and **Ctrl+Shift+Tab** move to the next or previous item in the sidebar, in order, on every computer. **⌘[** and **⌘]** (Ctrl+[ and Ctrl+] on Windows and Linux) go back and forward through the screens you have visited; on Windows and Linux, Alt+← and Alt+→ do too, except while you are typing. **Help → Take the Tour** walks through the app one screen at a time, using the [sample investigation](getting-started.md#try-the-sample-investigation).

The **Overview** is the investigation's front page. Type a question in the box at the top to start a conversation in [Ask Claude](#ask-claude). Under it, one line gives the number of documents, entities, facts and timeline events, each a link to its screen. Then comes [the story so far](#story-so-far), a page on where the whole investigation stands; the latest briefing, on what the last documents added; and **Worth your time**, the first five items on the short list Review keeps for you (see [Worth your time](#worth-your-time)), with a link to the rest. At the side, **Everything else** counts the other contradictions, inferred links, document requests, watchlist alerts and disputed facts still open; none of it is urgent. **Housekeeping**, folded to one line under it, totals the possible duplicate documents, possible same entities, gaps in the record and items Watchdog set aside; click it to see all four. **In progress** lists what is still being added. Each item links to the screen that deals with it.

<a id="story-so-far"></a>**The story so far** is one account of the whole investigation: what the documents show, what is disputed, what was looked for and not found and, now and then, what might be a story and what would have to be confirmed first. Watchdog rewrites it each time you add documents, starting with the second batch; after the first, the briefing says everything there is to say. It is written from the facts themselves, not from its own last version, and page numbers in it open the source as they do in a briefing. If documents have been added since it was written, it says how many, and **Update** rewrites it after showing you the cost. An investigation made with an earlier version of Watchdog offers **Write the story so far**. **Read it all** opens the whole page in [Reports](#reports), where **History** keeps the earlier versions. In a large investigation it draws on several hundred of the most telling facts rather than all of them, so a matter it does not mention may still be in the documents.

Watchdog remembers when you last opened Review in each investigation. In Review, each item a batch added since then is labelled **New**.

A typical loop, once the first batch is in: add documents, read the briefing and the story so far, work through Review, then ask questions. After a substantial batch, **Find connections** in Ask Claude looks for connections you did not think to ask about.

## Adding documents

Drop files or folders onto the window, or choose **Add documents** (top right, or **File → Add Documents…**). The dialog takes you through four steps:

![The Add documents dialog, on its first step: files to add, and the files already waiting in the investigation.](images/app-add.png)

1. **Choose.** Pick files or folders, or drop them onto the open dialog: the list of files to add lights up while you drag, and dropped files join it. The dialog also lists anything already waiting in the investigation, file by file, such as pages from **Fetch Links** or documents read but not yet extracted, and offers to retry documents that failed before. **Options** holds every setting for this run only: models, effort, **Documents at once**, **Record skill**, **Second-read check**, **Wait out rate limits** and the rest. A model or effort left on its setting says under it which model, or which effort, the run will use. Files have to be read before they can be priced, so the likely cost is shown at step 3. When documents are already read and waiting, **Estimate cost** shows it here too, and **Compare all models** shows it for each model.
2. **Reading documents.** The files are copied into the investigation (the originals stay where they are) and converted to text on your computer, with OCR (optical character recognition) for scanned pages, and a small model on your computer lists the names and figures on each page for the model that reads them next. Recordings are transcribed here, one at a time; the first one also downloads the transcription model, once. Everything you chose is read together, several files at a time (one at a time on a Mac that reads them with its graphics processor, which is faster at each one). Nothing is sent anywhere during this step. Reading uses most of your computer's processors and memory, so only one investigation reads documents at a time: if another investigation is reading when you start, this step waits, says which investigation it is waiting for, and starts when that one finishes. You can stop it while it waits.
3. **Before sending documents to a model.** Files from this reading that could not be read are listed first, then any set aside because the investigation already has them. Each is mentioned once, not again the next time you add documents. If a document is partly in another language, for example some pages in English and some scanned pages in French, Watchdog says so here and offers **Read again in French**: it reads those scanned pages again in their own language, on your computer, before anything is sent. It costs nothing; without it the pages are added as first read. (A document mostly in one other language needs no question: its scanned pages are read in that language as it is read. See [how the language is decided](how-it-works.md#the-documents-language).) Then the public-records warning, with the number of documents, which model receives them and, if you keep more than one key, which key pays. Under it are the run's likely cost and how long it may take; [Controlling cost](models-and-cost.md#controlling-cost) says how both are worked out. Nothing is sent until you choose **Acknowledge and add**. **Back** returns to step 1, where you can change the models or add more files; what has been read stays read. With [Auto-approve](models-and-cost.md#auto-approve) on and every step on your Claude subscription, this step is a short notice instead; when every step runs on a model server on this computer, it is skipped.

   When nothing needs your confirmation, which means Auto-approve applies or every step runs on this computer, steps 2 to 4 run side by side: each document goes to the model as soon as it has been read, while the rest are still being read, so the whole run finishes sooner. A document partly in another language is the exception. It is read but not sent, and once the run ends the dialog offers **Answer the question**, which asks about it as step 3 would have, then adds it.
4. **Adding.** Each document is extracted, then the finishing steps write everything to the investigation and produce a briefing. **Hide** closes the dialog while the run continues, with its progress in the corner of the window; the **Show progress** button on that card opens the dialog again. **Stop** ends it cleanly, and adding again resumes it.

A bar across the top of the dialog follows the whole run, in five parts: **Read** (on this computer), a diamond for the confirmation, **Extract**, **Write up** and **Brief** (these three use the model). Each part fills by its own count: files read, documents extracted, then the finishing steps. The parts are not sized by time, because how long a run takes depends on the documents, so a part that fills quickly may be followed by one that fills slowly. A line above the bar says what is happening now, such as "Extracting · 4 of 9 documents" or "Writing up · step 9 of 10", and names the step. When documents are read and extracted side by side, **Read** and **Extract** fill together and the line reads "Reading and extracting", with both counts; no time left is given until reading ends, since until then it is not known how many documents there will be. Once enough of a part is done to judge its pace, the line also says roughly how long is left, such as "About 6 minutes left at this pace". That figure assumes the rest goes as fast as what is done so far, so it can move as documents of different sizes finish; in **Write up** and **Brief** it covers only the step under way, since the steps differ too much to time together. The new documents appear in the investigation part-way through **Write up**, once every document in the batch has been extracted and matched with what the investigation already holds; the summaries, timeline and briefing follow. The dialog says which of the two it is waiting for. Below it, the dialog lists the files being read, then the documents being extracted, then the finishing steps; a step marked **Nothing to do** had no work in this run. The diamond is drawn dashed when the confirmation was not needed. The card in the corner shows the same bar while the dialog is hidden.

You can add more files at any point. Dropped at step 3, they take you back to step 1: the documents already read stay waiting, so the next confirmation covers them and the new ones together. Dropped while documents are being read, they are read next, before anything is sent. Dropped during a run, they are listed in the dialog to read when it finishes.

The run stays with the investigation you started it in, and you can add documents to several investigations at once: open another investigation and choose **Add documents** there, and it gets its own dialog while the first carries on. Each corner card names its investigation when that is not the one open, and **Show progress** switches to it. If an investigation that is not open reaches its confirmation, a notice says so, with **Switch to** that investigation; nothing is sent to a model until you confirm. Two things are shared between investigations: reading documents happens one investigation at a time, and on a Claude subscription the investigations share the **Documents at once** setting (see [Models and cost](models-and-cost.md#controlling-cost)). A step that is waiting for another investigation says which one.

Quitting Watchdog stops every run in every investigation, so if anything is running it asks first and lists what would stop. If you quit anyway, each run stops as **Stop** would stop it: finished documents are kept, and adding documents again finishes the rest.

**Rename files before adding them.** Watchdog labels documents by their filename: `shell-co-annual-report-2023.pdf` is useful; `scan0042.pdf` is not.

**Duplicates are handled automatically.** A file byte-identical to one already added, under any name, is set aside rather than processed twice. Watchdog tells you once, when you add it; the copy then stays on the **Documents** screen under **Set aside** until you choose **Remove**. Similar but not identical files, such as a redlined revision, are flagged on the Duplicates tab in Review, never skipped.

**Right after installing or updating,** adding documents waits until setup has downloaded what it needs to read them, in the background. The buttons say why, and the **Finishing setup…** bar at the bottom of the sidebar shows how far along it is.

**File → Fetch Links…** downloads web pages from a list of addresses into the investigation. They wait there until the next time you choose **Add documents**, which reads them along with anything else you add.

### Supported file types

| Format | Extensions | Notes |
|--------|-----------|-------|
| PDF | `.pdf` | Text-based, scanned, or a mix; OCR applied page by page wherever the text layer is missing or garbled, or is only a stamp typed over a scan |
| Word | `.docx` | Tables and formatting preserved |
| Excel | `.xlsx` | |
| PowerPoint | `.pptx` | |
| Image | `.jpg`, `.jpeg`, `.png`, `.tiff`, `.tif`, `.bmp`, `.webp` | OCR applied automatically |
| Web page | `.html`, `.htm` | |
| Plain text | `.txt`, `.csv`, `.md` | Accents are read correctly whether the file was saved on Windows, on a Mac or as Unicode |
| Rich text | `.rtf` | |
| Email | `.eml`, `.msg` | The message only: add its attachments as separate files |
| Audio | `.mp3`, `.m4a`, `.wav`, `.aac`, `.ogg`, `.oga`, `.opus`, `.flac` | Transcribed on your computer |
| Video | `.mp4`, `.m4v`, `.mov`, `.webm`, `.mkv`, `.avi` | The sound track is transcribed; a video with no sound cannot be added |

### Recordings

A recording is transcribed on your computer by a speech-recognition model, before anything else happens to it. A transcript's "pages" are blocks of five minutes, so a fact from a recording cites a time range such as 10:00–15:00 rather than a page; click it to play that passage. Each passage starts with the time it was spoken.

A machine transcript is a draft, not a record. It has no speaker names, so it cannot tell you who said what unless the speech itself does ("Councillor Ferreira, you have the floor"). It mishears names first, then figures and technical terms. Watchdog tells the model it is reading a transcript and to flag names and figures that look wrong, but before you quote anyone, click the timestamp and listen. The model used is set under [Transcription](models-and-cost.md#transcription).

### Sidecar files

A document's details are where it came from (`source`), when you got it (`obtained`), your notes for the extraction model (`notes`) the [record skill](how-it-works.md#record-skills) it is read with (`skill`) and the language it is in (`language`). Every one is optional. They live in a small `.yml` file next to the document, called a sidecar.

The simplest way to set them is **Edit details**, which writes the sidecar for you:

- **Before a document is added:** under **Not yet added** on **Documents**, the pencil beside a file waiting to be added, or one read and waiting for the model.
- **Afterwards:** on the document's **Details** tab.

Changing the source, the date obtained or the notes costs nothing and is saved at once: the document's note shows the new source and date straight away, and its earlier version stays in [history](#history-and-your-notes). Changing the record skill of a document already extracted means extracting it again, which is billed, so Watchdog shows the same estimate and public-records acknowledgement as **Retry extraction** and changes nothing until you agree. That is only possible while the document's text is still kept for a retry (as it is for an extraction flagged as having few facts); otherwise the record skill cannot be changed there. The language is used when the document is read, so it can be set only on a file waiting to be added.

You can also write a sidecar yourself, before adding the document. Give it the document's name with `.yml` added, as in `shell-co-annual-report-2023.pdf.yml`:

```yaml
source: https://www.sedar.com/filing/xyz
obtained: 2026-06-05
notes: Check the director change on page 12.
skill: corporate-filings
language: French
```

`source`, `obtained` and `notes` are kept with the document. `skill` pins that one document's [record skill](how-it-works.md#record-skills) and skips classification for it, so a batch of mixed document types can be pinned one by one; it must name a skill from **Settings → Record skills**. `language` says what language the document is in, as a name (`French`) or a code (`fr`), so Watchdog reads its scanned pages in that language instead of working it out; use it when you know and the document has too little text for Watchdog to tell. Any other field is dropped. A sidecar Watchdog cannot make sense of, such as one with a line that is not in this form, does not stop the document: it is added without details, the run’s output says so, and the sidecar stays in `incoming/`. A sidecar you write yourself is read once, when the document is read, so write it before adding the document; after that, use **Edit details**. Files saved by **Fetch Links** and web sources you kept arrive with a sidecar already attached.

## Reading a document

**Documents** shows every document as a grid of first-page thumbnails or a sortable list. **Not yet added**, above it, shows files not yet in the investigation (waiting, failed or set aside), says why any failed, and has **Retry** (send failed documents to the model again) and **Put back** (leave them waiting for the next time you add documents). Files that could not be read have **Try again** (read the same files again) and **Remove** (move Watchdog's copies to the trash, for when you will add a fixed file); see [A file could not be read](troubleshooting.md#a-file-could-not-be-read). Files set aside as duplicates or for having no text have **Remove** too; see [A file was set aside](troubleshooting.md#a-file-was-set-aside).

Documents that nearly match one another, such as many copies of one summons, are listed as one, with a note of how many are behind it. **Show copies** lists them all. Every copy is still in the investigation, with its own facts, and a search finds each of them. A pair you marked **Different documents** in [Review](#duplicates) is listed separately.

![A scanned document open in Watchdog: the page on the left, the facts taken from it on the right, each with its date, page and source passage.](images/app-document.png)

Open a document to read it: the original on the left, with page navigation and zoom, and what Watchdog took from it on the right. It starts with the **Summary**: what the document is and what matters in it, in a few sentences. Under it, **Worth following up** lists the leads and open questions the model noted as it read the document: suggestions to check, not facts. (A document processed before Watchdog kept them has none.) Below that, **What to look for in this kind of record** opens general advice from the [record skill](how-it-works.md#record-skills) the document was read with: what is easy to miss, and which official registers to check next. Claude can use the same advice in a conversation. **Facts** lists every fact as a short line; its page number scrolls the original to that page and marks the passage it rests on, and a click opens it on its source passage, the entities it names and the buttons to mark it. If you arrive from a citation or a search result, the document opens at that page, with its facts beside it. Other tabs show the entities it names, its full extracted text (for a Word file, a slide deck or a spreadsheet, with its headings, lists and tables laid out), its details (including what read its text, either the file's own text or the OCR engine that read its scanned pages, the language it is in and which scanned pages were read in that language, and metadata embedded in the file, such as author and creation date, which is a lead, not a fact) and [your notes](#history-and-your-notes).

<a id="finding-words-in-a-document"></a>**Find in document** sits above the original in every kind of viewer; press ⌘F (Ctrl+F) to jump to it. It ignores capitals, accents, the style of quotation marks, dashes and line-break hyphens, so "Renee" finds "Renée". On a scanned page, find highlights the match on the scan itself, and you can select and copy its text; the highlight's position within a line is an estimate. When find turns up nothing, **Search the extracted text instead** opens the Text tab.

A recording opens in a player with its transcript below; the passage being spoken is highlighted as it plays. Some formats (`.avi` and some `.mkv` files) cannot be played inside Watchdog; **⋯ → Open original** plays them in another app.

### Background documents

Some documents are worth having just in case, but are not what the story rests on. To stop them filling [Review](#review), keep them as background: choose **Select** on the Documents screen, click the documents (or **Select all shown**, after filtering), then **Keep as background**. An open document has the same choice in its **⋯** menu.

Review, its counts on the Overview and `requests.md` then leave out anything that rests only on background documents: a contradiction between two of them, an inferred link only they support, a request only they make, a possible duplicate, two records named nowhere else, and their facts under **Worth checking**. An item that also involves another document stays, and so does every [watchlist](#watchlist) alert. The line at the top of Review says how many items were left out, and **Show them** lists them again.

Nothing else changes. A background document is read, searched, cited and summarized like any other, and its facts still reach briefings and Ask Claude. **Filters → Background only** narrows the list to these documents, and **Not background** takes the mark off.

### Few facts and Retry extraction

Now and then a model stops part-way through its answer and keeps only one or two facts, even when the rest of the answer looks normal. Watchdog checks for this in two ways. It compares the number of facts with the length of the document's text: about one for every 1,000 words or fewer, where one per 250 is typical, is flagged. And it notices an answer that stopped in the middle, which shows as a placeholder where a fact's quotation should be; this catches short documents too. Either way the document is still added, but it is marked **Few facts** in the list and its page shows a warning with **Retry extraction**. The [processing log](#activity-and-maintenance) records it too.

When any documents are marked this way, the Documents screen says so at the top, with **Retry all…** to send them together. A second try usually comes back complete.

**Retry extraction** (or **Retry all…**) sends the document again to the extraction model, with your current models and effort, then runs the finishing step. It shows the estimated cost and, where it applies, the public-records warning first, and nothing is sent until you confirm. Anything else waiting to be added stays where it is. The earlier facts stay until the new extraction has been checked and saved, then the new ones replace them, on the document and on every entity and date they were filed under. An entity named only by the earlier extraction is removed, unless you wrote notes on it. If the new one still has few facts, the warning stays. A short document with few facts is flagged only when its answer stopped part-way, and you can change when the other warning appears under [Settings → Processing](models-and-cost.md#thin-extraction-words-per-fact).

### Text could not be read

Some files carry a broken text layer: the page looks normal when you open it, but the text Watchdog takes from it is a string of codes, usually long runs of digits or symbols, instead of words. A model given that text has nothing to work with, so the document comes back with no facts, or only a note that its text is unreadable.

Watchdog checks each page's text for this before it accepts the extraction. A page is counted as unreadable when hardly any of its words contain a letter, in any alphabet, and most of the rest are not shaped like amounts, dates or counts. Tables are left out of the check, so a financial statement or a spreadsheet full of figures is not flagged. The document is still added, but it is marked **Unreadable text** in the list, and its page shows a **Text could not be read** warning naming the pages affected. The [processing log](#activity-and-maintenance) records it too.

Retrying the extraction will not help, because the model would receive the same codes, so no **Retry extraction** button is offered for those pages. Instead, open the original and look at the pages named:

- **If they read normally**, the file's text layer is broken. Save or print the file as an image (most PDF readers can print to a PDF as an image), or scan the paper copy, and add that copy. Watchdog then reads its pages with OCR (optical character recognition), as it does any scan.
- **If they are blank, or really are codes**, there is nothing more to get from this copy. Ask the source for a better one.

You can change when the warning appears under [Settings → Processing](models-and-cost.md#unreadable-text-letter-share).

## Checking facts

Every fact Watchdog extracts is a claim to check, not a finding. The app gives you what you need to check it, and a place to record that you did.

### Source passages

Under each fact is the text from the document that supports it:

- **A quotation**, when the model quoted the source and Watchdog confirmed the wording is there.
- **The closest passage**, labelled with its page. Watchdog found it by comparing the fact's names, figures and dates with the sentences on the cited page, using ordinary code, no AI (see [How a passage is found](how-it-works.md#how-a-passage-is-found)). It is the sentence most likely to be the source, not proof that it supports the claim.
- **"No matching passage found"**, when nothing on the cited page shares enough with the fact. It may combine several passages, rest on reasoning, or cite the wrong page. Read the page yourself.

**find on page** beside a passage scrolls the original to it and marks it.

### Stated and inferred

The model marks a fact *(inferred)* when it reasoned to it rather than read it in the document. Treat an inferred fact as a lead to verify. But the mark is the model's own hint, not a check: it marks very few facts this way, and an unmarked fact is not thereby guaranteed to be stated in the document.

A fact taken from a lawsuit, an affidavit, a complaint or a news release should name who is making the claim ("The plaintiff alleges…"), because it is one side's account. Watchdog asks the model to do this for every such fact and to keep a court's own findings apart from what each side argued. It does not check that the model did, so read the page before you treat a claim from a court file as established. Documents processed before this was added keep their earlier wording unless you process them again.

On an entity's page, a fact that says **link inferred** reached the entity through a model's judgement: the document named the entity by a label it did not define, such as an abbreviation, and a model matched the label to this entity (see [matching labels to entities](how-it-works.md#fact-tags)). The fact itself is as the document states it; check the page to confirm it is about this entity.

Watchdog also checks every number in a fact against the page it cites, and the pages either side, allowing for figures printed in thousands or rounded. Where a number does not check out, the fact carries a note: *figure not found in the document — may be derived* (usually a total or difference the model calculated; check the arithmetic), or *found on another page, not the one cited*. Roughly two to three per cent of facts carry one, so a note is worth stopping on. Dates are not checked this way.

### Marking facts

Watchdog uses every fact as extracted until you say otherwise, so you never have to work through them one by one. When a fact is wrong, click it to open it, then click **Disputed**, the thumbs-down: the source, or another record, does not support it. Two smaller buttons beside it, **Verified** (you read the source and the fact holds) and **Can't verify**, are there if you want a record of what you checked, for instance before publication. Click a mark again to clear it. Watchdog records your name and the time; set the name under [Your name](models-and-cost.md#verification). Once a fact is marked, **Add note** records what you checked it against. Marking never changes the fact and never calls an AI model.

The bar above the facts filters them (all, not checked, no passage, inferred, figures); a line under it says what the last three mean while one is chosen. Select a fact, then use the keyboard: Enter opens it, J and K move, D disputes it, V or C marks it, N edits the note.

A fact you mark Disputed is never hidden. Wherever it appears (the document, the entity, the timeline, Review, citations, the notes on disk and what Claude is told) it carries the label **disputed**, and the summaries are told not to present it as established.

**Review → Verification** lists the investigation's facts with the same buttons. It opens on the facts you disputed, then on **Worth checking**: facts you have not marked that the model inferred, that carry a figure not found in the document, or that have no matching passage on their page. Other filters show can't verify, verified, all facts, and **changed since marked**, for facts whose wording or page changed after a document was processed again. Your mark stays with the old wording, since you did not check the new words. Every change rewrites `verification.md` in the investigation's folder, the written record of your checks.

## Review

**Review** is where everything Watchdog flagged waits for you, in three groups:

- **Worth your time**: the few items that could change what you believe or what you do next. If you only read one tab, read this one.
- **Everything else**: the other contradictions, inferred links, document requests and watchlist alerts, one tab each.
- **Housekeeping**: duplicates, merges, gaps and what Watchdog [set aside](#set-aside).

The number beside Review in the sidebar counts the items on Worth your time. Read an item, open it if you need more, then mark it handled or keep it open. **Mark handled** removes an item from the queue, the Overview and future briefings, without deleting it; **Handled**, at the top right, lists what you have handled, and **Bring back** returns one. The keyboard works throughout: J and K move, H marks handled, O opens, S keeps open and moves on, X selects, U undoes.

**Requests**, **Duplicates**, **Merges** and **Gaps** are tables rather than cards: one row each, with a tick box. Tick rows with the mouse or X, or tick every row from the box in the heading, then choose what to do with all of them from the bar at the bottom. The row you are on opens underneath with the full detail. On these tabs, H gives the row's everyday answer (not the same, these are copies, or handled) to the ticked rows, or to the row you are on when none is ticked.

![The Review screen on Worth your time, each item with a plain title and one line on why it matters.](images/app-review.png)

<a id="start-here"></a>
### Worth your time

At the end of every run, an AI model reads each new contradiction, inferred link and document request once, along with what the model that read each new document noted to follow up, and asks one question: would settling this change what you believe about the story, or what you do next? The few that would go on this list, each with a plain title and a line on why. Money that does not add up, who really controls a company or a sworn statement that a record contradicts can qualify; a difference in a phone number or a job title does not. Click an item to see the claims and the documents behind it.

There is no fixed number, though Watchdog aims for about a dozen at most, so the longer the list is, the more a new item has to matter to join it. An item stays until you deal with it, even when newer ones arrive. The one exception is a request whose document you have since added, which moves to [Set aside](#set-aside). Three buttons move an item:

- **Mark handled** closes it.
- **Not worth my time** takes it off the list and leaves it open under Everything else (a lead from a document's notes stays on that document's page). Watchdog won't put it back.
- **Worth my time**, on any contradiction, inferred link or request elsewhere in Review, puts it on the list yourself.

Items tied to your [watchlist](#watchlist) come first, then those about the most connected entities. The title and reason are the model's reading, not a finding, so check the documents before relying on either. Watchlist alerts are not judged, since you chose the terms: they keep their own tab.

In an investigation processed before this list existed, the tab is called **Start here** and shows up to seven items ranked by ordinary code (no AI): watchlist terms first, then the most connected entities, then conflicts between two documents. The next run replaces it, or choose **Bring up to date** under **Activity → Maintenance** to sort what is already there, after seeing what it costs.

### Set aside

The same model moves four kinds of item out of the way, under **Housekeeping → Set aside**, each group with its reason:

- **You may already have this**: a request for a document that looks like one already in the investigation, with a link to it.
- **What each side says**: opposing parties giving their own versions, as they do in any dispute. That is not an error in the record. When a neutral record contradicts one of them, the item stays a contradiction.
- **Likely typos and reading errors**: small differences in a name, date or number that look like a slip in a document or in reading a scan.
- **Repeats**: the same two facts already compared under another entity. Code decides this one.

Nothing here is deleted or marked handled, and the model can be wrong. **Put back** returns an item to its queue, where it stays.

### Contradictions

When a document disagrees with something already in the investigation, the item appears here with both claims and their sources, and on the entity's page. Two official records that disagree can be the story. **Ask Claude** on an item opens a conversation pointed at it. If you spot a conflict Watchdog missed, choose **Record a contradiction…** from the entity's **⋯** menu.

<a id="re-checking-contradictions"></a>Each run compares new facts with the facts already recorded, not old facts with each other. For an entity with more than 200 recorded facts, it picks those closest to the new ones, by the names, figures, dates and words they share, so a conflict worded in quite different terms can be missed. **Re-check** beside an entity's Contradictions heading compares every recorded fact about the entity with every other, after showing how many model calls it takes and what it should cost; **Activity → Maintenance → Re-check contradictions** does it for every entity. An entity needing more than 45 calls cannot be re-checked, and its button says so. What a re-check finds is filed like any other contradiction, without repeating one already recorded or handled.

<a id="leads"></a>
### Inferred links

An inferred link is a relationship the AI model reasoned to rather than read in a document. Ordinary code (no AI) lists them at the end of every run, with the relationship and the entity it belongs to. Treat each as a suggestion for reporting, not a finding: open the entity, read the documents it cites and decide whether the link holds.

Inferred facts and figures not found in their document are listed under **Review → Verification → Worth checking**, beside their page, rather than here. The two other kinds of loose end the sweep finds, entities named but never profiled and entities that recur with no relationships, are under [Gaps](#gaps).

**Copy links** copies the open ones, or the ones you have selected, as a table to paste into an email or a spreadsheet. **Run full lead sweep** refreshes the list.

### Gaps

Gaps are places the extraction left the record unfinished. They are housekeeping: most are minor, and a large investigation can have hundreds, so they are a table of one row each, worked through in bulk. Ordinary code (no AI) lists them at the end of every run, in two kinds:

- an entity named as a relationship target that has no record of its own: a company someone directs, say, that you have no records on;
- an entity that turns up in several documents but has no relationships.

The row you are on opens underneath. For an entity named but never profiled it shows who names it, how, on which page, and links to each document under **Named in**. The AI model sometimes points a relationship at something it never wrote down as an entity, leaving only a short label (an id) instead of a name. Before anything is saved, Watchdog tries to match that label to an entity it already has (see [matching relationship targets](how-it-works.md#relationship-targets)); a label it cannot match stays a gap that says so, and the document is the only way to tell who or what it means. A relationship whose target the AI model matched says **inferred** beside the target on the entity's page and **target inferred** on the Network; hover over it to see the label the document gave.

From the open row you can open the entity's page, ask Claude about it, or mark it handled. Tick rows and choose **Mark ticked handled** to clear several at once; **Handled** lists them, and **Bring back** returns one. **Copy gaps** copies the open gaps, or the ticked ones, as a table to paste into an email or a spreadsheet, and **Run full lead sweep** refreshes the list. Gaps never appear on Worth your time and do not count towards the number beside Review in the sidebar.

### Duplicates

Documents judged to be near-copies of one already in the investigation, one row each, with the document it closely matches; the row you are on shows both side by side. Tick the pairs you have checked, then choose **These are copies** (H) if they are the same record, or **Different documents** (D) if the difference matters. Neither deletes anything. A copy stays marked as a copy in Documents and on its page; for different documents, the possible-duplicate flag goes from both. Either answer can be reversed under **Handled** with **Bring back**.

When several documents nearly match the same one, such as a summons issued many times, a line above the table groups them, and **They are all copies** answers for the whole group. Open one or two first: a form letter sent to different people is a near-copy too.

### Merges

Two documents often name the same person or company, and Watchdog has to decide whether they mean the same one. It never decides on a name alone (see [how Watchdog decides two names are the same](how-it-works.md#same-entity)). Pairs it was unsure about wait at the top of this tab as **possible same entities**, one row each: both names, how many documents each is in, the strongest evidence they share (the same registration number, say, or the same relationship to the same company) and how confident Watchdog was. The row you are on shows the two records side by side with their facts.

Tick the pairs that are one and choose **Merge ticked** (M); Watchdog asks first, listing which record each pair keeps: the one named in more documents, or else the longer name. The pairs are merged one at a time, and each merge goes into **Recent merges**, where it can be undone on its own. If one pair cannot be merged, the others still are, and the tab says which failed and why. Tick the pairs that are not one and choose **Not the same for ticked** (H); Watchdog never merges those two automatically. To choose which record to keep, use **Merge…** on the open row instead.

A row marked **Check this record** is the reverse: one record that may be two people or bodies. The AI model said so while writing the record's summary, because some of the facts do not seem to belong together, and the open row gives its reason and the facts it means. If two records were joined by mistake, undo that merge under **Recent merges**. If the record is right, choose **Record is right**. The check happens only when Watchdog writes a summary, so a record no new document has touched is not looked at.

When many records share one name, the queue does not list every possible pair. A short name that cannot be told apart, such as "Mr. Pike" in five documents, is shown as four pairs, each record beside the one named in the most documents. For a name the AI model compared, only the records it could not tell apart are listed.

When three or more records with the same name and type are joined by open pairs, a line above the queue offers **Merge all N records named "…"…**. This is for a name that turns up in nearly every document, such as a government department, where the pairs would otherwise need a click each. Watchdog asks first, listing the records and the one it keeps: the record named in the most documents, or else the longer name, as with **Merge ticked**. The records are then merged into it one at a time. Each merge is listed in **Recent merges** and can be undone on its own, and if one cannot be merged, the others still are and the tab says which failed and why. A record you marked **Not the same** as another in the group is left out, and Watchdog says so; merging it would join two records you said are different.

Below the queue, **Recent merges** lists every merge, newest first: which records, how confident the decision was, and who decided (Watchdog's rules, the AI model by name, or you). If a merge is wrong, open it and choose **Undo merge**; Watchdog gives the merged record back its own facts, documents and relationships, and marks the pair Not the same. Contradictions recorded while the two were joined, your notes and the summary stay with the surviving entity. Where a merge cannot be split exactly, the button says why. The same record is kept in `merges.md`.

A note above the queue, such as "3 merges to check", appears only when an earlier version of Watchdog joined records because documents gave them the same role in a case or a contract, such as "Defendant by Counterclaim", and not the same name. They may be different people or companies. Open each one and choose **Undo merge**, or **Keep merged** if it was right. Watchdog changes nothing until you choose.

### Requests

Documents your documents refer to but you do not have: the transcript a hearing order cites, an exhibit filed but never attached. Each carries why it matters, where it can plausibly be obtained, and links to the documents that named it.

The table lists the requests most cited first. **By likely source**, the default, groups them by the office or company the AI model said holds them, so one request letter can cover a group; **Most cited first** shows one list. The grouping goes by the name at the start of the likely source and ignores what follows a comma, a bracket or words such as "or" and "by", so "City Clerk" and "the City Clerk, by access request" fall together. Two names for one place, such as a registry's official name and a description of it, are grouped by a model when a run adds a source it has not seen (see [grouping request sources](how-it-works.md#request-sources)); such a group says **grouped by AI**, hovering over it shows the names it joined, and **Show apart** undoes a grouping you disagree with for good. Each request keeps its own wording. Tick a group's heading to tick all its requests. **Copy requests** copies them, or the ticked ones, as a table to paste into an email or a spreadsheet. For a document held by a public body, [Ask Claude](#ask-claude)'s **Draft a records request** drafts the request letter: a freedom-of-information, access-to-information or public-records request. Mark requests handled (H) once you have filed them or decided not to. When a run adds a request, a model merges any open requests it judges to name the same document; if one seems missing, check whether it was merged into a differently worded one.

## Entities

**Entities** lists every person, organization, public body, place, asset and proceeding, with the number of documents each appears in. Search by name or alias, sort, and filter by type, by contradictions or to **Single-source** entities, named in only one document, which is where a duplicate usually shows up.

![An entity's page: its type, aliases and counts, a summary with page citations, its facts and its relationships.](images/app-entity.png)

An entity's page shows everything the documents say about it:

- **Facts** from every document, in the order things happened (or by document), as lines that open the same way as in the document reader. The first 10 are listed, with any further down that you marked; **Show all** lists the rest.
- **Summary**, written by an AI model from the facts. Watchdog writes one by itself for [the names that matter most](how-it-works.md#entity-summaries); for any other, choose **Write a summary**, which shows the likely cost first. **Update summary** writes it again from the facts as they stand, and a summary that newer documents have overtaken is marked **Out of date**. A sentence that rests on a fact ends in a citation such as **p. 4** (see [Citations](#citations)). Treat it as a reading aid, and the facts as the record. Until there is a summary, the page shows what the documents say the entity is, such as its role in a company, and its facts.
- **Contradictions**, **Timeline**, **Relationships**, the documents it appears in, and [your notes](#history-and-your-notes).

### Duplicate entities

Sometimes one person or company ends up as two entities, usually because a name is spelled differently. Select the two on the Entities screen and choose **Merge…**, or open one and choose **Merge into another entity…** from its **⋯** menu. The dialog shows both before you commit. Everything combines onto the survivor, and the merge is recorded under your name; it can be undone from [Merges](#merges). Afterwards, **Rebuild search index** removes the merged entity from Search, and **Refresh summary from all sources** rewrites the survivor's summary.

### Removing an entity

Processing profiles everything the documents name, including things that are not part of your story: an office on a letterhead, a research centre that helped you, your own newsroom. To take one out, choose **Remove from investigation…** from its **⋯** menu, from a selected dot's card in the [Network](#timeline-and-network), or select one or more on the Entities screen. The dialog says what will happen before anything changes.

A removed entity is left out of the Network (with every line to it), the Entities list, entity notes in Search, Review and the counts on the Overview. Documents added later that name it do not bring it back, and neither does Watchdog deciding that a new record is the same thing.

Nothing is deleted. The documents still say what they say: the entity's facts stay in each document's note and in source passages in Search, and other entities keep their relationships to it in their own notes. The AI model also still reads those facts when it writes summaries and briefings and looks for contradictions, so removing an entity does not change what a summary is based on. An export of the investigation's entities still includes it.

Removed entities are listed under **Removed** at the bottom of the Entities screen's type list, with who removed each and when. **Bring back** shows one again; it is also on the entity's own page, which still opens. If a removed entity is merged with another, the survivor keeps its own state: it is hidden only if it was removed itself. Undoing that merge removes the split record again.

## Timeline and Network

**Timeline** lays out every dated event by year and month, each linked to its page. Filter it by entity, type, years or a word. An event whose fact you disputed stays, labelled **disputed**; one the model inferred, or whose figure or quotation did not match its page, says so too.

It opens on **Key events**. An event is one when at least one of these is true: a briefing or an entity's summary cites its fact; you marked its fact verified; or its words, or someone or something it names, match your [watchlist](#watchlist). The other events are not dropped: each month has a line such as "4 more events" that shows them in place, years in a row with no key event share one line ("2015 to 2019: 12 events, none of them key"), and **Everything** lists them all. Watchdog opens on whichever of the two you chose last, and on **Everything** when you come from an entity's page.

In an investigation whose briefings and summaries cite no dated fact yet, an event is key when it connects two of the main names instead, meaning the most connected entities and those that several documents are mainly about. A [background document](#background-documents)'s events count only when you verified them or they match your watchlist. Key events are a way to skim: read **Everything** before you conclude that something isn't there.

An event dated only to a month or a year says **month only** or **year only**. One that covers a period is shown as a range, such as "Apr–Jun 2024", under the month it starts, and says **range**. When a model, not the document's own wording, settled a date (a period, a quarter, a date in words or one written in figures that could be read two ways), the event says **date inferred**; hover over it to see the date as printed, and check the page before you rely on it. [How it works](how-it-works.md#dates) explains how dates are read.

![The Timeline: a bar chart of events by year, then each dated event with its entities and the page it came from.](images/app-timeline.png)

**Network** draws the entities as a graph: each dot an entity, sized by how many documents name it and coloured by type, with one line between two related entities. Hover over a dot to see its connections, click for details, double-click to open it. Click a line for every relationship between the two, with the documents and pages that state it. Two documents that describe a relationship in different words ("lawyer for", "counsel for") give it a line each. In an investigation begun in an earlier version, some are grouped under one line, with each document's own words shown as "As written"; **Show wordings separately** undoes a grouping you disagree with. A slider sets the minimum number of documents for an entity to be drawn. To take something that is not part of your story out of the graph for good, use **Remove from investigation…** on its card (see [Removing an entity](#removing-an-entity)).

![The Network screen: entities as coloured dots by type, joined by lines where documents state a relationship.](images/app-network.png)

## Search

**Search** covers the whole investigation without involving Claude, in three sections: **exact matches** of your words, **source passages** ranked by how close they are in meaning, and **notes** (what the investigation has concluded). Searching for "conflict of interest" finds passages about recusals even when the phrase never appears, while a case number or a dollar figure still finds its passage.

Lead a phrase with `-` to push away from it, or `+` to pull towards another idea, as in `consulting fee +offshore -salary`; put quotes around words that must appear together. **Options** sets how many results each section shows, hides weak matches, and turns re-ranking on or off.

**Every investigation** checks a name across all your investigations. It lists entities whose names contain what you typed, then those with only a **similar name**, then every literal occurrence in the documents. A similar name is one that could be the same: "T. Roy" or "Tom Roy" for Thomas Roy, or "Acme Holdings Limited" for Acme Holdings Ltd. Two people can share a name like that, so check the documents before you treat them as one. It does not catch misspellings. **Search by meaning**, below the results, finds the three closest passages in each investigation; there are always some, even when nothing is relevant. **Check a list of names** checks a whole list, such as a board roster or a sanctions list, and reports what each name hit, with similar names marked; a name that could not be checked says "Not checked", never "No hits".

### Citations

Summaries, briefings and the pages Claude saves cite the facts they rest on, with a marker such as **p. 4**. Hover over it to see the fact, the kind of document it comes from, the closest passage, any warnings and whether you have checked it; click to open the document at that page. The marker itself says when a fact needs care: **p. 4 · inferred** for one the model reasoned to, **p. 4 · disputed** for one you marked. One Watchdog cannot match to a stored fact reads **source not found**: that happens when a document is processed again and its facts are reworded, when a merge is undone, or when Claude wrote the citation wrong. **Activity → Maintenance → Check citations** lists every such case.

Watchdog also compares each cited sentence of a summary or briefing with the facts it cites. When a figure, a date or a name in the sentence is in none of them, a note follows it, such as *(check: “March 4, 2022” is not in the cited facts)*. The sentence may still be right, resting on a fact it does not cite, so follow it up. The reverse is not a guarantee: a sentence with no note can use the right figure and still say the wrong thing about it. Rounded figures, and the sum or difference of two cited ones, are accepted.

A document's own summary is written before its facts have citations, so Watchdog adds them, linking each sentence to the facts of that document that match it closely. It leaves a sentence alone when none does.

Sentences without a citation are expected: a model connecting facts or summing up. Anything you publish should rest on cited facts you have checked.

## Context

**Context** holds the investigation's brief, `context.md`, and the background material behind it. The brief says what you are investigating, as open questions; it is sent to the model with every document you add and shapes every briefing, so the Overview asks for it until it says something. The question you typed when you created the investigation is its first version. See [Set the context](getting-started.md#set-the-context) for what to put in it and what to leave out.

- **Add background files…** copies files you choose (published stories, notes, screenshots) into the investigation's `context/` folder. The originals stay where they are, and nothing is added as a document.
- **What are you trying to find out?** A sentence or two in this box, saved with **Save as the brief**, is enough to start. The box is there until the investigation has a brief.
- **Build it with Claude**, or **Update with Claude** once a brief exists, starts a conversation on this screen: Claude reads the background files, interviews you, and writes or updates the brief. If there are none, it asks for some first; add them with **Add background files…**, which stays above the conversation, and tell Claude when they are in. Background files can be PDFs (scanned or not), Word, PowerPoint and Excel files, saved web pages, images or plain text. Watchdog converts them to text on your computer, the same way it reads documents, so a large file can take a minute; Claude checks any name or figure that came from OCR against the page itself. Past context conversations are listed here too.
- **Edit**, or **Write it yourself** when there is no brief, changes it by hand, and **History** shows its earlier versions.

## Watchlist

**Watchlist**, under Work in the sidebar, holds terms to flag whenever they appear in new documents: a name, a company, an address, a phrase. Matching is case-insensitive and whole-word; wrap a term in slashes, like `/14\s+Quay Street/`, for a pattern. Every run scans its new documents, and matches appear on Review's **Alerts** tab with the page and surrounding words, where you mark them handled like any other item. Each term shows how many of its matches are still open and links to them; **Edit watchlist** on the Alerts tab comes back here. **Check every document now** checks documents added before a term was. No model is called. The list is `watchlist.md` in the investigation's folder, and **History** shows its earlier versions.

To watch for a name in all your work, turn on **Every investigation** before you add it. Each investigation then checks its own new documents for that term too, and lists any match in its own **Alerts**. These terms are marked **Every investigation**, and removing one removes it from all of them. They are kept on this computer in `watchlist.md` in Watchdog's settings folder (`.watchdog` in your home folder), not in any investigation's folder, and have no **History**. When one matches, though, the term is written with the match in that investigation's folder, where anyone you share the folder with can read it. To see where a name already appears, use **Every investigation** in [Search](#search).

## Ask Claude

**Ask Claude** is a conversation with Claude about the investigation, working from its documents and citing the page for each claim. When the documents can't settle a question, it can [look on the web](#looking-on-the-web), asking you first. Each conversation starts with a short account of where the whole investigation stands, which Watchdog builds from its records, so Claude knows the state of things without re-reading everything. It also lists the answers and threads saved from earlier conversations, so Claude can build on them instead of starting over. Start a new conversation for each new line of inquiry. **What Claude is given**, on [the story so far](#story-so-far), shows exactly what Claude receives.

![An Ask Claude conversation: a question, the searches Claude ran, and an answer with a page citation for each claim.](images/app-ask.png)

You can go to another screen while Claude is working. It finishes the answer and saves it; the sidebar shows a turning circle beside **Ask Claude** while it works, a **1** when the answer is in, and a **?** when Claude needs you to allow something before it can go on. A conversation you have left closes by itself ten minutes after its last answer, and opens again when you send another message. If you quit Watchdog while Claude is answering, the app asks first.

A question you have typed but not sent stays in the box when you go to another screen and come back, for each conversation, until you quit Watchdog. It is never saved to disk.

The documents Claude reads are treated as untrusted, since any of them could contain text written to steer it. So a conversation stays inside its own investigation, cannot read Watchdog's settings or keys, cannot run programs on your computer, and changes no file except its own pages. Before it changes the investigation's records (an entity's summary, a contradiction, the watchlist, the timeline), the app shows what it is about to do and asks. **Allow once** allows that one action; **Allow for this conversation** stops asking for that kind of change until the conversation closes. Every change Claude makes is recorded in [history](#history-and-your-notes). Adding documents, merging entities and marking items handled stay with you.

With the Wayback Machine keys set up (see [the Settings reference](models-and-cost.md#settings-reference)), you can also ask Claude to save a web page to the Wayback Machine. It asks first, and Watchdog sends the page with your keys, so Claude only ever sees the archive link.

A document's and an entity's page have a button that opens a conversation about that page: the box names it, and you type the question. In [Requests](#requests), **Draft a request** starts the letter for one request, or one letter for everything a source holds.

Claude can tell when each document was added, so you can ask what is in the last batch, or what came in this week.

Ask in plain language, or start from one of the four cards on an empty conversation. Choosing a card only puts words in the box, so you can change them before you send:

- **What's in the latest documents** asks what matters in the documents you added last, and what they change.
- **What's worth chasing** asks for the few leads that matter most, with the next step for each.
- **What connects** looks across the whole investigation for links and oddities, and saves a short report of the few that matter most. Watchdog counts the shared addresses, and the people with a role in several organizations, on your computer; Claude then reads the documents to judge which mean anything. It leaves out what you or Review have already set aside. It reads widely, so it costs more than a question, up to the conversation's [spending limit](models-and-cost.md#a-spending-limit-for-one-conversation).
- **Draft a records request** drafts a records request (freedom of information, access to information or public records) for documents in [Requests](#requests), or for any record you name. It takes the record's title, dates and file numbers from your documents, asks where you will file it, and saves the draft to [Reports](#reports) with a list of what to check before filing. The draft names no law, fee or deadline unless you give it one, since those differ from place to place. A request letter tells the body what you know, so Claude points out any detail that comes from a document that is not public and asks before using it. Claude never files anything.

Typing `/` in the box also lists the last two. A substantial answer is saved to [Reports](#reports), where you can keep building on it: ask Claude to add to the page, or to bring it up to date. To have an entity's summary written again from every fact recorded about it, use **Refresh summary from all sources** on its page. To check the investigation's records for damage, use **Check the records** under **Activity → Maintenance**, which is free.

Claude works mostly from the facts Watchdog recorded and the notes built from them, which is quicker and cheaper than reading the documents again. When a question needs the source itself, it reads the pages it needs, and where the text alone can't answer (a table's layout, a ticked box, a signature, handwriting, or a scanned page whose text may be misread) it can look at an image of the page, one page at a time. It does so before relying on a screenshot of a website or database record, a form, or a redacted page, where the text loses which label a value sits under and how long a blacked-out value is. Watchdog also tells it when reading a page has lost something, such as a wide table whose columns ran together, so that it checks the image before using a figure from that page. Nothing marks a signature, a stamp or handwriting: if one matters to your question, name the document and page and ask Claude to look at it. When seeing the page would help, for a table, a signature or wording you should check, it can show you that passage on the original page, highlighted, in the conversation; click it to open the document at that page.

When Claude suggests one of these shortcuts in an answer, it appears as a button: click it to put the shortcut in the box, then add to it or press Enter. A page Claude saves is named in its answer as a link that opens the page in [Reports](#reports).

A selector chooses the Claude model for new conversations: Sonnet, the default, or Haiku, which is cheaper and suits simpler questions. Ask Claude always runs on Claude, whatever the other steps use, so asking a question sends text from the investigation to Anthropic. If only a [local model](models-and-cost.md#local-and-self-hosted-models) has read the documents, Watchdog asks you first, once for each investigation.

The conversation's header shows what it has cost so far and what the last answer cost. Each conversation has a spending limit, US$5 by default; when it is reached, Watchdog stops the conversation, even in the middle of an answer. See [A spending limit for one conversation](models-and-cost.md#a-spending-limit-for-one-conversation).

### Looking on the web

When a question needs more than the documents hold, such as who is behind a redacted name or what a public register says today, Claude asks whether it may look on the web. **Allow for this conversation** lets it search, and open what it finds, until the conversation closes. Say no and it answers from the documents alone.

What Claude types into a search or a web address leaves your computer. It is told never to include an unpublished name or detail, or anything from a document that is not public, and you can read each search as it runs. When it writes an address itself, such as a query to a government database, the app shows you the whole address and asks once for each site before anything is sent.

The answer keeps the two apart: what your documents say, then what came **From the web**, each claim with its source, its address and how far to trust it. A match found that way is a lead for you to confirm, not an identification. For a bigger question, Claude agrees with you on how wide to look, works in rounds, and checks in after each. Where a public source answers queries, such as a register or an open-data portal, it reads the answer exactly as the site gives it.

Nothing from the web becomes part of the investigation by itself. Claude lists the sources it relied on above the conversation. Choose **Keep these sources** to download them, or **Don't keep**; open the list to leave out one. Kept sources go through the same reading and extraction as any document, with a note of where they came from and what kind of source they are, so a blog post is never confused with a primary record. The list waits for you if you close the conversation. A source that can't be downloaded (the site refuses, takes too long to answer, or sends back a page with no text, even in the [capture browser](install.md#optional-full-page-snapshots) when it is installed) is shown with the reason: **Try again** retries it, **Remove** takes it off the list, and you can open it in your browser and save it yourself. [Web archiving](models-and-cost.md#web-archiving) can also save each source to the [Wayback Machine](https://web.archive.org).

Earlier versions had a separate Web research screen. Its conversations are in Ask Claude's list, and its memos are still in [Reports](#reports).

#### What the site can see

Every page Watchdog downloads or Claude reads is a visit from your own internet connection. The site's log records your network's address, often your newsroom's, along with the page and the time. If the owner should not know that someone is looking, use a connection that does not identify you, such as a [VPN](https://en.wikipedia.org/wiki/Virtual_private_network) your newsroom approves, or ask a colleague how your newsroom handles it.

- Downloads and register queries look like an ordinary web browser. To have Watchdog give its own name instead, turn on **Tell websites Watchdog is downloading** under [Web archiving](models-and-cost.md#web-archiving).
- When Claude itself opens a page during a conversation, the site is told that the visitor is Claude.
- Saving a page to the Wayback Machine makes a **public** copy with the date on it, which anyone can find, the site's owner included.
- A saved page shown in Watchdog loads nothing from the internet. **⋯ → Open original** opens it in your browser, which may contact the site, so Watchdog asks first.

## Reports

**Reports** gathers everything Watchdog and Claude write for you to read. Pinned at the top are [the story so far](#story-so-far) and the processing history. **What Claude is given**, on the story's page, shows the summary of the investigation that every Ask Claude conversation starts with. Below them come the pages Claude has saved from Ask Claude, in three groups: **Threads**, **Saved answers** and **Records requests**. Each kind of report has its own colour: threads purple, saved answers blue, records requests teal, briefings green and research memos orange. Then come the briefing from each run and the research memos, grouped by month. A briefing is listed by its headline, with the date and time below (one written by an earlier version, by what its run added, such as "4 documents added · 8 new entities"). Once there are earlier documents to compare with, a section called **What this changes** says what the new ones confirm, contradict or answer; now and then **Could be a story** suggests one, with what is still to confirm. It ends with one line for each kind of item its batch added to Review, and with the documents themselves, each opening on its summary. **Ask about this**, above it, starts a conversation about that batch. A research memo is listed by the subject it researched. Leads, gaps and watchlist alerts are not listed here: you work through them in [Review](#review). The number beside each heading counts its items. A saved answer is listed by its title, or by the question it answers. When documents about its subjects have been added since it was written, it says how many, and you can ask Claude to bring it up to date. A report you have not opened yet has a dot beside it, and the number beside **Reports** in the sidebar counts them; a page Claude updates counts as new again. The first time you open an investigation, everything already in it counts as read. The investigation's brief has its own screen, [Context](#context).

## History and your notes

Entity pages, a document's **Notes** tab and the pages Claude saves each have a **Your notes** section that is yours to write. Watchdog never writes to it, and it survives every run. **Edit notes** opens it; notes are plain Markdown and save as you type.

Your notes stay on your computer. The AI models that process documents never receive them, and neither does Claude in Ask Claude: it reads a page only up to your notes, and it can't open the notes you add when you mark a fact. If you want Claude to use them, turn on **Settings → Conversations → Let Claude read your notes**; they are then sent to Anthropic like everything else Claude reads. This covers your notes sections and your notes on facts. What you type into a question, into the investigation's brief, or into the files in its `context/` folder does go to Claude. So can your notes if you open the investigation's folder in Claude Code or another AI tool yourself, since Watchdog is not there to hold them back.

You can also write in the same section in Obsidian or another editor. If the notes changed there while you were typing in the app, Watchdog saves neither over the other: it shows the other version and asks whether to **Keep both**, **Keep only mine** or **Keep only the other**. Saving the investigation's brief works the same way.

The rest of an entity or document note is rewritten from Watchdog's records on every run. If you type somewhere else in the note, the next rewrite moves your text to the end of the notes section, under a line saying where it came from. Changes to the properties at the top of the note are not kept.

Watchdog keeps the earlier versions of what it writes. **History**, on every entity, document (in its **⋯** menu, as **Version history**), briefing, saved page, `context.md` and the watchlist, lists a file's versions with when and why each was recorded ("Documents added: contract.pdf and 3 more", "Merged The City into City of Port Calder (by you)"). Select one to see what changed. Your own pages can be restored whole with **Restore this version**; for entity and document notes, which are rebuilt from the facts on every run, **Restore my notes** puts back your notes section.

If an earlier version holds something that should not be kept, such as a source's name typed into your notes, take it out of the file, then choose **Remove…** on the version in History. Watchdog says how many stored copies will be deleted; it cannot be undone. **Settings → Version history → Clear history…** removes every past version. A copy made by a backup or a sync service is not affected.

## Activity and Maintenance

**Activity** lists everything the app has run, with its full output; **Stop** ends a run cleanly so it can be resumed. Jobs from other investigations are listed too, with the investigation's name; when there are any, a switch above the list shows only the open investigation's. While something runs, a card in the corner of the window shows its progress. **Usage** shows tokens, cost and timing for each run and each Ask Claude conversation; on a subscription, the figures are what the work would cost at published rates, marked as not billed once Claude Code has confirmed the subscription paid (see [Models and cost](models-and-cost.md#controlling-cost)).

![The Usage tab under Activity: tokens, cost and time for each run.](images/app-usage.png)

**Maintenance** runs each step of adding documents on its own, plus repairs. Each card says what it does, and anything that sends text to a model shows the public-records warning first.

| Card | What it does |
|---|---|
| **Pre-processing** | Converts every file waiting to be added to text on your computer, and lists the names and figures on each page. |
| **Processing** | Extracts facts with a model and stages the result, with **Estimate** first. |
| **Post-processing** | Finishes a batch: merges entities, flags contradictions, writes summaries, the timeline and the briefing. Safe to run again. |
| **Requeue failed documents** | Puts failed documents back in the queue. |
| **Lead sweep** | Refreshes the inferred links and gaps, with no model call. |
| **Check citations** | Lists citations whose fact can no longer be found. |
| **Re-check contradictions** | [Re-checks](#re-checking-contradictions) every entity with two or more facts. |
| **Bring this investigation up to date** | Applies [improvements made since its documents were processed](#bringing-an-investigation-up-to-date). |
| **Rebuild the timeline** | Regenerates the timeline from the records. |
| **Rebuild notes** | Rewrites every entity and document note from the records, keeping your notes. No model call. |
| **Rebuild the search index** | Rebuilds search from what Watchdog has already read, after changing the search model or merging entities. |
| **Export the graph** | Writes entities and relationships as CSV or a Cypher script for tools such as [Neo4j](https://neo4j.com) or [Gephi](https://gephi.org). |
| **Export a copy for troubleshooting** | Writes either a text report of counts alone, safe to post with a report of a problem, or one zip file of Watchdog's records and notes for this investigation, for your own use, never for an issue. The dialog shows the report in full before it is saved. The original documents go in the zip only if you include them. See [sending a copy of the investigation](troubleshooting.md#sending-a-copy-of-the-investigation). |
| **Saved model reasoning** | Saves one run's model reasoning to a zip, or clears what was saved, when [Save model reasoning](models-and-cost.md#save-model-reasoning) is on. See [sharing debugging information](troubleshooting.md#sharing-debugging-information). |
| **Refresh Claude setup** | Updates this investigation's instructions and shortcuts for Claude. Watchdog does this by itself whenever a conversation starts; use it to do it now, for example before opening the folder in Claude Code. |

### Bringing an investigation up to date

Watchdog keeps improving how it reads documents, but most improvements apply as documents are processed, so an investigation started with an earlier version does not get them for the documents it already holds. When there is something to apply, the Overview shows **Watchdog has improved since these documents were processed** once, and **Activity → Maintenance → Bring this investigation up to date** keeps it until it is done. A new investigation never needs it.

**Review the steps** lists what would change, how many model calls each step needs and one estimate of the cost, before anything is sent. The steps are:

- **Cost of past long prompts.** Before this version, a model call whose prompt was over the model's [long-prompt line](models-and-cost.md#long-prompts) was recorded at the lower rate, although the provider billed all of it at the higher one. Watchdog prices those calls again from the token counts it stored, so **Activity → Usage** matches your bill (a [key's spending limit](models-and-cost.md#spending-limit) keeps the amount it had already counted); the step's summary gives the total before and after. No AI model is used, and an investigation with no such call skips the step.
- **Free fixes to saved extractions.** Points a fact's entity tag at the entity its document meant when the tag is a near miss, and moves the citations of a one-page text (a plain-text, CSV or Markdown file) to page 1, with their quotes and passages found again. No AI model is used.
- **Date ranges missing from the timeline.** Earlier versions could drop an event covering a range of dates from the timeline when they matched a month-only event to an exact day in the same month. Watchdog puts those events back from the facts it saved, which were never affected. No AI model is used.
- **Broken links to original files.** In earlier versions, retrying a document's extraction could leave Watchdog looking for the original file in the wrong folder. Watchdog finds the file by its name and contents and corrects its record. No AI model is used.
- **Dates lost by the old date reader.** Before October 2026, a date the date reader could not read was erased. Watchdog reads it back from the fact's own words when they state exactly one full date; the AI model reads the others that name a year, and its dates are marked inferred, as on any fact. A fact whose words name no year stays undated: only processing its document again could recover a date that was printed there.
- **Newer rules for matching records.** Merges records whose names differ only by an accent or a hyphen, and adds to **Possible same entities** those that share a name but not a registration number, or a number but not a name. Each merge is recorded under [Merges](#merges) and can be undone. No AI model is used; the few records a model should compare wait for the next time you add documents.
- **Records with the same name.** Compares every group of records that share a name and type, as processing now does for the groups a new batch touches. Each merge is recorded under [Merges](#merges) and can be undone; records the model cannot tell apart go to **Possible same entities**.
- **Housekeeping over every document.** Matches fact tags and relationships that name no entity to the entity meant, and [groups the places document requests can be got from](#requests), over every document rather than only the latest batch. What the model matched is marked inferred.

Afterwards, the notes and the timeline are rebuilt. Your marks on facts, handled Review items, removed entities and wordings you showed apart are kept; a mark moves with its fact when the fact's page is corrected. The steps run one after another and respect the investigation's [spending limit](models-and-cost.md#spending-limit). If one stops, at the limit, on a failed call or when you choose **Stop**, the steps that finished are kept and the rest wait: run it again to finish them. Each run is one version in [History](#history-and-your-notes).

## Managing investigations

**All investigations** (click the investigation's name at the top of the sidebar) lists every investigation with its counts and anything that needs attention, and what is running in it, if anything; in the menu at the top of the sidebar, an investigation with a run going is marked **running**. The **⋯** menu on each offers **Rename…**, **Edit description…**, **Move to another folder…**, **Archive** (hides it from the list and from cross-investigation search), **Show in folder**, **Open in Obsidian**, **Processing history**, **Remove from Watchdog…** (its files stay on disk) and **Remove and delete files…**, which deletes the folder after you type its name, along with [what Watchdog keeps about it elsewhere on your computer](#what-deleting-an-investigation-removes). **Move to another folder…** will not put an investigation in a folder that already holds another one. **Rename…** renames the investigation's folder to match, and you can also rename the investigation from its own page by pointing at its name and clicking the pencil. Renaming or moving an investigation closes any Ask Claude conversation open in it; its conversations stay listed under the new name and can be resumed. If you allowed Watchdog into the investigation's folder alone, renaming asks to allow the folder that holds it, since the renamed folder is a new one beside it. **Add existing folder…** brings an investigation folder back, and **Settings → Check vaults** looks for any whose folder has moved or broken, or whose records are [damaged](troubleshooting.md#a-record-file-is-damaged).

### What deleting an investigation removes

**Remove and delete files…** deletes the investigation's folder and what is kept about it outside the folder: your Ask Claude and Web research conversations, the output of past runs, pictures of documents' first pages, usage and cost records, and Claude Code's own copies of conversations. [Claude Code](https://code.claude.com/docs/en/overview) is the Anthropic program Watchdog uses to talk to Claude; it saves each conversation in the `.claude` folder in your home folder so that it can be resumed. If you opened the investigation's folder in Claude Code yourself, those conversations are deleted too. Deleting a single conversation in Ask Claude also deletes Claude Code's copy of it.

Watchdog cannot remove copies made by a backup or a synced folder, files you exported, or what an AI provider keeps of the text it was sent. **Remove from Watchdog…** deletes nothing, conversations included.

Version 1.3 and earlier left an investigation's conversations and the output of its runs behind. If there are any on your computer, **Settings → Check vaults** lists the folders they belong to and offers to delete them.

The **sample investigation** is listed here with a **Sample** label; its menu adds **Take the tour** and **Rebuild the sample…**.

## Your files and Obsidian

Each investigation is an ordinary folder of Markdown files (plain text with light formatting) on your computer, and nothing in it is in a proprietary format. You can do all your work in the app, but the files are yours and stay readable without it. **File → Show in Folder** opens the folder. The parts worth knowing:

- `entities/` and `documents/` hold a note for every entity and document, rebuilt from Watchdog's records on every run, apart from your notes section. A deleted note comes back with **Rebuild notes**.
- `morgue/` holds every original file after it is processed, beside its full extracted text, in a folder named after the entity the document is mainly about. The text has the same name as the original and ends in `.md`, or in `-text.md` when that name is already taken, as it is for an original that is itself a Markdown file. An original stays in the folder it was first put in, even if you retry its extraction. A document that shows no clear subject (an unreadable scan, a cover page) goes in `morgue/_no-subject/` instead, rather than under a made-up "Unknown" entity.
- `story.md` is the story so far, and `briefings/`, `queries/` and `wiki/` hold what Watchdog and Claude write for you to read.
- `context.md` is your brief, and `context/` the background material it was drawn from.
- `timeline.md`, `verification.md`, `merges.md`, `requests.md` and `watchlist.md` are written records of what the app shows. Edit them in the app, not on disk.
- `incoming/` holds files waiting to be read, with `failed/` and `skipped/` for files that could not be read or were set aside.
- Hidden folders (`.watchdog/`, `.claude/`, `.obsidian/`) hold Watchdog's internal records, Claude's instructions and Obsidian's settings. Do not edit them by hand.

[Obsidian](https://obsidian.md), a free note-taking app, opens an investigation as a vault: **Open in Obsidian** on an investigation, document, entity or note opens it there. Every citation in a note links to the page of the original file, and `dashboard.base` shows live tables ([Obsidian Bases](https://help.obsidian.md/bases)) of the most-mentioned entities, recent documents and single-source entities. You do not need Obsidian to use Watchdog.

### Folder access

Watchdog changes files only in folders you have allowed, which limits the damage if a document contains instructions meant to trick an AI, or if something goes wrong. You allow a folder by choosing it for a purpose: the folder that holds your investigations, an existing investigation, a destination to move or export to. **Settings → Folder access** lists each allowed folder, and **Allow a folder** adds one; a folder inside one already allowed is covered by it, so it is not listed again. **Remove access** stops Watchdog changing files there and deletes nothing. If you open an investigation outside the allowed folders, Watchdog asks before it does anything. Reading is not limited.

---

**Where next:** [How it works](how-it-works.md) for what happens to your documents and why, or [Troubleshooting](troubleshooting.md) if something is not working.
