---
description: Rewrite an entity's Summary from every recorded fact about it, with citations (writes through the write_entity tool)
argument-hint: <entity-id> [entity-id ...]
---

# /watchdog-entity — Entity summary refresh

Rewrite the Summary of one or more entities from everything recorded about them.

Usage: `/watchdog-entity <entity-id> [entity-id ...]`

Run this when an entity has accumulated enough documents that its Summary may have drifted, or when a central figure in the investigation deserves a fuller one. Only the Summary changes. The entity's timeline, its facts and its relationships are built from what processing recorded, and a refresh leaves them alone.

---

## For each entity in `$ARGUMENTS`

### 1. Read the recorded facts

Call the `mcp__watchdog__facts` tool with `entity` set to the id or name, and `limit` 200. If it matches no entity, or several, say so and move to the next one.

When the result has `next_start`, call again with that `start` until you have read every fact. For an entity with many hundreds of facts, tell the journalist how many there are before reading them all, since each costs tokens, and say in your answer if you stopped early.

Then read the entity's note (`entities/<type>/<id>.md`) for its current Summary, its Contradictions and Relationships, and the journalist's `## Notes`, which show what matters to them.

You do not need to read the documents again. When a fact needs its context, read that page with `mcp__watchdog__read_page`.

### 2. Write the new Summary

It should:
- State who or what this entity is (type, role, sector)
- Say what it did that matters to this investigation, specifically: names, dates, figures
- Name patterns, key relationships, contradictions and unresolved questions
- Be as long as the material needs: a few sentences for a minor entity, several paragraphs for a central one

**Cite as you write.** End each sentence that rests on a recorded fact with that fact's `cite` link, copied exactly from the `facts` result: `[[documents/<slug>#^f-<id>|p. N]]`. A name, date, figure, role or event always needs one. A sentence that only connects what the cited ones say may stand without. Describe an allegation as an allegation, and say so where a fact is marked `disputed` or its `basis` is `inferred`.

The new Summary **replaces** the existing one entirely.

### 3. Store it

Call the `mcp__watchdog__write_entity` tool with `entity_id` and `summary`. The app asks the journalist first. Never edit the entity note or the registry yourself.

If the result has `fix`, correct those citations and store the summary again.

Then print: `Refreshed: <name>`

---

## After all entities are processed

Say how many were refreshed, and list any that were not found.
