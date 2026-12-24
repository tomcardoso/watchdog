"""JSON schemas for the model reasoning tasks the Python orchestrator runs (#118).

The model is called only for reasoning; these schemas are the contract for what it
must return. EXTRACTION mirrors what ``postflight._validate`` requires (plus the richer
fields write_vault consumes) — keep the two in sync.
"""

# Provenance of a fact/role: `stated` = directly in the document, `inferred` = the model reasoned
# to it (a lead to verify, not a finding). Omit-default: absent ⇒ `stated`, so the model emits
# `basis` only for the rare `inferred` exception (#143; supersedes the old 4-level `confidence`).
# A fact that *conflicts* with the vault is not a basis level — it is captured by `[!contradiction]`.
_BASIS = {"type": "string", "enum": ["stated", "inferred"]}
_NULLABLE_STR = {"type": ["string", "null"]}


def _obj(properties: dict, required: list[str]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


# The fact primitive (D26). Each material fact is emitted once and rendered deterministically into
# the document note, the entity notes (`entities`) and the timeline (`date`, set only when the fact
# is a datable occurrence). `quote_locator` is the opening words of a source sentence, which
# post-flight expands into the full `quote` from the page text (D170).
_KEY_FACT = _obj(
    {
        "fact": {"type": "string"},
        "page": {"type": ["integer", "null"]},
        "basis": _BASIS,
        # Nullable, not bare "string": a gpt-nano sectioned extraction nulled `date` on 21 of 26
        # key_facts in one live document rather than omitting it — the same weak-json_object-mode
        # null-vs-omit gap fixed elsewhere in this schema (#490). Every reader already treats null
        # and absent the same (dates.sanitize's `if not raw`, explode_key_facts's
        # `(fact.get("date") or "").strip()`, merge.py's `f.get("date")` truthiness check).
        "date": _NULLABLE_STR,                                        # set ⇒ also a timeline event
        "entities": {"type": "array", "items": {"type": "string"}},   # entity ids the fact is about
        "quote_locator": {"type": "string"},   # first ~6-12 words of the source sentence (only when
                                                # wording matters); resolved to a full quote in Python
    },
    ["fact"],   # basis omitted ⇒ stated (the overwhelming default)
)

# A concrete document a reporter could go and get — distinct from a "lead" (an open-ended
# thread to investigate): a known-to-exist artifact with a type, a reason, and often a venue.
# This content is *moved* out of `scratchpad` (#365), not duplicated — extract_instructions.md
# tells the model not to also describe documents-to-request there.
_DOCUMENT_REQUEST = _obj(
    {
        "type": {"type": "string",
                  "description": "the kind of document, e.g. hearing transcript, enabling "
                                  "regulation, criminal complaint"},
        "what": {"type": "string",
                 "description": "the specific artifact, identified precisely enough to ask for it"},
        "why_it_matters": {"type": "string",
                            "description": "what obtaining it would establish"},
        "likely_source": {"type": "string",
                           "description": "where it can plausibly be obtained — registry, court, "
                                           "regulator, FOI office, published source"},
    },
    ["type", "what", "why_it_matters"],
)

_ROLE = _obj(
    {
        "relationship": {"type": "string"},
        "target_id": {"type": "string"},   # target_name + target_type are derivable from this id
        "page": {"type": ["integer", "null"]},
        "basis": _BASIS,
        "date_range": {"type": ["string", "null"]},
    },
    ["relationship", "target_id"],
)

# The graph layer (D26): entity identity and relationships. What a document says about an entity
# lives in `key_facts`, tagged by entity id. Extraction names only the entities this document
# mentions (D118): no vault matching and no contradictions, which need the whole batch.
_ENTITY = _obj(
    {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "type": {"type": "string",
                 "description": ("exactly one of the fixed entity classes: person, "
                                 "organization, public-body, place, asset, proceeding")},
        "aliases": {"type": "array", "items": {"type": "string"}},
        "roles": {"type": "array", "items": _ROLE},
        # Whether `name` is the entity's own name or a description standing in for one (D401):
        # entity identity merges same-named non-person records on the first, not the second.
        "name_kind": {"type": "string", "enum": ["proper", "stand-in"],
                      "description": ("for anything but a person: \"proper\" when `name` is the "
                                      "entity's own name, \"stand-in\" when it is a description "
                                      "the document uses in place of one (\"the Agency\", \"the "
                                      "Company\")")},
    },
    ["id", "name", "type"],
)

# Fields `orchestrate._stamp_document` sets after the call (sha256, filename, page count,
# provenance, file metadata, morgue document type) are not in the schemas: the model never fills
# them, validation runs only on the raw response, and Claude's strict structured-output mode caps
# the number of optional properties — a dense document once exceeded it.
_DOCUMENT = _obj(
    {
        "title": {"type": "string"},
        "document_type": {"type": "string"},
        "date_of_document": _NULLABLE_STR,
        "summary": {"type": "string"},
        # Visible scratch space, read by nothing downstream (#570). Ordered ahead of key_facts
        # because structured-output decoding fills an object's properties in schema-declaration
        # order — a model with no private reasoning channel (extract_instructions.md's scaffold
        # section only addresses this field to that model) gets to work through plan, evidence
        # triage, and a consistency pass here BEFORE it has to commit to key_facts. A model that
        # already has a private channel (thinking) has no reason to use it and normally won't;
        # optional, so leaving it empty costs nothing.
        "plan": {"type": "string"},
        "key_facts": {"type": "array", "items": _KEY_FACT},
    },
    ["title", "document_type", "summary", "key_facts"],
)

# Full single-document extraction (simple path, and the merged result of a sectioned doc).
# `entities` is declared BEFORE `document` (#651, following D208's own assumption that
# structured-output decoding fills an object's properties in schema-declaration order): the
# roster of entity ids `document.key_facts[].entities` tags against should exist before the
# model has to write those tags, not after (D211 found the opposite order was a real source of
# dangling tags — this addresses the root cause that fix only made visible).
EXTRACTION = _obj(
    {
        "entities": {"type": "array", "items": _ENTITY},
        "document": _DOCUMENT,
        # Null when the document has no identifiable primary subject (D393): the original is filed
        # under morgue/_no-subject/ rather than under an entity invented to fill the field.
        "morgue_entity_id": _NULLABLE_STR,
        "scratchpad": {"type": "string"},   # curated briefing notes (Step 9 of the old skill)
        # Concrete documents this document refers to that a reporter could go and get (#365) —
        # moved out of scratchpad, not duplicated. Optional: omit entirely when none apply.
        "document_requests": {"type": "array", "items": _DOCUMENT_REQUEST},
    },
    ["document", "entities", "morgue_entity_id", "scratchpad"],
)

# title/document_type/summary widened to nullable for sections only (not EXTRACTION, where
# they're required and always meant to carry real content): once #496 made document.key_facts
# required on every section, gpt-nano started explicitly nulling these three — genuinely
# section-1-only fields it has nothing to say on past section 1 — on later sections instead of
# omitting them, the same "OpenAI's json_object mode gives no wire-level shape enforcement" gap
# that motivated widening morgue_entity_id/observations below. Reproduced
# directly: a SECTION document with these three set to None hard-failed with the exact three
# "None is not of type 'string'" errors seen on a live gpt-nano ingest.
_SECTION_DOCUMENT_PROPS = {
    **_DOCUMENT["properties"],
    "title": _NULLABLE_STR,
    "document_type": _NULLABLE_STR,
    "summary": _NULLABLE_STR,
}

# One page-range section's partial contribution; merge.merge_extractions assembles the whole. Only
# section 1 supplies document metadata and the morgue field. `document` and `document.key_facts`
# are required on every section, so a model can't silently omit a section's facts. `entities` is
# not required: a section may genuinely name no new entities, and the merge reads it with a
# default.
SECTION = _obj(
    {
        # `entities` before `document`, mirroring EXTRACTION (#651) — same decode-order
        # reasoning, so a section's key_facts tag ids the section has already named.
        "entities": {"type": "array", "items": _ENTITY},
        "document": _obj(_SECTION_DOCUMENT_PROPS, ["key_facts"]),
        # Nullable (not bare "string"): OpenAI's json_object mode gives no wire-level shape
        # enforcement, so a model that means "nothing for this section" sometimes emits an
        # explicit `null` here instead of omitting the key — bare "string" made that a hard
        # schema-validation failure for the whole section. Every downstream reader already
        # treats null and absent identically (merge.py's `sec.get(...) or ...` folding across
        # sections, postflight's emptiness checks on the merged document, orchestrate.py's
        # `.get(...) or ""` reads) — so widening costs nothing and stops a validator rejection
        # that was never actually protecting a real invariant.
        "morgue_entity_id": _NULLABLE_STR,
        "observations": _NULLABLE_STR,   # appended to the carry-forward scratchpad
        # Same field as EXTRACTION's, moved out of `observations` (#365) — optional, omit when
        # this section names nothing obtainable. merge.merge_extractions unions across sections.
        "document_requests": {"type": "array", "items": _DOCUMENT_REQUEST},
    },
    ["document"],
)

# The verification pass (#535): a second, cheap read of the *same* document text asking only
# "what material fact is on the page and absent from this fact list". `missing_facts` reuses
# `_KEY_FACT` unchanged, so a candidate that survives `verify.merge_candidates` is shape-identical
# to a fact the extractor emitted and every downstream reader sees no new shape. Nothing else is
# asked for — no entities, no document metadata, no summary: the extractor already produced those,
# and the whole point of running this on a cheap model at low effort is that its output stays
# short (D172).
VERIFY = _obj({"missing_facts": {"type": "array", "items": _KEY_FACT}}, ["missing_facts"])


# Classify a document to a domain-skill filename (records/<name>.md).
CLASSIFY = _obj(
    {"skill": {"type": "string"}},
    ["skill"],
)

# Whole-document digest for sectioned extraction (#279): no single section call ever sees the
# whole document, so the digest is composed once from the merged key_facts.
DIGEST = _obj({"summary": {"type": "string"}}, ["summary"])


# Entity synthesis: prose for the multi-mention entities in the bundle.
SYNTHESIS = _obj(
    {
        "entity_syntheses": {
            "type": "array",
            "items": _obj(
                {"entity_id": {"type": "string",
                               "description": "the internal id of the entity being synthesized, "
                                               "copied verbatim from the bundle"},
                 "summary": {"type": "string",
                             "description": "a rewritten, up-to-date summary of the entity across "
                                             "all its mentions"},
                 "analysis": {"type": "string",
                              "description": "optional analytical notes on patterns across the "
                                              "entity's mentions (contradictions, escalating roles, "
                                              "recurring counterparties)"},
                 "mixed": {"type": "string",
                           "description": "why some of these facts seem to be about a different "
                                          "person or body, with their ids; empty when nothing "
                                          "shows it"}},
                ["entity_id", "summary"],
            ),
        }
    },
    ["entity_syntheses"],
)

# Reconciliation (D118): the two jobs that need the whole entity set.
#
#   `merges`         — entity resolution over Python-blocked candidate pairs; the model confirms or
#                      rejects each by pair `index`, so it can't invent an id. Each item carries an
#                      explicit `same` verdict and code merges only on `true` (D387): an item's mere
#                      presence once meant "merge", and a model that wrote its rejections into the
#                      list had them applied.
#   `groups`         — same-name groups (#755): per group, by member index, the sets that are one
#                      thing and the sets it could not rule out. Optional, since a call may carry
#                      no group (and the contradiction re-check never does); code checks each
#                      answer (`reconcile.NameGroups`).
#   `contradictions` — structured fields that are exactly `contradiction.run`'s arguments, so the
#                      callout is written by the deterministic writer (D81) and a bad document
#                      reference fails validation instead of landing in a note.
RECONCILE = _obj(
    {
        "merges": {
            "type": "array",
            "items": _obj(
                {"pair": {"type": "integer",
                          "description": "index into the CANDIDATE PAIRS list"},
                 "same": {"type": "boolean",
                          "description": "true only when you are confident the two sides are one "
                                         "real-world thing; false when they are different or you "
                                         "are not sure (code merges only on true)"},
                 "keep": {"type": "string", "enum": ["a", "b"],
                          "description": "which side of the pair survives, \"a\" or \"b\" "
                                         "(never an id); the other is folded into it. When `same` "
                                         "is false, either"},
                 "reason": {"type": "string",
                            "description": "one clause on why these are, or are not, the same "
                                           "real-world thing"}},
                ["pair", "same", "keep", "reason"],
            ),
        },
        "groups": {
            "type": "array",
            "items": _obj(
                {"group": {"type": "integer",
                           "description": "index into the SAME-NAME GROUPS list"},
                 "same": {"type": "array",
                          "description": "each set of members that are one real-world thing; a "
                                         "member in no set stays a record of its own",
                          "items": _obj(
                              {"members": {"type": "array", "items": {"type": "integer"},
                                           "description": "two or more member numbers"},
                               "keep": {"type": "integer",
                                        "description": "the member number that survives, one of "
                                                       "`members`"},
                               "reason": {"type": "string",
                                          "description": "one clause on what in the facts shows "
                                                         "they are one thing"}},
                              ["members", "keep", "reason"])},
                 "unsure": {"type": "array",
                            "items": {"type": "array", "items": {"type": "integer"}},
                            "description": "sets of member numbers, each in no `same` set together, "
                                           "that might be one thing but the facts do not show it; "
                                           "each member in at most one set"}},
                ["group", "same", "unsure"],
            ),
        },
        "contradictions": {
            "type": "array",
            "items": _obj(
                {"entity_id": {"type": "string",
                               "description": "the entity the conflict is about, copied verbatim "
                                              "from the bundle"},
                 "label": {"type": "string",
                           "description": "a short label for the conflict, e.g. 'Insolvency date'"},
                 "a_value": {"type": "string",
                             "description": "the first claim's conflicting value, stated briefly"},
                 "a_doc": {"type": "string",
                           "description": "the slug of the document the first claim comes from — "
                                          "the `<slug>` in the [[documents/<slug>|…]] link the "
                                          "claim is filed under in the bundle"},
                 "a_page": {"type": ["integer", "null"]},
                 "b_value": {"type": "string",
                             "description": "the second claim's conflicting value"},
                 "b_doc": {"type": "string",
                           "description": "the slug of the document the second claim comes from"},
                 "b_page": {"type": ["integer", "null"]},
                 "a_fact": {"type": ["string", "null"],
                            "description": "the short id of the first claim's fact, e.g. "
                                           "'f:3a9c', copied from the bundle; null if none"},
                 "b_fact": {"type": ["string", "null"],
                            "description": "the short id of the second claim's fact"}},
                ["entity_id", "label", "a_value", "a_doc", "b_value", "b_doc"],
            ),
        },
    },
    ["merges", "contradictions"],
)

# The briefing written at the end of a run (D485). Python writes the page from this: the headline is
# its title, and the lines about Review and the documents' own summaries are added in code.
BRIEFING = _obj(
    {
        "headline": {"type": "string",
                     "description": "the most important thing the documents show, in one plain "
                                    "sentence of at most 20 words"},
        "account": {
            "type": "array",
            "items": _obj(
                {"heading": {**_NULLABLE_STR,
                             "description": "null for the opening part; otherwise a few words"},
                 "text": {"type": "string", "description": "one or more short paragraphs"}},
                ["heading", "text"],
            ),
            "description": "what the documents show, by subject",
        },
        "changes": {"type": "array", "items": {"type": "string"},
                    "description": "what the new documents confirm, contradict, answer or add to "
                                   "what was already known, at most four; empty when nothing was known before"},
        "story_ideas": {"type": "array", "items": {"type": "string"},
                        "description": "a possible story and what would have to be confirmed, at "
                                       "most two; usually empty"},
        "not_shown": {"type": "array", "items": {"type": "string"},
                      "description": "what the documents leave unanswered that matters, at most three"},
        "next_steps": {"type": "array", "items": {"type": "string"},
                       "description": "what to do next and what it would settle, at most three"},
    },
    ["headline", "account", "changes", "story_ideas", "not_shown", "next_steps"],
)

# The story so far (D519): where the whole investigation stands. Code links and checks the
# citations; the headings are kept so the next version can keep them.
STORY = _obj(
    {"headline": {"type": "string"},
     "summary": {"type": "string", "description": "two to four sentences, with citations"},
     "matters": {"type": "array", "description": "one to four parts, most important first",
                 "items": _obj({"heading": {"type": "string"}, "text": {"type": "string"}}, ["heading", "text"])},
     "disputed": {"type": "array", "items": {"type": "string"}, "description": "at most five"},
     "missing": {"type": "array", "items": {"type": "string"}, "description": "at most five"},
     "story_ideas": {"type": "array", "items": {"type": "string"}, "description": "at most three; usually empty"}},
    ["headline", "summary", "matters", "disputed", "missing", "story_ideas"],
)

# One group of a batch too large to brief in one call (D518): notes for the briefing to be
# written from, with the facts' citations.
BRIEFING_GROUP = _obj(
    {"notes": {"type": "array", "items": {"type": "string"},
               "description": "what this group of documents shows, most important first, at most 15"}},
    ["notes"],
)

# Whether passages found in the full text answer something the briefing says is missing (D518).
# Code checks that the passage is one the statement was shown and holds the answer's figures.
GAP_CHECK = _obj(
    {"answers": {"type": "array", "items": _obj(
        {"item": {"type": "integer"},
         "answered": {"type": "boolean"},
         "passage": {"type": "string", "description": "the passage's letter, or empty"},
         "answer": {"type": "string", "description": "what the passage shows, or empty"}},
        ["item", "answered", "passage", "answer"],
    )}},
    ["answers"],
)

# Semantic dedup of one date's colliding timeline events. The model returns `groups` — one
# cluster per surviving event, each `{keep, duplicates}` naming the index to keep and the
# indices of the pure restatements that fold into it. Python re-selects from the original
# objects (which already carry page/basis/source_sha256) and unions each group's entity tags
# onto the survivor (#237), rather than echoing full events back.
TIMELINE_DEDUP = _obj(
    {"groups": {"type": "array", "items": _obj(
        {"keep": {"type": "integer"},
         "duplicates": {"type": "array", "items": {"type": "integer"}}},
        ["keep", "duplicates"],
    )}},
    ["groups"],
)

# Cross-precision timeline reconciliation for one month (#239). The model matches each
# month-precision (YYYY-MM) event to the day-precision (YYYY-MM-DD) event it restates, if any:
# `matches` is `{coarse, precise}` index pairs. Python drops the matched coarse event and unions
# its entity tags onto the precise survivor; unmatched coarse events are left untouched. Only
# coarse→precise matches are expressible, so a precise event can never be dropped and two precise
# events can never collapse into each other.
TIMELINE_PRECISION_MATCH = _obj(
    {"matches": {"type": "array", "items": _obj(
        {"coarse": {"type": "integer"}, "precise": {"type": "integer"}},
        ["coarse", "precise"],
    )}},
    ["matches"],
)

# Document-request dedup (#416): exact-string matching at record time only converges identical
# wording, so paraphrased citations of the same real document stay as separate open requests.
# Same shape and code/model split as TIMELINE_DEDUP — the model groups by sameness, Python
# performs the merge — so it is the same schema.
REQUEST_DEDUP = TIMELINE_DEDUP

# Relationship labels (D291): for each numbered pair of entities, the groups of its numbered
# wordings that name the same relationship, and which member wording is the canonical label.
# Pairs and wordings are referred to by number only; code checks every group and records it
# (`relationships.apply`). A pair with nothing to group is left out.
RELATIONSHIP_LABELS = _obj(
    {"pairs": {"type": "array", "items": _obj(
        {"pair": {"type": "integer"},
         "groups": {"type": "array", "items": _obj(
             {"labels": {"type": "array", "items": {"type": "integer"}},
              "canonical": {"type": "integer"},
              "reason": {"type": "string"}},
             ["labels", "canonical", "reason"],
         )}},
        ["pair", "groups"],
    )}},
    ["pairs"],
)
