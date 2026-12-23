"""Watchdog's tools for Ask Claude sessions (`watchdog/session_tools.py`, D299), against the demo
investigation: what each returns, that none reaches outside its investigation, and that the ones
that write keep folder access and version history."""

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from watchdog import session_tools
from watchdog.pipeline import embed, entity_facts, fulltext, history
from watchdog.session_tools import SessionTools, ToolError
from tests.demo_support import copy_demo



@pytest.fixture(scope="module")
def demo(demo_build, tmp_path_factory):
    root, stdout = demo_build
    vault, home = copy_demo(root, tmp_path_factory.mktemp("session-tools-demo") / "copy")
    return vault


@pytest.fixture
def vault(demo, tmp_path):
    copy = tmp_path / "port-calder"
    shutil.copytree(demo, copy)
    entity_facts.clear_cache()
    return copy


@pytest.fixture
def tools(vault):
    return SessionTools(vault)


def _log(v: Path) -> list[dict]:
    return [json.loads(line) for line in (history.history_dir(v) / "log.jsonl").read_text().splitlines()]


def _last_cause(v: Path) -> dict:
    return _log(v)[-1]["cause"]


def _entity(v: Path, eid: str) -> dict:
    return json.loads((v / ".watchdog" / "registry" / "entities.json").read_text())[eid]


# ── read-only tools ───────────────────────────────────────────────────────────────────────

def test_search_returns_the_query_skills_json_with_citable_facts(tools, vault, monkeypatch):
    """The semantic lane needs fastembed, so it is faked; the exact lane runs on a real index."""
    sha = next(iter(json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())))
    doc = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())[sha]
    fact = entity_facts.FactIndex(vault).document_facts(sha)[0]
    page = fact["page"]
    fulltext.add_document(vault, doc["filename"], sha, [{"page": page, "markdown": "Zanzibarquay sold twice."}])
    monkeypatch.setattr(embed, "index_stats", lambda v: {"passages": 1, "notes": 0, "total": 1})
    seen = []

    def fake(v, query, top_n=5, min_score=0.0, scope="all", rerank=True):
        seen.append((scope, top_n, min_score, rerank))
        return ([{"filename": doc["filename"], "page": page, "text": "Lot 14 sold twice.", "score": 0.81}]
                if scope == "corpus" else [])
    monkeypatch.setattr(embed, "search", fake)

    out = json.loads(tools.search("Zanzibarquay", top=3))
    assert seen == [("corpus", 3, -1.0, True), ("notes", 3, -1.0, True)]
    assert out["query"] == "Zanzibarquay" and out["passages"][0]["score"] == 0.81
    assert any(f["cite"].startswith(f"[[{doc['document_note']}#^f-") for f in out["passages"][0]["facts"])
    assert any(h["kind"] == "corpus" and h["page"] == page for h in out["exact"])


def test_search_result_stays_under_the_tool_result_ceiling(tools, vault, monkeypatch):
    """A long multi-word query matched whole notes in the exact lane and repeated each page's facts
    under every hit, so the result ran past Claude Code's limit and was saved to a file instead."""
    sha = next(iter(json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())))
    doc = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())[sha]
    page = entity_facts.FactIndex(vault).document_facts(sha)[0]["page"]
    huge = ("Filler words about nothing. " * 4000) + "Ridgeline paid Northgate on behalf. " + ("More filler. " * 4000)
    fulltext.add_document(vault, doc["filename"], sha, [{"page": page, "markdown": huge}])
    monkeypatch.setattr(embed, "index_stats", lambda v: {"passages": 1, "notes": 0, "total": 1})
    monkeypatch.setattr(embed, "search", lambda v, q, top_n=5, min_score=0.0, scope="all", rerank=True: (
        [{"filename": doc["filename"], "page": page, "text": "x" * 30_000, "score": 0.5}] * top_n
        if scope == "corpus" else [{"note_path": "entities/a.md", "preview": "y" * 30_000, "score": 0.4}] * top_n))

    raw = tools.search("Ridgeline paid Northgate behalf", top=6)
    assert len(raw) <= session_tools.SEARCH_MAX_CHARS
    out = json.loads(raw)
    hit = next(h for h in out["exact"] if h["kind"] == "corpus")
    assert hit["text_cut"] and "Ridgeline paid Northgate" in hit["text"] and len(hit["text"]) < 1_000
    ids = [f["id"] for h in out["passages"] + out["exact"] for f in h.get("facts", [])]
    assert len(ids) == len(set(ids))  # each fact listed once
    assert out["passages"][0]["text_cut"]


def test_fit_search_trims_facts_then_hits_and_says_so():
    fact = lambda i: {"id": f"f-{i}", "cite": f"[[documents/d#^f-{i}|p. 1]]", "fact": "z" * 500, "page": 1, "mark": None}  # noqa: E731
    out = {"query": "q", "notes": [], "exact": [],
           "passages": [{"filename": "d.pdf", "page": i, "text": "t", "score": 0.5,
                         "facts": [fact(i * 100 + j) for j in range(12)]} for i in range(12)]}
    fitted = session_tools._fit_search(out, "q")
    assert len(session_tools._json(fitted)) <= session_tools.SEARCH_MAX_CHARS
    assert "cut" in fitted and fitted["passages"][0]["facts_more"] > 0


def test_search_on_an_unindexed_investigation_says_so(tools, monkeypatch):
    monkeypatch.setattr(embed, "index_stats", lambda v: {"passages": 0, "notes": 0, "total": 0})
    out = json.loads(tools.search("anything"))
    assert out["passages"] == [] and "no search index" in out["note"]
    with pytest.raises(ToolError):
        tools.search("  ")


def test_leads_are_the_sweep_without_callout_bodies(tools):
    out = json.loads(tools.leads())
    assert out["total"] > 0
    assert {u["id"] for u in out["unprofiled"]} >= {"audit-committee-of-council"}
    callout = out["contradictions"][0]["callouts"][0]
    assert set(callout) == {"summary", "rid"}


def test_check_citations_reports_only_what_needs_attention(tools, vault):
    out = json.loads(tools.check_citations())
    assert out["checked"] >= 1 and out["citations"] == out["found"] + out["not_found"]
    (vault / "queries" / "q.md").write_text("Paid [[documents/capital-payment-register-2022#^f-0000000000|p. 1]].")
    out = json.loads(tools.check_citations(["queries/q.md"]))
    assert out["checked"] == 1 and out["not_found"] == 1
    assert out["pages_with_problems"][0]["source_not_found"] == [
        "documents/capital-payment-register-2022#^f-0000000000"]


@pytest.fixture
def empty_queue(vault):
    from watchdog.pipeline import research
    research.queue_path(vault).unlink(missing_ok=True)      # the demo comes with one source waiting


def test_research_seen_lists_addresses_or_says_none(tools, empty_queue):
    assert tools.research_seen() == "No sources captured yet."


def _source(url):
    return {"url": url, "title": "T", "source_type": "news", "relevance": "why"}


def test_a_second_research_session_adds_to_the_first_ones_sources(tools, vault, empty_queue):
    first = json.loads(tools.research_queue([_source("https://a.example/1"), _source("https://a.example/2")]))
    assert len(first["added"]) == 2 and first["queued_in_this_conversation"] == 2
    second = SessionTools(vault)
    assert "Queued, not downloaded yet:\nhttps://a.example/1\nhttps://a.example/2" in second.research_seen()
    out = json.loads(second.research_queue([_source("https://a.example/2"), _source("https://b.example")]))
    assert out["added"] == ["https://b.example"] and out["already_queued"] == ["https://a.example/2"]
    assert out["waiting"] == 3 and out["queued_in_this_conversation"] == 1


def test_a_session_takes_back_only_what_it_queued(tools, vault, empty_queue):
    tools.research_queue([_source("https://a.example/1")])
    second = SessionTools(vault)
    second.research_queue([_source("https://b.example")])
    with pytest.raises(ToolError, match="Only sources queued in this conversation"):
        second.research_queue(remove=["https://b.example", "https://a.example/1"])
    assert json.loads(second.research_queue(remove=["https://b.example"]))["waiting"] == 1
    with pytest.raises(ToolError, match="at least one source"):
        second.research_queue()


def test_queuing_needs_folder_access(tools, monkeypatch, tmp_path):
    monkeypatch.setenv("WATCHDOG_ENFORCE_ACCESS", "1")
    monkeypatch.setenv("WATCHDOG_ACCESS_FILE", str(tmp_path / "none.json"))
    with pytest.raises(ToolError, match="hasn't been allowed"):
        tools.research_queue([_source("https://a.example/1")])


def _converted(monkeypatch, result: dict) -> list:
    """Stand in for pre-processing; returns the list of files it was asked to convert."""
    from watchdog.pipeline import preprocess_batch
    calls = []

    def fake(path, *a, **kw):
        calls.append(path)
        return dict(result)
    monkeypatch.setattr(preprocess_batch, "preprocess_one", fake)
    return calls


def test_read_background_says_which_pages_were_ocrd_and_converts_once(tools, vault, monkeypatch):
    (vault / "context").mkdir(exist_ok=True)
    (vault / "context" / "story.pdf").write_bytes(b"%PDF")
    calls = _converted(monkeypatch, {"pages": [{"page": 1, "markdown": "Filed"}, {"page": 2, "markdown": "Scan"}],
                                     "metadata": {"ocr_used": True, "ocr_pages": [2]}})
    out = json.loads(tools.read_background("context/story.pdf"))
    assert [(p["page"], p["read_by"], p["text"]) for p in out["pages"]] == [
        (1, "text layer", "Filed"), (2, "OCR", "Scan")]
    assert out["page_count"] == 2 and "next_page" not in out and "OCR" in out["note"]
    tools.read_background("context/story.pdf", first_page=2)
    assert len(calls) == 1


def test_read_background_pages_through_a_long_file(tools, vault, monkeypatch):
    (vault / "context").mkdir(exist_ok=True)
    (vault / "context" / "report.docx").write_bytes(b"x")
    page = "w" * (session_tools.BACKGROUND_CHARS // 2)
    _converted(monkeypatch, {"pages": [{"page": n, "markdown": page} for n in (1, 2, 3)],
                             "metadata": {"ocr_used": False}})
    first = json.loads(tools.read_background("context/report.docx"))
    assert [p["page"] for p in first["pages"]] == [1, 2] and first["next_page"] == 3
    rest = json.loads(tools.read_background("context/report.docx", first_page=3))
    assert [p["page"] for p in rest["pages"]] == [3] and "next_page" not in rest and "note" not in rest
    with pytest.raises(ToolError, match="no page 4"):
        tools.read_background("context/report.docx", first_page=4)


def test_read_background_goes_on_through_one_long_page(tools, vault, monkeypatch):
    (vault / "context").mkdir(exist_ok=True)
    (vault / "context" / "memo.docx").write_bytes(b"x")
    text = "".join(f"{n:07d} " for n in range(15_000))
    _converted(monkeypatch, {"pages": [{"page": 1, "markdown": text}], "metadata": {"ocr_used": False}})
    got, start = "", 0
    while start is not None:
        out = json.loads(tools.read_background("context/memo.docx", first_page=1, start=start))
        got += out["pages"][0]["text"]
        start = out.get("next_start")
    assert got == text


@pytest.mark.parametrize("file", ["context.md", "queries/x.pdf", "context/../log.md", "context/missing.pdf",
                                  "context/link.pdf", "context/photo.png", "context/notes.txt"])
def test_read_background_reads_only_documents_in_context(tools, vault, tmp_path, monkeypatch, file):
    (vault / "context").mkdir(exist_ok=True)
    (vault / "queries" / "x.pdf").write_bytes(b"%PDF")
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes(b"%PDF")
    (vault / "context" / "link.pdf").symlink_to(outside)
    for name in ("photo.png", "notes.txt"):
        (vault / "context" / name).write_bytes(b"x")
    calls = _converted(monkeypatch, {"pages": [], "metadata": {}})
    with pytest.raises(ToolError):
        tools.read_background(file)
    assert calls == []


def test_read_background_reports_a_failed_conversion(tools, vault, monkeypatch):
    (vault / "context").mkdir(exist_ok=True)
    (vault / "context" / "broken.pdf").write_bytes(b"x")
    _converted(monkeypatch, {"error": "Docling conversion failed: bad xref"})
    with pytest.raises(ToolError, match="couldn't be converted: Docling conversion failed"):
        tools.read_background("context/broken.pdf")


# ── confinement ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("page", ["../elsewhere.md", "/etc/passwd", "{outside}", "queries", "nope.md"])
def test_check_citations_reads_only_files_in_its_investigation(tools, vault, tmp_path, page):
    outside = tmp_path / "elsewhere.md"
    outside.write_text("x")
    with pytest.raises(ToolError, match="not a file in this investigation"):
        tools.check_citations([page.format(outside=outside)])


def test_a_symlink_out_of_the_investigation_is_refused(tools, vault, tmp_path):
    secret = tmp_path / "credentials.json"
    secret.write_text('{"anthropic_api_key": "sk-not-real"}')
    (vault / "queries" / "link.md").symlink_to(secret)
    with pytest.raises(ToolError):
        tools.check_citations(["queries/link.md"])


def test_no_tool_takes_a_folder_project_or_file_outside_the_investigation():
    """The confinement the old commands enforced in code (D257) is structural here: a tool set is
    bound to one investigation, and the only path any tool takes is a page inside it."""
    for name in session_tools.TOOLS:
        props = session_tools.SCHEMAS[name][1]["properties"]
        assert not {"vault", "project", "path", "batch", "everywhere", "extraction"} & set(props)
        assert session_tools.SCHEMAS[name][1].get("additionalProperties") is False
    assert set(session_tools.SCHEMAS["check_citations"][1]["properties"]) == {"pages"}


def test_writes_are_refused_where_watchdog_has_no_folder_access(vault, tmp_path, monkeypatch):
    access = tmp_path / "access.json"
    access.write_text(json.dumps({"version": 1, "folders": []}))
    monkeypatch.setenv("WATCHDOG_ENFORCE_ACCESS", "1")
    monkeypatch.setenv("WATCHDOG_ACCESS_FILE", str(access))
    tools = SessionTools(vault)
    before = (vault / "watchlist.md").read_text()
    for call in (lambda: tools.watchlist_add(["Harbourgate"]), tools.timeline,
                 lambda: tools.write_entity("robert-delacroix", "x"),
                 lambda: tools.contradiction_add("robert-delacroix", "l", "a", "x", "b", "y")):
        with pytest.raises(ToolError, match="hasn't been allowed"):
            call()
    assert (vault / "watchlist.md").read_text() == before
    json.loads(tools.leads())                         # reading is not a change


def test_a_folder_that_is_no_longer_an_investigation_is_refused(tmp_path):
    with pytest.raises(ToolError, match="no longer a Watchdog investigation"):
        SessionTools(tmp_path).leads()


# ── tools that write: the library function, the lock, a version of the history ────────────

def test_write_entity_stores_the_summary_as_one_session_version(tools, vault):
    before = _entity(vault, "robert-delacroix")["timeline_events"]
    assert before
    cite = json.loads(tools.facts(entity="robert-delacroix"))["facts"][0]["cite"]
    text = f"A councillor named in the purchase records ({cite})."
    out = json.loads(tools.write_entity("robert-delacroix", text))
    assert out["citations"] == {"found": 1, "not_found": []} and "fix" not in out
    entry = _entity(vault, "robert-delacroix")
    assert entry["synthesis"]["summary"] == text and entry["synthesis"]["by"] == "session"
    assert entry["timeline_events"] == before               # a refresh never touches it (D461)
    assert cite.split("|")[0] in (vault / "entities/person/robert-delacroix.md").read_text().split("## Facts")[0]
    cause = _last_cause(vault)
    assert cause == {"kind": "session", "tool": "write_entity"}
    assert history.label(cause) == "Written in an Ask Claude session"
    changed = json.dumps(_log(vault)[-1])
    assert "entities/person/robert-delacroix.md" in changed and "entities.json" in changed


def test_write_entity_asks_for_citations_it_can_find(tools):
    assert "cites no recorded fact" in json.loads(tools.write_entity("robert-delacroix", "A councillor."))["fix"]
    out = json.loads(tools.write_entity(
        "robert-delacroix", "He voted ([[documents/council-minutes-2022-02-08#^f-0000000000|p. 1]])."))
    assert out["citations"]["not_found"] == ["documents/council-minutes-2022-02-08#^f-0000000000"]
    assert "name no recorded fact" in out["fix"]


def test_write_entity_reports_an_unknown_entity(tools):
    with pytest.raises(ToolError, match="not found"):
        tools.write_entity("nobody-here", "x")


def test_watchlist_add_appends_dedupes_and_records(tools, vault):
    out = json.loads(tools.watchlist_add(["Harbourgate Surety", "harbourgate surety", "Pier 9"]))
    assert out == {"added": ["Harbourgate Surety", "Pier 9"], "skipped": 1}
    assert "Pier 9" in (vault / "watchlist.md").read_text()
    assert _last_cause(vault) == {"kind": "session", "tool": "watchlist_add"}


def test_contradiction_add_writes_the_callout_and_records(tools, vault):
    out = tools.contradiction_add("robert-delacroix", "Date of the vote", "8 February 2022",
                                  "council-minutes-2022-02-08", "15 February 2022",
                                  "capital-payment-register-2022", a_page=3)
    assert out.startswith("Added the contradiction to ")
    assert any("Date of the vote" in c for c in _entity(vault, "robert-delacroix")["contradictions"])
    assert _last_cause(vault) == {"kind": "session", "tool": "contradiction_add"}
    again = tools.contradiction_add("robert-delacroix", "Date of the vote", "8 February 2022",
                                    "council-minutes-2022-02-08", "15 February 2022",
                                    "capital-payment-register-2022", a_page=3)
    assert again.startswith("Already recorded")
    with pytest.raises(ToolError, match="not found"):
        tools.contradiction_add("robert-delacroix", "l", "a", "no-such-doc", "b", "capital-payment-register-2022")


def test_timeline_rebuilds_and_records(tools, vault):
    (vault / "timeline.md").unlink()
    assert tools.timeline().startswith("timeline.md rebuilt: ")
    assert (vault / "timeline.md").is_file()
    assert _last_cause(vault) == {"kind": "session", "tool": "timeline"}


# ── the in-process MCP server ─────────────────────────────────────────────────────────────

def test_the_server_is_named_watchdog_and_serves_every_tool(vault, monkeypatch):
    import claude_agent_sdk
    captured = {}

    def fake_server(name, version="1.0.0", tools=None):
        captured.update(name=name, tools=tools)
        return {"type": "sdk", "name": name}
    monkeypatch.setattr(claude_agent_sdk, "create_sdk_mcp_server", fake_server)
    assert session_tools.sdk_server(vault)["name"] == "watchdog"
    served = {t.name: t for t in captured["tools"]}
    assert set(served) == set(session_tools.TOOLS)
    for name, t in served.items():
        hints = t.annotations.model_dump(by_alias=True)
        assert hints["readOnlyHint"] is (name in session_tools.READ_TOOLS) and hints["destructiveHint"] is False
    out = asyncio.run(served["leads"].handler({}))
    assert "is_error" not in out and json.loads(out["content"][0]["text"])["total"] > 0
    err = asyncio.run(served["check_citations"].handler({"pages": ["../../x"]}))
    assert err["is_error"] is True and "not a file in this investigation" in err["content"][0]["text"]
    assert session_tools.tool_name("search") == "mcp__watchdog__search"


def test_the_real_server_builds(vault):
    server = session_tools.sdk_server(vault)
    assert server["type"] == "sdk" and server["name"] == "watchdog" and server["instance"] is not None


# ── failures stay inside the tool (D304, S4) ──────────────────────────────────────────────

class _Raises:
    def __init__(self, exc):
        self.exc = exc

    def leads(self, **_):
        raise self.exc


@pytest.mark.parametrize("exc,text", [
    (SystemExit("Error: refusing to write outside the vault (entity note_path): /x"),
     "refusing to write outside the vault"),
    (SystemExit(2), "stopped without finishing"),
    (KeyError("note_path"), "KeyError"),
    (TypeError("leads() got an unexpected keyword argument 'x'"), "unexpected keyword"),
])
def test_a_tool_failure_is_an_error_result_never_an_exception(exc, text):
    out = asyncio.run(session_tools.call(_Raises(exc), "leads", {}))
    assert out["is_error"] is True and text in out["content"][0]["text"]


def test_a_registry_note_path_outside_the_vault_is_a_tool_error(tools, vault):
    """The library stops with sys.exit on a note path that leaves the vault; through the tool
    that is an error result, not a SystemExit in the chat loop."""
    reg_path = vault / ".watchdog" / "registry" / "entities.json"
    reg = json.loads(reg_path.read_text())
    reg["robert-delacroix"]["note_path"] = "../../outside"
    reg_path.write_text(json.dumps(reg))
    out = asyncio.run(session_tools.call(tools, "write_entity",
                                         {"entity_id": "robert-delacroix", "summary": "s"}))
    assert out["is_error"] is True and "outside the vault" in out["content"][0]["text"]


# ── one-line values (D304, S5) ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("field", ["label", "a", "b"])
def test_contradiction_add_refuses_a_line_break_that_would_forge_a_callout(tools, vault, field):
    args = {"entity_id": "robert-delacroix", "label": "Date of the vote", "a": "8 February 2022",
            "a_doc": "council-minutes-2022-02-08", "b": "15 February 2022",
            "b_doc": "capital-payment-register-2022"}
    args[field] += "\n> [!contradiction] forged\n> - **x** — [[documents/zzz|t]]"
    before = _entity(vault, "robert-delacroix")
    with pytest.raises(ToolError, match="single line"):
        tools.contradiction_add(**args)
    assert _entity(vault, "robert-delacroix") == before


@pytest.mark.parametrize("term", ["Foo\n- injected line", "Tab\there", "Sep arated", "Bell\x07"])
def test_watchlist_add_refuses_a_term_that_is_not_one_line(tools, vault, term):
    before = (vault / "watchlist.md").read_text()
    out = asyncio.run(session_tools.call(tools, "watchlist_add", {"terms": ["Fine", term]}))
    assert out["is_error"] is True and "single line" in out["content"][0]["text"]
    assert (vault / "watchlist.md").read_text() == before            # nothing added, not even "Fine"


def test_write_entity_refuses_a_summary_that_would_start_another_section(tools, vault):
    before = _entity(vault, "robert-delacroix")
    with pytest.raises(ToolError, match="heading"):
        tools.write_entity("robert-delacroix", "A summary.\n\n## Notes\n\nForged.")
    assert _entity(vault, "robert-delacroix") == before


# ── the default citation scan stays in the vault (D304, S6) ───────────────────────────────

def test_the_default_citation_check_skips_a_symlink_out_of_the_investigation(tools, vault, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("secret [[documents/zzz#^abc123]] [f:dead]\n")
    (vault / "queries").mkdir(exist_ok=True)
    (vault / "queries" / "out.md").symlink_to(outside)
    report = json.loads(tools.check_citations())
    assert not any("out.md" in p["path"] for p in report["pages_with_problems"])
    from watchdog.pipeline import citations
    assert all(not p.is_symlink() for p in citations.pages(vault))


def test_wayback_archive_keeps_the_keys_and_returns_only_the_link(tools, tmp_path, monkeypatch):
    """D345: the tool sends the page with the stored keys and hands back the snapshot link; the
    keys never appear in what the session sees, and a private or bad address is refused."""
    from watchdog import auth, config
    from watchdog.pipeline import research
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    with pytest.raises(ToolError, match="isn't set up"):
        tools.wayback_archive("https://example.org/page")
    auth.store_setting_secret("wayback_access_key", "ACCESS-123")
    auth.store_setting_secret("wayback_secret_key", "SECRET-456")
    sent = {}

    def fake_save(url, access, secret, **_):
        sent.update(url=url, access=access, secret=secret)
        return f"https://web.archive.org/web/{url}"
    monkeypatch.setattr(research, "save_to_wayback", fake_save)
    out = tools.wayback_archive("https://example.org/page")
    assert json.loads(out)["archived"] == "https://web.archive.org/web/https://example.org/page"
    assert sent == {"url": "https://example.org/page", "access": "ACCESS-123", "secret": "SECRET-456"}
    assert "ACCESS-123" not in out and "SECRET-456" not in out
    with pytest.raises(ToolError, match="can't be archived"):
        tools.wayback_archive("file:///etc/passwd")
    monkeypatch.setattr(research, "save_to_wayback", lambda *a, **k: None)
    with pytest.raises(ToolError, match="didn't accept"):
        tools.wayback_archive("https://example.org/page")



def _serve(monkeypatch, responses):
    """Fake the research fetcher: each call takes the next response (bytes and type, or an
    exception), and records the address asked for."""
    from watchdog.pipeline import research
    asked = []

    def fake_fetch(url, **kw):
        asked.append(url)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r[0], r[1], url
    monkeypatch.setattr(research, "fetch", fake_fetch)
    monkeypatch.setattr(research, "validate_url", lambda u: u)
    return asked


def test_fetch_data_returns_the_response_exactly_with_params_encoded(tools, monkeypatch):
    """D434: no summary in between, so every record comes back; params are encoded once."""
    rows = [{"dot_number": str(n), "legal_name": f"CARRIER {n}"} for n in range(9)]
    asked = _serve(monkeypatch, [(json.dumps(rows).encode(), "application/json")])
    out = json.loads(tools.fetch_data("https://data.example.gov/resource/x.json",
                                      params={"$where": "add_date='20011017' AND units='2'", "$limit": 100}))
    assert asked == ["https://data.example.gov/resource/x.json?%24where=add_date%3D%2720011017%27+AND+units%3D%272%27&%24limit=100"]
    assert json.loads(out["text"]) == rows and out["records"] == 9
    assert out["content_type"] == "application/json" and out["fetched"].endswith("Z")
    assert "next_start" not in out and "untrusted" in out["note"].lower()
    # a query string already in the address is kept, and the params added after it
    _serve(monkeypatch, [(b"a,b\n1,2\n", "text/csv")])
    tools.fetch_data("https://data.example.gov/x.csv?a=1", params={"b": True})
    assert tools._fetched and "https://data.example.gov/x.csv?a=1&b=true" in tools._fetched


def test_fetch_data_pages_a_long_response_without_fetching_again(tools, monkeypatch):
    body = ("x" * (session_tools.DATA_CHARS + 10)).encode()
    asked = _serve(monkeypatch, [(body, "text/plain")])
    first = json.loads(tools.fetch_data("https://data.example.gov/big.txt"))
    assert len(first["text"]) == session_tools.DATA_CHARS and first["next_start"] == session_tools.DATA_CHARS
    second = json.loads(tools.fetch_data("https://data.example.gov/big.txt", start=first["next_start"]))
    assert len(second["text"]) == 10 and "next_start" not in second and len(asked) == 1
    with pytest.raises(ToolError, match="past its end"):
        tools.fetch_data("https://data.example.gov/big.txt", start=10**9)


def test_fetch_data_retries_a_rate_limit_then_gives_up_plainly(monkeypatch):
    from watchdog.pipeline import research
    waits = []
    _serve(monkeypatch, [research.HttpRefused(429, "u", "2"), research.HttpRefused(503, "u"),
                         (b"[]", "application/json")])
    got = session_tools._fetch_text("https://data.example.gov/r.json", sleep=waits.append)
    assert got["records"] == 0 and waits == [2, session_tools.DATA_RETRY_WAITS[1]]
    _serve(monkeypatch, [research.HttpRefused(429, "u")] * (len(session_tools.DATA_RETRY_WAITS) + 1))
    with pytest.raises(ToolError, match="still refusing"):
        session_tools._fetch_text("https://data.example.gov/r.json", sleep=lambda s: None)
    _serve(monkeypatch, [research.HttpRefused(404, "https://data.example.gov/r.json")])
    with pytest.raises(ToolError, match="HTTP 404"):
        session_tools._fetch_text("https://data.example.gov/r.json", sleep=lambda s: None)


def test_fetch_data_refuses_a_file_a_private_address_and_bad_params(tools, monkeypatch):
    _serve(monkeypatch, [(b"%PDF-1.7", "application/pdf")])
    with pytest.raises(ToolError, match="not text"):
        tools.fetch_data("https://data.example.gov/report.pdf")
    monkeypatch.undo()
    with pytest.raises(ToolError, match="can't be fetched"):
        tools.fetch_data("http://127.0.0.1:8765/settings")
    with pytest.raises(ToolError, match="can't be fetched"):
        tools.fetch_data("file:///etc/passwd")
    with pytest.raises(ToolError, match="params"):
        tools.fetch_data("https://data.example.gov/x.json", params={"a": ["list"]})



# ── the D415 reading tools ──────────────────────────────────────────────────────────────────

def _doc(vault, name="contract-c-2022-041-pier-9-servicing.pdf"):
    docs = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())
    sha = next(s for s, d in docs.items() if d["filename"] == name)
    return sha, docs[sha]


def test_a_figure_is_one_keyword_as_well_as_its_parts():
    assert embed._tokenize("paid $41,306,825.") == ["paid", "41", "306", "825", "41306825"]
    assert "41306825" in embed._tokenize("41 306 825")
    assert "5120000" not in embed._tokenize("Note 5 120,000")     # a plain space parts two numbers


def test_exact_wording_is_the_short_query_the_quotes_or_what_is_asked():
    assert session_tools._exact_wording("Northgate Civil", None) == "Northgate Civil"
    assert session_tools._exact_wording('who paid "Ridgeline Holdings" on behalf of whom', None) == '"Ridgeline Holdings"'
    assert session_tools._exact_wording("Ridgeline paid on behalf of Northgate Housing Corp", None) == ""
    assert session_tools._exact_wording("long question about the money", "$41,306,825") == "$41,306,825"


def test_a_long_question_skips_the_exact_lane_and_says_how_to_run_it(tools, monkeypatch):
    monkeypatch.setattr(embed, "index_stats", lambda v: {"passages": 1, "notes": 0, "total": 1})
    monkeypatch.setattr(embed, "search", lambda *a, **k: [])
    out = json.loads(tools.search("which payments went to which affiliates in each year"))
    assert out["exact"] == [] and "exact" in out["exact_skipped"]


def test_search_filtered_to_documents_limits_passages_and_exact_hits(tools, vault, monkeypatch):
    sha, rec = _doc(vault)
    other, orec = _doc(vault, "news-release-pier-9-award.pdf")
    fulltext.add_document(vault, rec["filename"], sha, [{"page": 1, "markdown": "Zanzibarquay clause."}])
    fulltext.add_document(vault, orec["filename"], other, [{"page": 1, "markdown": "Zanzibarquay news."}])
    monkeypatch.setattr(embed, "index_stats", lambda v: {"passages": 1, "notes": 0, "total": 1})
    seen = {}

    def fake(v, query, top_n=5, min_score=0.0, scope="all", rerank=True, only=None):
        seen[scope] = only
        return []
    monkeypatch.setattr(embed, "search", fake)
    out = json.loads(tools.search("Zanzibarquay", documents=["Contract C-2022-041"]))
    assert seen == {"corpus": embed.doc_ids(sha, rec["filename"])}                 # notes aren't one document's
    assert [h["path"] for h in out["exact"]] and all(h["text"].startswith("Zanzibarquay clause") for h in out["exact"])
    assert out["filtered_to"] == 1
    with pytest.raises(ValueError, match="No document matches"):
        tools.search("x", documents=["no such thing"])


def test_facts_by_entity_figure_and_dates(tools):
    out = json.loads(tools.facts(entity="Robert Delacroix", limit=2))
    assert out["entity"]["id"] == "robert-delacroix" and out["shown"] == 2 and out["matched"] > 2 and "more" in out
    assert all(f["cite"].startswith("[[documents/") for f in out["facts"])
    figure = json.loads(tools.facts(contains="48600000"))          # no separators finds $48,600,000
    assert figure["matched"] and all("48,600,000" in f["fact"] for f in figure["facts"])
    dated = json.loads(tools.facts(date_from="2022-04", date_to="2022-04"))
    # A date given only as a year overlaps the month, so it counts as in range.
    assert dated["facts"] and all((f["date"] or f["document_date"]) in ("2022", "2022-04") or
                                  (f["date"] or f["document_date"]).startswith("2022-04") for f in dated["facts"])
    with pytest.raises(ValueError, match="at least one filter"):
        tools.facts()


def test_read_page_returns_the_page_and_its_facts(tools, vault):
    sha, rec = _doc(vault)
    page = entity_facts.FactIndex(vault).document_facts(sha)[0]["page"]
    fulltext.add_document(vault, rec["filename"], sha, [{"page": page, "markdown": "The page's own words."}])
    out = json.loads(tools.read_page(rec["title"], page))
    assert out["pages"][0]["text"] == "The page's own words." and out["pages"][0]["facts"]
    assert "no page 999" in pytest.raises(ToolError, tools.read_page, rec["filename"], 999).value.args[0]


def _committed(vault, sha):
    """A document's stored extraction, to add facts to."""
    path = vault / ".watchdog" / "extracted" / f"{sha}.json"
    return path, json.loads(path.read_text())


def _with_facts(vault, sha, facts):
    path, art = _committed(vault, sha)
    art["document"]["key_facts"] = facts
    path.write_text(json.dumps(art))
    entity_facts.clear_cache()


def test_read_page_lists_every_fact_on_the_page(tools, vault):
    """D462: it used to stop at twelve without saying so."""
    sha, rec = _doc(vault)
    _with_facts(vault, sha, [{"fact": f"Payment number {n} was made.", "page": 1, "entities": []} for n in range(31)])
    fulltext.add_document(vault, rec["filename"], sha, [{"page": 1, "markdown": "A register."}])
    page = json.loads(tools.read_page(rec["title"], 1))["pages"][0]
    assert len(page["facts"]) == 31 and "facts_more" not in page


def test_a_page_with_more_facts_than_fit_says_so_and_facts_lists_them_all(tools, vault):
    sha, rec = _doc(vault)
    _with_facts(vault, sha, [{"fact": f"Payment {n}: " + "w" * 300, "page": 1, "entities": []} for n in range(150)])
    fulltext.add_document(vault, rec["filename"], sha, [{"page": 1, "markdown": "A register."}])
    raw = tools.read_page(rec["title"], 1)
    out = json.loads(raw)
    page = out["pages"][0]
    assert len(raw) < session_tools.SEARCH_MAX_CHARS and "facts_note" in out
    assert len(page["facts"]) + page["facts_more"] == 150
    seen, start = [], 0
    while start is not None:
        got = json.loads(tools.facts(documents=[rec["title"]], page=1, limit=200, start=start))
        seen += [f["id"] for f in got["facts"]]
        start = got.get("next_start")
    assert len(seen) == len(set(seen)) == 150
    with pytest.raises(ValueError, match="exactly one document"):
        tools.facts(entity="robert-delacroix", page=1)


def test_a_page_too_long_for_one_reply_can_be_read_to_its_end(tools, vault):
    sha, rec = _doc(vault)
    text = "".join(f"{n:08d} " for n in range(12_000))
    fulltext.add_document(vault, rec["filename"], sha, [{"page": 1, "markdown": text}])
    got, start = "", 0
    while start is not None:
        raw = tools.read_page(rec["title"], 1, start=start)
        out = json.loads(raw)
        assert len(raw) < session_tools.SEARCH_MAX_CHARS
        got += out["pages"][0]["text"]
        assert bool(out["pages"][0]["facts"]) is (start == 0)        # listed once, with the first part
        start = out.get("next_start")
        assert start is None or out["next_page"] == 1
    assert got == text.strip() or got == text
    with pytest.raises(ToolError, match="past its end"):
        tools.read_page(rec["title"], 1, start=len(text) + 5)


def test_read_page_goes_past_pages_without_text(tools, vault):
    sha, rec = _doc(vault)
    reg = vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(reg.read_text())
    docs[sha]["page_count"] = 9
    reg.write_text(json.dumps(docs))
    fulltext.add_document(vault, rec["filename"], sha,
                          [{"page": 1, "markdown": "One."}, {"page": 7, "markdown": "Seven."}])
    out = json.loads(tools.read_page(rec["title"], 1, 3))
    assert out["pages_without_text"] == [2, 3] and out["next_page"] == 7
    out = json.loads(tools.read_page(rec["title"], 2, 6))
    assert out["pages"] == [] and out["next_page"] == 7
    out = json.loads(tools.read_page(rec["title"], 7, 8))
    assert "next_page" not in out and "No page after 8" in out["end"]


def test_facts_finds_a_whole_figure_only(tools, vault):
    sha, rec = _doc(vault)
    _with_facts(vault, sha, [{"fact": f"The fee was {x}.", "page": 1, "entities": []}
                             for x in ("$5,000", "$4,125,000", "$5,000.00", "$5,000.75", "15,000", "$50,000", "5000 in 2022")])
    found = [f["fact"] for f in json.loads(tools.facts(contains="5,000", documents=[rec["title"]]))["facts"]]
    assert found == ["The fee was $5,000.", "The fee was $5,000.00.", "The fee was 5000 in 2022."]


def test_facts_says_when_a_date_range_leaves_undated_facts_out(tools, vault):
    sha, rec = _doc(vault)
    path, art = _committed(vault, sha)
    art["document"].pop("date_of_document", None)
    path.write_text(json.dumps(art))
    reg = vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(reg.read_text())
    docs[sha]["date_of_document"] = None
    reg.write_text(json.dumps(docs))
    _with_facts(vault, sha, [{"fact": "Dated.", "page": 1, "date": "2022-01-01"}, {"fact": "Undated.", "page": 1}])
    out = json.loads(tools.facts(documents=[rec["title"]], date_from="1900"))
    assert out["matched"] == 1 and out["undated"].startswith("1 more fact(s)")


def test_two_documents_with_one_filename_keep_their_own_facts_in_search(tools, vault, monkeypatch):
    reg = vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(reg.read_text())
    a, b = list(docs)[:2]
    docs[b]["filename"] = docs[a]["filename"]
    reg.write_text(json.dumps(docs))
    entity_facts.clear_cache()
    page = entity_facts.FactIndex(vault).document_facts(b)[0]["page"]
    monkeypatch.setattr(embed, "index_stats", lambda v: {"passages": 1, "notes": 0, "total": 1})
    monkeypatch.setattr(embed, "search", lambda v, q, scope="all", **kw: [] if scope != "corpus" else [
        {"filename": docs[a]["filename"], "doc": b[:16], "page": page, "text": "x", "score": 0.5}])
    hit = json.loads(tools.search("Zanzibarquay"))["passages"][0]
    assert hit["note"] == docs[b]["document_note"] and hit["facts"]
    assert all(f["id"].split(":")[2] == b[:12] or f["cite"].startswith(f"[[{docs[b]['document_note']}#") for f in hit["facts"])


def test_show_excerpt_checks_the_words_are_on_the_page(tools, vault):
    sha, rec = _doc(vault)
    fulltext.add_document(vault, rec["filename"], sha, [{"page": 2, "markdown": "The contract value is\n$48,600,000 — firm."}])
    out = json.loads(tools.show_excerpt(rec["filename"], 2, "contract value is $48,600,000 - firm", "The value"))
    assert out["shown"] and out["sha"] == sha and out["page"] == 2 and out["caption"] == "The value"
    with pytest.raises(ToolError, match="not on page 2"):
        tools.show_excerpt(rec["filename"], 2, "a different figure")


def test_save_page_needs_a_title_keeps_the_notes_and_returns_the_link(tools, vault):
    page = "---\ntitle: Who controls Northgate\nquestion: Who?\n---\n\n## Answer\n\nNobody yet.\n"
    with pytest.raises(ToolError, match="title"):
        tools.save_page("queries/who-controls.md", "## Answer\n")
    with pytest.raises(ToolError, match="queries/<slug>.md"):
        tools.save_page("entities/person/x.md", page)
    out = json.loads(tools.save_page("queries/who-controls.md", page))
    assert out["created"] and out["link"] == "[[queries/who-controls|Who controls Northgate]]"
    saved = (vault / "queries" / "who-controls.md").read_text()
    assert "## Notes" in saved                                     # a new page gets the section
    (vault / "queries" / "who-controls.md").write_text(saved.replace("never overwritten. -->", "never overwritten. -->\nMy lead."))
    json.loads(tools.save_page("queries/who-controls.md", page + "\n## Notes\n\nOverwritten?\n"))
    text = (vault / "queries" / "who-controls.md").read_text()
    assert "My lead." in text and "Overwritten?" not in text


# ── view_page (D416) ────────────────────────────────────────────────────────────────────────

def test_view_page_returns_the_page_as_an_image(tools, vault):
    pytest.importorskip("pypdfium2")
    import base64
    _, rec = _doc(vault)
    out = tools.view_page(rec["filename"], 1)
    text, image = out["content"]
    info = json.loads(text["text"])
    assert info["page"] == 1 and info["read_by"] in ("text layer", "OCR")
    assert image["type"] == "image" and image["mimeType"] in ("image/png", "image/jpeg")
    data = base64.b64decode(image["data"])
    from PIL import Image
    import io
    with Image.open(io.BytesIO(data)) as im:
        assert max(im.size) <= session_tools.VIEW_LONG_EDGE
    with pytest.raises(ToolError, match="no page 99"):
        tools.view_page(rec["filename"], 99)


def test_view_page_draws_an_image_original_and_refuses_a_file_without_pages(tools, vault):
    pytest.importorskip("pypdfium2")
    docs = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())
    png = next(d for d in docs.values() if d["filename"].endswith(".png"))
    assert tools.view_page(png["filename"], 1)["content"][1]["type"] == "image"
    sha, rec = next((s, d) for s, d in docs.items() if d["filename"].endswith(".pdf"))
    text = vault / "morgue" / "notes.txt"
    text.write_text("plain")
    docs[sha] = {**rec, "morgue_path": "morgue/notes.txt"}
    (vault / ".watchdog" / "registry" / "documents.json").write_text(json.dumps(docs))
    with pytest.raises(ToolError, match="no fixed pages"):
        tools.view_page(rec["filename"], 1)


def test_view_page_result_passes_through_the_server_as_an_image(tools, vault):
    pytest.importorskip("pypdfium2")
    _, rec = _doc(vault)
    out = asyncio.run(session_tools.call(tools, "view_page", {"document": rec["filename"], "page": 1}))
    assert [c["type"] for c in out["content"]] == ["text", "image"] and not out.get("is_error")


def test_read_page_says_how_each_page_was_read(tools, vault):
    sha, rec = _doc(vault)
    fulltext.add_document(vault, rec["filename"], sha, [{"page": 1, "markdown": "One."}, {"page": 2, "markdown": "Two."}])
    docs = json.loads((vault / ".watchdog" / "registry" / "documents.json").read_text())
    docs[sha]["unreadable_text"] = {"pages": [2], "page_count": 2}
    (vault / ".watchdog" / "registry" / "documents.json").write_text(json.dumps(docs))
    out = json.loads(tools.read_page(rec["filename"], 1, 2))
    assert [p["read_by"] for p in out["pages"]] == ["text layer", "unreadable text"]
    assert "view_page" in out["reading_note"]


def test_collapsed_tables_are_long_pages_of_table_rows():
    from watchdog.session_lookup import collapsed_tables
    prose = "A sentence of ordinary text on the page. " * 40
    row = "| Payroll Pension | 7 8 | (4,763) (4,322) |" + " " * 40
    pages = [{"page": n, "text": prose} for n in range(1, 6)]
    table = {"page": 6, "text": "\n".join([row] * 20)}                 # an ordinary table
    collapsed = {"page": 7, "text": "\n".join([row] * 80)}
    long_prose = {"page": 8, "text": prose * 4}
    assert collapsed_tables([*pages, table, collapsed, long_prose]) == {7}
    assert collapsed_tables([table, collapsed]) == set()               # nothing to compare with
    assert collapsed_tables([]) == set()


def test_read_page_points_to_pages_whose_text_lost_something(tools, vault):
    sha, rec = _doc(vault)
    prose, row = "Ordinary text on the page. " * 40, "| Payroll Pension | 7 8 | (31,310) |"
    fulltext.add_document(vault, rec["filename"], sha, [
        {"page": 1, "markdown": prose}, {"page": 2, "markdown": "\n".join([row] * 120)},
        {"page": 3, "markdown": prose}, {"page": 4, "markdown": prose}])
    path = vault / ".watchdog" / "extracted" / f"{sha}.json"
    ext = json.loads(path.read_text())
    ext["document"]["ocr_unsure_pages"] = [3]
    path.write_text(json.dumps(ext))
    out = json.loads(tools.read_page(rec["filename"], 1, 4))
    assert [("ran together" in p.get("view", ""), "unsure" in p.get("view", "")) for p in out["pages"]] == [
        (False, False), (True, False), (False, True), (False, False)]
    assert "view_page" in out["view_note"]
    # A Word file has no page image to look at.
    reg = vault / ".watchdog" / "registry" / "documents.json"
    docs = json.loads(reg.read_text())
    docs[sha]["morgue_path"] = "morgue/report.docx"
    docs[sha]["page_count"] = 4
    reg.write_text(json.dumps(docs))
    out = json.loads(tools.read_page(rec["filename"], 1, 2))
    assert not any("view" in p for p in out["pages"]) and "view_note" not in out


def test_a_page_that_cannot_be_drawn_is_one_sentence(tmp_path):
    from watchdog import page_image
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"%PDF-1.4 not really")
    assert page_image.main([str(bad), "1", "800"]) == 2


def test_save_page_refuses_a_folder_that_links_outside_the_investigation(tools, vault, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    shutil.rmtree(vault / "wiki", ignore_errors=True)
    (vault / "wiki").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ToolError, match="isn't a page inside"):
        tools.save_page("wiki/escape.md", "---\ntitle: T\n---\nBody\n")
    assert not list(outside.iterdir())


def test_save_page_updates_an_existing_page_under_its_own_name(tools, vault):
    (vault / "wiki").mkdir(exist_ok=True)
    (vault / "wiki" / "Land Deal.md").write_text("---\ntitle: Land deal\n---\nOld\n\n## Notes\n\nMine.\n")
    out = json.loads(tools.save_page("wiki/Land Deal.md", "---\ntitle: Land deal\n---\nNew\n"))
    assert not out["created"] and "Mine." in (vault / "wiki" / "Land Deal.md").read_text()
    with pytest.raises(ToolError, match="slug"):
        tools.save_page("wiki/New Page.md", "---\ntitle: T\n---\nBody\n")      # a new page needs a slug


def test_exact_search_filtered_to_many_documents_filters_after_the_query(vault, monkeypatch):
    sha, rec = _doc(vault)
    fulltext.add_document(vault, rec["filename"], sha, [{"page": 1, "markdown": "Zanzibarquay."}])
    monkeypatch.setattr(fulltext, "_KEYS_IN_SQL", 1)
    hits = fulltext.search(vault, "Zanzibarquay", keys={sha, "other-sha"})
    assert [h["key"] for h in hits] == [sha]
    assert fulltext.search(vault, "Zanzibarquay", keys={"other-sha", "third"}) == []


def test_the_facts_fold_never_joins_numbers_parted_by_a_plain_space():
    from watchdog import session_lookup
    assert session_lookup.fold("Note 5 120,000") == "note 5 120000"
    assert session_lookup.fold("$41,306,825") == "$41306825"


# ── saved pages keep what Claude wrote, and need a source (D465) ──────────────────────────

_PAGE = "---\ntitle: Who controls Northgate\n---\n\n## Answer\n\n{answer}\n\n## Notes\n\n{notes}"


def test_sections_written_after_the_notes_are_moved_above_them(tools, vault):
    tools.save_page("queries/n.md", _PAGE.format(answer="Q1.", notes=""))
    page = vault / "queries" / "n.md"
    page.write_text(page.read_text().rstrip() + "\n\nMy note.\n\n## My own heading\n\nMine.\n")
    again = _PAGE.format(answer="Q1 and more.", notes="My note.\n\n## My own heading\n\nMine.\n\n## Update\n\nQ2 NEW\n")
    out = json.loads(tools.save_page("queries/n.md", again))
    text = page.read_text()
    assert out["moved_above_notes"]["sections"] == ["Update"] and "left_out" not in out
    assert text.index("Q2 NEW") < text.index("## Notes") < text.index("My note.") < text.index("## My own heading")
    assert text.count("Mine.") == 1 and text.count("Q2 NEW") == 1


def test_text_written_in_the_reporters_notes_is_reported_not_dropped_silently(tools, vault):
    tools.save_page("queries/n.md", _PAGE.format(answer="Q1.", notes=""))
    out = json.loads(tools.save_page("queries/n.md", _PAGE.format(answer="Q1.", notes="Claude was here.")))
    assert out["left_out"]["text"] == "Claude was here." and "Claude was here" not in (vault / "queries/n.md").read_text()
    out = json.loads(tools.save_page("queries/n.md", _PAGE.format(answer="Q1.", notes="<!-- x -->\n")))
    assert "left_out" not in out


@pytest.mark.parametrize("answer,flagged", [
    ("The city paid $4,125,000 on 8 February 2022.", True),
    ("The city paid 12% more.", True),
    ("Nobody recorded who controls it.", False),
    ("The city paid $4,125,000 (minutes.pdf, p. 3).", False),
    ("The city paid $4,125,000 ([[documents/council-minutes-2022-02-08|Minutes]]).", False),
    ("The register lists 14 (https://example.org, read 2026-01-02).", False),
])
def test_a_page_of_figures_with_no_source_is_sent_back(tools, answer, flagged):
    out = json.loads(tools.save_page("queries/f.md", _PAGE.format(answer=answer, notes="")))
    assert ("no_citations" in (out.get("fix") or {})) is flagged
    assert ("First fix" in out["tell_the_reporter"]) is flagged
