// TypeScript mirror of gui/API.md — the contract with `python -m watchdog.gui.server`.
// Keep the two in step: a shape changed in one is changed in the other.

export type EntityType = 'person' | 'organization' | 'public-body' | 'place' | 'asset' | 'proceeding'
export const ENTITY_TYPES: EntityType[] = ['person', 'organization', 'public-body', 'place', 'asset', 'proceeding']

// ── app ──────────────────────────────────────────────────────────────────────
export interface AppInfo {
  version: string
  python: string
  python_version: string
  platform: string
  watchdog_home: string
  config_file: string
  setup_complete: boolean
  projects_dir: string | null
  claude_code: { installed: boolean; logged_in: boolean }
  obsidian_installed: boolean
}

// ── projects ─────────────────────────────────────────────────────────────────
export interface ProjectStats {
  documents: number
  entities: number
  last_ingest: string | null
  incoming: number
  awaiting: number
  failed: number
  history_bytes: number | null // the version history's size on disk (D288)
}
export interface Project {
  slug: string
  name: string
  description: string | null
  path: string
  archived: boolean
  /** The sample investigation built for learning Watchdog (D303). */
  sample: boolean
  created: string | null
  health: string | null
  access: boolean // the user has allowed Watchdog to work in this folder
  stats: ProjectStats
}
/** Who holds a run lock (D293). A lock whose run died is cleared before status is reported, so
 * a holder here is a run in progress: on this computer, on another one (a synced folder), or
 * `unknown` for a lock written by an older Watchdog. */
export interface RunLock {
  where: 'here' | 'elsewhere' | 'unknown'
  host: string | null
  started_at: string | null
}
export interface RunLocks {
  chew: RunLock | null
  ingest: RunLock | null
}
export interface ProjectStatus {
  project: Project
  by_type: Record<string, number>
  documents_by_type: Record<string, number>
  locks: RunLocks
  /** One line when a run on this computer stopped before it finished; null otherwise. */
  stopped_run: string | null
  pending_finalization: { docs: number; entities: number } | null
  size_bytes: number
}
export interface DoctorIssue { kind: 'missing' | 'corrupt_registry' | 'damaged_records'; slug: string; name: string; path: string; problem: string; suggestion: string }

// ── vault ────────────────────────────────────────────────────────────────────
export interface DocumentRow {
  sha: string
  filename: string
  title: string | null
  document_type: string | null
  date_of_document: string | null
  page_count: number | null
  record_skill: string | null
  ingested_at: string | null
  /** The earlier document this one closely matches; null once the reporter called them different
   * documents in Review (D328). */
  near_duplicate_of: string | null
  /** "copies" once the reporter confirmed the match in Review (D328), else null. */
  duplicate_verdict?: 'copies' | null
  /** The earliest document this one is a near copy of, which stands for it in Documents (D496). */
  copy_of?: string | null
  /** The reporter keeps it as background: Review sets aside what rests on such documents alone (D488). */
  background?: boolean
  note: string | null
  original: string | null
  fulltext: string | null
  ext: string
  entity_count: number
  source: string | null
  obtained: string | null
  summary: string | null
  /** "audio" or "video" for a recording, else null (D273). */
  media_kind?: 'audio' | 'video' | null
  duration_seconds?: number | null
  /** Set when the extraction kept implausibly few facts for the document's length (D367);
   * `retry` is whether Retry extraction can send its text again. */
  thin_extraction?: ThinExtraction | null
  /** Set when some pages' converted text is codes or symbols rather than words (D392). */
  unreadable_text?: UnreadableText | null
}

export interface UnreadableText {
  pages: number[]
  /** How many pages the document's text has; null when not recorded. */
  page_count: number | null
}

export interface ThinExtraction {
  facts: number | null
  words: number | null
  expected_min: number | null
  /** The answer ended early, a fact carrying a placeholder in place of a quote (D376). */
  ended_early: boolean
  retry: boolean
}

export interface EntityRef { id: string; name: string; type: EntityType | string }

export interface EntityRow {
  id: string
  name: string
  type: EntityType | string
  aliases: string[]
  doc_count: number
  role_count: number
  contradiction_count: number
  first_seen: string | null
  last_updated: string | null
  note: string | null
  has_summary: boolean
  summary: string | null
}

export interface Summary {
  name: string
  path: string
  /** `title` is the briefing's headline, null for one written before briefings had one (D485). */
  briefing: { path: string; name: string; date: string | null; title: string | null } | null
  /** The story so far (`story.md`, D519): `behind` documents were added since it was written, and `updated` names its
   * parts that draw on the latest documents. Null until there is one; `story_offer` says whether to offer writing it. */
  story: { title: string; at: string | null; documents: number; behind: number; updated: string[] } | null
  story_offer: boolean
  headline: string | null
  contradictions: number
  /** Inferred relationships to verify (D399): the only leads that need judgement. */
  leads: number
  /** Entities named but never profiled or mentioned often but unconnected: tidy-up (D399). */
  gaps: number
  near_duplicates: number
  possible_same: number
  alerts: number
  /** Open document requests (tidy-up, D328). */
  requests: number
  incoming: number
  awaiting_dig: number
  awaiting_bark: number
  pending_finalize: boolean
  failed: number
  research_urls: number
  context_unseeded: boolean
  /** No context.md yet, or an empty one (D342). */
  context_missing: boolean
  has_work: boolean
  totals: { documents: number; entities: number; pages: number; events: number }
  recent_documents: DocumentRow[]
  top_entities: EntityRow[]
  verification: VerificationSummary
  /** Entities removed from the investigation that still have a record (D326). */
  hidden_entities?: number
  /** Items that need the reporter's judgement: contradictions, leads (inferred relationships), alerts, disputed facts (D327). */
  judgement: number
  /** Tidy-up: possible duplicate documents, possible same entities, document requests and gaps in the record (D327, D328, D399). */
  tidy_up: number
  /** What was set aside: what each side says, likely typos, repeats, documents already held (D492). */
  set_aside: number
  /** The reporter's list (D492). Until Review has been sorted (`judged`), Start here is shown instead. */
  worth: WorthList
  /** The short ranked slice to start with (D327). */
  start_here: StartHereItem[]
  /** What the latest briefing's batch added to Review, or null when it has no record. */
  batch: { briefing: string; at: string | null; added: Record<ReviewKind, number> } | null
  /** Open items a batch added since Review was last opened; null when it never was. */
  since_review: { since: string; added: Record<ReviewKind, number> } | null
  /** The Overview's one line on what is new (D328): since the last visit to Review once there has
   * been one, otherwise what the latest batch added; null when there is nothing to say. */
  summary_line: { kind: 'since' | 'batch'; at: string | null; added: Record<ReviewKind, number> } | null
}

/** One Start here item (D327). A watchlist term's alerts are one item (D328): `term`, the
 * `documents` it was found in, and every hit's id in `rids`. */
export interface StartHereItem { rid: string; rids: string[]; kind: ReviewKind; title: string; note: string | null; reason: string; term?: string | null; documents?: string[] }

/** Worth your time (D492): the open items that could change what the reporter believes or does next.
 * `title` and `reason` are the model's, or the item's own title when the reporter added it. */
export interface WorthItem { rid: string; rids: string[]; kind: 'contradictions' | 'leads' | 'requests' | 'notes'; title: string; reason: string; note: string | null; name: string | null; sha: string | null; detail: string[]; by: 'model' | 'reporter' | null; new: boolean }
export interface WorthList { judged: boolean; items: WorthItem[] }
/** Why an item was set aside under Housekeeping (D492). */
export type SetAside = 'sides' | 'slip' | 'repeat' | 'have'

// The verification ledger (D271): a reporter's own check of a fact.
export type VerifyStatus = 'verified' | 'disputed' | 'unverifiable'
export interface FactMark { status: VerifyStatus; note: string | null; by: string | null; at: string | null }
export interface VerificationSummary {
  facts: number; verified: number; disputed: number; unverifiable: number; unmarked: number
  unlocated: number; orphaned: number; read_only?: boolean
}
export type PassageMethod = 'quote' | 'matched' | 'unlocated'
export interface LedgerFact {
  id: string; fact: string; page: number | null; basis: 'stated' | 'inferred' | string; figures_unverified: string[]
  sha: string; filename: string; title: string
  /** From a document kept as background (D488): never offered under Worth checking. */
  background?: boolean
  passage_method: PassageMethod | null; passage_page: number | null; mark: FactMark | null
}
export interface OrphanMark extends FactMark { id: string; fact: string; page: number | null; sha256: string | null; filename: string | null }

export interface Fact {
  id: string
  fact: string
  page: number | null
  basis: 'stated' | 'inferred' | string
  date: string | null
  quote: string | null
  entities: EntityRef[]
  figure_note: string | null
  quote_note?: string | null
  added_by: string | null
  passage: string | null                 // the supporting text: the resolved quote or the closest passage code found (D270)
  passage_page: number | null
  passage_method: PassageMethod | null   // null: the document predates passages
  passage_score: number | null
  mark: FactMark | null
}

/** A recording's time map (D273): page n is the block from `start` to `end` seconds. */
export interface MediaInfo {
  kind: 'audio' | 'video'
  duration_seconds: number | null
  page_seconds: number | null
  pages: { page: number; start: number; end: number }[]
  language: string | null
  model: string | null
}

export interface DocumentDetail extends DocumentRow {
  frontmatter: Record<string, unknown>
  body: string
  facts: Fact[]
  /** `summary` with each sentence linked to the document's facts it restates (D516). */
  summary_md: string | null
  /** Leads and open questions the model noted while reading it (D517), one a line; [] for none. */
  reading_notes: string[]
  entities: (EntityRef & { role: string | null })[]
  pages: { page: number; text: string }[]
  file_metadata: Record<string, unknown>
  sidecar: Record<string, unknown> | null
  metadata: Record<string, unknown> | null
  extract_model: string | null
  extract_effort: string | null
  record_skill_hash: string | null
  duplicates: { sha: string; filename: string; note: string | null }[]
  /** Audio and video only (D273). */
  media: MediaInfo | null
  /** The language its pages were read in (D383); null for a document read before it was recorded. */
  language: DocumentLanguage | null
  /** Pages that gave no text (blank, a picture, or missed), and scanned pages the OCR engine was
   * unsure of (D474). Empty for a document read before they were recorded. */
  pages_without_text: number[]
  ocr_unsure_pages: number[]
  /** Pages with saved positions of OCR'd text, fetched with `vault.textPositions` (D289). */
  positions_pages: number[]
}

/** One page's OCR'd lines (D289): `[left, top, right, bottom, text]` in the page's own units
 * (PDF points, or pixels for an image), origin at the top left of a `width` x `height` page. */
export interface PagePositions {
  width: number
  height: number
  lines: [number, number, number, number, string][]
}

export interface TextPositions {
  unit: 'line' | null
  engine: string | null
  pages: number[]
  boxes: Record<string, PagePositions>
}

export interface TimelineEvent {
  date: string
  precision: 'day' | 'month' | 'year' | null
  /** A range's end (D330); the event is filed under its start `date`. */
  end?: string | null
  end_precision?: 'day' | 'month' | 'year' | null
  /** The date as the document printed it, when code or the model rewrote it (D329, D330). */
  date_text?: string | null
  /** The model, not the document's own wording, settled this date (D330). */
  date_inferred?: boolean
  text: string
  entities: EntityRef[]
  sha: string | null
  filename: string | null
  page: number | null
  note: string | null
  disputed: boolean                    // the reporter disputes the fact behind it (D285)
  document_type?: string | null
  /** What else to know about the fact behind it: inferred, or a figure not confirmed (D516). */
  warnings?: string[]
  /** `vault.timeline` only: why it is one of the Timeline's key events, or null (D489, D497). */
  key?: 'verified' | 'watchlist' | 'cited' | 'main' | null
}

/** One document's wording of a relationship, with where each document states it (D291). */
export interface RelationshipWording {
  text: string
  sources: { sha: string | null; page: number | null }[]
}

/** One relationship of an entity with one counterpart (D291): `role` is the canonical label when
 * the documents' wordings were grouped (`group` is then the grouping's id), else the wording most
 * of its documents use; `wordings` are the documents' own words. */
export interface Relationship {
  role: string
  target_id: string
  target_name: string | null
  target_type: string | null
  direction: 'out' | 'in'
  docs: string[]
  group: string | null
  wordings: RelationshipWording[]
  sources: { sha: string | null; page: number | null; wording: string }[]
  /** The model matched the relationship's target to a record (D332); `target_texts` are the ids
   * the documents gave it. */
  target_inferred: boolean
  target_texts: string[]
}

/** One relationship on a graph edge, in its own direction (D291). */
export interface GraphRelationship {
  from: string
  to: string
  label: string
  group: string | null
  docs: string[]
  basis: 'stated' | 'inferred'
  date_ranges: string[]
  target_inferred: boolean
  target_texts: string[]
  wordings: RelationshipWording[]
}

/** One edge per pair of entities (D291): `labels` lists every distinct relationship between
 * them, `role` joins them, `docs` are the documents stating any of them, `directed` is true when
 * every relationship runs source → target. */
export interface GraphEdge {
  source: string
  target: string
  role: string
  labels: string[]
  docs: string[]
  directed: boolean
  relationships: GraphRelationship[]
}

/** One of an entity's facts (D280): a document fact tagged to the entity, with its source. */
export interface EntityFact extends Fact {
  sha: string
  title: string | null
  document_type?: string | null
  doc_date: string | null
  note: string | null
  /** The fact reached this entity through a tag an AI model matched (D333). */
  link_inferred?: boolean
}

/** The AI-written summary of an entity, kept in the registry (D280). */
export interface EntitySynthesis {
  summary: string
  analysis: string | null
  by: 'model' | 'session' | string | null
  model: string | null
  made_at: string | null
  facts_total: number | null
  facts_shown: number | null
  stale: 'merge' | 'undo' | string | null
  stale_notice: string | null          // the out-of-date warning the note shows (D285, D520)
  /** The summary and analysis with their citations rendered as fact links (D283). */
  summary_md?: string
  analysis_md?: string | null
  citations?: CitationCounts
}

/** How a text's fact citations resolved (D283). */
export interface CitationCounts {
  cited: number
  linked: number
  unknown: number
  missing: number
  disputed: number
}

/** The fact a citation link names. */
export interface CitedFact {
  id: string
  sha: string
  fact: string
  page: number | null
  title: string | null
  note: string | null
  date: string | null
  basis: string | null
  document_type?: string | null
  /** Figures or a quotation Watchdog could not confirm on the page, in words (D516). */
  warnings?: string[]
  mark: VerifyStatus | null
  passage: string | null
  passage_page: number | null
}

export interface CitationStatus {
  target: string
  block: string
  status: 'found' | 'not_found'
  fact: CitedFact | null
  disputed?: boolean
  label?: string | null
}

/** What `vault.checkRecords` found (watchdog/health.py): one entry per kind of damage. */
export interface RecordsReport {
  checked: { documents: number; entities: number; saved_pages: number }
  problems: { kind: string; title: string; count: number; fix: string; examples: string[] }[]
}

export interface CitationReport {
  checked: number
  citations: number
  found: number
  not_found: number
  disputed: number
  unresolved_short: number
  pages: { path: string; items: CitationStatus[]; citations: number; found: number; not_found: number; disputed: number; unresolved_short: number }[]
}

export interface EntityDetail extends EntityRow {
  frontmatter: Record<string, unknown>
  body: string
  sections: {
    summary: string | null
    analysis: string | null
    contradictions: string | null
    timeline: string | null
    relationships: string | null
    notes: string | null
  }
  documents: DocumentRow[]
  relationships: Relationship[]
  contradictions: { rid: string; summary: string; text: string; resolved: boolean }[]
  timeline: TimelineEvent[]
  facts: EntityFact[]                  // every fact tagged to the entity, in date order (D280)
  synthesis: EntitySynthesis | null
  /** Removed from the investigation (D326): hidden from the views until brought back. */
  hidden?: { at: string | null; by: string | null } | null
}

/** An entity removed from the investigation (D326), as the Removed list shows it. */
export interface HiddenEntity { id: string; name: string; type: EntityType | string; at: string | null; by: string | null; exists: boolean; doc_count: number }

export interface GraphData {
  nodes: { id: string; name: string; type: string; doc_count: number }[]
  edges: GraphEdge[] // docs: document sha256s
  documents: Record<string, { title: string; note: string | null }>
}

export type NoteKind = 'entity' | 'document' | 'briefing' | 'query' | 'wiki' | 'other'
export interface Note {
  path: string
  exists: boolean
  frontmatter: Record<string, unknown>
  body: string
  title: string | null
  kind: NoteKind
}

export type LinkKind = 'document' | 'entity' | 'briefing' | 'query' | 'wiki' | 'note' | 'original' | 'fulltext' | 'missing'
export interface ResolvedLink { path: string | null; kind: LinkKind; sha: string | null; page: number | null }

/** A document's details: the fields of its `.yml` sidecar a reporter sets (D381). `''` removes one. */
export type DetailKey = 'source' | 'obtained' | 'notes' | 'skill' | 'language'
export type DetailValues = Partial<Record<DetailKey, string>>
export interface DocDetails {
  values: Record<DetailKey, string>
  stage: 'waiting' | 'queued' | 'staged' | 'added'
  /** A new record skill means extracting again, which is billed. */
  skill_costs: boolean
  /** The document's text is kept, so it can be extracted again (D367). */
  reextract: boolean
}

export interface PipelineState {
  incoming: { name: string; path: string; size: number; modified: string; sidecar: boolean }[]
  chew_failed: { name: string; path: string; size: number; reason: string | null }[]
  skipped: { name: string; path: string; size: number; reason: string | null }[]
  queued: { sha: string; filename: string; page_count: number | null; est_tokens: number | null; staged: boolean; reason?: string | null }[]
  failed: { sha: string; filename: string; reason: string | null }[]
  pending_finalization: { docs: number; entities: number } | null
  locks: RunLocks
  stopped_run: string | null
  research_urls: number
  batch_pending: Record<string, unknown> | null
}

export interface BriefingRow {
  path: string
  name: string
  kind: 'briefing' | 'leads' | 'alerts' | 'research'
  date: string | null
  title: string | null
}

export interface DocumentRequest {
  rid: string
  type: string | null
  what: string
  why: string | null
  likely_source: string | null
  cited_in: { sha: string; filename: string; note: string | null }[]
  added: string | null
  /** How many documents cite it, and the key of its likely source's group (D328). */
  cite_count: number
  source_key: string
  /** Set aside because the investigation seems to hold it, and as which documents (D492). */
  set_aside: SetAside | null
  held: { sha: string; title: string }[]
}

/** Requests grouped by the holder their likely source names (D328); `key` is "" for no source. */
/** A source group of open requests (D328). `grouped_by: "model"` when an AI model joined several
 * wordings of one place under `label` (D334); `wordings` are the requests' own. */
export interface RequestGroup {
  key: string
  label: string
  count: number
  documents: number
  grouped_by?: 'model' | null
  wordings?: string[]
}

// ── ingest ───────────────────────────────────────────────────────────────────
export type Effort = 'low' | 'medium' | 'high' | 'xhigh' | 'max'
export interface RunOptions {
  extractor_model?: string
  classifier_model?: string
  finalizer_model?: string
  finalizer_writing_model?: string
  finalizer_housekeeping_model?: string
  extractor_effort?: Effort
  classifier_effort?: Effort
  finalizer_effort?: Effort
  concurrency?: number
  classify_pages?: number
  skill?: string
  limit?: number
  verify?: boolean | null
  force?: boolean
  wait?: boolean
  skip_briefing?: boolean
  chew_workers?: number
  chunk_workers?: number
  /** Retry extraction (D367): re-extract only these documents, by sha, though already added. */
  reextract?: string[]
}

export interface Preflight {
  documents_to_send: number
  incoming: number
  queued: number
  staged: number
  failed: number
  /** Documents a submitted batch holds (D447): a run collects them and sends none again. */
  in_batch?: number
  pending_finalization: { docs: number; entities: number } | null
  auth: { mode: 'subscription' | 'api-key' | 'none' | null; ok: boolean; reason: string | null }
  models: { stage: string; backend: string | null; model: string; effort: string | null; label: string }[]
  auto_approve: { enabled: boolean; approve: boolean; blocker: string | null }
  warning_text: string
  /** False when every stage runs on a model server on this computer: no acknowledgement (D306). */
  ack_required: boolean
  /** The plain line shown instead of the acknowledgement when `ack_required` is false. */
  ack_note: string | null
  /** In the sample investigation (D307): queued files it has no prepared answer for, which a
   * run refuses, and the refusal's wording. Null in any other investigation. */
  sample: { unprepared: string[]; refusal: string } | null
  /** Which labelled key pays for each provider the run uses (#690, D290). */
  billing?: Billing[]
  /** The investigation's spending limit (D324), or null when it has none. `warning` is set once
   * it is reached: the run would stop before sending anything. Never a reason to skip the pause. */
  spending_limit?: (SpendingStatus & { warning: string | null }) | null
  /** Documents about to be sent that are partly in another language (D383): their scanned pages
   * in that language can be read again in it, on this computer, before anything is sent. */
  language_questions?: LanguageQuestion[]
}

/** A document partly in another language (D383): 1-indexed scanned pages by language code, and
 * each language's name. */
export interface LanguageQuestion { sha: string; filename: string; pages: Record<string, number[]>; names: Record<string, string> }

/** The language a document's pages were read in (D383), from pre-processing. */
export interface DocumentLanguage {
  /** ISO 639-1 code; null when no page had enough text to judge. */
  code: string | null
  source: 'detected' | 'sidecar' | 'undetermined'
  mixed: boolean
  /** 1-indexed page numbers by language. */
  pages: Record<string, number[]>
  /** Scanned pages read again in their language, by language. */
  reread?: Record<string, number[]>
  /** A mixed document's other-language scanned pages, not (yet) read again. */
  ask?: Record<string, number[]>
  /** Why some pages could not be read in their language. */
  notes?: string[]
}

/** An investigation's spending limit and the processing spend recorded since its last reset
 * (D324). Recorded cost only: Claude subscription calls, Ask Claude don't count. */
export interface SpendingStatus {
  limit_usd: number | null
  reset_at: string | null
  spent_usd: number
  remaining_usd: number | null
  reached: boolean
}

/** `spend.limit`: the status, how Claude is billed here (on the subscription the limit doesn't
 * apply), and whether this is the sample investigation. */
export interface SpendingLimitInfo extends SpendingStatus { claude_mode: string | null; sample: boolean }

/** One provider's paying key for a run: its label, never the key (D290). `missing` means the
 *  investigation chose a key this computer doesn't have, and the run will stop before any call. */
export interface Billing {
  provider: string
  provider_label: string
  label: string | null
  source: 'env' | 'chosen' | 'default' | 'none'
  missing: boolean
  message: string | null
  several: boolean
}

/** A stored key, masked (`auth.status` key_sets). `users`: investigations here that chose it. */
export interface LabelledKey {
  id: string; label: string; masked: string; default: boolean; users?: string[]; encrypted?: boolean; locked?: boolean
  /** The key's own spending limit (D347): `usd` null for none; `spent` since `since`. */
  limit?: { usd: number | null; since: string | null; spent: number; reached: boolean }
}

/** Where this computer's keys are kept (D295). `store`: `encrypted` with the operating system's
 * secure storage (`backend`: keychain, dpapi, gnome_libsecret, kwallet…), `plaintext` in a file only
 * the user's account can read (`reason`: no secure storage, or Linux's `basic_text`), or `unknown`
 * when the backend runs without the app. `locked` counts stored keys that could not be decrypted. */
export interface KeyStorage {
  store: 'encrypted' | 'plaintext' | 'unknown'
  backend: string | null
  reason: 'unavailable' | 'basic_text' | null
  encrypted: number
  plaintext: number
  locked: number
}

/** `auth.investigationKeys`: per provider, this computer's keys and the investigation's choice. */
export interface InvestigationKeys {
  claude_mode: string | null
  providers: {
    provider: string
    provider_label: string
    keys: LabelledKey[]
    chosen: { id: string | null; label: string | null } | null
    resolved_label: string | null
    source: Billing['source']
    missing: boolean
    message: string | null
    env: boolean
    used: boolean
  }[]
}

export interface Estimate {
  text: string
  estimate: Record<string, unknown> | null
  all_models: { label: string; provider: string; cost_usd: number; note: string | null }[] | null
  /** Set when the estimate's upper end would pass what is left under the spending limit (D324). */
  spending_warning?: string | null
  /** How long extracting and writing up may take, in seconds, from this computer's earlier runs
   * with the same model (issue 842); null when none has been timed. Also a line of `text`. */
  time?: { low_s: number; high_s: number; span: string; runs: number; source: string } | null
}

/** `contradictions.estimate`: what a contradiction re-check would send and cost (D287). */
/** What a call the reporter asks for would send and cost, shown before it starts. */
export interface ModelCallEstimate {
  est_tokens: number
  real_tokens: number | null
  cost_low: number | null
  cost_high: number | null
  subscription: boolean
  price_multiplier: number
  model: { model: string; backend: string | null; effort: string | null; label: string; name: string }
  auth: { mode: string | null; ok: boolean; reason: string | null }
  /** The sample investigation answers from prepared answers: no model, no cost (D307). */
  sample?: boolean
  billing?: Billing[]
  busy: boolean
  engine_ready: boolean
}

export interface RecheckEstimate extends ModelCallEstimate {
  scope: 'entities' | 'all'
  entities: { id: string; name: string; facts: number; documents: number; calls: number }[]
  skipped: { id: string; name: string; reason: 'too_few_facts' | 'too_large' | 'not_found'; facts?: number; calls?: number }[]
  calls: number
  facts: number
  max_entity_calls: number
}

/** One pending step of "Bring this investigation up to date" (D336). */
export interface MigrationStep { id: string; title: string; description: string; calls_model: boolean }
/** `migrations.status`: the pending steps and whether the Overview's one-time banner is due. */
export interface MigrationStatus { pending: MigrationStep[]; banner: boolean; applied: number; busy?: boolean }
/** `migrations.estimate`: each pending step's work and cost, and the totals, before it starts. */
export interface MigrationEstimate {
  steps: (MigrationStep & { items: number; calls: number; est_tokens: number; detail: string; cost_low: number | null; cost_high: number | null; model: string | null; subscription?: boolean })[]
  calls: number
  est_tokens: number
  cost_low: number | null
  cost_high: number | null
  subscription: boolean
  auth: { mode: string | null; ok: boolean; reason: string | null }
  billing?: Billing[]
  busy: boolean
  engine_ready: boolean
}

// ── jobs ─────────────────────────────────────────────────────────────────────
export type JobState = 'running' | 'done' | 'failed' | 'cancelled'
export interface DocProgress { filename: string; state: string; detail: string | null }
export interface ProgressState {
  stage: string | null
  done: number | null
  total: number | null
  current: string | null
  /** A transient detail beside the stage, such as which recording is being transcribed. */
  note?: string | null
  docs: Record<string, DocProgress>
  /** Post-processing's stages in order, once the run announces them (D413). */
  plan?: string[] | null
  /** The stages that have started, in order. */
  seen?: string[]
  /** The latest files pre-processing finished (at most 200): outcome and page count. */
  files?: ChewFile[]
  /** How many files pre-processing has finished in all. */
  file_count?: number
  /** Reading's own count: a run that extracts while it still reads (D431) has both under way,
   * and its `stage` stays extraction's. `active` is false once reading has ended. */
  reading?: { done: number; total: number | null; active: boolean } | null
  /** Waiting for a slot this computer's investigations share: another investigation's
   * pre-processing (D420) or its extraction on the same Claude subscription (D421), `vault`
   * naming it when known. Null once the work starts. */
  waiting?: { reason: 'pre-processing' | 'subscription'; vault: string | null } | null
  /** When the current stage began, in seconds since 1970 by this computer's clock (issue 842). */
  stage_since?: number | null
}
/** The two folders in `incoming/` for files that were not queued: `failed` could not be read,
 * `skipped` are exact duplicates and files with no text. */
export type SetAsideFolder = 'failed' | 'skipped'
/** One file a `chew` job set aside, in its result's `set_aside` (D450). Not `failed` and no
 * `reason`: it had no readable text. */
export interface SetAsideFile {
  name: string
  reason: string | null
  failed: boolean
}
export interface ChewFile {
  name: string
  outcome: 'ok' | 'skipped' | 'failed' | 'duplicate'
  pages: number | null
}
export interface Job<O extends OpName = OpName> {
  id: string
  label: string
  kind: string
  vault: string | null
  /** The operation the worker runs (D298), and its checked parameters. */
  op: O
  params: OpParams[O]
  /** The operation's return value, once it has finished; null until then or when it failed. */
  result: unknown
  state: JobState
  exit_code: number | null
  started: string
  finished: string | null
  progress: ProgressState
}
export interface LogLine { t: string; stream: 'out' | 'err'; text: string }
/** A quick operation run to completion: its exit code, its return value, what it printed and,
 * when it failed, the reason it gave. */
export interface ActionResult<R = unknown> { code: number; result: R | null; log: string; error: string | null }

// ── operations (D298) ───────────────────────────────────────────────────────
// Every change the app makes is one of these, run in a worker process. The backend checks the
// parameters against the operation's own schema (`jobs.ops`); a shared run option an operation
// doesn't take is dropped, anything else unknown is refused.
type IngestModels = Pick<RunOptions, 'extractor_model' | 'classifier_model' | 'extractor_effort' | 'classifier_effort' | 'concurrency' | 'classify_pages' | 'skill' | 'verify' | 'wait'>
type FinalizerModels = Pick<RunOptions, 'finalizer_model' | 'finalizer_writing_model' | 'finalizer_housekeeping_model' | 'finalizer_effort' | 'skip_briefing'>
type NoParams = Record<string, never>
export interface OpParams {
  add: RunOptions & { paths?: string[]; retry?: boolean; skip_warning?: boolean; overlap?: boolean }
  chew: { paths?: string[]; chew_workers?: number; chunk_workers?: number; waiting?: boolean }
  'reread-language': { shas: string[] }
  dig: IngestModels & { skip_warning?: boolean; limit?: number; force?: boolean }
  bark: FinalizerModels
  requeue: NoParams
  'unreadable-retry': NoParams
  reindex: NoParams
  export: { format?: 'csv' | 'cypher'; output?: string | null }
  'troubleshooting-copy': { output: string; originals?: boolean }
  'reasoning-export': { output: string; run: string }
  'reasoning-clear': NoParams
  'diagnostics-report': { output: string }
  'merge-entities': { keep: string; merge: string }
  'merge-entity-pairs': { keep: string[]; merge: string[] }
  'merge-entity-group': { keep: string; merge: string[] }
  'undo-merge': { id: string }
  'set-details': { values: DetailValues; sha?: string; path?: string }
  'mark-background': { shas: string[]; background: boolean }
  'hide-entities': { ids: string[] }
  'unhide-entities': { ids: string[] }
  'add-contradiction': { entity: string; label: string; a: string; a_doc: string; a_page?: number; b: string; b_doc: string; b_page?: number }
  'recheck-contradictions': { ids?: string[]; all?: boolean }
  'write-story': Record<string, never>
  'write-summary': { id: string }
  migrate: NoParams
  'rebuild-timeline': NoParams
  'rebuild-notes': NoParams
  'repair-records': NoParams
  'lead-sweep': NoParams
  'watchlist-check': NoParams
  'refresh-claude-setup': NoParams
  'research-fetch': { file?: string }
  'fetch-links': { targets: string[] }
  'download-model': { model: string }
  'projects-new': { name: string; description?: string; dir?: string }
  'projects-register': { path: string; name: string }
  'projects-rename': { slug: string; name: string }
  'projects-describe': { slug: string; description?: string }
  'projects-move': { slug: string; path: string }
  'projects-delete': { slug: string; purge?: boolean }
  'forget-leftovers': { folders: string[] }
  'projects-archive': { slug: string; archived?: boolean }
  'sample-create': { dir?: string; rebuild?: boolean }
}
export type OpName = keyof OpParams
/** One run whose model reasoning was saved (D368). */
export interface ReasoningRun {
  run_id: string
  calls: number
  with_reasoning: number
  bytes: number
  started: string | null
  documents: string[]
}
export interface ReasoningRuns { enabled: boolean; folder: string; runs: ReasoningRun[] }
/** What a copy for troubleshooting would hold, before compression (D323). */
export interface TroubleshootingSize { files: number; bytes: number; originals_files: number; originals_bytes: number }
export interface OpParamSpec { type: 'str' | 'int' | 'bool' | 'float' | 'list[str]' | 'dict[str, str]'; required: boolean; default: unknown; nullable: boolean }
export interface OpSpec { params: Record<string, OpParamSpec>; vault: boolean; engine: 'add' | 'index' | null; kind: 'job' | 'action' }

// ── the sample investigation and its tour (D303) ─────────────────────────────
/** Where the sample is, or would be built: `slug` is set when it is listed. */
export interface SampleStatus { slug: string | null; path: string; listed: boolean; exists: boolean; archived: boolean }
/** What each tour step opens in the sample (`sample.tour`). */
/** A question with a prepared Ask Claude conversation in the sample (D309). */
export interface SampleQuestion {
  id: string
  question: string
  blurb: string
  /** Stops at a permission card before changing the sample. */
  writes: boolean
}
/** One event of a prepared conversation: a chat event's name and payload, and the delay before it. */
export interface SamplePlayback {
  after_ms: number
  event: 'chat.message' | 'chat.delta' | 'chat.status' | 'chat.permission'
  data: { session: string } & Record<string, unknown>
}

export interface TourTargets {
  sample: true
  briefings: number
  scanned: { sha: string; filename: string; title: string | null; page: number; find: string }
  entity: { id: string; name: string; fact: string }
  contradiction: { rid: string; title: string }
  duplicate: { rid: string; title: string }
  lead: { rid: string; title: string }
  search: string
  incoming: string[]
  runs: number
}

// ── search ───────────────────────────────────────────────────────────────────
export interface SearchPassage { filename: string; page: number | null; text: string; score: number; sha?: string | null; note?: string | null; original?: string | null }
export interface SearchNote { note_path: string; preview: string; score: number }
export interface SearchExact { kind: string; title: string | null; path: string | null; page: number | null; text: string; sha?: string | null; note?: string | null; original?: string | null }
export interface SearchResult {
  query: string
  index_empty: boolean
  exact_error: string | null
  semantic_error?: string | null
  /** The engine's background setup has not finished, so only exact matches were searched (D272). */
  semantic_pending?: boolean
  exact: SearchExact[]
  passages: SearchPassage[]
  notes: SearchNote[]
}
export interface BatchResult {
  terms: { term: string; checked: boolean; hits: { vault_name?: string; kind: string; title: string | null; note: string | null; page: number | null; text: string; similar?: string }[] }[]
}
export interface EverywhereResult {
  vaults: { slug: string; name: string; path: string; entity_hits: { id: string; name: string; type: string; note: string | null; /** Only a similar name (D490): the spelling it resembles. */ similar?: string }[]; exact: SearchExact[] }[]
  skipped: { slug: string; reason: string }[]
}
/** The passages closest in meaning in each investigation (D490). `pending`: the search models are
 * still being installed, so nothing was searched. */
export interface EverywhereMeaning {
  pending: boolean
  vaults: { slug: string; name: string; passages: SearchPassage[] }[]
  skipped: { slug: string; reason: string }[]
}

// ── review ───────────────────────────────────────────────────────────────────
export type ReviewKind = 'contradictions' | 'leads' | 'alerts' | 'duplicates' | 'merges' | 'gaps'
export const REVIEW_KINDS: ReviewKind[] = ['contradictions', 'leads', 'alerts', 'duplicates', 'merges', 'gaps']
export interface ReviewItem { kind: ReviewKind; rid: string; title: string; detail: string[]; note: string | null; pair?: SamePair; term?: string; cited?: { sha: string; filename: string; note: string | null }[]; entity?: string | null; related?: string[]; doc_count?: number; new?: boolean; document?: string; set_aside?: SetAside | null
  /** A possible duplicate's earliest near copy, so a group of them is answered together (D496). */
  copy_of?: { sha: string; title: string } }

/** What `merge-entity-pairs` returns (D328): each pair merged, failed (with why) or already one. */
export interface MergePairRow { keep: string; merge: string; keep_name: string; merge_name: string; error?: string }
export interface MergePairsResult { merged: MergePairRow[]; failed: MergePairRow[]; skipped: MergePairRow[] }
/** What `merge-entity-group` returns (D402): `merge-entity-pairs`' result plus the records left out
 * because the reporter marked them Not the same as one in the group. */
export interface MergeGroupResult extends MergePairsResult { left_out: { id: string; name: string; not_same_as: string; not_same_as_name: string }[] }
/** Open possible-same pairs joining three or more records of one name (`review.sameNameGroups`, D402). */
export interface SameNameRecord { id: string; name: string; type: string; doc_count: number }
export interface SameNameGroup { key: string; name: string; type: string; size: number; keep: SameNameRecord; merge: SameNameRecord[]; left_out: (SameNameRecord & { not_same_as: SameNameRecord })[]; rids: string[] }

// Entity identity (D279): a "possible same" pair left for the reporter, and the merge log.
export type MergeTier = 'high' | 'medium' | 'low' | 'manual'
export interface SameFact { id: string; sha: string; fact: string; page: number | null; document: string; date: string | null; disputed?: boolean }
export interface SameSide { id: string; name: string; type: string; aliases: string[]; documents: string[]; facts: SameFact[]; roles: { relationship: string; target: string }[]; note: string | null; doc_count: number }
export interface MergeEvidence { surface?: string | null; identifier?: { scheme: string; value: string } | null; shared?: { relationship: string; target_id: string; target_name: string }[] }
export interface SamePair { tier: MergeTier; rule: string; model_declined: boolean; evidence: MergeEvidence; a: SameSide; b: SameSide }
export interface MergeLogEntry {
  id: string
  keep: { id: string; name: string; type: string; exists: boolean; note: string | null }
  merged: { id: string; name: string; type: string }
  tier: MergeTier
  decided_by: 'rule' | 'model' | 'reporter'
  rule: string | null
  reason: string
  model: string | null
  reporter: string | null
  same_name: boolean
  at: string | null
  first_at: string | null
  identifier: { scheme: string; value: string } | null
  shared: { relationship: string; target_id: string; target_name: string }[]
  documents: { sha: string; title: string }[]
  document_count: number
  facts: { id: string; fact: string; page: number | null; sha: string; title: string; disputed: boolean }[]
  /** Why this merge should be checked: it rested on a role ("the Plaintiff"), not a name (D481). */
  doubt: string | null
  undo_available: boolean
  undo_reason: string | null
  undone: { at: string; by: string; split_id: string } | null
}

// ── settings ─────────────────────────────────────────────────────────────────
export type SettingKind = 'bool' | 'int' | 'float' | 'choice' | 'model' | 'effort' | 'path' | 'text' | 'secret'
export interface SettingKey {
  key: string
  short: string
  help: string
  default: unknown
  current: unknown
  display: string
  kind: SettingKind
  choices: string[] | null
  is_set?: boolean
}
/** `hidden`: listed for completeness, shown elsewhere (each step's model is set on Models & keys, D347). */
export interface SettingsSchema { sections: { title: string; blurb: string; keys: SettingKey[]; hidden?: boolean }[] }
export interface ModelChoice {
  value: string
  label: string
  provider: string
  backend: string | null
  input_per_mtok: number | null
  output_per_mtok: number | null
  context_window: number | null
  efforts: string[]
  notes: string | null
}
export interface AuthStatus {
  /** Something the reader should know about the change just made, such as a key saved unchecked. */
  warning?: string | null
  claude: {
    mode: string
    logged_in: boolean
    reason: string | null
    // How Ask Claude and setting the context are billed (D318); `session_mode_own` when
    // they have their own choice rather than following processing.
    session_mode?: string | null
    session_mode_own?: boolean
    signed_in?: boolean
    session_reason?: string | null
    /** The stored Anthropic key Ask Claude pay with on an API key (D348). */
    session_key_id?: string | null
  }
  /** One row per step (D347): `config_key` is the setting its model picker writes, `set` whether
   * that setting is set (else `value` is the default it falls back to), `paid_with` what pays. */
  stages: { stage: string; config_key: string; value: string; set: boolean; provider: string; ready: boolean; billing: string | null; paid_with: string | null }[]
  keys: { provider: string; masked: string; in_use: string; source: 'stored' | 'env' }[]
  key_sets?: Record<string, LabelledKey[]>
  storage?: KeyStorage
  providers?: { provider: string; label: string; env: string; requires_key: boolean; base_url_setting: string | null; base_url: string | null; ready: boolean }[]
}
export interface SkillInfo { name: string; description: string; source: 'package' | 'user' }
export interface SetupCheck {
  deps: { label: string; ok: boolean; hint: string | null; required?: boolean }[]
  playwright: boolean
  gliner_model: boolean
  projects_dir: string | null
  config_exists: boolean
}

/** Which local models are on disk (`setup.models`). `reranker` is null when it is switched off. */
export interface SetupModels {
  docling: boolean
  gliner: boolean
  embedding: boolean
  reranker: boolean | null
  ocr: string | null
  claude_cli: string | null
  /** The configured transcription model is downloaded (D273). Downloaded on demand. */
  transcription?: boolean
  transcription_model?: string
  transcription_size_mb?: number
}

// ── usage ────────────────────────────────────────────────────────────────────
export interface UsageRunRow {
  ts: string
  file: string
  calls: number
  input_tokens: number
  output_tokens: number
  cost_usd: number
  backends: string
  subscription: boolean
  subscription_confirmed?: boolean | null
  extra_usage_calls?: number
  stages: Record<string, number> // stage → cost
  by_key?: KeyCost[]
  cache_read_tokens?: number
  cache_write_tokens?: number
  latency_s?: number
  /** `run` for a processing run; `ask` or `research` for an Ask Claude or Web research session (D296). */
  kind?: UsageKind
  title?: string | null
}
export type UsageKind = 'run' | 'ask' | 'research'
/** Cost per labelled key that paid (#690); `label` null for calls no stored key paid for. */
export interface KeyCost { label: string | null; cost_usd: number; calls: number }
export interface UsageRun {
  ts: string
  kind?: UsageKind
  title?: string | null
  stages: { stage: string; model: string; backend: string; calls: Record<string, unknown>[]; totals: Record<string, number>; wall_seconds: number | null }[]
  totals: Record<string, number>
  subscription_note: string | null
  /** Whether Claude Code confirmed every subscription call ran on the login (#872); null with none. */
  subscription_confirmed?: boolean | null
  /** Subscription calls stopped after extra usage began paying for them; each may have been charged. */
  extra_usage_calls?: number
  /** Those calls (up to 20, oldest first): stage, document, when the call ended (UTC ISO). */
  extra_usage?: { stage: string; filename: string | null; at: string | null }[]
  /** Subscription work in this investigation waits until the reporter acknowledges those calls (D408). */
  extra_usage_pending?: boolean
  /** Calls extra usage paid for because Settings allows it (D410), with the cost Claude Code reported. */
  extra_usage_charged?: { calls: number; cost_usd: number }
  by_key?: KeyCost[]
  peak_concurrency?: number | null
  batch_note?: string | null
  corpus?: { documents: number; pages: number } | null
  cost_per_page?: number | null
}

// ── research ─────────────────────────────────────────────────────────────────
export interface ResearchStatus {
  queued: {
    url: string; title: string | null; source_type: string | null; relevance: string | null
    /** Set once a download of it failed (D346). */
    failed: { error: string; attempts: number } | null
  }[]
  wayback_configured: boolean
}

// ── chat ─────────────────────────────────────────────────────────────────────
/** `research`: a conversation from the Web research screen of an earlier version (D509), which can
 *  be read and carried on in Ask Claude but not started. */
export type ChatMode = 'ask' | 'context' | 'research'
export interface ChatMessage {
  id: string
  role: 'user' | 'assistant' | 'tool' | 'system'
  text: string
  tool?: { name: string; input: unknown; result: string | null; is_error: boolean }
  ts: string
}
export interface ChatSessionRow { session: string; mode: ChatMode; title: string; started: string; updated: string; model: string | null }

// ── version history (D286) ───────────────────────────────────────────────────
export type HistoryCauseKind = 'run' | 'merge' | 'undo_merge' | 'mark' | 'rebuild' | 'notes' | 'edit' | 'review' | 'session' | 'restore' | 'repair' | 'cleared' | 'found'
export interface HistoryCause { kind: HistoryCauseKind; first?: boolean; incomplete?: boolean; [k: string]: unknown }
// `removed`: how many of this version's file changes were removed from the history (D288).
export interface HistoryVersion { version: number; at: string | null; cause: HistoryCause; label: string; files: number; removed: number }
export type RestoreKind = 'page' | 'notes' | 'none'
export interface FileHistory {
  path: string; tracked: boolean; restore: RestoreKind; exists: boolean; too_new: boolean
  // `latest`: the file's newest recorded version, which cannot be removed; `removed_before`: how
  // many of the file's versions just before this one were removed (D288).
  versions: (HistoryVersion & { deleted: boolean; current: boolean; latest: boolean; removed_before: number })[]
}
export interface DiffSegment { t: 'eq' | 'del' | 'ins'; s: string }
export interface DiffLine { op: ' ' | '-' | '+'; old: number | null; new: number | null; segments: DiffSegment[] }
export interface FileDiff {
  path: string
  before: { version: number | null; exists: boolean }
  after: { version: number | null; exists: boolean }
  removed_between: number // versions removed between the two compared, whose changes this diff includes (D288)
  hunks: { old_start: number; new_start: number; lines: DiffLine[] }[]
  added: number; removed: number; truncated: boolean; identical: boolean
}
export interface HistoryRemoval {
  removed: { path: string; version: number }[]
  kept_current: string[] // whole-version removal: files this version left as they are now, kept
  purged: number // stored contents deleted from disk
  shared: { path: string; version: number }[] // removed versions whose text another version still holds
  freed_bytes: number
  dry_run: boolean
}
export interface HistoryStats { versions: number; files: number; objects: number; bytes: number; since: string | null; too_new: boolean }

// ── the method table: name → [params, result] ────────────────────────────────
export interface Methods {
  'access.list': [Record<string, never>, { enforced: boolean; file: string; folders: { path: string; label: string; granted: string | null }[] }]
  'app.ping': [Record<string, never>, { ok: boolean }]
  'app.info': [Record<string, never>, AppInfo]

  'projects.list': [{ all?: boolean }, Project[]]
  'projects.get': [{ slug: string }, Project]
  'projects.forPath': [{ path: string }, Project | null]
  'projects.status': [{ slug: string }, ProjectStatus]
  'projects.log': [{ slug: string; lines?: number }, { lines: string[] }]
  'projects.doctor': [Record<string, never>, { issues: DoctorIssue[] }]
  /** Folders of investigations deleted earlier that conversations or job output are still kept for. */
  'projects.leftovers': [Record<string, never>, string[]]
  'sample.status': [{ dir?: string }, SampleStatus]
  'sample.tour': [{ vault: string }, TourTargets]
  'sample.questions': [{ vault: string }, SampleQuestion[]]
  'sample.conversation': [{ vault: string; id: string }, { session: string; events: SamplePlayback[]; waiting: string | null }]
  'sample.conversationAnswer': [{ vault: string; id: string; request_id: string; allow: boolean }, { events: SamplePlayback[] }]

  'vault.summary': [{ vault: string }, Summary]
  'vault.documents': [{ vault: string }, DocumentRow[]]
  'vault.document': [{ vault: string; sha: string }, DocumentDetail]
  'vault.textPositions': [{ vault: string; sha: string; pages?: number[] }, TextPositions]
  'vault.entities': [{ vault: string }, EntityRow[]]
  'vault.entity': [{ vault: string; id: string }, EntityDetail]
  'vault.hiddenEntities': [{ vault: string }, { items: HiddenEntity[] }]
  'vault.graph': [{ vault: string }, GraphData]
  'vault.relationshipSplit': [{ vault: string; group: string }, { group: string; status: string; by: string | null; at: string | null }]
  'vault.requestSourceSplit': [{ vault: string; group: string }, { group: string; status: string; by: string | null; at: string | null }]
  'vault.timeline': [{ vault: string }, { events: TimelineEvent[] }]
  'vault.note': [{ vault: string; path: string }, Note]
  'vault.saveNotes': [{ vault: string; path: string; text: string; bases?: string[] }, { ok: boolean }]
  'vault.resolveLink': [{ vault: string; target: string }, ResolvedLink]
  'vault.citations': [{ vault: string; links: string[] }, Record<string, CitationStatus>]
  'vault.checkCitations': [{ vault: string }, CitationReport]
  'vault.checkRecords': [{ vault: string }, RecordsReport]
  'vault.troubleshootingSize': [{ vault: string }, TroubleshootingSize]
  'vault.diagnosticsReport': [{ vault: string }, { text: string }]
  'vault.reasoningRuns': [{ vault: string }, ReasoningRuns]
  'vault.pipeline': [{ vault: string }, PipelineState]
  'vault.details': [{ vault: string; sha?: string; path?: string }, DocDetails]
  'vault.briefings': [{ vault: string }, BriefingRow[]]
  'vault.notes': [{ vault: string }, { path: string; kind: 'query' | 'request' | 'wiki'; title: string; modified: string; newer: number }[]]
  'vault.readFile': [{ vault: string; path: string }, { text: string; exists: boolean }]
  'vault.sessionPrimer': [{ vault: string }, { text: string; chars: number; budget: number }]
  'vault.currentState': [{ vault: string }, { text: string }]
  'vault.startBrief': [{ vault: string; question: string }, { ok: true }]
  'vault.briefForm': [{ vault: string }, { text: string }]
  'vault.writeFile': [{ vault: string; path: string; text: string; base?: string }, { ok: boolean }]
  'vault.requests': [{ vault: string; include_background?: boolean }, { open: DocumentRequest[]; groups: RequestGroup[]; resolved_count: number }]
  'vault.contextFiles': [{ vault: string }, { name: string; size: number; modified: string }[]]
  'vault.addContextFiles': [{ vault: string; paths: string[] }, { added: string[]; skipped: string[] }]

  'history.file': [{ vault: string; path: string }, FileHistory]
  'history.read': [{ vault: string; path: string; version: number }, { path: string; version: number; exists: boolean; text: string }]
  'history.diff': [{ vault: string; path: string; version: number; against?: 'previous' | 'current' }, FileDiff]
  'history.restore': [{ vault: string; path: string; version: number }, { path: string; part: RestoreKind; version: number | null }]
  'history.versions': [{ vault: string; limit?: number; before?: number }, { versions: (HistoryVersion & { changes: { path: string; deleted: boolean }[] })[]; total: number; more: boolean; too_new: boolean }]
  'history.stats': [{ vault: string }, HistoryStats]
  'history.remove': [{ vault: string; version: number; path?: string; older?: boolean; dry_run?: boolean }, HistoryRemoval]
  'history.clear': [{ vault: string }, { removed_versions: number; freed_bytes: number; versions: number; bytes: number }]

  'verify.mark': [{ vault: string; id: string; status: VerifyStatus | null; note?: string | null }, FactMark & { id: string }]
  'verify.facts': [{ vault: string }, { summary: VerificationSummary; facts: LedgerFact[]; orphaned: OrphanMark[]; reporter: string }]

  'ingest.preflight': [{ vault: string; options?: RunOptions }, Preflight]
  'ingest.configured': [{ options?: RunOptions }, {
    models: Partial<Record<'extractor_model' | 'classifier_model' | 'finalizer_model' | 'finalizer_writing_model' | 'finalizer_housekeeping_model', string | null>>
    efforts: Partial<Record<'extractor_effort' | 'classifier_effort' | 'finalizer_effort', Effort | 'default' | null>>
  }]
  'ingest.estimate': [{ vault: string; stage: 'dig' | 'bark'; all_models?: boolean; options?: RunOptions }, Estimate]

  'jobs.ops': [Record<string, never>, Record<OpName, OpSpec>]
  'jobs.start': [{ vault: string | null; op: OpName; params?: OpParams[OpName]; label: string; kind?: string }, Job]
  'jobs.cancel': [{ id: string }, { ok: boolean }]
  'jobs.list': [Record<string, never>, Job[]]
  'jobs.get': [{ id: string }, Job & { log: LogLine[] }]
  'jobs.undoMerge': [{ vault: string; id: string }, Job]
  'jobs.recheckContradictions': [{ vault: string; ids?: string[]; all?: boolean }, Job]
  'contradictions.estimate': [{ vault: string; ids?: string[]; all?: boolean }, RecheckEstimate]
  'story.estimate': [{ vault: string }, ModelCallEstimate]
  'jobs.writeStory': [{ vault: string }, Job]
  'entity.summaryEstimate': [{ vault: string; id: string }, ModelCallEstimate]
  'jobs.writeSummary': [{ vault: string; id: string }, Job]
  'jobs.migrate': [{ vault: string }, Job]
  'migrations.status': [{ vault: string }, MigrationStatus]
  'migrations.estimate': [{ vault: string }, MigrationEstimate]
  'migrations.dismissBanner': [{ vault: string }, MigrationStatus]
  'action.run': [{ vault: string | null; op: OpName; params?: OpParams[OpName]; timeout?: number }, ActionResult]

  'search.query': [{ vault: string; query: string; top?: number; threshold?: number | null; rerank?: boolean }, SearchResult]
  'search.batch': [{ vault: string | null; terms: string[]; everywhere?: boolean }, BatchResult]
  'search.everywhere': [{ query: string; top?: number }, EverywhereResult]
  'search.everywhereMeaning': [{ query: string; top?: number }, EverywhereMeaning]
  'search.status': [{ vault: string }, { total: number; documents: number; notes: number }]

  'review.items': [{ vault: string; kinds?: ReviewKind[]; since?: string | null; include_background?: boolean }, { items: ReviewItem[]; counts: Record<ReviewKind, number>; set_aside: number; start_here: StartHereItem[]; worth: WorthList }]
  'review.place': [{ vault: string; rids: string[]; where: 'worth' | 'other' }, { placed: string[] }]
  'review.opened': [{ vault: string }, { opened_at: string; previous: string | null }]
  'review.resolve': [{ vault: string; rids: string[]; label?: 'review' | 'copies' | 'different' }, { resolved: string[] }]
  'review.unresolve': [{ vault: string; rids: string[] }, { unresolved: string[] }]
  'review.resolved': [{ vault: string }, { items: { rid: string; label: string; resolved_at: string; kind: string }[] }]
  'review.leads': [{ vault: string }, Record<string, unknown>]
  'review.watchlist': [{ vault: string }, { terms: { term: string; regex: boolean; hits: number; shared: boolean }[] }]
  'review.watchlistAdd': [{ vault: string; term: string; shared?: boolean }, { added: string | null }]
  'review.watchlistRemove': [{ vault: string; term: string; shared?: boolean }, { removed: string }]
  'review.mergeLog': [{ vault: string; limit?: number }, { merges: MergeLogEntry[]; total: number; too_new: boolean; undo_available: boolean }]
  'review.sameNameGroups': [{ vault: string }, { groups: SameNameGroup[] }]
  'review.mergePreview': [{ vault: string; keep: string; merge: string }, { keep: EntityRow; merge: EntityRow; both_have_summary: boolean; type_mismatch?: boolean }]

  'settings.schema': [Record<string, never>, SettingsSchema]
  'settings.set': [{ key: string; value: string }, { key: string; value: unknown; display: string }]
  'settings.models': [Record<string, never>, { models: ModelChoice[]; efforts: string[] }]
  'auth.status': [Record<string, never>, AuthStatus]
  'auth.setAnthropicMode': [{ mode: 'subscription' | 'api-key'; key?: string }, AuthStatus]
  'auth.setSessionMode': [{ mode: 'subscription' | 'api-key' | null; id?: string | null }, AuthStatus]
  'auth.setKey': [{ provider: string; key: string; id?: string }, AuthStatus]
  'auth.deleteKey': [{ provider: string; id?: string }, AuthStatus]
  'auth.addKey': [{ provider: string; label: string; key: string; make_default?: boolean }, AuthStatus & { id: string; warning?: string | null }]
  'auth.renameKey': [{ provider: string; id: string; label: string }, AuthStatus]
  'auth.setKeyLimit': [{ provider: string; id: string; usd: string | null }, AuthStatus]
  'auth.resetKeyLimit': [{ provider: string; id: string }, AuthStatus]
  'auth.setDefaultKey': [{ provider: string; id: string }, AuthStatus]
  'auth.investigationKeys': [{ vault: string }, InvestigationKeys]
  'auth.chooseKey': [{ vault: string; provider: string; id: string | null }, InvestigationKeys]
  'spend.limit': [{ vault: string }, SpendingLimitInfo]
  'spend.setLimit': [{ vault: string; usd: number | string | null }, SpendingLimitInfo]
  'spend.reset': [{ vault: string }, SpendingLimitInfo]
  'spend.acknowledgeExtraUsage': [{ vault: string }, { extra_usage_pending: boolean }]
  'auth.setBaseUrl': [{ provider: 'local' | 'openrouter'; url: string }, AuthStatus]
  'skills.list': [Record<string, never>, { skills: SkillInfo[]; user_dir: string }]
  'skills.read': [{ name: string }, { name: string; text: string }]
  /** The parts of a skill written for a person: what is easy to miss, and official sources. */
  'skills.advice': [{ name: string }, { skill: string; about: string; look_for: string; sources: string } | null]
  'setup.check': [Record<string, never>, SetupCheck]
  'setup.models': [Record<string, never>, SetupModels]
  'setup.downloadModel': [{ model: 'transcription' | 'capture' }, Job]
  'setup.complete': [{ projects_dir?: string }, { projects_dir: string; ocr_engine: string | null }]
  'auth.routeIngestion': [{ provider: string; model: string }, AuthStatus]

  'usage.runs': [{ vault: string }, { runs: UsageRunRow[]; corpus: { documents: number; pages: number } | null }]
  'usage.run': [{ vault: string; ts?: string }, UsageRun]

  'research.status': [{ vault: string }, ResearchStatus]
  'research.dismiss': [{ vault: string; urls: string[] }, { removed: number }]

  'chat.start': [{ vault: string; mode: ChatMode; model?: string | null; prompt?: string; confirmed?: boolean }, { session: string }]
  'chat.send': [{ session: string; text: string }, { ok: boolean }]
  'chat.interrupt': [{ session: string }, { ok: boolean }]
  // The screen no longer shows it: a turn in progress carries on (D501).
  'chat.leave': [{ session: string }, { working: boolean; research_queued: number }]
  'chat.working': [Record<string, never>, { session: string; title: string; vault: string }[]]
  'chat.close': [{ session: string }, { ok: boolean; research_queued: number }]
  'chat.closeVault': [{ vault: string }, { closed: number }]
  'chat.permission': [{ session: string; request_id: string; allow: boolean; for_conversation?: boolean }, { ok: boolean }]
  'chat.list': [{ vault: string }, ChatSessionRow[]]
  'chat.get': [{ session: string }, {
    session: string; mode: ChatMode; title: string; messages: ChatMessage[]
    /** Still open on the engine's side; the fields below come only then. */
    live: boolean
    state?: 'thinking' | 'idle'
    permissions?: Events['chat.permission'][]
    cost_usd?: number; limit_usd?: number | null; turn_cost_usd?: number | null
  }]
  'chat.resume': [{ session: string }, { session: string }]
  'chat.delete': [{ session: string }, { ok: boolean }]
}
export type MethodName = keyof Methods
export type Params<M extends MethodName> = Methods[M][0]
export type Result<M extends MethodName> = Methods[M][1]

// ── events (server → app, plus a few from the Electron main process) ─────────
export interface Events {
  'server.ready': { protocol: number; pid: number; methods: string[] }
  'backend.status': BackendStatus
  'job.started': { job: Job }
  'job.log': { id: string; lines: LogLine[] }
  'job.progress': { id: string; progress: ProgressState; event: Record<string, unknown> }
  'job.finished': { job: Job }
  'chat.delta': { session: string; message_id: string; text: string }
  'chat.message': { session: string; message: ChatMessage }
  'chat.permission': { session: string; request_id: string; tool: string; input: unknown; description: string | null; title?: string | null; scope?: string | null; once_only?: boolean; note?: string | null; vault?: string; mode?: ChatMode; chat_title?: string }
  'chat.status': {
    session: string
    vault?: string
    mode?: ChatMode
    title?: string
    state: 'thinking' | 'idle' | 'closed' | 'error'
    detail: string | null
    cost_usd: number | null
    /** The conversation's spending limit, when one holds it (#875); null for none. */
    limit_usd?: number | null
    /** What the last answer cost, once its result arrived. */
    turn_cost_usd?: number | null
    /** 'cost_limit' when the spending limit stopped the conversation. */
    reason?: string | null
  }
  'menu.command': { command: string }
  'files.dropped': { paths: string[] }
  'update.state': UpdateState
  'engine.progress': EngineProgress
  'claude.signin': { url: string | null }
}
export type EventName = keyof Events

/** A folder the user has allowed Watchdog to change (main/access.ts). */
export interface FolderGrant { path: string; label: string; granted: string }

/** The in-app updater's state (main/updater.ts). */
export interface UpdateState {
  state: 'idle' | 'available' | 'downloading' | 'ready'
  version: string | null
  percent: number | null
  error: string | null
}

export interface BackendStatus {
  state: 'starting' | 'ready' | 'error' | 'stopped'
  python: string | null
  source: string | null // where the python was found: env | settings | managed | path
  message: string | null
  stderrTail: string[]
  /** No Python that can run Watchdog was found, and the app can build its own (the engine). */
  needsEngine?: boolean
}

// ── the managed engine (built by the main process; see src/main/engine.ts) ───
export type EngineState = 'idle' | 'running' | 'done' | 'failed' | 'cancelled'
export interface EngineStep {
  id: string
  label: string
  optional: boolean
  /** 1: needed before the app can be used. 2: installed in the background (D272). */
  phase: 1 | 2
  state: 'pending' | 'running' | 'done' | 'warning' | 'failed' | 'skipped'
  detail: string | null
  /** With 'warning': its library doesn't load on this computer, so downloading again won't help. */
  broken?: boolean
}
/** One snapshot of an install run; `log` carries only the lines added since the last event. */
export interface EngineProgress {
  id: number
  state: EngineState
  /** The phase the run is in (or ended in). */
  phase: 1 | 2 | null
  /** Documents can be added: everything but the search reranker is in place. */
  reading: boolean
  steps: EngineStep[]
  log: string[]
  error: string | null
}
export interface EngineStatus {
  /** 'installing' while a run is in progress; otherwise the run's failed/cancelled state or the engine's own. */
  state: 'missing' | 'outdated' | 'ready' | 'installing' | 'failed' | 'cancelled'
  /** Phase 1 (what the app needs to open): 'ready' when installed and matching the app. */
  engine: 'missing' | 'outdated' | 'ready'
  /** Phase 2 too: every library and the model step. */
  complete: boolean
  /** Everything that reads documents is in place; the search reranker may still be downloading.
   * Adding documents waits for this. */
  reading: boolean
  dir: string
  installedVersion: string | null
  bundledVersion: string | null
  modelsDone: boolean
  modelResults: Record<string, 'ok' | 'warn' | 'broken'> | null
  canInstall: boolean
  /** The Python the backend runs on when it is not the managed engine. */
  usingExternal: string | null
  /** WATCHDOG_FORCE_ONBOARDING: "1" or the id of the step to start on. */
  forceOnboarding: string | null
  simulated: boolean
  /** ~/.watchdog/config.json exists: the existing signal that setup has been done. */
  setupConfigExists: boolean
  /** The current (or last) run, so a screen opened mid-install can catch up. */
  run: { id: number; state: EngineState; phase: 1 | 2 | null; reading: boolean; steps: EngineStep[]; log: string[]; error: string | null }
}

// ── the bridge exposed on window.watchdog by the preload script ──────────────
export interface WatchdogBridge {
  rpc<M extends MethodName>(method: M, params?: Params<M>): Promise<Result<M>>
  on<E extends EventName>(event: E, cb: (data: Events[E]) => void): () => void
  backend: {
    status(): Promise<BackendStatus>
    restart(): Promise<BackendStatus>
    choosePython(): Promise<BackendStatus>
  }
  engine: {
    status(): Promise<EngineStatus>
    install(opts?: { fresh?: boolean }): Promise<EngineStatus>
    cancel(): Promise<void>
    reinstall(): Promise<EngineStatus>
  }
  claude: {
    status(): Promise<{ installed: boolean; loggedIn: boolean; method: 'subscription' | 'token' | 'api_key' | 'other' | null; plan: string | null; email: string | null }>
    /** Opens the browser; resolves when the person has signed in, or with the reason it did not. */
    signIn(): Promise<{ ok: boolean; message: string | null }>
    cancel(): Promise<void>
    /** True while a sign-in is waiting for the browser; signIn() then joins it rather than restarting. */
    signInActive(): Promise<boolean>
    /** Passes the code the sign-in page shows, when the browser did not open on its own, to the
     * waiting sign-in. `ok` means it was passed on; signIn() resolves with whether it worked. */
    submitCode(code: string): Promise<{ ok: boolean; message: string | null }>
  }
  dialog: {
    openFiles(opts?: { title?: string; folders?: boolean; multi?: boolean }): Promise<string[]>
    /** `grant`: why Watchdog will change files there; choosing the folder grants access to it. */
    openFolder(opts?: { title?: string; grant?: string }): Promise<string | null>
    saveFile(opts?: { title?: string; defaultPath?: string }): Promise<string | null>
    confirm(opts: { title: string; message: string; detail?: string; confirm: string; destructive?: boolean }): Promise<boolean>
  }
  shell: {
    openPath(path: string): Promise<string>
    showItemInFolder(path: string): void
    openExternal(url: string): Promise<void>
    openInObsidian(vault: string, note?: string): Promise<boolean>
  }
  files: {
    pathForFile(file: File): string
    /** Moves the investigation's unreadable (`failed`, D363) or other set-aside (`skipped`, D450)
     * files and their sidecars to the system trash; how many went. */
    trashSetAside(vault: string, folder: SetAsideFolder): Promise<number>
    url(absPath: string): string
  }
  thumbs: {
    get(key: string): Promise<string | null> // data URL or null
    put(key: string, dataUrl: string): Promise<void>
    /** Delete the pictures of these documents, by id. */
    forget(shas: string[]): Promise<void>
  }
  prefs: {
    get<T = unknown>(key: string): Promise<T | null>
    set(key: string, value: unknown): Promise<void>
  }
  notify(title: string, body: string): void
  access: {
    list(): Promise<FolderGrant[]>
    /** The grant that already allows `path` (the folder itself or one above it), or null. */
    covering(path: string): Promise<FolderGrant | null>
    /** Ask the user, in a native prompt, to allow `path`. Resolves true once granted. */
    request(path: string, label: string, why: string): Promise<boolean>
    revoke(path: string): Promise<FolderGrant[]>
  }
  updates: {
    get(): Promise<UpdateState>
    check(): Promise<void>
    download(): Promise<void>
    install(): Promise<void>
  }
  platform: string
  /** The app's own release version (0.1.0-beta.3), which the updater compares; the engine's is `app.info`'s `version`. */
  appVersion: string
}
