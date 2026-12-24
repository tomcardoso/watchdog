"""Named guard tests for ARCHITECTURE.md §15's invariants (I1-I12), #349.

Each test name starts with the invariant id it guards (`test_I1_...`, `test_I2_...`, etc.), so
a failing rule shows up as a specific, named red bar instead of relying on code review to catch
a regression. This file exists to make the rule -> test mapping explicit; it does not replace
the broader unit coverage those modules already have elsewhere (some overlap with existing
tests is expected and fine).

Deliberately NOT guarded here, and why:

- **I1's `document.summary` grounding.** ARCHITECTURE §15 is explicit that this is "a prompt
  instruction, not a verified postcondition" — no code checks the digest's claims against
  `key_facts`, so there is nothing mechanical to assert. A hallucinated summary claim would not
  be caught by any test, guard or otherwise.
- **I2's "chew costs no API tokens" as a cost claim.** The import-graph and monkeypatched-socket
  guards below verify no network *library* is reachable/usable from the chew path; they cannot
  prove the absence of a cost line item, which is a billing fact, not a code property.
- **I3's "skills are read directly from the package, never duplicated on disk by a background
  process."** Covered here only at the two boundaries that matter mechanically (classifier index
  contents, and vault creation not copying `skills/records/`). We do not re-guard the merge
  semantics between package and user skill directories — `tests/test_skills_catalog.py` already
  covers that in detail and this file does not duplicate it.
- **I4's provider-side interpretation of the `effort` knob** (e.g. that Haiku silently drops it).
  That is provider behaviour, already covered in `tests/test_model_client.py`; the guard below
  only asserts the *pipeline* never changes what it asks for on retry.
- **I5's Claude Code research session itself** (the `/watchdog-research` skill that curates
  URLs) is a separate, uncapturable process — nothing in this repo can mechanically assert what
  an interactive session does. The guard below instead asserts the deterministic Python side of
  the boundary: `pipeline/research.py`'s enumerable write paths never touch vault notes.
- **I6's metadata allowlisting and length caps** are exercised where the parsers live —
  `tests/test_file_metadata.py`. Only the defusedxml rule is guarded here, statically.
- **I8 (transcribe, don't correct)** is a prompt instruction with no ground truth to check a
  transcribed value against, exactly like I1's summary grounding.
- **I9** is guarded at the colour gate and at the import-time colour constants every styled
  string uses, so piped output carries no escape bytes. Its "`--json` is plain even on a real
  terminal" half is not guarded here: that would need a pseudo-terminal at import time. The
  `--json` output tests in `tests/test_cli.py` cover the payloads, without a terminal.
- **I10** is guarded statically: no module of the desktop app's backend calls a pipeline entry
  point that writes a vault; those run only inside operations, in the worker. That the app builds
  no command line is `tests/test_worker.py::test_no_app_path_builds_a_watchdog_command_line`. Its
  other half — the app keeps the gates — lives in the app's own code (gui/) and its end-to-end
  test, not here.

I2's runtime guard was confirmed to run hermetically (the direct-text preprocessing path does
not import Docling), so both the static and runtime layers described in the issue are present.
"""

import asyncio
import ast
import importlib.resources
import json
import socket
from pathlib import Path

from watchdog import model_client as mc
from watchdog import skills_catalog as sc
from watchdog.pipeline import orchestrate, preprocess, research
from tests.keys_support import item, stored  # noqa: F401

_SRC = Path(__file__).resolve().parents[1] / "src" / "watchdog"


# ── I1 — deterministic code writes; the model only reasons ───────────────────

def test_I1_stamp_document_overrides_every_model_lied_field():
    """`_stamp_document` is the single place identity/provenance/derived fields are set. Build a
    fake extraction where the model lies about every field it stamps, and confirm the pipeline's
    own values win on all of them — sha256, filename, original_path, page_count, record_skill,
    record_skill_hash, extract_model, extract_effort, source/obtained (from the sidecar), and
    the derived morgue_document_type/morgue_entity_id."""
    pf = {"filename": "real.pdf", "original_path": "incoming/real.pdf",
          "page_count": 7, "pages": [{}],
          "sidecar": "source: FOI A-2026-001\nobtained: 2026-01-02\n"}

    lied_extraction = {
        "document": {
            "sha256": "0" * 64,                       # model's fabricated hash
            "filename": "totally-different.pdf",
            "original_path": "incoming/elsewhere.pdf",
            "page_count": 999,
            "record_skill": "wrong-skill.md",
            "record_skill_hash": "deadbeefdead",
            "extract_model": "claude-opus-9000",
            "extract_effort": "ultra",
            "source": "the model made this up",
            "obtained": "1999-01-01",
            "document_type": "Some Type",
        },
        "morgue_document_type": "some-other-slug",
        "morgue_entity_id": "Acme Corp/subsidiary",   # would break the morgue path if kept raw
    }

    orchestrate._stamp_document(
        lied_extraction, sha="realsha256", pf=pf, skill_label="court-documents.md",
        skill_text="SKILL BODY", extract_model="sonnet", extract_effort="low",
    )

    d = lied_extraction["document"]
    assert d["sha256"] == "realsha256"
    assert d["filename"] == "real.pdf"
    assert d["original_path"] == "incoming/real.pdf"
    assert d["page_count"] == 7
    assert d["record_skill"] == "court-documents.md"
    assert d["record_skill_hash"] != "deadbeefdead"
    assert d["extract_model"] == mc.resolve_model_id("sonnet")
    assert d["extract_effort"] == "low"
    assert d["source"] == "FOI A-2026-001"           # sidecar wins, not the model's claim
    assert d["obtained"] == "2026-01-02"
    assert lied_extraction["morgue_document_type"] == "some-type"     # derived, not "some-other-slug"
    assert lied_extraction["morgue_entity_id"] == "acme-corp-subsidiary" or \
        "/" not in lied_extraction["morgue_entity_id"]


# ── I2 — local-first preprocessing, no source-doc egress ──────────────────────

_NETWORK_LIBS = {"httpx", "requests", "aiohttp", "anthropic", "openai", "urllib.request"}


def _module_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:            # module level only — lazy imports inside functions are fine
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_I2_chew_path_imports_no_network_library_at_module_level():
    """Static guard: none of the chew-path modules (preprocess.py, preprocess_batch.py, and the
    watchdog.* modules they import) may import a network library at module level. Docling/OCR
    imports are lazy (inside functions) specifically so the module can be imported, and its
    direct-text path exercised, without ever touching the network — this guard would catch a
    regression that hoisted one of those imports to module scope, or added a new one."""
    chew_files = [
        _SRC / "pipeline" / "preprocess.py",
        _SRC / "pipeline" / "preprocess_batch.py",
        _SRC / "progress.py",   # imported by preprocess_batch
    ]
    for f in chew_files:
        imports = _module_level_imports(f)
        offending = {
            lib for lib in _NETWORK_LIBS
            if any(mod == lib or mod.startswith(lib + ".") for mod in imports)
        }
        assert not offending, f"{f} imports network library at module level: {offending}"


def test_I2_direct_text_preprocessing_survives_no_network(tmp_path, monkeypatch):
    """Runtime guard: with socket creation itself disabled, the direct-text chew path (used for
    .txt/.md/etc, no Docling/OCR involved) still succeeds end to end. This is the closest thing to
    proof that a source document never needs the network to be chewed."""
    def _blocked(*a, **k):
        raise AssertionError("network access attempted during local preprocessing")

    monkeypatch.setattr(socket, "socket", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)

    doc = tmp_path / "note.txt"
    doc.write_text("hello from a source document\n", encoding="utf-8")

    result = preprocess.process_direct_text(doc)
    assert result["pages"][0]["markdown"] == "hello from a source document\n"
    assert result["metadata"]["source_type"] == "direct_text"


# ── I3 — skills/prompts are global, never per-vault; prompts never leak into the index ────

def test_I3_prompt_templates_never_appear_in_skills_catalog():
    """prompts/ holds prompt *templates* (extract/synthesis/briefing/etc instructions to the
    model) — a structurally different thing from record skills (domain knowledge loaded by
    /ingest). Nothing under src/watchdog/prompts/ should ever surface as a catalog entry or in
    the classifier index text handed to the model."""
    prompt_names = {
        p.stem for p in (_SRC / "prompts").iterdir()
        if p.name.endswith(".md") and not p.name.startswith("_")
    }
    assert prompt_names, "expected at least one prompt template to check against"

    catalog_names = set(sc.catalog().keys())
    assert not (prompt_names & catalog_names)

    index = sc.build_index()
    for name in prompt_names:
        assert f"`{name}.md`" not in index


def test_I3_fresh_vault_copies_no_record_skills_directory(tmp_path, monkeypatch):
    """Creating a vault installs the per-vault Claude Code command skills (workflow slash
    commands like /watchdog-query) but must never copy the global record-skills directory
    (src/watchdog/skills/records/) onto disk anywhere under the vault — those stay
    package-resident and are read live via watchdog.skills_catalog (D21)."""
    from watchdog.ops.projects import create

    monkeypatch.setattr("watchdog.config.HOME", tmp_path / "home")
    vault = create("Fresh", parent=tmp_path / "vault")
    commands_dir = vault / ".claude" / "commands"

    installed = {p.name for p in commands_dir.glob("*.md")}
    assert installed, "expected a new investigation to have at least one command file"

    record_skill_names = {
        p.name for p in (importlib.resources.files("watchdog") / "skills" / "records").iterdir()
        if p.name.endswith(".md")
    }
    assert not (installed & record_skill_names)
    assert not (commands_dir / "records").exists()
    # no "records" directory should exist anywhere under the new vault
    assert not any(p.name == "records" for p in vault.rglob("*") if p.is_dir())


# ── I4 — configured model and effort only; no automatic escalation ───────────

class _FakeBackend:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    async def __call__(self, prompt, model_id, schema, api_key, max_tokens, effort=None):
        self.calls.append({"model_id": model_id, "effort": effort})
        return self.outputs.pop(0)


def test_I4_retry_after_invalid_json_keeps_same_model_and_effort(monkeypatch):
    """A failed call retries on the *same* model at the *same* effort — never escalating either
    knob to recover. Feed acomplete_json one invalid-JSON response then a valid one and assert
    both attempts hit the identical model id and effort."""
    monkeypatch.setattr(mc.auth, "resolve_auth",
                        lambda *a, **k: {"mode": "api-key", "key": "sk-ant-x"})
    backend = _FakeBackend(
        {"text": "not json", "usage": {"input_tokens": 10}, "cost_usd": 0.01},
        {"text": '{"name": "Acme"}', "usage": {"input_tokens": 10}, "cost_usd": 0.01},
    )
    monkeypatch.setitem(mc._ABACKENDS, "claude-api", backend)

    schema = {"type": "object", "properties": {"name": {"type": "string"}},
              "required": ["name"], "additionalProperties": False}

    result = asyncio.run(mc.acomplete_json(
        task="extract", prompt="p", schema=schema, model="sonnet", effort="low"))

    assert result.attempts == 2
    assert len(backend.calls) == 2
    models = {c["model_id"] for c in backend.calls}
    efforts = {c["effort"] for c in backend.calls}
    assert len(models) == 1, f"model changed across retry attempts: {backend.calls}"
    assert len(efforts) == 1, f"effort changed across retry attempts: {backend.calls}"


# ── I5 — research output re-enters via incoming/, never a direct vault write ─────────

def test_I5_research_deposit_never_writes_outside_incoming(tmp_path):
    """pipeline/research.py is the deterministic egress gate behind /watchdog-research — its
    model boundary is a separate, uncapturable Claude Code session (nothing to mock in-process),
    so this guards the Python side: deposit_one's only writes are the source document and its
    .yml sidecar under incoming/. Pre-seed vault notes research must never touch, run a deposit,
    and assert none of them changed."""
    vault = tmp_path / "vault"
    sentinels = {
        "entities" / Path("person") / "jane-doe.md": "# Jane Doe\noriginal content\n",
        Path("timeline.md"): "# Timeline\noriginal content\n",
        Path("hot.md"): "# Hot\noriginal content\n",
        Path("context.md"): "# Context\noriginal content\n",
    }
    for rel, content in sentinels.items():
        p = vault / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    def _fetch(url, **kwargs):
        return b"plain text body", "text/plain", url

    path = research.deposit_one(vault, "https://example.com/doc", title="A Doc",
                                fetcher=_fetch)

    assert path.parent == vault / "incoming"
    for rel, content in sentinels.items():
        assert (vault / rel).read_text(encoding="utf-8") == content, \
            f"{rel} was modified by a research deposit"


# ── I7 — the vault mutates only at the finalize commit ───────────────────────

def _committed_state(vault: Path) -> dict:
    """A snapshot of the *committed* vault surface — the state write_vault produces at commit,
    excluding the staging/bookkeeping under `.watchdog/` that extraction legitimately touches
    (the staged artifact, the queue, the run lock/log/usage)."""
    reg = vault / ".watchdog" / "registry"
    notes = sorted(
        p.relative_to(vault).as_posix()
        for sub in ("entities", "documents", "morgue")
        for p in (vault / sub).rglob("*") if p.is_file()
    )
    briefings = (vault / "briefings")
    return {
        "entities.json":  (reg / "entities.json").read_text(encoding="utf-8"),
        "documents.json": (reg / "documents.json").read_text(encoding="utf-8"),
        "notes":          notes,
        "timeline":       (vault / "timeline.md").exists(),
        "briefings":      sorted(p.name for p in briefings.glob("*")) if briefings.exists() else [],
    }


def test_I7_vault_unmutated_until_the_finalize_commit(tmp_path, monkeypatch):
    """Extraction stages a durable artifact and writes no committed vault state: after an
    extract-only run (`skip_finalize`), entity/document notes, the morgue, the registries,
    timeline and briefings are exactly what a fresh vault had — only the staged artifact appeared.
    The commit pass at finalize is the sole writer of that state (D126-D129)."""
    from tests.test_write_vault import make_vault
    from tests.test_orchestrate import _queue_doc, _mock, _extraction

    vault = make_vault(tmp_path)
    _queue_doc(vault, text="Acme Corp filed an annual report.")
    _mock(monkeypatch, extraction=_extraction())

    before = _committed_state(vault)
    asyncio.run(orchestrate.run(vault, skip_finalize=True))

    # Extraction ran and staged a durable artifact...
    assert (vault / ".watchdog" / "extracted" / "abc123.json").exists()
    # ...but touched nothing in the committed vault. This is the invariant.
    assert _committed_state(vault) == before, \
        "extraction mutated committed vault state before the commit pass (I7 violated)"

    # And the commit pass at finalize is what actually populates the vault — so the guard above
    # is asserting on a fixture that genuinely produces state, just later (not a vacuous pass).
    asyncio.run(orchestrate.finalize(vault, post_model="haiku"))
    assert _committed_state(vault) != before
    assert json.loads((vault / ".watchdog" / "registry" / "entities.json").read_text())


# ── I6 — anything parsed out of a source document is untrusted input ─────────

def test_I6_no_module_parses_xml_with_the_stdlib():
    """The stdlib XML parsers expand internal entities (a crafted .docx is a billion-laughs
    bomb); source-document XML goes through defusedxml. No module may import them, at any level."""
    stdlib_xml = ("xml.etree", "xml.dom", "xml.sax", "xml.parsers")
    for f in _SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                    else [node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            bad = [m for m in mods if m == "xml" or m.startswith(stdlib_xml)]
            assert not bad, f"{f.relative_to(_SRC)} imports stdlib XML: {bad}"


# ── I9 — output is plain text ─────────────────────────────────────────────────

def test_I9_no_module_writes_terminal_escape_codes():
    """Operations report through the worker's line protocol and the app shows the lines as text,
    so nothing in the package emits an ANSI escape sequence. The only escapes allowed are inside
    the patterns that strip them from third-party output."""
    import re
    escape = re.compile(r"\\x1b|\\033|\\u001b")
    offenders = []
    for f in sorted(_SRC.rglob("*.py")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if escape.search(line) and "_ANSI = re.compile" not in line:
                offenders.append(f"{f.relative_to(_SRC)}: {line.strip()}")
    assert not offenders, offenders


# ── I10 — the app's mutations go through library operations ───────────────────

def test_I10_the_app_backend_never_calls_a_vault_writing_entry_point():
    """The app changes a vault by running an operation in the worker (`watchdog.gui.jobs`, D298)
    or through a small library write in-process. Calling the pipeline's writers from the backend
    itself would skip the worker's isolation and the operation's own locks and gates. `demo*.py`
    is exempt: it builds the fictional demo investigation by running the real pipeline, which is
    the point of it."""
    import re
    from pathlib import Path
    import watchdog.gui as gui
    writers = re.compile(r"\b(?:orchestrate\.(?:run|finalize)|write_vault\.run|merge_entities\.run|"
                         r"contradiction\.run|_commit_pending|write_entity\.run)\s*\(")
    root = Path(gui.__file__).parent
    offenders = [f"{p.relative_to(root)}: {m.group(0)}"
                 for p in sorted(root.rglob("*.py")) if not p.name.startswith("demo")
                 for m in writers.finditer(p.read_text(encoding="utf-8"))]
    assert not offenders, offenders



# ── I12: entity merges are tiered and recorded (D279) ─────────────────────────────────────────

def test_I12_a_person_is_never_folded_on_a_name_alone(tmp_path):
    """Same slug, same full name, nothing else in common: two records stay two, for the reconcile
    model or the reporter to decide."""
    from tests.test_identity import _commit, _person, _registry, _stage
    from tests.test_write_vault import make_vault
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_person("john-smith", "John Smith")])
    _commit(vault, ["sha-a"])
    _stage(vault, tmp_path, "sha-b", [_person("john-smith", "John Smith")])
    _commit(vault, ["sha-b"])
    assert sum(1 for e in _registry(vault).values() if e["name"] == "John Smith") == 2


def test_I12_every_automatic_fold_is_recorded_in_the_merge_log(tmp_path):
    """Every entity the fold moves onto another (an alias match here) leaves a merge-log entry
    naming both records, the tier and the rule."""
    import json as _json
    from tests.test_identity import _commit, _org, _stage
    from tests.test_write_vault import make_vault
    vault = make_vault(tmp_path)
    _stage(vault, tmp_path, "sha-a", [_org("ey", "Ernst & Young LLP", ["Ernst and Young LLP"])])
    _stage(vault, tmp_path, "sha-b", [_org("ernst-young", "Ernst and Young LLP")])
    _commit(vault, ["sha-a", "sha-b"])
    log = _json.loads((vault / ".watchdog" / "registry" / "merges.json").read_text())
    entry = next(m for m in log["merges"] if m["merged"]["id"] == "ernst-young")
    assert (entry["keep"]["id"], entry["tier"], entry["decided_by"]) == ("ey", "high", "rule")
    assert entry["rule"] and entry["occurrences"][0]["documents"] == ["sha-b"]


def test_I13_model_prose_is_never_an_input_and_notes_rebuild_from_facts(tmp_path):
    """An entity's stored AI summary reaches neither synthesis nor the contradiction check, both of
    which read the entity's facts; and its note rebuilds, facts and summary, from stored data."""
    import json as _json
    from watchdog.pipeline import entity_notes, reconcile, synthesis_bundle
    from watchdog.pipeline.write_vault import run as wv_run
    from tests.test_write_vault import make_extraction, make_vault
    vault = make_vault(tmp_path)
    (vault / "incoming" / "test-doc.pdf").write_text("dummy")
    wv_run(make_extraction(tmp_path), vault)
    wv_run(make_extraction(tmp_path, {"document": {"sha256": "def456", "filename": "two.pdf"}}), vault)
    (vault / "watchlist.md").write_text("Alice Smith\n")       # so a run summarizes the record (D511)
    reg = vault / ".watchdog" / "registry" / "entities.json"
    ents = _json.loads(reg.read_text())
    ents["alice-smith"]["synthesis"] = {"summary": "PROSE-ONLY-CLAIM about Alice.", "analysis": "",
                                        "by": "model"}
    reg.write_text(_json.dumps(ents))

    synth = _json.dumps(synthesis_bundle.build_bundle(vault, ["def456"]))
    assert "Smith is listed as director" in synth and "PROSE-ONLY-CLAIM" not in synth
    ledger = _json.dumps(reconcile.build_bundle(vault, ["def456"])["entities"])
    assert "Smith is listed as director" in ledger and "PROSE-ONLY-CLAIM" not in ledger

    note = vault / "entities" / "person" / "alice-smith.md"
    note.unlink()
    entity_notes.rebuild(vault, index_search=False)
    text = note.read_text()
    assert "## Summary\n\nPROSE-ONLY-CLAIM about Alice." in text
    assert text.index("## Summary") < text.index("## Facts")
    assert "Smith is listed as director" in text.split("## Facts", 1)[1]


# ── I16: a model call never bills an account the investigation did not choose (D290) ─────────

def test_I16_a_missing_chosen_key_never_falls_back(tmp_path, monkeypatch):
    """Every path that would send the provider's key stops, naming the key; none uses the default."""
    import asyncio
    import pytest
    from watchdog import model_client as mc
    from watchdog import auth
    from watchdog.gui import chat
    from watchdog.gui.rpc import RpcError
    monkeypatch.setattr("watchdog.config.HOME", tmp_path / "home")
    for p in auth.PROVIDERS.values():
        monkeypatch.delenv(p["env"], raising=False)
    vault = tmp_path / "case"
    (vault / ".watchdog").mkdir(parents=True)
    auth.save_state({"mode": "api-key", "keys": stored(openai="sk-default-1234567890",
                                                     anthropic="sk-ant-default-1234567890")})
    for provider in ("openai", "anthropic"):
        kid = auth.add_key(provider, "Globe", f"sk-{provider}-globe-1234567890")
        auth.choose_key(vault, provider, kid)
        auth.delete_key(provider, kid)
    sent = []

    async def backend(*a, **k):
        sent.append(a)
        return {"text": "{}", "usage": {}, "cost_usd": 0.0}
    for b in ("openai", "claude-api", "claude-agent-sdk"):
        monkeypatch.setitem(mc._ABACKENDS, b, backend)
    auth.use_investigation(vault)
    for b in ("openai", None, "claude-agent-sdk"):
        with pytest.raises(mc.ModelError, match="Globe"):
            asyncio.run(mc.acomplete_json(task="t", prompt="p", schema={"type": "object"}, backend=b))
    with pytest.raises(auth.KeyChoiceError):
        auth.check_run_keys(vault, ["openai", None, "openai-batch", "claude-batch"])
    with pytest.raises(RpcError):
        chat.ChatManager().start(vault, "ask", None, "who")
    assert sent == []


# ── I17: removing an entity hides it from views; it never changes a source's record (D326) ──

def test_I17_removing_an_entity_changes_no_record_and_no_model_input(tmp_path):
    """Removing an entity writes only its listing: every extraction, note, registry record and
    timeline is byte-for-byte unchanged, and the synthesis and reconcile inputs still carry its
    facts. Only the views leave it out."""
    import json as _json
    from watchdog.gui import vaultio
    from watchdog.pipeline import hidden, reconcile, synthesis_bundle
    from watchdog.pipeline.write_vault import run as wv_run
    from tests.test_write_vault import make_extraction, make_vault
    vault = make_vault(tmp_path)
    (vault / "incoming" / "test-doc.pdf").write_text("dummy")
    wv_run(make_extraction(tmp_path), vault)
    wv_run(make_extraction(tmp_path, {"document": {"sha256": "def456", "filename": "two.pdf"}}), vault)
    (vault / "watchlist.md").write_text("Alice Smith\n")       # so a run summarizes the record (D511)

    def files():
        return {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*")
                if p.is_file() and ".watchdog/history" not in p.as_posix()
                and p.name not in (hidden.FILE, ".write-lock")}

    def inputs():
        return (_json.dumps(synthesis_bundle.build_bundle(vault, ["def456"]), sort_keys=True),
                _json.dumps(reconcile.build_bundle(vault, ["def456"])["entities"], sort_keys=True))

    before, before_inputs = files(), inputs()
    hidden.run_hide(vault, ["alice-smith"], by="Test Reporter")
    assert hidden.hidden_ids(vault) == {"alice-smith"}
    assert files() == before
    assert inputs() == before_inputs and "Smith is listed as director" in before_inputs[0]
    assert "alice-smith" not in {r["id"] for r in vaultio.sorted_entity_rows(vault)}


# ── I18: a report meant for public posting is built from an allowlist of aggregates (D331) ───

def test_I18_the_diagnostics_report_holds_no_content(tmp_path):
    """Strings planted in the registry, an extraction and the processing log, and a registry field
    the report has never heard of, none reach the report."""
    import json as _json
    from watchdog.ops import diagnostics
    from tests.test_write_vault import make_vault
    vault = make_vault(tmp_path)
    reg = vault / ".watchdog" / "registry"
    (reg / "entities.json").write_text(_json.dumps({"e-1": {
        "id": "e-1", "name": "Plant Zulu Ltd", "type": "organization", "aliases": ["Zulu Alias"],
        "appears_in": ["a" * 64], "roles": [{"relationship": "owns the plant wharf", "basis": "stated"}],
        "synthesis": {"summary": "plant summary"}, "later_field": "plant later field"}}))
    (reg / "documents.json").write_text(_json.dumps({"a" * 64: {
        "filename": "plant-ledger.pdf", "title": "Plant Ledger", "page_count": 3, "later_field": "plant later"}}))
    (vault / ".watchdog" / "extracted").mkdir(parents=True, exist_ok=True)
    (vault / ".watchdog" / "extracted" / f"{'a' * 64}.json").write_text(_json.dumps({"document": {"key_facts": [
        {"fact": "plant fact", "quote": "plant quote", "basis": "stated", "date": "2020-01-01"}]}}))
    (reg / "processing.log").write_text(
        '[2026-01-01T00:00:00Z] WARN plant-ledger.pdf: quote "plant quote" missing on page 4 of Plant Zulu Ltd\n')
    text = diagnostics.text(vault).lower()
    assert "plant" not in text and "zulu" not in text
    assert "documents" in text and "page 4" not in text



def test_I19_migrations_are_registered_stamped_and_kept_out_of_model_inputs(tmp_path, monkeypatch):
    """Every migration is registered once with what the app shows; a new investigation is stamped
    with all of them; the stamp lives outside the registry and outside version history, so no
    model input or restore reads it; and the operation that runs them is the one model operation
    the app runs for it."""
    from watchdog import ops
    from watchdog.ops import projects as projects_op
    from watchdog.pipeline import history, migrations
    ids = [m.id for m in migrations.MIGRATIONS]
    assert ids and len(ids) == len(set(ids))
    assert all(m.title and m.description and m.calls_model == (m.stage is not None)
               for m in migrations.MIGRATIONS)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr("watchdog.config.HOME", home)
    monkeypatch.setattr("watchdog.obsidian.config_path", lambda: tmp_path / "obsidian.json")
    vault = projects_op.create("Invariant check", parent=tmp_path)
    assert set(migrations.load(vault)["applied"]) == set(ids) and migrations.pending(vault) == []
    rel = migrations.stamp_path(vault).relative_to(vault).as_posix()
    assert not rel.startswith(".watchdog/registry/") and not history.tracked(rel)
    assert ops.get("migrate").secrets


# ── I20: a call set to use the Claude subscription runs on the login or not at all (D406) ────

def test_I20_a_subscription_call_never_falls_through_to_metered_billing(monkeypatch):
    """A key Claude Code reports, a variable that bypasses the login, or extra usage paying each
    stops the call with a halting error, and the process refuses every later subscription call;
    a call that passed every check records the source Claude Code reported."""
    import asyncio
    import sys
    import types
    import pytest
    from watchdog import model_client as mc

    def init(source):
        return type("SystemMessage", (), {"subtype": "init", "data": {"apiKeySource": source},
                                          "content": None})()
    overage = type("RateLimitEvent", (), {"content": None, "rate_limit_info": type(
        "RateLimitInfo", (), {"status": "allowed", "rate_limit_type": None, "resets_at": None,
                              "raw": {"isUsingOverage": True}})()})()
    result = type("ResultMessage", (), {"result": "{}", "total_cost_usd": None, "usage": None,
                                        "is_error": False, "api_error_status": None,
                                        "duration_api_ms": None, "num_turns": None,
                                        "content": None})()
    stream: list = []

    async def fake_query(prompt, options):
        for m in stream:
            yield m
    sdk = types.ModuleType("claude_agent_sdk")
    sdk.query, sdk.ClaudeAgentOptions = fake_query, (lambda **kw: kw)
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)
    mc._agent_supports_tools.cache_clear()

    def call():
        return asyncio.run(mc._agent_complete_async("p", "model", {}, None))

    for source in sorted(mc.METERED_KEY_SOURCES):
        monkeypatch.setattr(mc, "_metered_stop", None)
        stream[:] = [init(source), result]
        with pytest.raises(mc.MeteredBillingError):
            call()
        stream[:] = [init("none"), result]
        with pytest.raises(mc.MeteredBillingError):    # refused for the rest of the process
            call()
    monkeypatch.setattr(mc, "_metered_stop", None)
    stream[:] = [init("none"), overage, result]
    with pytest.raises(mc.ProviderAuthError):
        call()
    from watchdog import auth
    for name in auth.SUBSCRIPTION_ENV_CONFLICTS:
        monkeypatch.setattr(mc, "_metered_stop", None)
        monkeypatch.setenv(name, "1")
        stream[:] = [init("none"), result]
        with pytest.raises(mc.MeteredBillingError):
            call()
        monkeypatch.delenv(name)
    for method in ("oauth_token", "api_key", "api_key_helper", "third_party", None):
        # A Console account's sign-in reports `apiKeySource: none` like the login (D407).
        monkeypatch.setattr(mc, "_metered_stop", None)
        monkeypatch.setattr(auth, "_auth_status_cache", None)
        monkeypatch.setattr(auth, "_run_auth_status",
                            lambda m=method: {"loggedIn": m is not None, "authMethod": m or "none"})
        stream[:] = [init("none"), result]
        with pytest.raises(mc.MeteredBillingError):
            call()
    monkeypatch.setattr(mc, "_metered_stop", None)
    monkeypatch.setattr(auth, "_auth_status_cache", None)
    monkeypatch.setattr(auth, "_run_auth_status", lambda: {"loggedIn": True, "authMethod": "claude.ai"})
    assert call()["usage"] == {"key_source": "none", "auth_method": "claude.ai"}
