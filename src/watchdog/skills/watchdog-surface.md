---
description: Full connection and anomaly analysis across the vault — shared addresses, director overlaps, clusters, contradictions — reported to briefings/
---

# /watchdog-surface — Find connections and anomalies across the vault

Perform a full connection and anomaly analysis across every entity and document in the vault. Surface things the journalist may have missed.

Run this on demand. It is computationally expensive on large vaults; run after adding a large batch of documents.

---

## 0. Read investigation context

Read `context.md` if it exists. This tells you what the journalist is pursuing and what questions they are trying to answer. Use it to prioritise which connections and anomalies to surface — findings that speak directly to the stated questions or known entities go first. If `context.md` is empty or missing, proceed without it.

---

## 1. Get the lay of the vault

Use Watchdog's look-up tools rather than the registry files, which are too large to read in most investigations:

- `mcp__watchdog__find_entities` lists entities, most documents first, with each one's note, its number of documents and the dates of its first and last document. Filter by `type`, `name`, `relationship` or `min_documents`.
- `mcp__watchdog__find_documents` lists documents by date, type or entity.
- `mcp__watchdog__facts` lists the recorded facts about an entity, in a date range, or holding certain words, each with its citation.

Each says how many match, and `next_start` where to go on. Start with the entities in two or more documents. In a large investigation you will not look at everything: say in the report what you covered and what you did not.

Read an entity's note (`<note>.md`) only when a step needs its `## Facts`, `## Summary` or `## Relationships`.

---

## 2. Connection analysis

### Shared addresses

List the `place` entities (`find_entities` with `type: place`; the type covers addresses and properties). For each with relationships or several documents, see who is tied to it: its note's `## Relationships`, and `facts` with `entity` set to it.

Flag any address shared by entities that have no other apparent connection — especially if those entities are organizations or have different registered agents.

### Shared directors / officers

Call `find_entities` with `type: person` and `relationship: director`, then `officer`. The matching relationships name the organizations. Leave out job titles that only contain the word ("Director of Procurement at"). Flag any person who:
- Is a director of 3 or more companies
- Appears in a role inconsistent with their prior appearances (e.g. previously only as a plaintiff, now as a director)

### Deterministic leads

Call the `mcp__watchdog__leads` tool and fold its result into the report — it already computes entities named but never profiled, entities recurring but unconnected, and unresolved contradictions from the entity graph. It gives each kind's count and first items; pass `kind` and `next_start` for more. Do not re-derive these by hand; spend the analysis effort on the connection patterns above and below, which code cannot judge.

### Company clusters

Find groups of companies that share 2 or more of: the same address, the same director, the same registered agent, the same filing date. Flag any cluster larger than 2.

### Timeline anomalies

Read `timeline.md` by the years that matter (it is grouped under `## <year>` headings; find them with `mcp__watchdog__find_text` and read those parts), or list a period's facts with `mcp__watchdog__facts` and `date_from`/`date_to`. Look for:
- A fact about an entity dated well before the first document that names it (`first_document`): an earlier document may be missing from the investigation
- A company formed or dissolved within 30 days of a large transaction involving it
- Clusters of events from multiple entities that all fall within a narrow date window — these often indicate a coordinated action worth examining

---

## 3. Contradiction scan

The pipeline records a contradiction in an entity's note as a `[!contradiction]` callout during post-processing, when reconciliation finds that one document contradicts a fact from another. The open ones are the `contradictions` in the `leads` result; read each entity's `## Contradictions` for the two sides.

For each callout found:
- Record the entity, the disputed fact, both values, and both source documents
- Note the basis (`stated` vs `inferred`) of each claim

Also perform a cross-document scan for contradictions not yet flagged:

For the entities in 3 or more documents (`find_entities` with `min_documents: 3`), starting with those closest to the journalist's questions, compare the following across the documents, from the entity's facts and relationships, and the source pages if needed:
- Date of incorporation / formation / registration
- Registered address or business address
- Director or officer appointments (is the person listed as the same role in all documents?)
- Transaction amounts (does the same transaction appear with different values in different documents?)

Flag any case where the same fact is stated differently in two documents and that discrepancy is not already captured in a `[!contradiction]` callout. Flag it whatever either claim's basis, as the pipeline's own check does; where one side is marked `inferred` or carries a figure note, say so beside it.

**Do not write `[!contradiction]` callouts into entity notes.** Entity notes are pipeline-owned: callouts are written during post-processing, when reconciliation compares every entity's claims across documents, and tracked by the resolutions layer (the journalist marks them handled in Review), and hand-inserted ones bypass both. Report newly found discrepancies in the surface report only, labelled as **candidate contradictions** so the journalist can verify them against the sources.

Include all contradictions (pre-existing callouts and new candidates, labelled as such) in the surface report under a dedicated section. For each **candidate**, ask the journalist whether to promote it now. If they explicitly confirm, call the `mcp__watchdog__contradiction_add` tool yourself with that candidate's values (the entity id, a short label, each side's value, the slug of its document and its page) and report what it returned. If they do not confirm, leave it as a candidate in the report only.

---

## 4. Anomaly analysis

### Disproportionate transactions

Transactions are recorded as facts and timeline events, not as entities: find them with `mcp__watchdog__facts` (`contains` a word such as "paid" or "transfer", or an entity). Compare their amounts to the apparent scale of the entities involved (revenue, assets mentioned in nearby documents). Flag any transaction that is more than 2x the annual revenue of either party, or that involves round numbers with no stated purpose.

### Dormant entities in active documents

Call `find_entities` with `quiet: true`: entities with three years or more between the dates of two of their documents, longest first. One that goes quiet and then reappears may be a dormant company being reactivated, or only a gap in what the investigation holds. Say which documents sit on each side of the gap. Never use `date_first_seen` for this: it is the day the entity was added to Watchdog.

### Documents with no extracted entities

Call `find_documents` with `without_entities: true`. These documents were ingested but not fully extracted — they may need re-ingestion.

### Entities mentioned in documents but missing entity notes

These are the `unprofiled` leads: names a relationship points at that have no entity of their own. The most often named are the ones worth raising.

---

## 5. Write a surface report

Write to `briefings/surface-<YYYY-MM-DD>.md`, or `surface-<YYYY-MM-DD>-2.md` and so on if a report already has that name; never replace an earlier report:

```markdown
---
date: <ISO 8601>
type: surface-report
entity_count: <n>
document_count: <n>
---

# Surface report — <date>

## Contradictions

<For each contradiction — pre-existing callouts, and new candidates found by this scan labelled **(candidate — verify against sources)**:>

### <Entity name> — <disputed fact>
- **[[entities/<type>/<id>|Entity Name]]**
- <Value A> — [[documents/<slug>|Document Title]], p. <n>
- <Value B> — [[documents/<slug>|Document Title]], p. <n>
- **Suggested follow-up:** <what would resolve this discrepancy>
- **Promotion status (candidates only):** <left as candidate | promoted with the contradiction_add tool>

<If no contradictions found: "No contradictions found.">

## Connections found

<For each significant connection discovered:>

### <Connection title>
- **Entities involved:** [[entities/person/entity-id|Entity Name]], [[entities/organization/entity-id|Organization Name]]
- **Nature of connection:** <what they share or how they relate>
- **Documents:** [[documents/doc-slug|Doc Title]] (p. X), [[documents/doc-slug|Doc Title]] (p. Y)
- **Why it matters:** <one sentence on investigative significance>

## Anomalies

<For each anomaly:>

### <Anomaly title>
- **Entity:** [[entities/<type>/<id>|Entity Name]]
- **What's unusual:** <specific description>
- **Source:** [[documents/<slug>|Document Title]] (p. N)
- **Suggested follow-up:** <one concrete next step>

## Leads and follow-up ideas

<Actionable leads the full vault suggests, typed and cited:>

- **[Question]** <Open question the vault raises but can't answer.> *Source: [[entities/<type>/<id>|Name]] or [[documents/<slug>|Title]]*
- **[Contact]** <Person or entity worth reaching out to, and why.>
- **[Document]** <Specific document that appears to exist but isn't in the vault.>
- **[FOI]** <Records request worth filing, based on a gap in the evidence.>

If context.md is filled in, prioritise leads that speak directly to the journalist's stated questions.

## Gaps in the vault

<Entities or relationships that appear to be missing:>
- <gap description>

---

*Run `/watchdog-query` to dig into any of these. Run `/watchdog-health` to check vault integrity.*
```

Print a summary: contradiction count, connection count, anomaly count, gap count, and the report's path (such as `briefings/surface-<YYYY-MM-DD>.md`), outside any code block so the app shows it as a link.

---

## Guidelines

- **Cite everything.** Every finding must link to a specific entity note and document. Where a finding rests on a recorded fact, cite the fact's line in its document note: `[[documents/<slug>#^f-<id>|p. N]]`, with the block id copied exactly from the `^f-…` at the end of the fact line in the entity or document note. Never invent an id; a fact the journalist marked disputed may be cited, described as disputed. Check the report with the `mcp__watchdog__check_citations` tool (`pages` set to the report's path) before finishing and fix anything it reports as not found.
- **Don't speculate.** Flag what the data shows; don't invent explanations.
- **Distinguish levels of certainty.** "Shares an address" is a fact. "May be a shell company" is an inference — label it as such.
- **Be brief.** The report is a prompt for investigation, not a comprehensive analysis. Each finding should be one short paragraph.
