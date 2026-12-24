"""The story so far (D519): one standing account of the whole investigation, rewritten as it grows.

A briefing says what a batch of documents showed. This says where the investigation stands: what
the documents establish, what is disputed, what is missing and what might be a story, in at most a
page, each statement citing the facts it rests on. It is `story.md` in the investigation's folder,
with `.watchdog/story.json` beside it for the app.

It is written from the stored facts, never from its own last version or from the briefings: prose
written from prose drifts, and a mistake in it would come to look established (I13). Only the last
version's headings and open questions are passed on, so that a matter keeps its name. `choose_facts`
picks the facts, with no model call; the model reads those and the reporter's brief; code links the
citations and checks them (`support.check_claims`), and what the account calls missing is looked
for in the full text first (`orchestrate._check_gaps`).

A run writes it after the briefing, from the second batch on: for the first, the briefing is the
account. The reporter can also ask for it (`run`), with the cost shown first.
"""

from __future__ import annotations

import asyncio
import datetime
import heapq
import math
import re
from pathlib import Path

from watchdog import progress
from watchdog.pipeline import chunking, citations, entity_facts, passages, support
from watchdog.pipeline.json_io import _read_json_or, write_text_atomic

FILE = "story.md"
_STATE = (".watchdog", "story.json")

FACT_CHARS = 80_000       # of fact lines at most, about 500 of them
DOCUMENT_CHARS = 24_000   # of document rows
OPEN_ITEMS = 15           # contradictions and requests on Worth your time shown to the model
# What an extra fact from a document already drawn on costs, so one long report can't fill the page.
_CROWDING = 0.06

BUSY = "Watchdog is adding documents to this investigation. Write the story when that has finished."


class Busy(RuntimeError):
    """A run holds the investigation."""


# ── state ────────────────────────────────────────────────────────────────────────────────────

def _state_path(vault: Path) -> Path:
    return Path(vault).joinpath(*_STATE)


def load(vault: Path) -> dict | None:
    """The record kept beside the story, or None when there is no story."""
    data = _read_json_or(_state_path(vault), None)
    return data if isinstance(data, dict) and (Path(vault) / FILE).is_file() else None


def status(vault: Path, documents: dict | None = None) -> dict | None:
    """What the app says about the story: ``{"title", "at", "documents", "behind", "updated"}``, or
    None when there isn't one. `behind` counts the documents recorded since it was written and
    `updated` names the parts that drew on the latest documents."""
    state = load(vault)
    if state is None:
        return None
    if documents is None:
        documents = _read_json_or(Path(vault) / ".watchdog" / "registry" / "documents.json", {})
    held = set(state.get("shas") or [])
    return {"title": state.get("headline") or "The story so far", "at": state.get("at"),
            "documents": len(held), "behind": sum(1 for sha in documents if sha[:12] not in held),
            "updated": list(state.get("updated") or [])}


# ── what the model reads ─────────────────────────────────────────────────────────────────────

def _brief_words(brief: str | None) -> set[str]:
    return set(passages.tokens(re.sub(r"<!--.*?-->", " ", brief or "", flags=re.S)))


def choose_facts(vault: Path, index: entity_facts.FactIndex, brief: str | None, batch: set[str],
                 limit: int = FACT_CHARS) -> list[dict]:
    """The facts the story is written from, in `limit` characters. A fact counts for more when a
    summary or briefing already cites it, the reporter verified it, it is about someone many
    documents name, it shares words with the brief, it matches the watchlist, or it is new; for
    less when its document is only background, and with each fact already taken from its document."""
    from watchdog.pipeline import background, hidden, watchlist
    cited = citations.cited_blocks(vault, index.entities)
    removed = hidden.hidden_ids(vault)
    aside = background.shas(vault)
    wanted, terms = _brief_words(brief), watchlist.load_terms(vault)
    degree = {eid: len(rec.get("appears_in") or []) for eid, rec in index.entities.items() if eid not in removed}
    most = math.log1p(max(degree.values(), default=1)) or 1.0

    def weight(sha: str, f: dict) -> float:
        text = f.get("fact") or ""
        w = 1.0 * (citations.block_id(f["id"]) in cited)
        w += 0.8 * ((f.get("mark") or {}).get("status") == "verified")
        w += 0.8 * max((math.log1p(degree.get(e, 0)) / most for e in f["entities"]), default=0)
        w += 0.6 * min(1.0, len(wanted & set(passages.tokens(text))) / 3)
        w += 0.6 * any(t["regex"].search(text) for t in terms)
        w += 0.4 * (sha in batch) + 0.2 * bool(f.get("date"))
        return w - 0.8 * (sha in aside)

    heap, per, said = [], {}, set()
    for d, sha in enumerate(index.documents):
        for n, f in enumerate(index.document_facts(sha)):
            heap.append((-weight(sha, f), d, n, 0, sha, f))
    heapq.heapify(heap)
    out, size = [], 0
    while heap:
        w, d, n, charged, sha, f = heapq.heappop(heap)
        taken = per.get(sha, 0)
        if taken > charged:      # its document gave others since: weigh it again
            heapq.heappush(heap, (w + _CROWDING * (taken - charged), d, n, taken, sha, f))
            continue
        same = " ".join(passages.tokens(f.get("fact") or ""))
        if same in said:
            continue
        cost = len(f.get("fact") or "") + 60
        if size + cost > limit:
            break
        said.add(same)
        per[sha] = taken + 1
        size += cost
        out.append({**f, "sha": sha})
    return out


def _open_items(vault: Path) -> list[str]:
    """The contradictions and requests on the reporter's list, or, where Review was never sorted,
    the open contradictions."""
    from watchdog import triage
    from watchdog.review import open_items
    worth = triage.worth_your_time(vault)
    rows = [i for i in worth["items"] if i["kind"] in ("contradictions", "requests")] if worth["judged"] \
        else open_items(vault, ("contradictions",))
    out = []
    for i in rows[:OPEN_ITEMS]:
        kind = "contradiction" if i["kind"] == "contradictions" else "document to request"
        # The callout's links are for a reader; the model needs the words.
        detail = " / ".join(re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", x) for x in i.get("detail") or [])
        out.append(f"({kind}) {i['title']}" + (f": {detail[:600]}" if detail else ""))
    return out


def gather(vault: Path, brief: str | None, batch: set[str], budget: int) -> tuple[dict, dict, entity_facts.FactIndex]:
    """What the model is given, the map from each short fact id to its D271 id, and the index the
    facts came from. `budget` is the whole call's, in characters."""
    from watchdog.pipeline.briefing_input import fact_line
    index = entity_facts.FactIndex(vault)
    facts = choose_facts(vault, index, brief, batch, min(FACT_CHARS, budget // 2))
    refs = entity_facts.short_refs(facts)
    by_doc: dict[str, list[dict]] = {}
    for f in facts:
        by_doc.setdefault(f["sha"], []).append(f)

    def row(sha: str) -> dict:
        rec = index.documents[sha]
        out = {"title": rec.get("title") or rec.get("filename") or sha[:12], "type": rec.get("document_type"),
               "date": rec.get("date_of_document")}
        return {**out, "new": True} if sha in batch else out

    order = sorted(index.documents, key=lambda s: (str(index.documents[s].get("date_of_document") or "9999"), s))
    documents = []
    for sha in order:
        if sha in by_doc:
            lines = [fact_line(f, refs[f["id"]]) for f in
                     sorted(by_doc[sha], key=lambda f: (f.get("page") or 0, f["id"]))]
            documents.append({**row(sha), "facts": lines})
    # Documents with no fact chosen are listed, as far as there is room, so that none is asked for.
    rest = [row(sha) for sha in order if sha not in by_doc]
    listed = (chunking.pack(rest, min(DOCUMENT_CHARS, budget // 8)) or [[]])[0]
    state = load(vault) or {}
    material = {"documents": documents, "others": listed, "others_unlisted": len(rest) - len(listed),
                "open_items": _open_items(vault),
                "before": {"headings": state.get("headings") or [], "left_open": state.get("open") or []}}
    return material, {ref: fid for fid, ref in refs.items()}, index


# ── writing it ───────────────────────────────────────────────────────────────────────────────

def _words(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def save(vault: Path, answer: dict, refs: dict, index: entity_facts.FactIndex, batch: set[str],
         found: list[str] = ()) -> str:
    """Write `story.md` and its record from the model's `answer` (`schemas.STORY`), linking and
    checking its citations as a briefing's are. Returns the headline."""
    from watchdog.pipeline.write_vault import _defang, _frontmatter, _write_json_atomic
    stats = citations.new_stats()
    facts = index.facts_by_id(refs.values())

    cited = support.renderer(refs, facts, index.entities, stats)

    def plain(text) -> str:
        return _words(_defang(citations.strip_short(text if isinstance(text, str) else ""))).strip("# ").rstrip(".")

    def bullets(key: str, most: int) -> str:
        return "\n".join(f"- {_words(x)}" for x in [cited(x) for x in answer.get(key) or []][:most] if x)

    headline = plain(answer.get("headline")) or "The story so far"
    new = {fid for fid in refs.values() if (facts.get(fid) or {}).get("sha", "") in batch}
    parts, headings, updated = [], [], []
    if summary := cited(answer.get("summary")):
        parts.append(f"{summary}\n")
    for m in answer.get("matters") or []:
        heading, text = (plain(m.get("heading")), cited(m.get("text"))) if isinstance(m, dict) else ("", "")
        if not text:
            continue
        heading = heading or "Also"
        headings.append(heading)
        if any(refs.get(r) in new for r in citations.short_refs_in(m["text"])):
            updated.append(heading)
        parts.append(f"## {heading}\n\n{text}\n")
    for title, body in (("What is disputed", bullets("disputed", 5)),
                        ("Looked for and not found", bullets("missing", 5)),
                        ("Answered elsewhere in the documents", "\n".join(f"- {x}" for x in found)),
                        ("Could be a story", bullets("story_ideas", 3))):
        if body:
            parts.append(f"## {title}\n\n{body}\n")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    body = (_frontmatter({"title": headline, "date": now, "documents": len(index.documents)})
            + f"\n# {headline}\n\n" + "\n".join(parts))
    write_text_atomic(Path(vault) / FILE, body)
    _write_json_atomic(_state_path(vault), {
        "version": 1, "at": now, "headline": headline, "headings": headings, "updated": updated,
        "open": [citations.strip_short(x) for x in answer.get("missing") or [] if isinstance(x, str)][:5],
        "shas": sorted(sha[:12] for sha in index.documents), "fact_refs": dict(sorted(refs.items())),
        "citations": stats})
    from watchdog.pipeline.orchestrate import _fts_add_note_safe
    _fts_add_note_safe(vault, "story", "story", headline, body)
    return headline


async def write(vault: Path, brief: str | None, batch: set[str], model: str, backend: str | None,
                effort: str | None) -> str:
    """Write the story from the investigation's facts: one call, and one more to look for what it
    calls missing. Returns the headline; a failed call raises and leaves the last story in place."""
    from watchdog.pipeline import orchestrate, prompts, schemas
    material, refs, index = gather(vault, brief, batch, chunking.prompt_budget_chars(model, backend, vault))
    r = await orchestrate._call_model(task="story", model=model, backend=backend, schema=schemas.STORY,
                                      prompt=prompts.build_story_prompt(brief, material), effort=effort, vault=vault)
    found = await orchestrate._check_gaps(vault, r.parsed, index, model, backend, effort, keys=("missing",))
    return save(vault, r.parsed, refs, index, batch, found)


# ── on request ───────────────────────────────────────────────────────────────────────────────

def writing_stage() -> tuple[str | None, str, str | None]:
    """(backend, model, effort) it is written with: the finishing step's writing model (D339)."""
    from watchdog.ops.ingest import RunOptions, resolve_plan
    plan = resolve_plan(RunOptions())
    return plan.overrides["story_backend"], plan.overrides["story_model"], plan.post_effort


def est_tokens(vault: Path, brief: str | None, model: str, backend: str | None) -> int:
    """chars/4 of what writing it now would send: the prompt itself, and an allowance for the
    pages the check for missing things reads."""
    from watchdog.pipeline import ingest_setup, prompts
    material, _refs, _index = gather(vault, brief, set(), chunking.prompt_budget_chars(model, backend, vault))
    return len(prompts.build_story_prompt(brief, material)) // 4 + ingest_setup._GAP_PAGES_EST


def run(vault: Path, *, model: str | None = None, backend: str | None = None, effort: str | None = None,
        say=print, check_keys: bool = True) -> dict:
    """Write the story now, under the processing lock. Raises `Busy` when a run holds it."""
    from watchdog import model_client
    from watchdog.pipeline import history, orchestrate
    from watchdog.pipeline.ingest_setup import STALE_SECONDS
    from watchdog.pipeline.locks import acquire_or_take_stale, heartbeat, lock_contents, release_lock
    from watchdog.vault_paths import processing_lock

    vault = Path(vault)
    if model is None:
        backend, model, effort = writing_stage()
    if check_keys:
        from watchdog.auth import check_run_keys
        check_run_keys(vault, [backend])
    lock = processing_lock(vault)
    if not acquire_or_take_stale(lock, lock_contents("write-story"), STALE_SECONDS):
        raise Busy(BUSY)
    out: dict = {"headline": None, "error": None, "spending_limit": None}
    try:
        with heartbeat(lock):
            orchestrate._begin_usage_run(vault)
            try:
                out["spending_limit"] = orchestrate._spending_stop()
                if not out["spending_limit"]:
                    progress.emit("stage", stage="story", done=None, total=None)
                    say("Writing the story so far…")
                    with history.recording(vault, {"kind": "story"}):
                        out["headline"] = asyncio.run(write(
                            vault, orchestrate._read_brief(vault), set(), model, backend, effort))
            except model_client.CALL_FAILURES as e:
                out["error"] = str(e)
            finally:
                orchestrate._end_usage_run(vault)
    finally:
        release_lock(lock)
    return out
