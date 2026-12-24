# Getting started

This walkthrough takes you through your first investigation from start to finish: creating an investigation, adding documents, watching them being read, reading the briefing, and asking Claude questions. It assumes Watchdog is already installed and set up; if not, start with the [installation guide](install.md).

Two things to keep in mind before you begin.

> **Public records only.** Your original files never leave your computer — all the file conversion and OCR happens locally. But the extracted text of each document (a plain-text representation of its contents) is sent to a cloud AI model for analysis. That is why Watchdog must only be used on documents that are public or presumptively public. Never process confidential source material, leaked documents, private correspondence, or anything that could identify a source. If in doubt, do not process it.

> **Verify before you publish.** AI extraction makes mistakes. Every fact Watchdog extracts links back to its source document, usually to the page, and facts the model inferred rather than read are marked as inferred — those are leads, not findings. Follow the link to the page before you publish anything.

## Is Watchdog right for this?

Watchdog is for the moment you have a pile of public records and want to know what is in it. People use it to follow a company, a person, a lawsuit or a situation as new records arrive; to find stories in a set of documents; to check facts; to mine records for names, dates and amounts; and to decide what to request or report next.

It reads every document you add once, and keeps the facts it recorded with links to where they came from. That takes some setup and some time, so it is worth most on medium to large sets of documents, and on sets that grow over weeks or months. Other tools suit other jobs:

- **A few files and one question.** Asking Claude or another AI assistant directly is quicker.
- **A very large archive to search or share with colleagues.** Look at [Google Pinpoint](https://journaliststudio.google.com/pinpoint/about).
- **Material that is not public.** Do not use Watchdog. [Datashare](https://icij.gitbook.io/datashare), from the International Consortium of Investigative Journalists, searches documents on your own computer. Decide with your newsroom whether it suits what you have.

## Try the sample investigation

If you would like to see what a finished investigation looks like before adding your own records, start with the sample. **Port Calder Waterfront (sample)** is a made-up case about a city's land purchase and a contract awarded without a tender. Every person, company and document in it is invented.

To open it, choose **Get started** or **Explore a sample investigation** at the end of setup, **Sample investigation** on the Investigations screen, or **Help → Take the Tour**. The first time, Watchdog builds it on your computer, which takes under a minute. It uses prepared answers instead of an AI model, so it costs nothing and needs no sign-in, key or internet connection. Its runs show $0 under **Activity → Usage**.

![The Investigations screen, with the Port Calder sample investigation listed and its counts.](images/app-projects.png)

The tour then opens one screen at a time and points at a real finding: the briefing, a scanned page you can search, an entity's facts and their sources, a fact you can mark as checked, a contradiction, a near-duplicate, a gap in the record, Search, the timeline and network, what a run costs, adding documents and Ask Claude. Use **Next** and **Back** to move through it, or **Skip tour** to close it. It remembers where you stopped, and **Help → Take the Tour** starts it again from the beginning.

Two files are left waiting to be added to the sample, a change order and the notes of a site meeting. When the tour reaches **Adding documents**, choose **Read documents** to add them and watch a run from start to finish: Watchdog reads the files on your computer, extracts their facts and writes a new briefing, which points to a new contradiction. Prepared answers stand in for the AI model here too, so the run costs nothing, sends nothing anywhere and does not ask you to confirm that the files are public records.

The sample only processes its own example files. If you add a document of your own to it, Watchdog stops before anything is sent and says so; create your own investigation for your documents. **Re-check contradictions** works in the sample with prepared answers.

**Ask Claude** in the sample offers four questions with conversations prepared in advance, so you can see what a session does without spending anything on a made-up case. Choose one and the conversation plays as if live: Claude searches the documents and reads the notes (each step appears as a row you can open), then answers with a citation for each claim. Choose a citation to open the document at the fact it cites. One question asks Claude to add a name to the watchlist, so you can see the card Claude shows before it changes anything; choose **Allow once** and the name really is added to the sample's watchlist. A label says the conversations are prepared. You can also type a question of your own about the sample. That one really goes to Claude, so it needs Claude set up under **Settings → Models & keys** (the app says so and offers the way there if it is not), and it is paid for like any other conversation: charged to your API key, or counted towards your Claude plan's usage. The first time, the app asks you to confirm. Your own conversations are kept in the list, as in any investigation. See [Ask Claude](using-watchdog.md#ask-claude).

You can change anything in the sample. To start it afresh, choose **Rebuild the sample…** from its **⋯** menu on the Investigations screen; that replaces only the sample. Delete it like any other investigation when you no longer need it.

## Create an investigation

Each investigation lives in its own folder on your computer: your documents, plus a linked set of notes Watchdog writes about them. To create your first, choose **Cancel** on the sample prompt that follows setup, then **New investigation** on the Investigations screen. Later, use **File → New Investigation…**, or open the investigation menu at the top of the sidebar and choose **New investigation…**.

The dialog asks for three things:

- **Name.** Use one that will still make sense in six months.
- **What are you trying to find out?** A sentence or two, as a question. Watchdog saves it as the investigation's brief, which goes to the AI model with every document, so leave out source names and unpublished tips. It also appears under the name on the Overview. You can leave it empty and set the context later.
- **Where to keep it.** The default is the investigations folder you chose in setup. If you pick a different folder, Watchdog asks permission to work there; see [Folder access](using-watchdog.md#folder-access).

Choose **Create investigation**. Watchdog makes a folder named after the investigation (for example `shell-company-investigation`) and sets up everything it needs inside it. You never need to open the folder, but [Your files and Obsidian](using-watchdog.md#your-files-and-obsidian) explains what is in it.

The investigation opens on its **Overview**. It is empty until you add documents.

## Set the context

Before adding records, tell Watchdog what you are investigating. If you answered **What are you trying to find out?** when you created the investigation, that is enough to start, and you can come back to this section when you know more. If you did not, the Overview asks for it first.

Open **Context**, under Work in the sidebar. If you left the question blank when you created the investigation, type it under **What are you trying to find out?** and choose **Save as the brief**: that is enough to start, and you can leave the rest until you have documents. For a fuller brief, carry on here. Choose **Add background files…** to give Watchdog what you already hold: published stories as PDFs, notes, screenshots of relevant web pages, anything that describes the scope. They are copied into the investigation's `context/` folder; they are background for the brief, not documents to process. Then choose **Build it with Claude**.

Claude reads the background files and interviews you — who the key people and companies are, what you are looking for, what documents you expect. It then writes `context.md`, an investigative brief that persists across every future conversation and tells Claude what you already know. You can also write the brief yourself with **Write it yourself**, which opens a short form with headings to fill in. Until something is filled in, the form counts as no brief, and nothing is sent.

Two things to keep in mind about the brief. First, it is sent to the AI model with every document you add, and used for the briefing, so it leaves your computer just as the documents do: keep source names, contact details, unpublished tips and anything confidential out of it, and out of the background files. Second, write it as open questions rather than conclusions: "I want to understand how the Pier 9 contract was awarded" or "I want to explore who owns the numbered company", not "the councillor hid her conflict". The model reads every document with the brief in view, and a brief that states what you expect to find can lead it to read the documents that way. Claude drafts the brief in this style; you can edit it at any time under **Context**. It also proposes a short list of watchlist candidates (names, companies and addresses drawn from the same material) for you to accept, edit or skip. Anything you approve is added to the watchlist right away.

The brief noticeably improves the quality of summaries and of connection-finding.

## Add documents

You can add documents two ways:

- **Drag them onto the window.** Drop files or whole folders anywhere in the app, and Watchdog adds them to the open investigation.
- **Choose Add documents.** The button is at the top right, and also under **File → Add Documents…**. On an empty investigation, the Overview shows **Choose files…** and **Choose a folder…** buttons that do the same.

Watchdog handles PDFs (scanned or not), Word documents, spreadsheets, presentations, images, web pages, plain text, and audio and video recordings, which it transcribes on your computer; see [Supported file types](using-watchdog.md#supported-file-types) for the full list.

**Rename files before adding them.** Watchdog uses the filename when labelling documents. `shell-co-annual-report-2023.pdf` is useful; `scan0042.pdf` is not.

**Add a sidecar file for provenance.** To record where a document came from, put a small `.yml` file next to it, with the document’s full name and `.yml` added, as in `shell-co-annual-report-2023.pdf` and `shell-co-annual-report-2023.pdf.yml`. It can contain a `source`, the date `obtained`, and `notes`; see [Sidecar files](using-watchdog.md#sidecar-files).

**Duplicates are handled automatically.** A document that is byte-identical to one already added, even under a new name, is set aside rather than processed twice. A separate check flags similar-but-not-identical files (a redlined revision, say) for your review, but never skips them.

## Confirm and watch the run

The Add documents dialog takes you through four steps.

1. **Choose.** Pick files or folders. The dialog also shows anything already waiting. **Options** lets you change the models and other settings for this run only. The defaults are fine for a first run.
2. **Reading documents.** Watchdog copies the files into the investigation (your originals stay where they are) and converts them to text on your computer, using OCR for scans and transcribing recordings. The first recording you add also downloads the transcription model, once. Nothing is sent anywhere during this step.
3. **Before anything is sent.** This is the public-records confirmation. It shows the exact number of documents about to be sent, which model will receive them, and what the run is likely to cost and how long it may take. Nothing goes until you choose **Acknowledge and add**; **Back** returns to your files with nothing sent. If you set Watchdog to skip this pause for runs that use only your Claude subscription, you see a short notice instead; see [Auto-approve](models-and-cost.md#auto-approve). If every step runs on a model server on this computer, there is nothing to confirm and this step is skipped; see [Local and self-hosted models](models-and-cost.md#local-and-self-hosted-models).
4. **Adding.** Watchdog extracts entities, facts and timeline events from each document, writes everything to the investigation, and produces a **briefing**.

A bar across the top of the dialog shows how far the whole run has got, from reading to the briefing; [Adding documents](using-watchdog.md#adding-documents) explains it. Large documents can take several minutes each to extract, so a long pause on one document is normal. On a Claude subscription, a large first batch can reach your plan's usage limit, which stops the run; nothing finished is lost, and [Hitting rate limits](troubleshooting.md#hitting-rate-limits) explains what to do. You can choose **Hide** to close the dialog; the run continues, and its progress stays visible in the corner of the window. **Stop** ends the run cleanly, and adding the documents again picks up where it left off. **Activity** lists every run with its full output.

By default every step runs on Claude Haiku, Claude's fast, inexpensive model, so nothing beyond the Anthropic key or Claude sign-in you set up is needed. [Models and cost](models-and-cost.md) covers choosing other models and providers, and what a run costs. [How it works](how-it-works.md) explains what each stage does to your documents, and what the AI model does and does not see.

## Read the briefing

When the run finishes, the **Overview** shows the latest briefing under its headline, with a button to read the whole thing. It is a short account, a page at most, of what the documents show, what they change about what you already had, what is missing and up to three things to do next. Page numbers in it open the source. At the end, **Documents added** lists each document in the batch; click one to read its own summary.

![The Overview of the sample investigation: a box to ask a question, the story so far and what is waiting on you.](images/app-overview.png)

From your second batch on, the Overview opens with **the story so far**, a page on where the whole investigation stands, with the latest briefing below it. Under those is **Worth your time**, a short list of the open items that could change what you believe or do next. At the side is what else is open, what is housekeeping and what is in progress, with each item linking to the screen that deals with it ([the Overview](using-watchdog.md#finding-your-way-around) explains each part). Every briefing Watchdog writes is kept under **Reports**.

## Explore the results

The sidebar lists the screens for the open investigation.

- **Documents** shows every document as a thumbnail or a list. Open one to read the original beside the facts taken from it; each fact's page number scrolls the original to that page.
- **Entities** lists every person, organization, place and so on, with the number of documents each appears in. An entity's page shows its summary, its relationships and the documents it appears in.
- **Timeline** lays out the dated events, with links to the page each came from. It opens on the key ones; **Everything** shows them all.
- **Network** draws entities and their relationships as a graph. Entities that appear in many documents, or connect to many others, stand out.
- **Search** finds exact words, passages ranked by meaning, and notes. Press Ctrl+K (⌘K on a Mac) anywhere to jump to something by name.

If the same person or company shows up twice under different names, see [Duplicate entities](using-watchdog.md#duplicate-entities). [Using Watchdog](using-watchdog.md) explains every screen.

## Review what needs a decision

Choose **Review** for the items Watchdog flagged. It opens on **Worth your time**, the few that could change what you believe or do next, and the count beside Review in the sidebar is the number on that list. **Everything else** holds the other contradictions, inferred links (relationships the model reasoned to), document requests and watchlist alerts, and **Housekeeping** holds possible duplicates, possible same entities, gaps in the record and what Watchdog set aside; they can wait. Mark an item handled and it stops appearing in briefings and on the Overview. All of it is refreshed after every run.

## Ask Claude

Choose **Ask Claude** and type a question, such as "Who are the directors of Shell Co Ltd?". Claude answers from the documents in your investigation and cites its sources; it goes to the web only when the question needs it, and asks you first. You can follow up ("what else has she signed?") in the same conversation. Past conversations are listed on the left, and you can start a new one with **New conversation**.

Start a new conversation for a new line of inquiry rather than reusing one that has run long. At the start of each conversation, Claude is given a short account of where the whole investigation stands, which Watchdog builds from its records, so it knows the state of things without re-reading everything, and a fresh conversation has the most working room for your questions.

Before Claude changes the investigation's records, Watchdog shows what it is about to do and asks you first; see [Ask Claude](using-watchdog.md#ask-claude).

## Where next

[Using Watchdog](using-watchdog.md) covers everything you do from here: checking facts, working through Review, searching, asking questions, researching on the web, and managing investigations. [Troubleshooting](troubleshooting.md) covers what to do if a run does not go as expected.
