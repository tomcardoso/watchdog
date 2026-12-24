"""Tests for preprocess helpers that don't require Docling to be installed."""

import json
import sys
from pathlib import Path

import pytest

from watchdog.pipeline import preprocess
from watchdog.pipeline.preprocess import (
    is_garbled,
    process_direct_text,
    process_pdf_slices,
    _ocr_slices,
    _markdown_pages,
)


def test_garbled_clean_text():
    assert not is_garbled("This is a normal sentence with words and spaces.")


def test_garbled_empty_string():
    # Empty text is not considered garbled — no text layer at all is a separate check
    assert not is_garbled("")


def test_garbled_symbol_heavy():
    assert is_garbled("©®™†‡§¶•∞≠≈∂∑∏√∫")


def test_garbled_mixed_borderline():
    # 50% alphanumeric — below the 0.6 default threshold
    assert is_garbled("abc©©©")


def test_garbled_numbers_and_spaces_count_as_readable():
    assert not is_garbled("12345 67890 page 4 of 12")


# ── process_direct_text ───────────────────────────────────────────────────────

def test_process_direct_text_returns_expected_shape(tmp_path):
    f = tmp_path / "doc.txt"
    f.write_text("hello world")
    result = process_direct_text(f)
    assert result["filename"] == "doc.txt"
    assert result["page_count"] == 1
    assert result["pages"] == [{"page": 1, "markdown": "hello world"}]
    assert result["metadata"]["source_type"] == "direct_text"
    assert result["metadata"]["ocr_used"] is False


def test_process_direct_text_has_sha256(tmp_path):
    f = tmp_path / "doc.txt"
    f.write_text("content")
    result = process_direct_text(f)
    assert len(result["sha256"]) == 64  # hex SHA-256


def test_process_direct_text_default_replaces_invalid_bytes(tmp_path):
    """Default behaviour (used for DIRECT_TEXT_SUFFIXES) is unchanged: invalid
    UTF-8 is substituted, not raised."""
    f = tmp_path / "mystery.bin"
    f.write_bytes(b"\x8c\xff\x00\x01")
    result = process_direct_text(f)
    assert result["pages"][0]["markdown"]  # decoded to replacement chars, no raise


def test_main_attaches_file_metadata_as_sibling_of_metadata(tmp_path, monkeypatch, capsys):
    """main() is the single convergence point for all three chew paths (#369) — it must
    attach `file_metadata` as a top-level key, a sibling of `metadata`, not nested inside it."""
    f = tmp_path / "doc.txt"
    f.write_text("hello world")
    monkeypatch.setattr("sys.argv", ["preprocess.py", str(f)])
    preprocess.main()
    result = json.loads(capsys.readouterr().out)
    assert "file_metadata" in result
    assert "file_metadata" not in result["metadata"]
    # .txt carries no embedded metadata layer at all (DIRECT_TEXT_SUFFIXES, not in the
    # file_metadata dispatch table) — a valid empty dict, not an error.
    assert result["file_metadata"] == {}


def test_main_captures_file_metadata_from_original_path_not_a_temp_file(tmp_path, monkeypatch, capsys):
    """A stand-in reader confirms main() calls file_metadata.extract() with the resolved
    original source path — the exact object chew must never substitute a cleaned/temp path for."""
    f = tmp_path / "doc.txt"
    f.write_text("hello world")
    monkeypatch.setattr("sys.argv", ["preprocess.py", str(f)])
    seen_paths = []
    monkeypatch.setattr(
        "watchdog.pipeline.file_metadata.extract",
        lambda path: (seen_paths.append(path), {"author": "stand-in"})[1],
    )
    preprocess.main()
    result = json.loads(capsys.readouterr().out)
    assert seen_paths == [f.resolve()]
    assert result["file_metadata"] == {"author": "stand-in"}


def test_run_isolated_stdout_discards_noise_ahead_of_the_json_line(monkeypatch, capsys):
    """docling-ibm-models' TableFormer logger defaults its own stream to sys.stdout, so a
    table-structure warning lands on the same channel as main()'s final print(json.dumps(...))
    — exactly what preprocess_one/_run_slice_subprocess parse as the subprocess's entire
    output. Real reproduction: a live table-bearing PDF failed chew with json.loads raising
    "Extra data: line 1 column 5 (char 4)" — the digits of a log line's leading timestamp
    parsed as a bare JSON number, then everything after it was "extra". _run_isolated_stdout
    must keep only main()'s last printed line no matter what was printed before it."""
    import watchdog.pipeline.preprocess as preprocess_mod

    def noisy_main():
        print("2026-09-16 17:25:49,550 MatchingPostProcessor WARNING  Orphan pdf_cell 70")
        print(json.dumps({"pages": [{"page": 1, "markdown": "ok"}]}))

    monkeypatch.setattr(preprocess_mod, "main", noisy_main)
    with pytest.raises(SystemExit) as exc_info:
        preprocess_mod._run_isolated_stdout()
    assert exc_info.value.code == 0

    out = capsys.readouterr().out
    assert out.count("\n") == 1   # exactly one line reaches the real stdout
    assert json.loads(out) == {"pages": [{"page": 1, "markdown": "ok"}]}


def test_run_isolated_stdout_preserves_exit_code_on_error(monkeypatch, capsys):
    """An error result still exits non-zero (main()'s own contract) even though the JSON now
    travels through the capture/replay path."""
    import watchdog.pipeline.preprocess as preprocess_mod

    def failing_main():
        print(json.dumps({"error": "boom"}))
        sys.exit(1)

    monkeypatch.setattr(preprocess_mod, "main", failing_main)
    with pytest.raises(SystemExit) as exc_info:
        preprocess_mod._run_isolated_stdout()
    assert exc_info.value.code == 1
    assert json.loads(capsys.readouterr().out) == {"error": "boom"}


def test_a_binary_file_of_unknown_type_goes_to_docling_not_read_as_text(tmp_path, monkeypatch):
    f = tmp_path / "mystery.bin"
    f.write_bytes(b"\x8c\xff\x00\x01" * 50)
    monkeypatch.setattr(preprocess, "_enable_docling_timings", lambda: None)
    monkeypatch.setattr(preprocess, "process_with_docling", lambda p, **k: {"error": "not a document"})
    assert preprocess.convert_file(f) == {"error": "not a document"}


_FRENCH = "Nom,Montant\nJérôme Côté,«12 500 $»\nL’été à Montréal – œuvre,300\n"


@pytest.mark.parametrize("encoding, recorded", [
    ("utf-8", None), ("utf-8-sig", None), ("cp1252", "cp1252"), ("mac_roman", "mac_roman"),
    ("utf-16", "utf-16"), ("utf-16-le", "utf-16-le"), ("utf-16-be", "utf-16-be"),
])
def test_a_text_file_is_read_in_the_encoding_it_was_saved_in(tmp_path, encoding, recorded):
    """Excel's CSVs are cp1252 on Windows, Mac Roman on a Mac and UTF-16 as Unicode text (D473)."""
    f = tmp_path / "list.csv"
    f.write_bytes(_FRENCH.replace("\n", "\r\n").encode(encoding))
    result = process_direct_text(f)
    assert result["pages"][0]["markdown"] == _FRENCH
    assert result["metadata"].get("text_encoding") == recorded


def test_a_mostly_utf8_file_with_a_broken_byte_stays_utf8(tmp_path):
    f = tmp_path / "cut.txt"
    f.write_bytes(("élève à Montréal " * 5).encode("utf-8") + b"\xc3")
    result = process_direct_text(f)
    assert result["pages"][0]["markdown"].startswith("élève à Montréal")
    assert "text_encoding" not in result["metadata"]


def test_rich_text_and_email_are_converted_or_refused_never_read_as_codes(tmp_path, monkeypatch):
    monkeypatch.setattr(preprocess, "process_with_docling", lambda p, **k: {"error": "format not allowed"})
    for name in ("letter.rtf", "mail.eml", "mail.msg"):
        f = tmp_path / name
        f.write_text("{\\rtf1 The company paid $500.}")
        assert "save it as a PDF" in preprocess.convert_file(f)["error"]
    assert ".htm" in preprocess.DOCLING_SUFFIXES


# ── _markdown_pages ───────────────────────────────────────────────────────────

class _FakeDoc:
    """Minimal stub for a Docling document that has export_to_markdown."""
    def __init__(self, text):
        self._text = text

    def export_to_markdown(self, **kw):
        return self._text


def test_markdown_pages_splits_on_page_break():
    sep = "\n\n<!-- page-break -->\n\n"
    doc = _FakeDoc(f"page one{sep}page two{sep}page three")
    pages = _markdown_pages(doc)
    assert len(pages) == 3
    assert pages[0] == {"page": 1, "markdown": "page one"}
    assert pages[2] == {"page": 3, "markdown": "page three"}


def test_markdown_pages_filters_empty_parts():
    sep = "\n\n<!-- page-break -->\n\n"
    doc = _FakeDoc(f"page one{sep}{sep}page three")
    pages = _markdown_pages(doc)
    assert len(pages) == 2


def test_markdown_pages_single_page_fallback():
    doc = _FakeDoc("no page breaks here")
    pages = _markdown_pages(doc)
    assert pages == [{"page": 1, "markdown": "no page breaks here"}]


def test_markdown_pages_empty_doc_fallback():
    doc = _FakeDoc("")
    pages = _markdown_pages(doc)
    assert pages == [{"page": 1, "markdown": ""}]


def test_markdown_pages_decodes_html_entities():
    """Docling HTML-escapes "&" to "&amp;" in some cells/paragraphs even though markdown
    doesn't require it there (#560) — decode it once here, at the chew/canonicalization
    boundary, so every downstream consumer (the model's own extraction input, the rendered
    morgue note, quote/figure matching) sees the real character rather than the escaped form."""
    doc = _FakeDoc("Ernst &amp; Young Inc. &lt;the Monitor&gt;")
    pages = _markdown_pages(doc)
    assert pages == [{"page": 1, "markdown": "Ernst & Young Inc. <the Monitor>"}]


def test_markdown_pages_entity_decoding_does_not_disturb_page_break_or_image_placeholder():
    sep = "\n\n<!-- page-break -->\n\n"
    doc = _FakeDoc(f"Ernst &amp; Young{sep}[image] on page two")
    pages = _markdown_pages(doc)
    assert pages == [
        {"page": 1, "markdown": "Ernst & Young"},
        {"page": 2, "markdown": "[image] on page two"},
    ]


# ── process_pdf_slices ───────────────────────────────────────────────────────

def _fake_extract(tmp_path):
    """Return a pdf_extract_pages stub that creates real temp files (so unlink works)."""
    def _extract(src, indices):
        f = tmp_path / f"slice_{indices[0]}.pdf"
        f.write_bytes(b"")
        return f
    return _extract


def test_process_pdf_slices_all_slices_fail_returns_error(tmp_path, monkeypatch):
    """When every slice subprocess fails, return an error dict rather than empty pages."""
    from pathlib import Path as _Path
    import watchdog.pipeline.preprocess as preprocess_mod

    monkeypatch.setattr(preprocess_mod, "pdf_extract_pages", _fake_extract(tmp_path))
    monkeypatch.setattr(preprocess_mod, "_run_slice_subprocess",
                        lambda slice_path, page_numbers, force_ocr, ocr_lang=None: {"error": "simulated failure"})

    result = process_pdf_slices(_Path("/fake/doc.pdf"), [(list(range(10)), False)])
    assert "error" in result
    assert "failed" in result["error"].lower()


def test_process_pdf_slices_partial_failure_returns_error(tmp_path, monkeypatch):
    """A single failed slice must fail the whole document, not queue it with a silent page gap (#251)."""
    from pathlib import Path as _Path
    import watchdog.pipeline.preprocess as preprocess_mod

    call_count = {"n": 0}

    def fake_slice(slice_path, page_numbers, force_ocr, ocr_lang=None):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return {"error": "slice 1 failed"}
        return {"pages": [{"page": page_numbers[0] + 1, "markdown": "ok page"}]}

    monkeypatch.setattr(preprocess_mod, "pdf_extract_pages", _fake_extract(tmp_path))
    monkeypatch.setattr(preprocess_mod, "_run_slice_subprocess", fake_slice)

    slices = [(list(range(0, 40)), False), (list(range(40, 80)), False)]
    result = process_pdf_slices(_Path("/fake/doc.pdf"), slices)
    assert "error" in result
    assert "slice 1 failed" in result["error"]


def test_process_pdf_slices_merges_interleaved_pages_in_order(tmp_path, monkeypatch):
    """Slices are grouped by OCR verdict, so their pages interleave in the
    original document and must be sorted, not concatenated (#605)."""
    from pathlib import Path as _Path
    import watchdog.pipeline.preprocess as preprocess_mod

    def fake_slice(slice_path, page_numbers, force_ocr, ocr_lang=None):
        tag = "ocr" if force_ocr else "text"
        return {"pages": [{"page": n + 1, "markdown": f"{tag} {n + 1}"} for n in page_numbers]}

    monkeypatch.setattr(preprocess_mod, "pdf_extract_pages", _fake_extract(tmp_path))
    monkeypatch.setattr(preprocess_mod, "_run_slice_subprocess", fake_slice)

    # Pages 2 and 4 need OCR; 1, 3, 5 keep their text layer.
    slices = [([0, 2, 4], False), ([1, 3], True)]
    result = process_pdf_slices(_Path("/fake/doc.pdf"), slices)

    assert [p["page"] for p in result["pages"]] == [1, 2, 3, 4, 5]
    assert [p["markdown"] for p in result["pages"]] == [
        "text 1", "ocr 2", "text 3", "ocr 4", "text 5",
    ]


# ── process_with_docling large-PDF fallback ───────────────────────────────────

def test_large_pdf_fallback_retries_after_all_chunks_fail(tmp_path, monkeypatch):
    """When large-PDF chunking fails entirely, pdf_preprocess fallback is tried."""
    from pathlib import Path as _Path
    import watchdog.pipeline.preprocess as preprocess_mod

    cleaned = tmp_path / "cleaned.pdf"
    cleaned.write_bytes(b"")

    call_log = []

    def fake_page_count(path):
        return 50  # always > CHUNK_SIZE so we go the sliced path

    def fake_slices(path, slices):
        call_log.append(str(path))
        if "fake" in str(path):
            return {"error": "all chunks failed"}
        return {"pages": [{"page": 1, "markdown": "recovered text"}]}

    monkeypatch.setattr(preprocess_mod, "pdf_page_count", fake_page_count)
    monkeypatch.setattr(preprocess_mod, "process_pdf_slices", fake_slices)
    monkeypatch.setattr(preprocess_mod, "pdf_preprocess", lambda p: cleaned)
    monkeypatch.setattr(preprocess_mod, "sha256_file", lambda p: "original-hash")
    # Prevent docling import from being tried
    monkeypatch.setattr(preprocess_mod, "pdf_page_samples",
                        lambda p: [preprocess_mod.PageSample("some text", False)] * 50)

    from watchdog.pipeline.preprocess import process_with_docling
    result = process_with_docling(_Path("/fake/doc.pdf"), force_ocr=False)

    assert "error" not in result, result
    assert result["sha256"] == "original-hash"   # original file's hash, not cleaned's
    assert result["filename"] == "doc.pdf"        # original filename, not temp name
    assert result["pages"][0]["markdown"] == "recovered text"
    assert len(call_log) == 2                     # tried original, then cleaned


def test_large_pdf_fallback_returns_original_error_if_preprocess_unavailable(tmp_path, monkeypatch):
    """If pdf_preprocess returns None, the original chunking error is returned."""
    from pathlib import Path as _Path
    import watchdog.pipeline.preprocess as preprocess_mod

    monkeypatch.setattr(preprocess_mod, "pdf_page_count", lambda p: 50)
    monkeypatch.setattr(preprocess_mod, "process_pdf_slices",
                        lambda path, slices: {"error": "all chunks failed"})
    monkeypatch.setattr(preprocess_mod, "pdf_preprocess", lambda p: None)
    monkeypatch.setattr(preprocess_mod, "pdf_page_samples",
                        lambda p: [preprocess_mod.PageSample("some text", False)] * 50)

    from watchdog.pipeline.preprocess import process_with_docling
    result = process_with_docling(_Path("/fake/doc.pdf"), force_ocr=False)

    assert "error" in result
    assert "chunks" in result["error"]


# ── main() dispatch — unknown suffix (#254) ───────────────────────────────────

def test_unknown_suffix_binary_file_falls_back_to_docling_not_silent_ok(tmp_path, monkeypatch, capsys):
    """A file with an unrecognized extension containing random binary bytes must
    not decode as replacement-character soup and queue as a silent OK. The
    strict decode should raise, routing to Docling instead."""
    import sys
    import random
    import watchdog.pipeline.preprocess as preprocess_mod

    f = tmp_path / "mystery.bin"
    rng = random.Random(42)
    f.write_bytes(bytes(rng.randrange(0, 256) for _ in range(2000)))

    docling_called = {}

    def fake_docling(path, force_ocr=False, detect=True):
        docling_called["path"] = path
        return {"error": "Docling conversion failed: simulated"}

    monkeypatch.setattr(preprocess_mod, "process_with_docling", fake_docling)
    monkeypatch.setattr(sys, "argv", ["preprocess.py", str(f)])

    with pytest.raises(SystemExit):
        preprocess_mod.main()

    assert docling_called  # fell through to Docling rather than a silent direct_text OK
    out = json.loads(capsys.readouterr().out)
    assert "error" in out


def test_unknown_suffix_garbled_but_valid_text_gets_flagged(tmp_path, monkeypatch, capsys):
    """A file with an unrecognized extension that happens to decode as valid
    UTF-8 but is symbol-heavy must come back flagged via garbled_detected
    rather than queueing silently as clean OK text."""
    import sys
    import watchdog.pipeline.preprocess as preprocess_mod

    f = tmp_path / "mystery.xyz"
    f.write_text("©®™†‡§¶•∞≠≈∂∑∏√∫", encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["preprocess.py", str(f)])
    preprocess_mod.main()  # decodes fine, no Docling fallback needed

    out = json.loads(capsys.readouterr().out)
    assert out["metadata"]["source_type"] == "direct_text"
    assert out["metadata"]["garbled_detected"] is True


# ── word_shape_ratio / is_word_shape_garbled — signal #2 (#597) ───────────────

def test_word_shape_clean_prose_scores_high():
    ratio = preprocess.word_shape_ratio("This is a normal sentence with words and spaces.")
    assert ratio == 1.0
    assert not preprocess.is_word_shape_garbled("This is a normal sentence with words and spaces.")


def test_word_shape_dot_leader_toc_line_still_reads_as_words():
    """A dot-leader table-of-contents line is heavy on '.' characters (tripping
    the character-ratio signal) but its actual words still read as words —
    this is the whole reason word-shape exists (#580/#597)."""
    toc_line = "Overview .................................................... 2"
    ratio = preprocess.word_shape_ratio(toc_line)
    assert ratio is not None and ratio > 0.5   # "Overview" and "2" are words; the dot run isn't
    assert not preprocess.is_word_shape_garbled(toc_line)


def test_word_shape_symbol_soup_scores_zero():
    assert preprocess.word_shape_ratio("©®™†‡§¶•∞≠≈∂∑∏√∫") == 0.0
    assert preprocess.is_word_shape_garbled("©®™†‡§¶•∞≠≈∂∑∏√∫")


def test_word_shape_empty_text_not_garbled():
    assert not preprocess.is_word_shape_garbled("")


def test_word_shape_ratio_none_for_no_tokens():
    assert preprocess.word_shape_ratio("") is None


@pytest.mark.parametrize("label,text", [
    ("accented French", "Réunion à Montréal avec Éric Thériault, chargé de l'équité."),
    ("German", "Der Aufsichtsrat genehmigte die Überprüfung der Geschäftsjahresausgaben."),
    ("Japanese", "取締役会は2019年度の営業費用の調整を承認した。"),
    ("Arabic", "وافق مجلس الإدارة على تسوية نفقات التشغيل."),
])
def test_word_shape_does_not_penalize_non_ascii_scripts(label, text):
    """A non-English script is not evidence of garbling. An ASCII-only token class
    scored accented French at 0.31 and Japanese at 0.00 — i.e. a permanent vote
    against every document not written in English, which combined with the
    font-CMap signal (composite /Type0 fonts are the norm for CJK) could reach
    the 2-of-3 threshold and force OCR on perfectly clean born-digital text."""
    assert preprocess.word_shape_ratio(text) == 1.0
    assert not preprocess.is_word_shape_garbled(text)


def test_word_shape_punctuation_only_page_abstains():
    """Nothing but dot leaders and brackets leaves no token to judge — the signal
    returns None (abstains) rather than voting garbled on no evidence. The
    character-ratio signal still fires on such a page."""
    assert preprocess.word_shape_ratio(".... ...... ()") is None
    assert not preprocess.is_word_shape_garbled(".... ...... ()")


# ── pdf_page_missing_font_cmap — signal #3 (#597) ──────────────────────────────
# Takes a duck-typed page object; plain nested dicts stand in for pypdf's
# DictionaryObject (which also supports .get()), so these run with no real PDF.

def _fake_page(fonts: dict) -> dict:
    return {"/Resources": {"/Font": fonts}}


def test_font_cmap_type0_without_tounicode_is_missing():
    page = _fake_page({
        "/F1": {"/Subtype": "/Type0", "/BaseFont": "ABCDEF+CustomBodyFont"},
    })
    assert preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_type0_with_tounicode_is_not_missing():
    page = _fake_page({
        "/F1": {"/Subtype": "/Type0", "/BaseFont": "ABCDEF+CustomBodyFont", "/ToUnicode": object()},
    })
    assert not preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_simple_truetype_without_tounicode_is_not_missing():
    """A simple font with a named encoding (WinAnsiEncoding etc.) decodes fine
    without ToUnicode; a simple font fires only on unmapped /Differences names (D386)."""
    page = _fake_page({
        "/F1": {"/Subtype": "/TrueType", "/BaseFont": "ABCDEF+Arial", "/Encoding": "/WinAnsiEncoding"},
    })
    assert not preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_dingbat_font_without_tounicode_is_excluded():
    """A Type0 Wingdings/Symbol font missing ToUnicode is a known, common case
    (bullets/icons) that says nothing about body-text readability — this is
    the exact false positive observed on the real #580 corpus document, where
    a decorative Wingdings font appears on both a garbled TOC page and clean
    body pages alike."""
    page = _fake_page({
        "/F1": {"/Subtype": "/Type0", "/BaseFont": "GFOLCA+Wingdings-Regular"},
    })
    assert not preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_no_fonts_is_not_missing():
    assert not preprocess.pdf_page_missing_font_cmap({"/Resources": {}})
    assert not preprocess.pdf_page_missing_font_cmap({})


# Simple fonts (D386): a /Differences array can rename a simple font's codes to glyph names
# that carry no character, which with no /ToUnicode leaves nothing to decode them by.

def _simple_font(subtype: str, differences: list, **extra) -> dict:
    return {"/Subtype": subtype, "/Encoding": {"/Type": "/Encoding", "/Differences": differences}, **extra}


_NUMERIC_GLYPHS = [0, "/.notdef", 1, "/1", "/2", "/3", "/4", "/5", "/6", "/7", "/8", "/9", "/10"]


@pytest.mark.parametrize("subtype", ["/Type3", "/Type1", "/TrueType", "/MMType1"])
def test_font_cmap_simple_font_with_numbered_glyphs_is_missing(subtype):
    """A print-to-PDF driver's Type3 font whose glyphs are named /1, /2, … and that has no
    /ToUnicode: pypdf reads `/1 /2 …`, Docling a run of digits. The same holds for any
    simple font subtype."""
    page = _fake_page({"/T3_0": _simple_font(subtype, _NUMERIC_GLYPHS)})
    assert preprocess.pdf_page_missing_font_cmap(page)


@pytest.mark.parametrize("names", [
    ["/g12", "/g13", "/g14", "/g15"],
    ["/glyph1", "/glyph2", "/glyph3"],
    ["/cid101", "/cid102", "/cid103"],
])
def test_font_cmap_simple_font_with_index_glyph_names_is_missing(names):
    page = _fake_page({"/F1": _simple_font("/Type1", [32, *names])})
    assert preprocess.pdf_page_missing_font_cmap(page)


@pytest.mark.parametrize("names", [
    ["/space", "/A", "/b", "/c", "/zero", "/one", "/comma", "/period"],   # Adobe Glyph List names
    ["/uni0041", "/uni00E9", "/u1F600", "/uni00410042"],                  # names that spell the code point
    ["/a.sc", "/b.sc", "/one.oldstyle", "/T_h"],                          # suffix variants
    ["/f_f_i", "/T_h", "/c_t"],                                           # ligatures
    ["/a1", "/a2", "/a3"],                                                # ZapfDingbats names are in the list
])
def test_font_cmap_simple_font_with_real_glyph_names_is_not_missing(names):
    page = _fake_page({"/F1": _simple_font("/Type3", [65, *names])})
    assert not preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_simple_font_with_a_few_odd_names_is_not_missing():
    """Mostly real names with one or two private glyphs (a logo, a custom mark): the
    text still decodes, so the font doesn't vote."""
    page = _fake_page({"/F1": _simple_font("/Type1", [65, "/A", "/B", "/C", "/D", "/logo1", "/7"])})
    assert not preprocess.pdf_page_missing_font_cmap(page)


@pytest.mark.parametrize("encoding", ["/WinAnsiEncoding", "/MacRomanEncoding", "/StandardEncoding", None])
def test_font_cmap_simple_font_with_named_encoding_is_not_missing(encoding):
    font = {"/Subtype": "/Type1", "/BaseFont": "/Helvetica"}
    if encoding:
        font["/Encoding"] = encoding
    assert not preprocess.pdf_page_missing_font_cmap(_fake_page({"/F1": font}))


def test_font_cmap_simple_font_numbered_glyphs_with_tounicode_is_not_missing():
    page = _fake_page({"/T3_0": _simple_font("/Type3", _NUMERIC_GLYPHS, **{"/ToUnicode": object()})})
    assert not preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_simple_dingbat_font_with_numbered_glyphs_is_excluded():
    page = _fake_page({"/F1": _simple_font("/Type1", _NUMERIC_GLYPHS, **{"/BaseFont": "/ABCDEF+Wingdings"})})
    assert not preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_simple_font_differences_of_only_notdef_is_not_missing():
    page = _fake_page({"/F1": _simple_font("/Type3", [0, "/.notdef", "/.notdef"])})
    assert not preprocess.pdf_page_missing_font_cmap(page)


def test_font_cmap_glyph_check_falls_back_without_pypdf_glyph_list(monkeypatch):
    """The Adobe Glyph List comes from a private pypdf module; if a release moves it, bare
    numbers and index-style names still count as unmapped and ordinary names don't."""
    monkeypatch.setattr(preprocess, "_adobe_glyph_names", lambda: None)
    assert preprocess.pdf_page_missing_font_cmap(_fake_page({"/F1": _simple_font("/Type3", _NUMERIC_GLYPHS)}))
    assert preprocess.pdf_page_missing_font_cmap(_fake_page({"/F1": _simple_font("/Type1", [1, "/g1", "/g2"])}))
    assert not preprocess.pdf_page_missing_font_cmap(_fake_page({"/F1": _simple_font("/Type1", [65, "/A", "/B"])}))


def _type3_text_pdf(path, differences, *, to_unicode: bool = False):
    """A one-page PDF whose only text is drawn in a Type3 font with the given /Differences,
    the shape a print-to-PDF driver writes (invented glyphs, a few filled squares)."""
    import pypdf
    from pypdf.generic import (ArrayObject, DictionaryObject, FloatObject, NameObject,
                               NumberObject, StreamObject)
    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(612, 792)
    glyph = StreamObject()
    glyph.set_data(b"600 0 0 0 500 700 d1 0 0 500 700 re f")
    names = [d for d in differences if isinstance(d, str) and d != "/.notdef"]
    procs = DictionaryObject({NameObject(n): writer._add_object(glyph) for n in names})
    diffs = ArrayObject([NumberObject(d) if isinstance(d, int) else NameObject(d) for d in differences])
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type3"),
        NameObject("/FontBBox"): ArrayObject([FloatObject(v) for v in (0, 0, 600, 700)]),
        NameObject("/FontMatrix"): ArrayObject([FloatObject(v) for v in (0.001, 0, 0, 0.001, 0, 0)]),
        NameObject("/CharProcs"): writer._add_object(procs),
        NameObject("/Encoding"): DictionaryObject({NameObject("/Type"): NameObject("/Encoding"),
                                                   NameObject("/Differences"): diffs}),
        NameObject("/FirstChar"): NumberObject(1),
        NameObject("/LastChar"): NumberObject(len(names)),
        NameObject("/Widths"): ArrayObject([NumberObject(600)] * len(names)),
    })
    if to_unicode:
        cmap = StreamObject()
        cmap.set_data(b"")
        font[NameObject("/ToUnicode")] = writer._add_object(cmap)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/T3_0"): writer._add_object(font)})})
    codes = "".join(f"\\{i:03o}" for i in range(1, len(names) + 1))
    content = StreamObject()
    content.set_data(f"BT /T3_0 12 Tf 72 700 Td ({codes} {codes}) Tj ET".encode())
    page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(str(path))
    return path


def test_pdf_ocr_plan_forces_page_in_type3_font_with_numbered_glyphs(tmp_path):
    """End to end on a real PDF: the font signal now fires on numbered Type3 glyphs and,
    with word shape agreeing on the extracted glyph codes, the page is sent to OCR."""
    numbered = [1, *[f"/{i}" for i in range(1, 13)]]
    pdf = _type3_text_pdf(tmp_path / "t3.pdf", numbered)
    (sample,) = preprocess.pdf_page_samples(pdf)
    assert sample.missing_font_cmap
    assert preprocess.pdf_ocr_plan(pdf, 1) == ([0], [0])


def test_pdf_page_samples_type3_font_with_real_glyph_names_not_flagged(tmp_path):
    named = [1, "/H", "/e", "/l", "/o", "/space", "/w", "/r", "/d"]
    pdf = _type3_text_pdf(tmp_path / "t3.pdf", named)
    (sample,) = preprocess.pdf_page_samples(pdf)
    assert not sample.missing_font_cmap


# ── page_garble_signals / is_page_garbled — level 1: signals -> page verdict ───

def test_page_garbled_requires_at_least_two_signals():
    """One signal firing alone must not condemn a page — this is the
    require-agreement combination rule chosen in D189 for #597."""
    PS = preprocess.PageSample
    # A dot-leader line: heavy on '.' (trips char_ratio) but its actual tokens
    # ("Overview", "2") still read as words (does not trip word_shape).
    only_ratio = PS(text="Overview .......................................... 2", missing_font_cmap=False)
    signals = preprocess.page_garble_signals(only_ratio)
    assert signals == {"char_ratio": True, "word_shape": False, "font_cmap": False}
    assert not preprocess.is_page_garbled(only_ratio)

    only_cmap = PS(text="This is ordinary clean prose text.", missing_font_cmap=True)
    assert sum(preprocess.page_garble_signals(only_cmap).values()) == 1
    assert not preprocess.is_page_garbled(only_cmap)


def test_page_garbled_two_signals_agreeing_is_enough():
    PS = preprocess.PageSample
    soup = PS(text="©®™†‡§¶•∞≠≈∂∑∏√∫", missing_font_cmap=False)  # char_ratio + word_shape fire
    assert sum(preprocess.page_garble_signals(soup).values()) == 2
    assert preprocess.is_page_garbled(soup)


def test_page_garbled_all_three_signals_agreeing():
    PS = preprocess.PageSample
    worst = PS(text="©®™†‡§¶•∞≠≈∂∑∏√∫", missing_font_cmap=True)
    assert sum(preprocess.page_garble_signals(worst).values()) == 3
    assert preprocess.is_page_garbled(worst)


def test_page_garbled_dot_leader_toc_page_not_garbled():
    """The #580 case at the page-verdict level: char_ratio fires on the dot
    leaders, but word_shape doesn't (real words present) and there's no font
    signal — only 1 of 3 votes, so the page reads as clean."""
    toc_page = preprocess.PageSample(
        text=("Overview ...................................................... 2\n"
              "Review of fiscal 2019-2020 .................................... 4\n"),
        missing_font_cmap=False,
    )
    signals = preprocess.page_garble_signals(toc_page)
    assert signals["char_ratio"] is True
    assert signals["word_shape"] is False
    assert not preprocess.is_page_garbled(toc_page)


# ── pdf_ocr_plan — level 2: page verdicts -> a per-page plan (#580, #605) ─────

_BODY = "This report reviews the fiscal year in clear, ordinary prose."
_TOC = ("Overview ...................................................... 2\n"
        "Review of fiscal 2019-2020 .................................... 4\n")
_SOUP = "©®™†‡§¶•∞≠≈∂∑∏√∫"


def _plan(monkeypatch, samples):
    import watchdog.pipeline.preprocess as preprocess_mod
    monkeypatch.setattr(preprocess_mod, "pdf_page_samples", lambda p: samples)
    return preprocess_mod.pdf_ocr_plan("fake.pdf", len(samples))


def _sample(text, missing_font_cmap=False):
    return preprocess.PageSample(text=text, missing_font_cmap=missing_font_cmap)


def test_plan_dot_leader_toc_page_does_not_force_ocr(monkeypatch):
    """A dot-leader table-of-contents page alongside clean body-text pages must
    not be forced — nor drag its neighbours into OCR (#580)."""
    force, garbled = _plan(monkeypatch, [_sample(_TOC), _sample(_BODY), _sample(_BODY)])
    assert force == []
    assert garbled == []


def test_plan_symbol_soup_on_every_page_still_forces_ocr(monkeypatch):
    """Genuinely garbled text across every page must still be caught — the fix
    must not make the detector toothless."""
    force, garbled = _plan(monkeypatch, [_sample(_SOUP)] * 3)
    assert force == [0, 1, 2]
    assert garbled == [0, 1, 2]


def test_plan_all_pages_empty_forces_every_page_but_reports_no_garble(monkeypatch):
    """A fully scanned document must still force OCR everywhere, but via the
    no-text-layer path, not the garbled one — the two have different causes and
    only the second is reported as garbled_detected."""
    force, garbled = _plan(monkeypatch, [_sample("")] * 3)
    assert force == [0, 1, 2]
    assert garbled == []


def test_plan_scopes_ocr_to_the_garbled_page_alone(monkeypatch):
    """The point of #605: one bad page among clean ones is forced by itself,
    instead of condemning every page in the document."""
    force, garbled = _plan(
        monkeypatch,
        [_sample(_BODY), _sample(_SOUP, missing_font_cmap=True), _sample(_BODY)],
    )
    assert force == [1]
    assert garbled == [1]


def test_plan_forces_a_page_with_no_text_layer_among_clean_pages(monkeypatch):
    """A scanned insert in a born-digital document is forced on its own — free
    insurance, since a page with no text layer has nothing for OCR to destroy,
    and it covers the case Docling's bitmap_area_threshold drops (D192)."""
    force, garbled = _plan(monkeypatch, [_sample(_BODY), _sample(""), _sample(_BODY)])
    assert force == [1]
    assert garbled == []       # no text layer is not the same as a junk one


def test_plan_forces_everything_when_the_text_layer_cannot_be_read(monkeypatch):
    """If pypdf yields nothing at all, no page-level claim is possible — the
    document-wide force is the same verdict the `empty` path reached before."""
    import watchdog.pipeline.preprocess as preprocess_mod
    monkeypatch.setattr(preprocess_mod, "pdf_page_samples", lambda p: [])

    force, garbled = preprocess_mod.pdf_ocr_plan("fake.pdf", 12)
    assert force == list(range(12))
    assert garbled == []


# ── _ocr_slices — grouping pages into conversion passes (#605) ────────────────

def test_slices_clean_document_is_one_contiguous_group():
    """A document whose pages all agree must chunk exactly as it did before
    #605: contiguous runs of chunk_size, OCR off."""
    assert _ocr_slices(90, [], chunk_size=40) == [
        (list(range(0, 40)), False),
        (list(range(40, 80)), False),
        (list(range(80, 90)), False),
    ]


def test_slices_force_all_marks_the_single_group():
    assert _ocr_slices(5, [], chunk_size=40, force_all=True) == [([0, 1, 2, 3, 4], True)]


def test_slices_mixed_document_splits_into_two_groups_by_verdict():
    """Pages are grouped by verdict, not contiguity — so two scanned inserts
    cost two passes, not one pass per run of pages."""
    assert _ocr_slices(6, [1, 3], chunk_size=40) == [
        ([0, 2, 4, 5], False),
        ([1, 3], True),
    ]


def test_slices_alternating_pages_still_cost_only_two_passes():
    """The pathological case grouping exists to bound: every other page scanned
    would be one slice per page if slices had to be contiguous."""
    slices = _ocr_slices(40, list(range(1, 40, 2)), chunk_size=40)
    assert len(slices) == 2
    assert slices[0] == (list(range(0, 40, 2)), False)
    assert slices[1] == (list(range(1, 40, 2)), True)


def test_slices_each_group_is_split_at_chunk_size():
    slices = _ocr_slices(100, list(range(50)), chunk_size=40)
    assert [(len(pages), force) for pages, force in slices] == [
        (40, False), (10, False), (40, True), (10, True),
    ]


def test_slices_of_a_small_mixed_document_are_not_padded():
    """Every page appears exactly once across the slices, whatever the grouping."""
    slices = _ocr_slices(7, [2, 5], chunk_size=40)
    seen = sorted(p for pages, _ in slices for p in pages)
    assert seen == list(range(7))


# ── page renumbering across a slice boundary (#605) ───────────────────────────

def _stub_subprocess_run(monkeypatch, payload):
    """Stand in for the slice subprocess, returning payload as its stdout JSON."""
    import subprocess as subprocess_mod
    import watchdog.pipeline.preprocess as preprocess_mod

    class _Completed:
        stdout = json.dumps(payload)
        stderr = ""

    monkeypatch.setattr(preprocess_mod.subprocess, "run",
                        lambda *a, **k: _Completed())
    return subprocess_mod


def test_slice_pages_are_renumbered_to_the_original_document(monkeypatch, tmp_path):
    """A slice numbers its own pages from 1; they must come back as the pages
    they actually were in the source document."""
    _stub_subprocess_run(monkeypatch, {"pages": [
        {"page": 1, "markdown": "first"},
        {"page": 2, "markdown": "second"},
    ]})
    slice_path = tmp_path / "slice.pdf"
    slice_path.write_bytes(b"")

    result = preprocess._run_slice_subprocess(slice_path, [100, 148], force_ocr=True)
    assert [p["page"] for p in result["pages"]] == [101, 149]


def test_slice_page_outside_the_slice_is_an_error_not_a_guess(monkeypatch, tmp_path):
    """A page number the slice can't account for means the mapping is wrong; a
    silently misnumbered page is worse than a failed file, which gets retried."""
    _stub_subprocess_run(monkeypatch, {"pages": [{"page": 4, "markdown": "?"}]})
    slice_path = tmp_path / "slice.pdf"
    slice_path.write_bytes(b"")

    result = preprocess._run_slice_subprocess(slice_path, [0, 1], force_ocr=False)
    assert "error" in result


@pytest.mark.parametrize("force_ocr,expected_flag", [(True, "--force-ocr"),
                                                     (False, "--no-force-ocr")])
def test_slice_child_is_told_the_verdict_never_left_to_re_derive_it(
        monkeypatch, tmp_path, force_ocr, expected_flag):
    """pdf_extract_pages rewrites the slice through pypdf, which need not
    preserve the font resources the CMap signal reads — so the child must be
    handed the parent's decision, not score the slice for itself."""
    captured = {}

    class _Completed:
        stdout = json.dumps({"pages": []})
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return _Completed()

    monkeypatch.setattr(preprocess.subprocess, "run", fake_run)
    slice_path = tmp_path / "slice.pdf"
    slice_path.write_bytes(b"")

    preprocess._run_slice_subprocess(slice_path, [0], force_ocr=force_ocr)
    assert expected_flag in captured["cmd"]


def test_no_force_ocr_flag_skips_detection_entirely(monkeypatch, tmp_path):
    """--no-force-ocr means the parent already decided: the child must not run
    the garble ensemble again."""
    import watchdog.pipeline.preprocess as preprocess_mod

    def explode(*a, **k):
        raise AssertionError("detection must not run when the parent has decided")

    monkeypatch.setattr(preprocess_mod, "pdf_ocr_plan", explode)
    monkeypatch.setattr(preprocess_mod, "pdf_page_count", lambda p: 3)
    monkeypatch.setattr(preprocess_mod, "sha256_file", lambda p: "abc")
    monkeypatch.setattr(preprocess_mod, "build_converter",
                        lambda force, **kw: (_ for _ in ()).throw(RuntimeError("stop here")))

    pdf = tmp_path / "slice.pdf"
    pdf.write_bytes(b"")
    result = preprocess_mod.process_with_docling(pdf, detect=False)
    assert "error" in result   # stopped at the converter, having skipped detection


def test_build_converter_forces_cpu_accelerator():
    """build_converter never leaves Docling on AUTO (#682, D229): unless the caller names the Mac's
    GPU, the accelerator is pinned to the CPU."""
    docling_pipeline_options = pytest.importorskip("docling.datamodel.pipeline_options")
    docling_base_models = pytest.importorskip("docling.datamodel.base_models")

    converter = preprocess.build_converter(force_ocr=False)
    pdf_options = converter.format_to_options[docling_base_models.InputFormat.PDF]
    assert (pdf_options.pipeline_options.accelerator_options.device
            == docling_pipeline_options.AcceleratorDevice.CPU)


def test_build_converter_renders_forced_ocr_pages_at_the_ocr_scale():
    """Docling's threaded backend renders a page at 72 DPI and enlarges it for OCR, so the engine
    reads a blurred page (D352). A forced-OCR conversion renders at the OCR's own scale; a text
    conversion keeps Docling's default."""
    docling_base_models = pytest.importorskip("docling.datamodel.base_models")
    pytest.importorskip("docling.datamodel.backend_options")

    pdf = docling_base_models.InputFormat.PDF
    forced = preprocess.build_converter(force_ocr=True).format_to_options[pdf]
    if not preprocess._ocr_render_scale(type(forced), 3.0):
        pytest.skip("this Docling's default PDF backend renders on request")
    assert forced.backend_options.render_scale == forced.pipeline_options.ocr_options.scale
    assert preprocess.build_converter(force_ocr=False).format_to_options[pdf].backend_options is None


def _fake_docling_backend(monkeypatch, options_fields):
    """Stand-ins for the two Docling modules `_ocr_render_scale` imports, so it runs without
    Docling installed."""
    import types

    class Threaded:
        pass

    class Options:
        model_fields = options_fields

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    backend = types.ModuleType("docling.backend.docling_parse_backend")
    backend.ThreadedDoclingParseDocumentBackend = Threaded
    options = types.ModuleType("docling.datamodel.backend_options")
    options.ThreadedDoclingParseBackendOptions = Options
    for name in ("docling", "docling.backend", "docling.datamodel"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "docling.backend.docling_parse_backend", backend)
    monkeypatch.setitem(sys.modules, "docling.datamodel.backend_options", options)
    return Threaded


def _format_option(default_backend):
    import types
    return type("FormatOption", (), {"model_fields": {"backend": types.SimpleNamespace(default=default_backend)}})


def test_ocr_render_scale_only_for_the_threaded_backend(monkeypatch):
    threaded = _fake_docling_backend(monkeypatch, {"render_scale": None})

    out = preprocess._ocr_render_scale(_format_option(threaded), 3.0)
    assert out["backend_options"].render_scale == 3.0
    # A backend that renders on request reads a sharp page already.
    assert preprocess._ocr_render_scale(_format_option(object), 3.0) == {}


def test_ocr_render_scale_needs_the_option(monkeypatch):
    threaded = _fake_docling_backend(monkeypatch, {"render_pages": None})
    assert preprocess._ocr_render_scale(_format_option(threaded), 3.0) == {}


def test_ocr_render_scale_without_docling(monkeypatch):
    monkeypatch.setitem(sys.modules, "docling.backend.docling_parse_backend", None)
    assert preprocess._ocr_render_scale(_format_option(object), 3.0) == {}


def test_pdfs_are_read_with_pypdfium2_only_where_docling_parse_is_missing(monkeypatch):
    import importlib.util
    import types
    real = importlib.util.find_spec
    for name in ("docling", "docling.backend"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    module = types.ModuleType("docling.backend.pypdfium2_backend")
    module.PyPdfiumDocumentBackend = object
    monkeypatch.setitem(sys.modules, module.__name__, module)
    there = {"docling_parse": True}
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: there[n] if n in there else real(n, *a))
    assert preprocess._pdf_backend() == {}
    there["docling_parse"] = None
    assert preprocess._pdf_backend() == {"backend": object}


# ── OCR at the image's own resolution (D364) ──────────────────────────────────

def _scan_pdf(path, dpi, size_in=(8.5, 11)):
    """A one-page PDF holding one image that fills the page at `dpi`."""
    from PIL import Image
    Image.new("L", (int(size_in[0] * dpi), int(size_in[1] * dpi)), 255).save(path, resolution=dpi)
    return path


@pytest.mark.parametrize("dpi, expected", [
    (300, 300 / 72),                         # read at its own resolution
    (150, preprocess.OCR_SCALE_MIN),         # never below Docling's 216 DPI
    (1200, preprocess.OCR_SCALE_MAX),        # never above 600 DPI
])
def test_pdf_ocr_scale_is_the_images_own_resolution(tmp_path, dpi, expected):
    assert preprocess.pdf_ocr_scale(_scan_pdf(tmp_path / "scan.pdf", dpi)) == pytest.approx(expected)


def test_pdf_ocr_scale_reads_the_placement_not_the_page(tmp_path):
    """The scale comes from where the image is drawn: the same image drawn at half the size, or
    turned a quarter, has twice the pixels per point, or the same."""
    import pypdf
    from pypdf import Transformation
    src = _scan_pdf(tmp_path / "scan.pdf", 300)
    for transform, expected in ((Transformation().scale(0.5), 600 / 72),
                                (Transformation().rotate(90), 300 / 72)):
        writer = pypdf.PdfWriter(clone_from=str(src))
        writer.pages[0].add_transformation(transform)
        out = tmp_path / "moved.pdf"
        writer.write(str(out))
        assert preprocess.pdf_ocr_scale(out) == pytest.approx(expected)


def test_pdf_ocr_scale_follows_the_largest_image_on_the_page(tmp_path):
    """A small, sharp logo on a 300 DPI scan does not set the scale: the image covering the most
    of the page does."""
    import pypdf
    from pypdf import Transformation
    scan = _scan_pdf(tmp_path / "scan.pdf", 300)
    logo = _scan_pdf(tmp_path / "logo.pdf", 300, size_in=(1, 1))
    writer = pypdf.PdfWriter(clone_from=str(scan))
    writer.pages[0].merge_transformed_page(pypdf.PdfReader(str(logo)).pages[0],
                                           Transformation().scale(0.1))   # 3,000 DPI as drawn
    out = tmp_path / "with-logo.pdf"
    writer.write(str(out))
    assert preprocess.pdf_ocr_scale(out) == pytest.approx(300 / 72)


def test_pdf_ocr_scale_without_an_image_or_a_readable_file_is_the_floor(tmp_path):
    import pypdf
    writer = pypdf.PdfWriter()
    writer.add_blank_page(612, 792)
    blank = tmp_path / "blank.pdf"
    writer.write(str(blank))
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    assert preprocess.pdf_ocr_scale(blank) == preprocess.OCR_SCALE_MIN
    assert preprocess.pdf_ocr_scale(broken) == preprocess.OCR_SCALE_MIN


def _form_scan_pdf(path, tmp_path, *, page_cm, form_matrix=None):
    """A 300 DPI letter scan drawn through a form XObject: the page applies `page_cm` and draws
    the form, which applies `form_matrix` (its /Matrix) and draws the image at its pixel size."""
    import pypdf
    from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, StreamObject
    scan = pypdf.PdfReader(str(_scan_pdf(tmp_path / "src.pdf", 300)))
    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(612, 792)
    (src_image,) = scan.pages[0]["/Resources"]["/XObject"].values()
    image = writer._add_object(src_image.get_object().clone(writer))
    form = StreamObject()
    form.set_data(b"q 2550 0 0 3300 0 0 cm /Im0 Do Q")
    form.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                 NameObject("/BBox"): ArrayObject([FloatObject(v) for v in (0, 0, 2550, 3300)]),
                 NameObject("/Resources"): DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): image})})})
    if form_matrix:
        form[NameObject("/Matrix")] = ArrayObject([FloatObject(v) for v in form_matrix])
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/Fm0"): writer._add_object(form)})})
    content = StreamObject()
    content.set_data(f"q {page_cm} cm /Fm0 Do Q".encode())
    page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(str(path))
    return path


@pytest.mark.parametrize("page_cm, form_matrix", [
    ("0.24 0 0 0.24 0 0", None),            # scaled by the page around the form
    ("1 0 0 1 0 0", (0.24, 0, 0, 0.24, 0, 0)),  # scaled by the form's own /Matrix
])
def test_pdf_ocr_scale_follows_transforms_into_a_form(tmp_path, page_cm, form_matrix):
    """A scan drawn inside a form XObject is measured with every transformation above it: here
    2,550 px across 612 pt, 300 DPI, whichever level scales it."""
    pdf = _form_scan_pdf(tmp_path / "form.pdf", tmp_path, page_cm=page_cm, form_matrix=form_matrix)
    assert preprocess.pdf_ocr_scale(pdf) == pytest.approx(300 / 72)


def test_one_damaged_page_does_not_lower_the_others(monkeypatch, tmp_path):
    import pypdf
    writer = pypdf.PdfWriter()
    for path in (_scan_pdf(tmp_path / "a.pdf", 300), _scan_pdf(tmp_path / "b.pdf", 300)):
        writer.append(str(path))
    pdf = tmp_path / "two.pdf"
    writer.write(str(pdf))
    real = preprocess._page_image_scale
    calls = []

    def first_page_breaks(page, reader):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("damaged content stream")
        return real(page, reader)

    monkeypatch.setattr(preprocess, "_page_image_scale", first_page_breaks)
    assert preprocess.pdf_page_ocr_scales(pdf) == pytest.approx([preprocess.OCR_SCALE_MIN, 300 / 72])


def test_forced_slices_hold_no_more_pixels_than_chunk_size_pages_at_3x():
    """Forced pages are cut by pixels, in ascending scale, so a slice of 600 DPI pages holds about
    as many pixels as one of 216 DPI pages, and a sharp page does not raise a dull slice's scale."""
    scales = [3.0] * 4 + [6.0] * 4 + [3.0] * 2          # 6x is four pages' worth of 3x pixels
    slices = preprocess._ocr_slices(10, list(range(10)), 8, force_all=True, scales=scales)
    assert slices == [([0, 1, 2, 3, 8, 9], True), ([4, 5], True), ([6, 7], True)]
    # Without scales, and for pages keeping their text layer, slicing is by page count as before.
    assert preprocess._ocr_slices(10, [], 8) == [(list(range(8)), False), ([8, 9], False)]
    # A page over the whole budget alone is a slice of its own, never an empty one.
    assert preprocess._ocr_slices(2, [0, 1], 3, force_all=True, scales=[8.0, 8.0]) == [([0], True), ([1], True)]


def test_a_small_scan_over_the_pixel_budget_is_sliced(monkeypatch, tmp_path):
    """Twenty 600 DPI pages are under chunk_size by count but about 150 pages' worth of 3x pixels,
    so they are converted in slices rather than at once."""
    monkeypatch.setattr(preprocess, "pdf_page_count", lambda p: 20)
    monkeypatch.setattr(preprocess, "pdf_page_ocr_scales", lambda p: [600 / 72] * 20)
    monkeypatch.setattr(preprocess, "sha256_file", lambda p: "abc")
    seen = {}

    def slices(path, cut):
        seen["slices"] = cut
        return {"pages": [{"page": 1, "markdown": "x"}]}

    monkeypatch.setattr(preprocess, "process_pdf_slices", slices)
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"")
    preprocess.process_with_docling(pdf, force_ocr=True)
    assert len(seen["slices"]) == 4 and all(len(p) == 5 for p, _ in seen["slices"])


@pytest.mark.parametrize("force_ocr, expected", [(True, 4.5), (False, None)])
def test_a_forced_ocr_conversion_is_built_at_the_files_scale(monkeypatch, tmp_path, force_ocr, expected):
    """The single conversion (a small PDF, or one slice in its own process) builds its converter
    at the scale of the file it converts; a text conversion keeps Docling's default."""
    import types
    monkeypatch.setitem(sys.modules, "docling.document_converter",
                        types.SimpleNamespace(DocumentConverter=object))
    monkeypatch.setattr(preprocess, "pdf_page_count", lambda p: 1)
    monkeypatch.setattr(preprocess, "pdf_ocr_scale", lambda p: 4.5)
    seen = {}

    def build(force, **kw):
        seen.update(kw)
        raise RuntimeError("stop here")

    monkeypatch.setattr(preprocess, "build_converter", build)
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"")
    assert "error" in preprocess.process_with_docling(pdf, force_ocr=force_ocr, detect=False)
    assert seen["ocr_scale"] == expected


def test_build_converter_sets_a_forced_ocr_conversions_scale():
    """The OCR reads at the scale asked for, and D352 renders the page at that same scale."""
    docling_base_models = pytest.importorskip("docling.datamodel.base_models")
    pytest.importorskip("docling.datamodel.backend_options")
    pdf = docling_base_models.InputFormat.PDF
    forced = preprocess.build_converter(force_ocr=True, ocr_scale=4.5).format_to_options[pdf]
    assert forced.pipeline_options.ocr_options.scale == 4.5
    if preprocess._ocr_render_scale(type(forced), 3.0):
        assert forced.backend_options.render_scale == 4.5
    text = preprocess.build_converter(force_ocr=False, ocr_scale=4.5).format_to_options[pdf]
    assert text.pipeline_options.ocr_options.scale == 3.0


# ── metadata: what the page-scoped decision reports (#605) ────────────────────

def test_metadata_names_the_pages_when_ocr_was_page_scoped(monkeypatch, tmp_path):
    import watchdog.pipeline.preprocess as preprocess_mod

    monkeypatch.setattr(preprocess_mod, "pdf_page_count", lambda p: 6)
    monkeypatch.setattr(preprocess_mod, "pdf_ocr_plan", lambda p, n: ([1, 3], [1]))
    monkeypatch.setattr(preprocess_mod, "process_pdf_slices",
                        lambda p, slices: {"pages": [{"page": 1, "markdown": "x"}]})
    monkeypatch.setattr(preprocess_mod, "sha256_file", lambda p: "abc")

    result = preprocess_mod.process_with_docling(tmp_path / "doc.pdf")
    assert result["metadata"]["ocr_pages"] == [2, 4]        # 1-indexed
    assert result["metadata"]["ocr_used"] is True
    assert result["metadata"]["garbled_detected"] is True


def test_metadata_omits_ocr_pages_when_the_whole_document_was_ocred(monkeypatch, tmp_path):
    """`ocr_used` already says it — a page list adds nothing when it's every page."""
    import watchdog.pipeline.preprocess as preprocess_mod

    monkeypatch.setattr(preprocess_mod, "pdf_page_count", lambda p: 60)
    monkeypatch.setattr(preprocess_mod, "pdf_ocr_plan", lambda p, n: (list(range(60)), []))
    monkeypatch.setattr(preprocess_mod, "process_pdf_slices",
                        lambda p, slices: {"pages": [{"page": 1, "markdown": "x"}]})
    monkeypatch.setattr(preprocess_mod, "sha256_file", lambda p: "abc")

    result = preprocess_mod.process_with_docling(tmp_path / "doc.pdf")
    assert "ocr_pages" not in result["metadata"]
    assert result["metadata"]["ocr_used"] is True


def test_a_clean_small_pdf_never_reaches_the_slicing_path(monkeypatch, tmp_path):
    """No mixed verdict and under chunk_size: one in-process conversion, exactly
    as before #605. Slicing a document that doesn't need it would cost a
    subprocess and a Docling start-up for nothing."""
    import watchdog.pipeline.preprocess as preprocess_mod

    monkeypatch.setattr(preprocess_mod, "pdf_page_count", lambda p: 5)
    monkeypatch.setattr(preprocess_mod, "pdf_ocr_plan", lambda p, n: ([], []))
    monkeypatch.setattr(preprocess_mod, "process_pdf_slices",
                        lambda p, slices: pytest.fail("must not slice a uniform small PDF"))
    monkeypatch.setattr(preprocess_mod, "build_converter",
                        lambda force, **kw: (_ for _ in ()).throw(RuntimeError("stop here")))

    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"")
    assert "error" in preprocess_mod.process_with_docling(pdf)


# ── pdf_ocr_plan — real corpus documents (#580, #605) ─────────────────────────
# Slow-ish (real pypdf extraction on real files) and skipped when the corpus
# isn't present, so kept separate from the fast synthetic tests above.

_CORPUS_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "corpora" / "extract"

# (total_pages, force_pages, garbled_pages) — measured over every page, which is
# strictly stronger than the three-page sample the #580 table was built from.
_CORPUS_EXPECTED = {
    # Page 1 is an image-only cover; the rest of the text layer is sound. Under
    # the pre-#605 sample this document was the false positive that forced OCR
    # over all 36 pages and flattened its reconciliation table.
    "Annual-Financial-Report-19-20.pdf": (36, [0], []),
    # The back cover is a full-page photograph with an address typed over it: read by OCR, like a
    # stamped scan, which it can't be told from (D475).
    "Annual-Financial-Report-20-21.pdf": (70, [69], []),
    # Pages 25-31 are a scanned court order bound into a born-digital report —
    # the mixed document this issue exists for.
    "Laurentian First Report of the Monitor.pdf": (34, [24, 25, 26, 27, 28, 29, 30], []),
    "Laurentian Pre-Filing Report of the Proposed Monitor.pdf": (47, [], []),
    # Genuinely no text layer on any page: still forced, all 17.
    "CV-21-00656040-00CL Laurentian U Initial Order 1 FEB 2021.pdf": (17, list(range(17)), []),
    "Pension Order Morawetz CJ- March 17 2021(as stamped by Court).PDF": (5, [], []),
}


@pytest.mark.skipif(not _CORPUS_DIR.is_dir(), reason="benchmark corpus not present")
@pytest.mark.parametrize("filename,expected", _CORPUS_EXPECTED.items())
def test_corpus_ocr_plans(filename, expected):
    """Regression table from #580/#597, now page by page: the AFR 19-20 misfire
    must stay fixed, the Initial Order's genuine empty text layer must keep
    forcing OCR, and no clean page in any of the six may read as garbled."""
    total_pages, force_pages, garbled_pages = expected
    assert preprocess.pdf_page_count(_CORPUS_DIR / filename) == total_pages
    result = preprocess.pdf_ocr_plan(_CORPUS_DIR / filename, total_pages)
    assert result == (force_pages, garbled_pages), (
        f"{filename}: expected (force, garbled)={(force_pages, garbled_pages)}, got {result}"
    )





# ── the OCR engine that actually read a document (D372) ──────────────────────

def _converter_with(*pipelines):
    import types
    return types.SimpleNamespace(initialized_pipelines={i: p for i, p in enumerate(pipelines)})


def test_the_engine_auto_picked_is_read_from_the_auto_model():
    import types

    class RapidOcrModel:
        pass

    class OcrAutoModel:
        def __init__(self):
            self._engine = RapidOcrModel()

    auto = _converter_with(types.SimpleNamespace(ocr_model=OcrAutoModel()))
    assert preprocess.ocr_engine_used(auto) == "rapidocr"


def test_an_engine_chosen_by_name_is_read_from_the_model_itself():
    import types

    class TesseractOcrModel:
        pass

    named = _converter_with(types.SimpleNamespace(ocr_model=TesseractOcrModel()))
    assert preprocess.ocr_engine_used(named) == "tesseract"


def test_no_ocr_model_is_none_and_no_pipeline_is_unknown():
    import types
    assert preprocess.ocr_engine_used(_converter_with(types.SimpleNamespace())) == "none"  # a Word file
    assert preprocess.ocr_engine_used(_converter_with()) == "unknown"                       # never converted
    assert preprocess.ocr_engine_used(object()) == "unknown"                                # not a converter


def test_the_metadata_names_the_engine_the_setting_and_the_platform(monkeypatch):
    monkeypatch.setattr(preprocess, "_config_get", lambda key, default=None: "auto" if key == "ocr_engine" else default)
    monkeypatch.setattr(preprocess, "_package_version", lambda name: {"rapidocr": "3.1", "docling": "2.9"}.get(name))
    meta = preprocess.ocr_provenance("rapidocr")
    assert meta == {"ocr_engine": "rapidocr", "ocr_engine_configured": "auto", "platform": sys.platform,
                    "ocr_engine_version": "3.1", "docling_version": "2.9"}


def test_direct_text_is_read_by_no_engine(tmp_path):
    f = tmp_path / "note.txt"
    f.write_text("plain text")
    assert preprocess.process_direct_text(f)["metadata"]["ocr_engine"] == "none"


def test_slices_report_the_engines_they_used(tmp_path, monkeypatch):
    """A document converted in slices records every engine its slices used, joined; a slice that
    used none (its text came from the file) adds nothing."""
    from pathlib import Path as _Path
    engines = iter(["tesseract", "rapidocr", "none"])

    def fake_slice(slice_path, page_numbers, force_ocr, ocr_lang=None):
        return {"pages": [{"page": page_numbers[0] + 1, "markdown": "text"}],
                "metadata": {"ocr_engine": next(engines)}}

    monkeypatch.setattr(preprocess, "pdf_extract_pages", _fake_extract(tmp_path))
    monkeypatch.setattr(preprocess, "_run_slice_subprocess", fake_slice)
    monkeypatch.setattr(preprocess, "_config_get", lambda key, default=None: 1 if key == "chunk_workers" else default)
    result = process_pdf_slices(_Path("/fake/doc.pdf"), [([0], True), ([1], True), ([2], False)])
    assert result["ocr_engine"] == "rapidocr+tesseract"


def test_tesseract_without_language_data_is_not_ready(monkeypatch):
    import types
    monkeypatch.setitem(sys.modules, "tesserocr", types.SimpleNamespace(get_languages=lambda: ("./", [])))
    assert preprocess._tesseract_ready() is False
    monkeypatch.setitem(sys.modules, "tesserocr", types.SimpleNamespace(get_languages=lambda: ("./", ["osd"])))
    assert preprocess._tesseract_ready() is False          # orientation data reads no text
    monkeypatch.setitem(sys.modules, "tesserocr", types.SimpleNamespace(get_languages=lambda: ("/td", ["eng", "osd"])))
    assert preprocess._tesseract_ready() is True


def test_auto_passes_over_tesseract_without_language_data_but_the_tesseract_setting_does_not(monkeypatch):
    """Under `auto`, a Tesseract with no language data used to fail the whole conversion; now
    another engine reads the document. Asked for by name, Tesseract is still used, so its own
    error says what is missing."""
    import types
    pytest.importorskip("docling")
    from docling.datamodel.pipeline_options import OcrAutoOptions, TesseractOcrOptions
    monkeypatch.setitem(sys.modules, "tesserocr", types.SimpleNamespace(get_languages=lambda: ("./", [])))
    monkeypatch.setattr(preprocess, "_tesseract_program", lambda: None)
    assert isinstance(preprocess._make_tesseract_opts(False), OcrAutoOptions)
    assert isinstance(preprocess._make_tesseract_opts(False, required=True), TesseractOcrOptions)


# ── auto's engine off macOS (D373) ───────────────────────────────────────────

def _auto_engine(monkeypatch, *, rapid: bool, tesseract_ready: bool, platform: str = "linux"):
    pytest.importorskip("docling")
    from docling.datamodel.base_models import InputFormat
    monkeypatch.setattr(preprocess, "_config_get", lambda key, default=None: "auto" if key == "ocr_engine" else default)
    monkeypatch.setattr(preprocess.sys, "platform", platform)
    monkeypatch.setattr(preprocess, "_rapidocr_installed", lambda: rapid)
    monkeypatch.setattr(preprocess, "_orient_rapidocr_by_page", lambda: None)
    monkeypatch.setattr(preprocess, "_tesseract_ready", lambda: tesseract_ready)
    monkeypatch.setattr(preprocess, "_tesseract_program", lambda: None)
    import types
    monkeypatch.setitem(sys.modules, "tesserocr", types.SimpleNamespace())
    conv = preprocess.build_converter(False, load_models=False)
    return type(conv.format_to_options[InputFormat.PDF].pipeline_options.ocr_options).__name__


def test_auto_uses_rapidocr_off_macos_even_with_tesseract_ready(monkeypatch):
    assert _auto_engine(monkeypatch, rapid=True, tesseract_ready=True) == "RapidOcrOptions"


def test_auto_falls_back_to_tesseract_then_doclings_pick_without_rapidocr(monkeypatch):
    assert _auto_engine(monkeypatch, rapid=False, tesseract_ready=True) == "TesseractOcrOptions"
    assert _auto_engine(monkeypatch, rapid=False, tesseract_ready=False) == "OcrAutoOptions"


def test_the_tesseract_setting_still_uses_tesseract(monkeypatch):
    pytest.importorskip("docling")
    import types
    from docling.datamodel.base_models import InputFormat
    monkeypatch.setattr(preprocess, "_config_get", lambda key, default=None: "tesseract" if key == "ocr_engine" else default)
    monkeypatch.setattr(preprocess, "_rapidocr_installed", lambda: True)
    monkeypatch.setitem(sys.modules, "tesserocr", types.SimpleNamespace())
    conv = preprocess.build_converter(False, load_models=False)
    assert type(conv.format_to_options[InputFormat.PDF].pipeline_options.ocr_options).__name__ == "TesseractOcrOptions"


# ── Tesseract without its Python binding: the installed program ─────────────

def _no_binding(monkeypatch, program, langs):
    pytest.importorskip("docling")
    monkeypatch.setitem(sys.modules, "tesserocr", None)        # the app ships no binding
    monkeypatch.setattr(preprocess, "_tesseract_program", lambda: program)
    monkeypatch.setattr(preprocess, "_tesseract_program_languages", lambda p: langs)


def test_without_the_binding_tesseract_runs_through_the_installed_program(monkeypatch):
    """The desktop app has no `tesserocr`, so the `tesseract` setting used to fall through to
    another engine without a word. It now runs the program, with the languages it has."""
    _no_binding(monkeypatch, "/opt/homebrew/bin/tesseract", ["eng", "snum"])
    from docling.datamodel.pipeline_options import TesseractCliOcrOptions
    for required in (True, False):
        opts = preprocess._make_tesseract_opts(True, required=required)
        assert isinstance(opts, TesseractCliOcrOptions)
        assert opts.tesseract_cmd == "/opt/homebrew/bin/tesseract"
        assert opts.lang == ["eng"] and opts.force_full_page_ocr is True


def test_a_program_with_no_language_data_is_passed_over_by_auto_but_not_by_the_setting(monkeypatch):
    _no_binding(monkeypatch, "/usr/bin/tesseract", [])
    from docling.datamodel.pipeline_options import OcrAutoOptions, TesseractCliOcrOptions
    assert isinstance(preprocess._make_tesseract_opts(False), OcrAutoOptions)
    assert isinstance(preprocess._make_tesseract_opts(False, required=True), TesseractCliOcrOptions)


def test_the_tesseract_setting_without_tesseract_fails_instead_of_using_another_engine(monkeypatch):
    _no_binding(monkeypatch, None, [])
    from docling.datamodel.pipeline_options import OcrAutoOptions
    assert isinstance(preprocess._make_tesseract_opts(False), OcrAutoOptions)
    with pytest.raises(RuntimeError, match="Tesseract isn't installed"):
        preprocess._make_tesseract_opts(False, required=True)


def test_the_program_is_found_where_its_installer_put_it_when_path_lacks_it(monkeypatch, tmp_path):
    """An app started from the Finder does not inherit the shell's PATH."""
    program = tmp_path / ("tesseract.exe" if sys.platform == "win32" else "tesseract")
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(preprocess, "_TESSERACT_DIRS", (str(tmp_path / "missing"), str(tmp_path)))
    assert Path(preprocess._tesseract_program()) == program
    monkeypatch.setattr(preprocess, "_TESSERACT_DIRS", (str(tmp_path / "missing"),))
    assert preprocess._tesseract_program() is None


def test_the_programs_languages_skip_the_heading_and_orientation_data(monkeypatch):
    import types
    out = 'List of available languages in "/opt/homebrew/share/tessdata/" (3):\neng\nosd\nfra\n'
    monkeypatch.setattr(preprocess.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=out))
    assert preprocess._tesseract_program_languages("tesseract") == ["eng", "fra"]

    def broken(*a, **k):
        raise OSError("not executable")
    monkeypatch.setattr(preprocess.subprocess, "run", broken)
    assert preprocess._tesseract_program_languages("tesseract") == []


def _easyocr_setting(monkeypatch, installed):
    pytest.importorskip("docling")
    from importlib import util
    from docling.datamodel.base_models import InputFormat
    real = util.find_spec
    monkeypatch.setattr(util, "find_spec", lambda name, *a: (object() if installed else None) if name == "easyocr" else real(name, *a))
    monkeypatch.setattr(preprocess, "_config_get", lambda key, default=None: "easyocr" if key == "ocr_engine" else default)
    conv = preprocess.build_converter(False, load_models=False)
    return type(conv.format_to_options[InputFormat.PDF].pipeline_options.ocr_options).__name__


def test_the_easyocr_setting_uses_easyocr_not_doclings_own_pick(monkeypatch):
    """It used to build Docling's `auto`, which reads with Apple Vision or RapidOCR first."""
    assert _easyocr_setting(monkeypatch, installed=True) == "EasyOcrOptions"


def test_the_easyocr_setting_without_easyocr_fails_instead_of_using_another_engine(monkeypatch):
    with pytest.raises(RuntimeError, match="EasyOCR isn't installed"):
        _easyocr_setting(monkeypatch, installed=False)


# ── each page's own text (D377, #816) ────────────────────────────────────────

class _CrossPageListDoc:
    """A Docling document whose list runs from page 1 onto page 2. The whole-document export
    prints the list before the page break, as Docling does; each page's own export is right."""
    pages = {1: object(), 2: object(), 3: object()}
    _own = {1: "Intro.\n\n- a) first\n- b) second", 2: "- c) third\n\nAfter the list.", 3: ""}

    def export_to_markdown(self, page_no=None, page_break_placeholder=None, **kw):
        if page_no is not None:
            return self._own[page_no]
        brk = page_break_placeholder or ""
        return "Intro.\n\n- a) first\n- b) second\n- c) third" + brk + "After the list." + brk


def test_a_list_crossing_a_page_break_keeps_each_item_on_its_own_page():
    pages = preprocess._markdown_pages(_CrossPageListDoc())
    assert pages == [{"page": 1, "markdown": "Intro.\n\n- a) first\n- b) second"},
                     {"page": 2, "markdown": "- c) third\n\nAfter the list."}]      # empty page 3 left out


def test_a_document_without_pages_is_exported_whole():
    class Docx:
        pages = {}
        def export_to_markdown(self, **kw):
            return "All of it &amp; more"
    assert preprocess._markdown_pages(Docx()) == [{"page": 1, "markdown": "All of it & more"}]


# ── RapidOCR orients a page's lines together (D382) ──────────────────────────

def test_a_group_is_upside_down_only_when_its_average_says_so():
    # One confident "180" among upright lines is the false flip that dropped whole lines.
    assert not preprocess._page_upside_down([("0", 0.9), ("0", 0.95), ("180", 0.95), ("0", 0.8)])
    assert preprocess._page_upside_down([("180", 1.0), ("180", 0.99), ("0", 0.6), ("180", 0.91)])
    assert not preprocess._page_upside_down([("180", 0.5)])     # a tie stays as printed
    assert not preprocess._page_upside_down([])


def test_tall_boxes_are_the_ones_rapidocr_crops_a_quarter_turn():
    assert preprocess._tall_box([[0, 0], [10, 0], [10, 15], [0, 15]])
    assert not preprocess._tall_box([[0, 0], [10, 0], [10, 14], [0, 14]])
    assert not preprocess._tall_box([[0, 0], [300, 0], [300, 20], [0, 20]])


def test_rapidocrs_patched_methods_keep_their_shape():
    """The fix replaces two of RapidOCR's own methods. If an upgrade renames one or changes what
    it takes, Watchdog falls back to RapidOCR's line-by-line turning, so this fails first."""
    pytest.importorskip("cv2")
    import inspect
    from rapidocr import RapidOCR
    for name, params in preprocess._RAPIDOCR_PATCHED.items():
        assert list(inspect.signature(getattr(RapidOCR, name)).parameters) == params, name
    assert callable(getattr(RapidOCR, "_load_cls_model", None))
    from rapidocr.ch_ppocr_cls import TextClsOutput
    out = TextClsOutput(img_list=[], cls_res=[])
    assert out.img_list == [] and out.cls_res == []


def _patched_rapidocr(monkeypatch):
    pytest.importorskip("cv2")
    from rapidocr import RapidOCR
    for name in preprocess._RAPIDOCR_PATCHED:
        monkeypatch.setattr(RapidOCR, name, getattr(RapidOCR, name))
    monkeypatch.setattr(RapidOCR, "_watchdog_page_orientation", False, raising=False)
    preprocess._orient_rapidocr_by_page()
    assert RapidOCR._watchdog_page_orientation
    return RapidOCR


class _Classifier:
    """RapidOCR's classifier as the patch uses it: verdicts given, lines turned above cls_thresh."""

    def __init__(self, verdicts):
        self.verdicts, self.cls_thresh = verdicts, 0.9

    def __call__(self, imgs):
        import cv2
        from rapidocr.ch_ppocr_cls import TextClsOutput
        out = [cv2.rotate(im, cv2.ROTATE_180) if "180" in lab and s > self.cls_thresh else im
               for im, (lab, s) in zip(imgs, self.verdicts)]
        return TextClsOutput(img_list=out, cls_res=list(self.verdicts))


def _lines(n):
    import numpy as np
    return [np.arange(6, dtype=np.uint8).reshape(2, 3) + 10 * i for i in range(n)]


def _turned(before, after):
    import numpy as np
    return [not np.array_equal(b, a) for b, a in zip(before, after)]


def test_lines_are_turned_only_when_the_page_majority_says_so(monkeypatch):
    RapidOCR = _patched_rapidocr(monkeypatch)
    ocr = object.__new__(RapidOCR)
    # An upright page with one confident false "180": nothing turns (RapidOCR turned it).
    classifier = _Classifier([("0", 0.99), ("180", 0.95), ("0", 0.9)])
    ocr._load_cls_model = lambda: classifier
    ocr._watchdog_tall = [False, False, False]
    lines = _lines(3)
    out, _ = ocr.cls_and_rotate(lines)
    assert _turned(lines, out) == [False, False, False]
    assert classifier.cls_thresh == 0.9                  # the classifier's own setting is restored
    # A sideways page: its tall lines mostly read upside down, so all of them turn, the one the
    # classifier doubted too; the wide line beside them is judged on its own.
    classifier = _Classifier([("180", 1.0), ("0", 0.6), ("180", 0.99), ("0", 0.99)])
    ocr._load_cls_model = lambda: classifier
    ocr._watchdog_tall = [True, True, True, False]
    lines = _lines(4)
    out, res = ocr.cls_and_rotate(lines)
    assert _turned(lines, out) == [True, True, True, False]
    assert res.img_list == out


def test_detection_notes_which_boxes_are_tall(monkeypatch):
    import numpy as np
    pytest.importorskip("cv2")
    from rapidocr import RapidOCR
    boxes = np.array([[[0, 0], [300, 0], [300, 20], [0, 20]], [[0, 0], [20, 0], [20, 300], [0, 300]]])
    det = type("Det", (), {"boxes": boxes})()
    monkeypatch.setattr(RapidOCR, "detect_and_crop", lambda self, img, op_record: (["a", "b"], det))
    RapidOCR = _patched_rapidocr(monkeypatch)
    ocr = object.__new__(RapidOCR)
    crops, got = ocr.detect_and_crop(None, {})
    assert crops == ["a", "b"] and got is det and ocr._watchdog_tall == [False, True]


def test_a_rapidocr_without_its_classifier_loader_is_left_as_it_is(monkeypatch, capsys):
    pytest.importorskip("cv2")
    from rapidocr import RapidOCR
    monkeypatch.setattr(RapidOCR, "_watchdog_page_orientation", False, raising=False)
    monkeypatch.setattr(RapidOCR, "_load_cls_model", None, raising=False)
    original = RapidOCR.cls_and_rotate
    preprocess._orient_rapidocr_by_page()
    assert RapidOCR.cls_and_rotate is original
    assert "_load_cls_model has changed" in capsys.readouterr().err


def test_a_changed_rapidocr_is_left_as_it_is(monkeypatch, capsys):
    pytest.importorskip("cv2")
    from rapidocr import RapidOCR
    monkeypatch.setattr(RapidOCR, "_watchdog_page_orientation", False, raising=False)
    monkeypatch.setattr(RapidOCR, "cls_and_rotate", lambda self, img, extra: None)
    original = RapidOCR.detect_and_crop
    preprocess._orient_rapidocr_by_page()
    assert RapidOCR.detect_and_crop is original and not RapidOCR._watchdog_page_orientation
    assert "cls_and_rotate has changed" in capsys.readouterr().err


# ── each document's language (D383) ─────────────────────────────────────────────

_FR = ("Attendu que la débitrice a déposé une demande visant l'obtention d'une ordonnance initiale "
       "en vertu de la Loi, le tribunal a pris connaissance de la déclaration sous serment du "
       "directeur financier ainsi que des pièces qui y sont jointes, et le contrôleur proposé a "
       "consenti à agir à ce titre.")
_EN = ("The applicant filed an application seeking an initial order under the Act, and the court "
       "has reviewed the affidavit of the chief financial officer together with the exhibits "
       "attached to it, and the proposed monitor has consented to act in that capacity.")


def _scan(texts: list[str], engine: str = "ocrmac", ocr_pages: list[int] | None = None) -> dict:
    return {"page_count": len(texts),
            "pages": [{"page": i + 1, "markdown": t} for i, t in enumerate(texts)],
            "metadata": {"ocr_used": True, "ocr_engine": engine,
                         **({"ocr_pages": ocr_pages} if ocr_pages else {})}}


def test_a_scan_mostly_in_another_language_is_read_again_in_it_without_a_question(monkeypatch):
    pytest.importorskip("py3langid")
    asked = []

    def fake_read(path, pages, ocr_lang):
        asked.append((pages, ocr_lang))
        return {"pages": [{"page": p, "markdown": f"relu {p}"} for p in pages],
                "text_positions": {"engine": "ocrmac", "pages": {str(p): {"lines": []} for p in pages}}}

    monkeypatch.setattr(preprocess, "_read_pages", fake_read)
    monkeypatch.setattr(preprocess, "_config_get", lambda key, default=None: default)
    result = _scan([_FR, _FR, "Signé"])
    preprocess.apply_language(Path("doc.pdf"), result)
    assert asked == [([1, 2, 3], ["fr-FR", "en-US"])]
    lang = result["metadata"]["language"]
    assert lang["code"] == "fr" and lang["source"] == "detected" and lang["mixed"] is False
    assert lang["reread"] == {"fr": [1, 2, 3]} and "ask" not in lang
    assert [p["markdown"] for p in result["pages"]] == ["relu 1", "relu 2", "relu 3"]
    assert set(result["text_positions"]["pages"]) == {"1", "2", "3"}


def test_born_digital_french_is_recorded_and_nothing_is_read_again(monkeypatch):
    pytest.importorskip("py3langid")
    monkeypatch.setattr(preprocess, "_read_pages", lambda *a: pytest.fail("nothing is scanned"))
    result = {"pages": [{"page": 1, "markdown": _FR}], "metadata": {"ocr_used": False, "ocr_engine": "ocrmac"}}
    preprocess.apply_language(Path("doc.pdf"), result)
    assert result["metadata"]["language"] == {"code": "fr", "source": "detected", "mixed": False,
                                              "pages": {"fr": [1]}}


def test_a_mixed_scan_asks_about_its_other_language_pages_and_reads_nothing_yet(monkeypatch):
    pytest.importorskip("py3langid")
    monkeypatch.setattr(preprocess, "_read_pages", lambda *a: pytest.fail("the reporter is asked first"))
    result = _scan([_EN, _EN, _EN, _FR, _FR], ocr_pages=[4])
    preprocess.apply_language(Path("doc.pdf"), result)
    lang = result["metadata"]["language"]
    assert lang["code"] == "en" and lang["mixed"] is True
    assert lang["pages"] == {"en": [1, 2, 3], "fr": [4, 5]}
    assert lang["ask"] == {"fr": [4]}


def test_a_sidecar_language_skips_detection(monkeypatch):
    monkeypatch.setattr(preprocess._language, "page_language", lambda text: pytest.fail("not detected"))
    monkeypatch.setattr(preprocess, "_read_pages", lambda path, pages, ocr_lang: {"pages": []})
    monkeypatch.setattr(preprocess, "_config_get", lambda key, default=None: default)
    result = _scan([_EN])
    preprocess.apply_language(Path("doc.pdf"), result, "fr")
    lang = result["metadata"]["language"]
    assert lang["source"] == "sidecar" and lang["code"] == "fr" and lang["reread"] == {"fr": [1]}
    assert result["pages"][0]["markdown"] == _EN   # a page the reread found nothing on keeps its text


def test_reread_reports_what_it_could_not_read_and_keeps_the_first_reading(monkeypatch):
    monkeypatch.setattr(preprocess, "_tesseract_languages", lambda: ["eng"])
    result = _scan([_FR], engine="tesseract")
    out = preprocess.reread(Path("doc.pdf"), result, {"fr": [1]})
    assert out["reread"] == {} and "no French language data" in out["notes"][0]
    assert result["pages"][0]["markdown"] == _FR

    monkeypatch.setattr(preprocess, "_read_pages", lambda *a: {"error": "boom"})
    out = preprocess.reread(Path("doc.pdf"), _scan([_FR]), {"fr": [1]})
    assert out["reread"] == {} and "boom" in out["notes"][0]


def test_reread_skips_a_language_the_ocr_languages_setting_already_read_in(monkeypatch):
    monkeypatch.setattr(preprocess, "_read_pages", lambda *a: pytest.fail("already read in French"))
    monkeypatch.setattr(preprocess, "_config_get",
                        lambda key, default=None: ["fr-FR", "en-US"] if key == "ocr_languages" else default)
    assert preprocess.reread(Path("doc.pdf"), _scan([_FR]), {"fr": [1]}) == {"reread": {}, "notes": []}


def test_merge_reading_adds_a_page_the_first_reading_missed():
    result = {"pages": [{"page": 1, "markdown": "a"}, {"page": 3, "markdown": "c"}],
              "text_positions": {"engine": "ocrmac", "pages": {"1": {"old": True}}}}
    preprocess._merge_reading(result, {"pages": [{"page": 2, "markdown": "b"}, {"page": 3, "markdown": "C"}],
                                       "text_positions": {"engine": "ocrmac", "pages": {"3": {"new": True}}}})
    assert [(p["page"], p["markdown"]) for p in result["pages"]] == [(1, "a"), (2, "b"), (3, "C")]
    assert result["text_positions"]["pages"] == {"1": {"old": True}, "3": {"new": True}}


def test_slice_subprocess_is_given_the_language_codes(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        import types
        return types.SimpleNamespace(stdout=json.dumps({"pages": [{"page": 1, "markdown": "x"}]}), stderr="")

    monkeypatch.setattr(preprocess.subprocess, "run", fake_run)
    preprocess._run_slice_subprocess(tmp_path / "s.pdf", [4], True, ["fra", "eng"])
    assert seen["cmd"][-2:] == ["--ocr-lang", "fra,eng"]
    preprocess._run_slice_subprocess(tmp_path / "s.pdf", [4], True)
    assert "--ocr-lang" not in seen["cmd"]


def test_stamp_document_carries_language():
    from watchdog.pipeline import orchestrate
    lang = {"code": "fr", "source": "detected", "mixed": False, "pages": {"fr": [1]}}
    ex = {"document": {}}
    orchestrate._stamp_document(ex, sha="s" * 64, skill_label="general-records", pf={
        "filename": "a.pdf", "pages": [], "processing": {"source_type": "docling", "language": lang}})
    assert ex["document"]["language"] == lang


# ── Step timings ──────────────────────────────────────────────────────────────

def test_main_reports_timings_with_a_total(tmp_path, monkeypatch, capsys):
    """Every file's JSON says how long its own process took, so the chew can show where time
    goes; a plain-text file has no Docling steps, only the language step and the total."""
    monkeypatch.setattr(preprocess, "_TIMINGS", {})
    f = tmp_path / "doc.txt"
    f.write_text("hello world")
    monkeypatch.setattr("sys.argv", ["preprocess.py", str(f)])
    preprocess.main()
    timings = json.loads(capsys.readouterr().out)["timings"]
    assert timings["total"] >= 0
    assert "language" in timings
    assert not any(k.startswith("docling_") for k in timings)


def test_docling_stage_times_are_summed_per_stage(monkeypatch):
    monkeypatch.setattr(preprocess, "_TIMINGS", {})

    class Item:
        def __init__(self, times):
            self.times = times

    class Conversion:
        timings = {"layout": Item([1.0, 2.0]), "ocr": Item([0.5])}

    preprocess._add_docling_timings(Conversion())
    preprocess._add_docling_timings(Conversion())
    assert preprocess.timings_snapshot() == {"docling_layout": 6.0, "docling_ocr": 1.0}


def test_docling_timings_ignore_a_conversion_without_them(monkeypatch):
    monkeypatch.setattr(preprocess, "_TIMINGS", {})
    preprocess._add_docling_timings(object())
    assert preprocess.timings_snapshot() == {}


def test_slice_timings_fold_into_the_parent_without_their_total(monkeypatch):
    monkeypatch.setattr(preprocess, "_TIMINGS", {"models": 1.0})
    preprocess._merge_timings({"models": 2.5, "docling_layout": 4.0, "total": 9.0, "bad": "x"})
    preprocess._merge_timings(None)
    assert preprocess.timings_snapshot() == {"models": 3.5, "docling_layout": 4.0}


def test_slice_subprocess_timings_are_merged_and_dropped_from_its_result(tmp_path, monkeypatch):
    monkeypatch.setattr(preprocess, "_TIMINGS", {})
    payload = {"pages": [{"page": 1, "markdown": "x"}],
               "timings": {"models": 2.0, "convert": 3.0, "total": 5.5}}

    class Done:
        stdout = json.dumps(payload)
        stderr = ""

    monkeypatch.setattr(preprocess.subprocess, "run", lambda *a, **k: Done())
    result = preprocess._run_slice_subprocess(tmp_path / "s.pdf", [4], False)
    assert "timings" not in result
    assert result["pages"][0]["page"] == 5
    snap = preprocess.timings_snapshot()
    assert snap["models"] == 2.0 and snap["convert"] == 3.0
    assert "slice_processes" in snap and "total" not in snap



# ── The Mac's GPU for Docling (MPS) ───────────────────────────────────────────

def test_build_converter_uses_mps_when_asked():
    docling_pipeline_options = pytest.importorskip("docling.datamodel.pipeline_options")
    docling_base_models = pytest.importorskip("docling.datamodel.base_models")
    converter = preprocess.build_converter(force_ocr=False, load_models=False, device="mps")
    pdf_options = converter.format_to_options[docling_base_models.InputFormat.PDF]
    assert (pdf_options.pipeline_options.accelerator_options.device
            == docling_pipeline_options.AcceleratorDevice.MPS)


@pytest.fixture
def mac_with_gpu(monkeypatch, tmp_path):
    import types
    monkeypatch.setattr(preprocess.sys, "platform", "darwin")
    monkeypatch.setattr(preprocess, "_mps_failed_here", False)
    fake_torch = types.SimpleNamespace(
        backends=types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: True)))
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setattr(preprocess.user_config, "HOME", tmp_path / "home")
    monkeypatch.setattr(preprocess, "_stack_versions",
                        lambda: {"docling": "2.159.0", "transformers": "5.27.1", "torch": "2.15.0"})
    return fake_torch


def test_docling_device_is_cpu_off_a_mac(monkeypatch):
    monkeypatch.setattr(preprocess.sys, "platform", "win32")
    assert preprocess.docling_device() == "cpu"


def test_docling_device_is_mps_on_a_mac_with_a_gpu(mac_with_gpu):
    assert preprocess.docling_device() == "mps"


def test_docling_device_is_cpu_when_pytorch_has_no_gpu(mac_with_gpu):
    mac_with_gpu.backends.mps.is_available = lambda: False
    assert preprocess.docling_device() == "cpu"


def test_a_gpu_failure_is_remembered_until_the_versions_change(mac_with_gpu, monkeypatch):
    preprocess._remember_mps_failed()
    assert preprocess.docling_device() == "cpu"
    monkeypatch.setattr(preprocess, "_mps_failed_here", False)   # a later process
    assert preprocess.docling_device() == "cpu"
    monkeypatch.setattr(preprocess, "_stack_versions",
                        lambda: {"docling": "2.159.0", "transformers": "5.28.0", "torch": "2.15.0"})
    assert preprocess.docling_device() == "mps"


def _stub_single_conversion(monkeypatch, tmp_path, outcomes):
    """process_with_docling's single-conversion path with a fake converter per device: each
    outcome is an exception to raise or None to succeed."""
    import types
    monkeypatch.setitem(sys.modules, "docling.document_converter",
                        types.SimpleNamespace(DocumentConverter=object))
    monkeypatch.setattr(preprocess, "pdf_page_count", lambda p: 1)
    monkeypatch.setattr(preprocess, "sha256_file", lambda p: "abc")
    monkeypatch.setattr(preprocess, "_markdown_pages", lambda doc: [{"page": 1, "markdown": "text"}])
    monkeypatch.setattr(preprocess, "ocr_engine_used", lambda c: "none")
    built = []

    class Converter:
        def __init__(self, device):
            self.device = device

        def convert(self, target):
            error = outcomes[self.device]
            if error is not None:
                raise error
            return types.SimpleNamespace(document=None, timings={})

    def build(force, **kw):
        built.append(kw["device"])
        return Converter(kw["device"])

    monkeypatch.setattr(preprocess, "build_converter", build)
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"")
    return pdf, built


def test_a_conversion_the_gpu_breaks_is_converted_again_on_the_cpu(mac_with_gpu, monkeypatch, tmp_path):
    pdf, built = _stub_single_conversion(monkeypatch, tmp_path, {
        "mps": RuntimeError("Cannot convert a MPS Tensor to float64 dtype"), "cpu": None})
    result = preprocess.process_with_docling(pdf, detect=False)
    assert "error" not in result
    assert built == ["mps", "cpu"]
    assert result["metadata"]["docling_device"] == "cpu"
    assert preprocess.docling_device() == "cpu"


def test_a_conversion_on_the_gpu_records_it(mac_with_gpu, monkeypatch, tmp_path):
    pdf, built = _stub_single_conversion(monkeypatch, tmp_path, {"mps": None})
    result = preprocess.process_with_docling(pdf, detect=False)
    assert built == ["mps"]
    assert result["metadata"]["docling_device"] == "mps"


def test_an_unrelated_failure_on_the_gpu_is_not_retried_on_the_cpu(mac_with_gpu, monkeypatch, tmp_path):
    monkeypatch.setattr(preprocess, "pdf_preprocess", lambda p: None)
    pdf, built = _stub_single_conversion(monkeypatch, tmp_path, {
        "mps": RuntimeError("Invalid code point"), "cpu": None})
    result = preprocess.process_with_docling(pdf, detect=False)
    assert "Invalid code point" in result["error"]
    assert built == ["mps"]
    assert preprocess.docling_device() == "mps"


# ── D474–D477: pages without text, stamped scans, coded text, poor OCR layers, images ─────────

_PROSE = "The company paid the contractor on March 14 for work at the harbour and the council approved it. " * 4


def _shifted(text, by=3):
    return "".join(chr((ord(c) - 97 + by) % 26 + 97) if c.islower() and c.isascii() else c for c in text)


def test_letters_in_no_language_are_garbled_on_their_own():
    PS = preprocess.PageSample
    coded = PS(_shifted(_PROSE), False)
    assert not any(preprocess.page_garble_signals(coded).values())
    assert preprocess.is_page_garbled(coded)
    # Real text in any language, and lists of codes or names, are not.
    for fine in (_PROSE,
                 "La société a payé l'entrepreneur le 14 mars pour des travaux au port de la ville. " * 4,
                 "Robert Delacroix Diane Whitcombe Amara Okafor Pierre Tremblay Wei Zhang Olga Novak " * 5,
                 " ".join(f"QXZ{n}-KJ" for n in range(100)),
                 "ᐃᓄᒃᑎᑐᑦ ᓄᓇᕗᒻᒥ ᑲᓇᑕᒥ ᐅᖃᐅᓯᖅ ᐊᑐᖅᑕᐅᕙᒃᑐᖅ " * 8):
        assert not preprocess.is_page_garbled(PS(fine, False)), fine[:40]


def test_a_poor_ocr_layer_is_only_judged_on_a_scan():
    PS = preprocess.PageSample
    poor = "Tbe c0ntractor 0n tbe barb0ur appr0ved tbe w0rk 0f Juue and tbe c0uncil " * 5
    assert preprocess.is_poor_ocr(PS(poor, False, image_share=1.0))
    assert not preprocess.is_poor_ocr(PS(poor, False))
    codes = "The 1st 2x4 beam, A4 paper, COVID19 rules, Q3 results and a 10km run on the 21st. " * 10
    assert not preprocess.is_poor_ocr(PS(codes, False, image_share=1.0))


def _stamped_scan_pdf(path, words):
    """A one-page scan with `words` typed over it, as a court or an e-filing system does."""
    import pypdf
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    writer = pypdf.PdfWriter(clone_from=str(_scan_pdf(path.with_suffix(".scan.pdf"), 100)))
    page = writer.pages[0]
    page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
        NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})})
    stream = DecodedStreamObject()
    stream.set_data(b"q " + page.get_contents().get_data() + b" Q BT /F1 9 Tf 40 700 Td (" + words.encode() + b") Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(str(path))
    return path


def test_a_scan_with_a_typed_stamp_is_read_by_ocr(tmp_path):
    stamped = _stamped_scan_pdf(tmp_path / "stamped.pdf", "Court File No. CV-21-00001 Filed 01-Feb-2021")
    assert preprocess.pdf_page_samples(stamped)[0].image_share == pytest.approx(1.0, abs=0.01)
    assert preprocess.pdf_ocr_plan(stamped, 1) == ([0], [])
    # A searchable scan's layer holds the whole page, and is kept.
    searchable = _stamped_scan_pdf(tmp_path / "searchable.pdf", _PROSE)
    assert preprocess.pdf_ocr_plan(searchable, 1) == ([], [])


def test_pages_without_text_are_named_and_counted(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"x")
    pages = [{"page": 1, "markdown": "Text"}, {"page": 3, "markdown": "More"}]
    out = preprocess._docling_result(f, pages, 4, ocr_used=True, garbled=False, ocr_unsure=[3])
    assert out["page_count"] == 4
    assert out["metadata"]["pages_without_text"] == [2, 4]
    assert out["metadata"]["ocr_unsure_pages"] == [3]
    # A page a second reading found text on is no longer listed.
    preprocess._merge_reading(out, {"pages": [{"page": 2, "markdown": "Found"}]})
    assert out["metadata"]["pages_without_text"] == [4]


def test_ocr_unsure_pages_come_from_doclings_page_scores():
    from types import SimpleNamespace as NS
    conv = NS(confidence=NS(pages={1: NS(ocr_score=0.93), 2: NS(ocr_score=0.31), 3: NS(ocr_score=float("nan"))}))
    assert preprocess._ocr_unsure_pages(conv) == [2]
    assert preprocess._ocr_unsure_pages(NS()) == []
