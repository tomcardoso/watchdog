# Getting started

This page takes you from an empty app to your first briefing. It assumes Watchdog is installed; if not, start with the [installation guide](install.md).

## The short version

1. **Connect Claude.** Setup asks for an [Anthropic](https://www.anthropic.com/) key or a Claude sign-in. If you skipped it, go to **Settings → Models & keys**.
2. **Choose New investigation** and give it a name. Under **What are you trying to find out?**, type one question. It goes to the AI model with every document.
3. **Drag in your files.** Ten or twenty public records make a good first batch.
4. **Check the cost and confirm.** Watchdog reads the files on your computer first. Nothing is sent to the AI model until you choose **Acknowledge and add**.
5. **Read the briefing** on the Overview when the run finishes.
6. **Choose a page number** in the briefing to open the source at that page, and check what it says.

To look around without spending anything, [try the sample investigation](#try-the-sample-investigation) first. The rest of this page explains each step.

Two rules apply throughout.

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

To open it, choose **Get started** or **Explore a sample investigation** at the end of setup, **Sample investigation** on the Investigations screen, or **Help → Take the Tour**. The first time, Watchdog builds it on your computer, which takes under a minute. It uses prepared answers instead of an AI model, so it costs nothing and needs no sign-in, key or internet connection.

![The Investigations screen, with the Port Calder sample investigation listed and its counts.](images/app-projects.png)

The tour points at a real finding on each screen. Use **Next** and **Back** to move through it, or **Skip tour** to close it; **Help → Take the Tour** starts it again. When it reaches **Adding documents**, choose **Read documents** to add two waiting files and watch a run from start to finish.

Two things work differently in the sample:

- **It takes only its own example files.** If you add a document of your own, Watchdog stops before anything is sent and says so.
- **Ask Claude offers four prepared conversations**, which cost nothing. You can also type a question of your own. That one really goes to Claude, so it needs a key or a sign-in and is paid for like any other; the app asks you to confirm the first time.

You can change anything in it. **Rebuild the sample…**, in its **⋯** menu on the Investigations screen, starts it afresh. Delete it like any other investigation when you no longer need it.

## Create an investigation

Each investigation lives in its own folder on your computer: your documents, plus a linked set of notes Watchdog writes about them. To create your first, choose **Cancel** on the sample prompt that follows setup, then **New investigation** on the Investigations screen.

The dialog asks for three things:

- **Name.** Use one that will still make sense in six months.
- **What are you trying to find out?** A sentence or two, as a question. Watchdog saves it as the investigation's brief, which goes to the AI model with every document, so leave out source names and unpublished tips. You can leave it empty and write it later.
- **Where to keep it.** The default is the investigations folder you chose in setup. If you pick a different folder, Watchdog asks permission to work there; see [Folder access](using-watchdog.md#folder-access).

The investigation opens on its **Overview**, which is empty until you add documents. You never need to open the folder, but [Your files and Obsidian](using-watchdog.md#your-files-and-obsidian) explains what is in it.

## Set the context

The question you typed is enough to start. If you left it blank, type it now: open **Context**, under Work in the sidebar, fill in **What are you trying to find out?** and choose **Save as the brief**.

A fuller brief makes the summaries and the connections Watchdog finds noticeably better, so it is worth coming back to. On the same screen, **Add background files…** takes what you already hold: published stories, notes, screenshots of web pages. They are background for the brief, not documents to process. Then choose **Build it with Claude**. Claude reads them, interviews you about the people, companies and documents involved, and drafts the brief, along with names you may want on your watchlist. Or choose **Write it yourself** for a short form.

Two things to keep in mind:

- **The brief leaves your computer**, as the documents do. Keep source names, contact details, unpublished tips and anything confidential out of it, and out of the background files.
- **Write open questions, not conclusions**: "I want to understand how the Pier 9 contract was awarded", not "the councillor hid her conflict". The model reads every document with the brief in view, and a brief that states what you expect to find can lead it to read the documents that way.

## Add documents

Drop files or whole folders anywhere in the app, or choose **Add documents** at the top right. Watchdog reads PDFs (scanned or not), Word documents, spreadsheets, presentations, images, web pages, plain text, and audio and video recordings; see [Supported file types](using-watchdog.md#supported-file-types).

- **Rename files first.** Watchdog labels documents by filename. `shell-co-annual-report-2023.pdf` is useful; `scan0042.pdf` is not.
- **Record where they came from**, if you can, in a small file beside each document; see [Sidecar files](using-watchdog.md#sidecar-files).
- **Don't worry about duplicates.** An exact copy of a document you already added is set aside. A similar one, such as a redlined revision, is added and flagged for you to look at.

## Confirm and watch the run

The Add documents dialog takes you through four steps.

1. **Choose.** Pick files or folders. The defaults under **Options** are fine for a first run.
2. **Reading documents.** Watchdog copies the files into the investigation (your originals stay where they are) and converts them to text on your computer. Nothing is sent anywhere during this step. The first recording you add also downloads the transcription model, once.
3. **Before anything is sent.** Watchdog shows how many documents are about to be sent, which model will receive them, what the run is likely to cost and how long it may take. Nothing goes until you choose **Acknowledge and add**; **Back** returns to your files with nothing sent. This step is shorter or skipped with [Auto-approve](models-and-cost.md#auto-approve) or when every step runs on [a model on this computer](models-and-cost.md#local-and-self-hosted-models).
4. **Adding.** Watchdog extracts entities, facts and timeline events from each document and writes a **briefing**.

A large document can take several minutes, so a long pause on one is normal. **Hide** closes the dialog and the run continues. **Stop** ends it cleanly, and adding the documents again picks up where it left off. On a Claude subscription, a large first batch can reach your plan's usage limit, which stops the run; nothing finished is lost, and [Hitting rate limits](troubleshooting.md#hitting-rate-limits) explains what to do.

By default every step runs on Claude Haiku, Claude's fast, inexpensive model, so nothing beyond the Anthropic key or Claude sign-in you set up is needed. [Models and cost](models-and-cost.md) covers choosing other models and providers, and what a run costs. [How it works](how-it-works.md) explains what each stage does to your documents, and what the AI model does and does not see.

## Read the briefing

When the run finishes, the **Overview** shows the latest briefing under its headline, with a button to read the whole thing. It is a short account, a page at most, of what the documents show, what they change about what you already had, what is missing and up to three things to do next. Page numbers in it open the source. At the end, **Documents added** lists each document in the batch; click one to read its own summary.

![The Overview of the sample investigation: a box to ask a question, the story so far and what is waiting on you.](images/app-overview.png)

From your second batch on, the Overview opens with **the story so far**, a page on where the whole investigation stands, with the latest briefing below it. Under those is **Worth your time**, a short list of the open items that could change what you believe or do next. Every briefing Watchdog writes is kept under **Reports**.

## Explore the results

The sidebar lists the screens for the open investigation.

- **Documents** shows every document as a thumbnail or a list. Open one to read the original beside the facts taken from it; each fact's page number scrolls the original to that page.
- **Entities** lists every person, organization, place and so on, with the number of documents each appears in. An entity's page shows its summary, its relationships and the documents it appears in.
- **Timeline** lays out the dated events, with links to the page each came from. It opens on the key ones; **Everything** shows them all.
- **Network** draws entities and their relationships as a graph. Entities that appear in many documents, or connect to many others, stand out.
- **Search** finds exact words, passages ranked by meaning, and notes. Press Ctrl+K (⌘K on a Mac) anywhere to jump to something by name.

If the same person or company shows up twice under different names, see [Duplicate entities](using-watchdog.md#duplicate-entities). [Using Watchdog](using-watchdog.md) explains every screen.

## Review what needs a decision

Choose **Review** for the items Watchdog flagged. It opens on **Worth your time**, the few that could change what you believe or do next. **Requests** lists documents yours refer to that you do not have. **All open items** holds the rest, which can wait. Mark an item handled and it stops appearing in briefings and on the Overview.

## Ask Claude

Choose **Ask Claude** and type a question, such as "Who are the directors of Shell Co Ltd?". Claude answers from the documents in your investigation and cites its sources; it goes to the web only when the question needs it, and asks you first. It also asks before it changes the investigation's records.

Start a new conversation for a new line of inquiry. Each one begins with a short account of where the whole investigation stands, so Claude knows the state of things without your explaining it again.

## Where next

[Using Watchdog](using-watchdog.md) covers everything you do from here: checking facts, working through Review, searching, asking questions, researching on the web, and managing investigations. [Troubleshooting](troubleshooting.md) covers what to do if a run does not go as expected.
