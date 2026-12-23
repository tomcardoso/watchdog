---
description: Check the investigation's files — missing or orphaned notes, dead links, index mismatches, an abandoned lock — and list open contradictions and possible duplicates
---

# /watchdog-health — Check the investigation

Watchdog does the checking; you explain what it found.

## 1. Run the check

Call the `mcp__watchdog__check_vault` tool. It compares every record, note and link in the investigation, however large, and returns:

| Field | What it holds |
|-------|---------------|
| `checked` | How many documents, entities, notes and saved pages were checked |
| `missing_notes` | Records whose note is gone |
| `orphaned_notes` | Notes with no record |
| `missing_fields` | Notes missing a front-matter field Watchdog writes |
| `dead_links` | Links to a file that doesn't exist, with the page they are on |
| `index_mismatches` | Where the entity list (`manifest.json`) or the counts (`registry.json`) disagree with the records |
| `missing_files` | `timeline.md` or `log.md`, when gone |
| `old_lock` | A processing lock left behind by a run that stopped |
| `waiting_on_the_reporter` | Open contradictions and possible duplicates: judgements for the journalist, not damage |
| `entities_without_relationships`, `entities_named_but_never_profiled` | Counts, for information |
| `healthy` | True when nothing is damaged |

A list longer than 40 comes back as `count` and `first`. Do not repeat the check by reading the registry files or the notes yourself.

## 2. Report

Start with the verdict in one sentence: nothing is damaged, or what is. Then:

- **Damage**, if any: each kind with its count and the items, or the first few and the total when there are many. Say what it means in plain words and what fixes it, from the table below.
- **Waiting on the journalist:** how many contradictions and possible duplicates are open, naming a few. They are handled in the app's Review.
- The information counts, in one line. An entity without relationships is not a fault.

| Problem | What to say |
|---------|-------------|
| A missing or incomplete note, or an index mismatch | Notes and indexes are written from the records; those the next batch of documents touches are written again. If the journalist deleted or moved a note, version history may still have it. |
| An orphaned note | It may be a page the journalist added. Ask before suggesting anything be deleted. |
| A dead link in a saved page (`queries/`, `wiki/`) | Offer to correct the link in that page. |
| A missing `timeline.md` | Offer to rebuild it with the `mcp__watchdog__timeline` tool, which asks the journalist first. |
| An old lock | The next run, or opening the investigation in Watchdog, clears it. |

Never edit the notes, the registry or the lock. You cannot merge entities from this session: if two documents that turn out to be the same produced two records for one person or company, suggest merging them in the app (Review → Possible same, or Merge on the entity's page).

End by suggesting `/watchdog-surface` to look for connections and anomalies.
