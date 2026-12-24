#!/usr/bin/env python3
"""
Watchdog document preprocessor.

Usage:
    python3 preprocess.py <file_path> [--force-ocr | --no-force-ocr]

Outputs a single JSON object to stdout:
{
  "filename": str,
  "sha256": str,
  "page_count": int,
  "pages": [{"page": int, "markdown": str}, ...],
  "metadata": {
    "ocr_used": bool,         # OCR was forced on at least one page
    "garbled_detected": bool, # at least one page's text layer read as junk
    "source_type": "direct_text" | "docling" | "transcript",
    "media": {...},           # audio/video only: kind, duration and each page's time range
                              # (see transcribe.process_media)
    "chunked": bool,          # true when the PDF was split for parallel processing
    "ocr_pages": [int],       # 1-indexed pages OCR'd, present only when OCR was
                              # page-scoped — i.e. some pages but not all (#605)
    "ocr_engine": str,        # the engine that read any OCR'd text (D372): `ocrmac`,
                              # `rapidocr`, `tesseract`, `easyocr`... (`a+b` when slices
                              # differed), `none` when the text came from the file itself,
                              # `unknown` when Docling could not be asked
    "ocr_engine_configured": str,  # the `ocr_engine` setting as written (`auto`...)
    "ocr_engine_version": str,     # that engine's package version, when installed as one
    "docling_version": str,
    "platform": str,               # sys.platform: `darwin`, `linux`, `win32`
    "language": {...}              # the document's language and what was read again in it
                                   # (D383, see apply_language); absent for a recording
  },
  "text_positions": {...},    # where each OCR'd line sits on its page, for pages read by a
                              # full-page OCR pass and for images; absent when there are none.
                              # Written to its own file by preprocess_batch, never queued (D289,
                              # see text_positions.py)
  "file_metadata": dict,      # embedded file properties (PDF/Office/EXIF/AV tags) — file-intrinsic
                              # claims the file makes about itself, a sibling of "metadata" above
                              # (which holds pipeline-asserted processing facts), see file_metadata.py
  "timings": {str: float}     # seconds spent in each step of reading this file (see _timed);
                              # diagnostic only, nothing reads it to decide anything
}

Exits non-zero on unrecoverable error; writes error JSON to stdout:
  {"error": str}
"""

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from watchdog import config as user_config
from watchdog.pipeline import language as _language
from watchdog.pipeline import text_encoding as _text_encoding
from watchdog.pipeline import text_positions as _text_positions
from watchdog.pipeline import transcribe as _transcribe

# alphanumeric+space ratio below which text is considered garbled by the character-class
# signal alone. Lowered from 0.75 (#580/#597): 0.75 was too aggressive for tables and
# financial documents — exactly what this tool reads most — and is now only one of three
# signals combined by is_page_garbled(), not a standalone verdict, so a lower (more easily
# tripped) value here no longer means a lower bar for forcing OCR. See DECISIONS D189.
GARBLED_THRESHOLD = 0.6
WORD_SHAPE_THRESHOLD = 0.3  # fraction of tokens that must look word-like, below which text reads as garbled
PAGE_GARBLE_VOTES_REQUIRED = 2  # of the signals in page_garble_signals(), how many must fire
# A page that is a picture with only a stamp or a running header typed over it (D475): images over
# this share of the page, and no more text than this many words.
SCAN_IMAGE_SHARE = 0.7
STAMP_MAX_WORDS = 40
# An embedded OCR layer of poor quality (D476): this share of a scanned page's words, and at least
# this many, with a digit standing in for a letter ("c0ntractor", "0f").
POOR_OCR_SHARE = 0.03
POOR_OCR_MIN = 4
# Docling's own "poor" grade: the OCR engine's mean confidence in a page's lines below this (D474).
OCR_UNSURE_BELOW = 0.5
CHUNK_SIZE = 40             # pages per chunk when splitting large PDFs
CHUNK_TIMEOUT = 300         # seconds per chunk subprocess
# A page Watchdog OCRs is rendered at the resolution of the image on it (D364): never below
# Docling's own OCR scale (3, 216 DPI, D352), and never above 600 DPI, so one extreme scan cannot
# exhaust memory with a slice of pages rendered at once.
OCR_SCALE_MIN = 3.0
OCR_SCALE_MAX = 600 / 72


def _perf_cpu_count() -> int:
    """Performance core count on Apple Silicon; total core count everywhere else."""
    try:
        r = subprocess.run(
            ["sysctl", "-n", "hw.perflevel0.logicalcpu"],
            capture_output=True, text=True, timeout=2,
        )
        if r.returncode == 0:
            n = int(r.stdout.strip())
            if n > 0:
                return n
    except Exception:
        pass
    return os.cpu_count() or 4


CHUNK_WORKERS = max(2, _perf_cpu_count() // 2)

# Where this process's time goes, by step, in seconds (`timings` in its JSON). Diagnostic only:
# pre-processing is slow on some computers and the total per file says nothing about why. Slices
# run in parallel subprocesses, so their steps are summed and can exceed the file's wall time.
_TIMINGS: dict[str, float] = {}
_TIMINGS_LOCK = threading.Lock()


def _add_time(key: str, seconds: float) -> None:
    with _TIMINGS_LOCK:
        _TIMINGS[key] = _TIMINGS.get(key, 0.0) + seconds


@contextmanager
def _timed(key: str):
    start = time.monotonic()
    try:
        yield
    finally:
        _add_time(key, time.monotonic() - start)


def _enable_docling_timings() -> None:
    """Ask Docling to time its own stages (layout, table structure, OCR, page parsing...), read
    back from each conversion by `_add_docling_timings`. A Docling without the setting converts
    as before, untimed."""
    try:
        from docling.datamodel.settings import settings
        settings.debug.profile_pipeline_timings = True
    except Exception:  # noqa: BLE001 — timing never stops a conversion
        pass


def _add_docling_timings(conversion) -> None:
    """Add a conversion's own stage times, each as `docling_<stage>`. Stages Docling runs side by
    side overlap, so these are time spent in each stage, not slices of the conversion's wall time."""
    try:
        for key, item in (getattr(conversion, "timings", None) or {}).items():
            _add_time(f"docling_{key}", float(sum(item.times)))
    except Exception:  # noqa: BLE001
        pass


def _merge_timings(timings) -> None:
    """Fold a slice subprocess's own `timings` into this process's (its `total` is not a step)."""
    if not isinstance(timings, dict):
        return
    for key, seconds in timings.items():
        if key != "total" and isinstance(seconds, (int, float)):
            _add_time(key, float(seconds))


def timings_snapshot() -> dict[str, float]:
    with _TIMINGS_LOCK:
        return {k: round(v, 2) for k, v in _TIMINGS.items()}


DIRECT_TEXT_SUFFIXES = {".txt", ".csv", ".md"}

# Images are OCR'd whole, so their text positions are kept like a scanned PDF page's (D289).
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".webp"}

DOCLING_SUFFIXES = {
    ".pdf", ".docx", ".pptx", ".xlsx",
    ".html", ".htm", ".xhtml",
    ".xml",
    ".asciidoc", ".adoc",
    ".tex",
    ".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".webp",
    ".vtt",
}

# Formats Docling reads whose raw text is codes, so a failed conversion is never read as plain text
# instead: what to tell the reporter when it does fail (D473).
CONVERT_OR_REFUSE = {".rtf": "Rich Text (.rtf)", ".eml": "email (.eml)", ".msg": "Outlook email (.msg)"}

# Audio and video are transcribed locally by pipeline/transcribe.py, not Docling (D273).
MEDIA_SUFFIXES = _transcribe.MEDIA_SUFFIXES


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_garbled(text: str) -> bool:
    """Character-class signal: True if too few characters are alphanumeric or
    whitespace to be real prose. One vote among several in page_garble_signals()
    — see D189/#597 for why this alone is no longer enough to force OCR."""
    if not text.strip():
        return False
    readable = sum(1 for c in text if c.isalnum() or c.isspace())
    return (readable / len(text)) < _config_get("garbled_threshold", GARBLED_THRESHOLD)


# Deliberately Unicode-aware (`\w`, not `[A-Za-z0-9]`): an accented or non-Latin script is
# not evidence of garbling, and an ASCII-only class would score French, German, Japanese or
# Arabic body text as symbol soup — turning this signal into a standing vote against every
# document that isn't in English, which is exactly the #580 false positive in a new place.
_WORD_TOKEN_RE = re.compile(r"^\w[\w'\-.,/]*$", re.UNICODE)
# Stripped from each token's edges before matching, so ordinary sentence punctuation (including
# CJK's full-width stops and the quotation marks Word substitutes) doesn't disqualify the word
# it's attached to. A token that is *only* punctuation strips to empty and is not counted at all.
_TOKEN_EDGE_PUNCT = ".,;:!?\"'()[]{}<>«»“”‘’。、—–"


def word_shape_ratio(text: str) -> "float | None":
    """Fraction of whitespace-delimited tokens that look like a real word or
    number (starts with a letter or digit in any script, then letters/digits/-'./,
    only) rather than a run of symbols or dot leaders. None when there are no
    tokens at all — including a page of nothing but punctuation, where this
    signal abstains rather than voting on no evidence."""
    tokens = [t.strip(_TOKEN_EDGE_PUNCT) for t in text.split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return None
    word_like = sum(1 for tok in tokens if _WORD_TOKEN_RE.match(tok))
    return word_like / len(tokens)


def is_word_shape_garbled(text: str) -> bool:
    """Word-shape signal: True if too few tokens look word-shaped to be real
    prose. Catches genuine symbol soup while passing content that the
    character-ratio signal alone misreads — a dot-leader table of contents is
    heavy on '.' characters but its actual words ("Overview", "Review of
    fiscal 2019-2020") still read as words (#580/#597)."""
    if not text.strip():
        return False
    ratio = word_shape_ratio(text)
    if ratio is None:
        return False
    return ratio < WORD_SHAPE_THRESHOLD


# Icon/dingbat font families: their glyphs are symbols (bullets, checkmarks), not
# characters, so an absent Unicode mapping there says nothing about whether the page's
# actual body text is readable. Matched against /BaseFont with any subset-tag prefix
# (e.g. "GFOLJD+SymbolMT") still intact.
_DINGBAT_FONT_RE = re.compile(r"wingding|dingbat|symbol|webding", re.IGNORECASE)


_SIMPLE_FONT_SUBTYPES = {"/Type1", "/MMType1", "/TrueType", "/Type3"}

# Glyph names that carry their character in the name itself (`uni0041`, `u1F600`), per the
# Adobe Glyph List specification.
_UNI_GLYPH_RE = re.compile(r"^(uni(?:[0-9A-F]{4})+|u[0-9A-F]{4,6})$")
# Used only if pypdf's glyph list can't be imported: names that say nothing about the
# character, such as a bare number (`7`) or a short prefix and a number (`g12`, `cid12`).
_OPAQUE_GLYPH_RE = re.compile(r"^(\d+|(g|gid|glyph|cid|index)\d+)$", re.IGNORECASE)


def _adobe_glyph_names():
    """pypdf's copy of the Adobe Glyph List (keys with a leading '/'), the list its own
    text extraction maps glyph names through. It lives in a private module, so None if a
    pypdf release moves it; the check then falls back to _OPAQUE_GLYPH_RE (D386)."""
    try:
        from pypdf._codecs import adobe_glyphs
    except Exception:
        return None
    return adobe_glyphs if isinstance(adobe_glyphs, dict) and adobe_glyphs else None


def _glyph_name_recoverable(name: str, agl) -> bool:
    """True if a /Differences glyph name leads back to a character: a name in the
    Adobe Glyph List or a `uniXXXX`/`uXXXX` name, including (per the AGL rules) a
    `.suffix` variant or `_` ligature of such names. A name like `7` or `g12` is a
    font-internal glyph index that says nothing about the character."""
    base = name.lstrip("/").split(".", 1)[0]
    if not base:
        return True
    if agl is None:
        return not _OPAQUE_GLYPH_RE.match(base)
    return all(("/" + part) in agl or _UNI_GLYPH_RE.match(part) for part in base.split("_"))


def _simple_font_glyphs_unmapped(font) -> bool:
    """True if a simple font's /Encoding /Differences array names most of its glyphs
    with names that carry no character (D386). A named encoding (WinAnsi, MacRoman,
    Standard) or a Differences array of real glyph names decodes fine."""
    enc = font.get("/Encoding")
    enc = enc.get_object() if hasattr(enc, "get_object") else enc
    if not hasattr(enc, "get"):
        return False
    diffs = enc.get("/Differences")
    diffs = diffs.get_object() if hasattr(diffs, "get_object") else diffs
    names = [str(d) for d in (diffs or []) if isinstance(d, str) and str(d) != "/.notdef"]
    if not names:
        return False
    agl = _adobe_glyph_names()
    unmapped = sum(1 for n in names if not _glyph_name_recoverable(n, agl))
    return unmapped * 2 > len(names)


def pdf_page_missing_font_cmap(page) -> bool:
    """Font-mapping signal: True if the page declares a font with no /ToUnicode
    CMap whose glyphs have no other reliable path back to characters, so the
    extractor is recovering glyph codes: a composite (/Type0) font, or a simple
    font (/Type1, /TrueType, /Type3) whose /Encoding /Differences names most of
    its glyphs with bare numbers or other names that aren't characters (D386).
    Tests a cause rather than a symptom, so when it fires it's close to
    authoritative; when it doesn't, it says nothing (most documents' simple
    fonts rely on a named encoding like WinAnsiEncoding instead, which needs no
    ToUnicode to decode reliably).

    Takes a pypdf-style page object (duck-typed: anything with `.get()` on
    itself and its nested "/Resources"/"/Font" entries works, so tests can
    pass plain dicts without constructing a real PDF) rather than page text,
    since this is a property of the page's font resources, not what was
    extracted from them (#597).
    """
    try:
        resources = page.get("/Resources")
        fonts = resources.get("/Font") if resources else None
        if not fonts:
            return False
        for font_ref in fonts.values():
            font = font_ref.get_object() if hasattr(font_ref, "get_object") else font_ref
            if "/ToUnicode" in font:
                continue
            if _DINGBAT_FONT_RE.search(str(font.get("/BaseFont", ""))):
                continue
            subtype = font.get("/Subtype")
            if subtype == "/Type0":
                return True
            if subtype in _SIMPLE_FONT_SUBTYPES and _simple_font_glyphs_unmapped(font):
                return True
        return False
    except Exception:
        return False


@dataclass
class PageSample:
    """One sampled PDF page's raw inputs to the garble ensemble.

    `missing_font_cmap` is computed once, at extraction time, from the real
    pypdf Page object — the ensemble itself (page_garble_signals, below) works
    from this plain, serializable record instead, so it stays testable without
    constructing a PDF (#597).
    """
    text: str
    missing_font_cmap: bool
    image_share: float = 0.0   # how much of the page its images cover, 0 to 1 (D475)


def is_coded_text(text: str) -> bool:
    """True for a page of letters that are words in no language: a font whose codes were shifted
    or shuffled ("Wkh frpsdqb sdlg"), which every shape-based signal passes (D476). The language
    detector has a class for text in no language. Only whole words of letters are shown to it, and
    they must be most of the page, so a page of part numbers, tickers or figures is not judged."""
    tokens = [t.strip(_TOKEN_EDGE_PUNCT) for t in text.split()]
    tokens = [t for t in tokens if t]
    words = [t for t in tokens if len(t) > 1 and t.isalpha()]
    if len(words) < _language.MIN_WORDS or len(words) * 2 < len(tokens):
        return False
    try:
        return _language.is_no_language(words)
    except ImportError:   # an engine installed before py3langid
        return False


# A digit read for a letter: inside a lower-case word ("c0ntractor", "appr0ved"), or a zero before
# one ("0f", "0n"). Real words with digits ("1st", "2x4", "A4", "Q3", "covid19") do not match.
_OCR_DIGIT_RE = re.compile(r"^(?:[^\W\d_]*[a-zà-ÿ][01][a-zà-ÿ]+|0[a-zà-ÿ]+)$")


def is_poor_ocr(sample: PageSample) -> bool:
    """True for a scan whose embedded text is a poor OCR of it (D476): enough of its words have a
    digit where a letter belongs. Only judged on a page that is mostly a picture, where there is
    something to read again."""
    if sample.image_share < SCAN_IMAGE_SHARE:
        return False
    tokens = [t for t in (t.strip(_TOKEN_EDGE_PUNCT) for t in sample.text.split()) if t]
    bad = sum(1 for t in tokens if _OCR_DIGIT_RE.match(t))
    return bad >= POOR_OCR_MIN and bad >= POOR_OCR_SHARE * len(tokens)


def is_stamped_scan(sample: PageSample) -> bool:
    """True for a scan with a stamp or running header typed over it (D475): images cover most of
    the page and its text layer holds a line or two. A searchable scan's layer holds the page."""
    return (sample.image_share >= SCAN_IMAGE_SHARE
            and len(sample.text.split()) <= STAMP_MAX_WORDS)


def page_garble_signals(sample: PageSample) -> dict:
    """Each independent garble signal's verdict for one sampled page, kept
    separate from the combination rule (is_page_garbled) so each heuristic can
    be reasoned about and tested on its own (#597)."""
    return {
        "char_ratio": is_garbled(sample.text),
        "word_shape": is_word_shape_garbled(sample.text),
        "font_cmap": sample.missing_font_cmap,
    }


def is_page_garbled(sample: PageSample) -> bool:
    """Verdict for one page: garbled if at least PAGE_GARBLE_VOTES_REQUIRED of the independent
    signals agree, or if its text is letters in no language (`is_coded_text`), which is decisive
    on its own because no real page reads that way (D476).

    Requiring agreement (not any-signal-fires) is deliberate: a false positive
    here is silently destructive — #580 showed OCR flattening a clean
    reconciliation table's headers into an unusable form, and nothing
    downstream can tell that happened. A false negative feeds the model
    imperfect text instead, which is also bad, but tends to be visible in the
    output rather than silently destroying something that was fine. See D189.
    """
    signals = page_garble_signals(sample)
    return sum(signals.values()) >= PAGE_GARBLE_VOTES_REQUIRED or is_coded_text(sample.text)


def pdf_page_count(path: Path) -> int:
    """Return the number of pages in a PDF, or 0 on failure."""
    try:
        import pypdf
        return len(pypdf.PdfReader(str(path)).pages)
    except Exception:
        return 0


def pdf_page_samples(path: Path) -> list[PageSample]:
    """One PageSample per page of a PDF, using pypdf.

    Every page, not the first few (#605): a 3-page sample can say nothing about
    page 150, and the OCR decision is now made per page. Affordable because both
    inputs are local and cheap — measured at roughly 100 pages/second across the
    benchmark corpus, against Docling's seconds *per page*.

    Kept per-page rather than joined into one blob: front matter (a cover, a
    dot-leader table of contents) is systematically unrepresentative of body
    text, and blending it with clean pages before scoring lets one bad page
    drag the whole sample below threshold (#580). The font-CMap signal is
    computed here, against the real pypdf Page object, while it's available
    (#597) — PageSample carries the result forward as a plain bool.

    A page whose text extraction raises is recorded as having no text rather
    than aborting the whole document: under a per-page decision one unreadable
    page costs OCR on that page, where before it cost the entire document.
    """
    try:
        import pypdf
        reader = pypdf.PdfReader(str(path))
        samples = []
        for page in reader.pages:
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            samples.append(
                PageSample(text=text, missing_font_cmap=pdf_page_missing_font_cmap(page),
                           # Only a page with text needs measuring: one without is OCR'd anyway.
                           image_share=_page_image_share(page, reader) if text.strip() else 0.0)
            )
        return samples
    except Exception:
        return []


def pdf_extract_pages(src: Path, indices: list[int]) -> Path:
    """Write the given 0-indexed pages of src to a temp PDF. Caller must delete.

    Takes an explicit page list rather than a range (#605): the pages needing
    OCR are not necessarily contiguous, and pulling them into one slice is what
    keeps a mixed document to two Docling passes instead of one per run.
    """
    import pypdf
    reader = pypdf.PdfReader(str(src))
    writer = pypdf.PdfWriter()
    for i in indices:
        if 0 <= i < len(reader.pages):
            writer.add_page(reader.pages[i])
    fd, tmp_str = tempfile.mkstemp(suffix=".pdf")
    tmp = Path(tmp_str)
    try:
        with os.fdopen(fd, "wb") as f:
            writer.write(f)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def process_direct_text(path: Path) -> dict:
    """A plain-text file as one page, read in the encoding it was saved in (D473), which is
    recorded as `text_encoding` when it is not UTF-8."""
    text, encoding = _text_encoding.decode(path.read_bytes())
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = {
        "filename": path.name,
        "sha256": sha256_file(path),
        "page_count": 1,
        "pages": [{"page": 1, "markdown": text}],
        "metadata": {"ocr_used": False, "garbled_detected": False,
                     "source_type": "direct_text", "chunked": False, "ocr_engine": "none"},
    }
    if encoding != "utf-8":
        out["metadata"]["text_encoding"] = encoding
    return out


def pdf_preprocess(src: Path) -> "Path | None":
    """Strip encryption (qpdf) + re-render (Ghostscript) a problem PDF.

    Returns a cleaned temp file path, or None if unavailable/failed.
    Caller is responsible for deleting the returned file.
    """
    fd, tmp_str = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    tmp = Path(tmp_str)
    mid = src

    fd2, qpdf_tmp_str = tempfile.mkstemp(suffix=".pdf")
    os.close(fd2)
    qpdf_tmp = Path(qpdf_tmp_str)
    preprocess_timeout = _config_get("preprocess_timeout", 120)
    r = None
    try:
        # qpdf and Ghostscript are optional helpers: where one is not installed the step is
        # skipped (the app ships without them), and no cleaned copy is offered.
        try:
            r = subprocess.run(
                ["qpdf", "--decrypt", "--no-warn", str(src), str(qpdf_tmp)],
                capture_output=True,
                timeout=preprocess_timeout,
            )
            if r.returncode == 0 and qpdf_tmp.exists():
                mid = qpdf_tmp
        except FileNotFoundError:
            pass

        try:
            r = subprocess.run(
                ["gs", "-dBATCH", "-dNOPAUSE", "-dSAFER", "-sDEVICE=pdfwrite",
                 "-dCompatibilityLevel=1.4", f"-sOutputFile={tmp}", str(mid)],
                capture_output=True,
                timeout=preprocess_timeout,
            )
        except FileNotFoundError:
            r = None
    finally:
        qpdf_tmp.unlink(missing_ok=True)

    if r is not None and r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
        return tmp
    if tmp.exists():
        tmp.unlink()
    return None


_config_cache: dict | None = None


def _reset_config_cache() -> None:
    global _config_cache
    _config_cache = None


def _config_get(key: str, default):
    """`config.json`, read once per process and then served from cache."""
    global _config_cache
    if _config_cache is None:
        _config_cache = user_config.read()
    return _config_cache.get(key, default)


def _config_force(key: str, value) -> None:
    """Override a config value for this process, loading config first if needed."""
    _config_get(key, None)
    _config_cache[key] = value  # type: ignore[index]


def _ocr_languages() -> list[str]:
    return _config_get("ocr_languages", [])


def _tesseract_ready() -> bool:
    """tesserocr is importable and finds at least one language's data. Installed without its
    data (no TESSDATA_PREFIX, or a package that ships none), Tesseract fails the whole conversion
    ("No language models have been detected") rather than letting another engine read it (D372)."""
    try:
        import tesserocr
        _path, langs = tesserocr.get_languages()
    except Exception:  # noqa: BLE001
        return False
    return any(lang != "osd" for lang in langs)


def _rapidocr_installed() -> bool:
    """RapidOCR is importable: `auto`'s engine off macOS (D373). It read the corpus's scanned
    pages slightly closer to the answer keys than Tesseract did, kept headings and image text
    Tesseract dropped, and needs no system install or language data."""
    from importlib.util import find_spec
    return any(find_spec(m) is not None for m in ("rapidocr", "rapidocr_onnxruntime"))


# RapidOCR decides each line's direction on its own: its classifier squeezes the line into
# 48x192 pixels and turns it 180 degrees when it reads "upside down" at over 0.9. On clean pages
# it says so of long upright lines, and the recogniser then reads the turned line as junk that
# passes its score threshold, so whole lines vanish without a gap (D382). Here the classifier's
# verdicts are pooled over the page instead, and every line of a group is turned or none is.
# Wide and tall boxes are pooled apart: RapidOCR turns a tall crop a quarter-turn before the
# classifier sees it, so a sideways page needs its tall lines corrected on their own.
_RAPIDOCR_PATCHED = {"detect_and_crop": ["self", "img", "op_record"], "cls_and_rotate": ["self", "img"]}


def _tall_box(box) -> bool:
    """A detected box RapidOCR crops a quarter-turn (`get_rotate_crop_image`: height at least
    1.5 times the width)."""
    import numpy as np
    p = np.asarray(box, dtype=np.float32)
    width = max(np.linalg.norm(p[0] - p[1]), np.linalg.norm(p[2] - p[3]))
    height = max(np.linalg.norm(p[0] - p[3]), np.linalg.norm(p[1] - p[2]))
    return width > 0 and height / width >= 1.5


def _page_upside_down(verdicts) -> bool:
    """Whether a group of a page's lines reads upside down: the classifier's (label, score)
    verdicts, averaged as the probability of "180", come to over one half."""
    if not verdicts:
        return False
    p180 = [score if "180" in label else 1 - score for label, score in verdicts]
    return sum(p180) / len(p180) > 0.5


def _orient_rapidocr_by_page() -> None:
    """Make RapidOCR turn a page's lines together (D382). Patches its class once per process; a
    RapidOCR whose two methods have changed shape is left as it is, with a warning, since a
    patch fitted to other code could misread every page."""
    try:
        import inspect
        from rapidocr import RapidOCR
    except Exception:  # noqa: BLE001 — Docling reports a missing or broken RapidOCR itself
        return
    if getattr(RapidOCR, "_watchdog_page_orientation", False):
        return
    for name, params in _RAPIDOCR_PATCHED.items():
        method = getattr(RapidOCR, name, None)
        if method is None or list(inspect.signature(method).parameters) != params:
            print(f"Warning: RapidOCR's {name} has changed; its lines are oriented one by one "
                  "(D382).", file=sys.stderr)
            return
    if not callable(getattr(RapidOCR, "_load_cls_model", None)):
        print("Warning: RapidOCR's _load_cls_model has changed; its lines are oriented one by one "
              "(D382).", file=sys.stderr)
        return
    detect_and_crop = RapidOCR.detect_and_crop

    def detect_and_crop_noting_tall(self, img, op_record):
        crops, det_res = detect_and_crop(self, img, op_record)
        self._watchdog_tall = [_tall_box(box) for box in det_res.boxes]
        return crops, det_res

    def cls_and_rotate_by_page(self, img):
        import cv2
        classifier = self._load_cls_model()
        threshold, classifier.cls_thresh = classifier.cls_thresh, 2.0   # verdicts, no turning
        try:
            res = classifier(img)
        finally:
            classifier.cls_thresh = threshold
        tall = getattr(self, "_watchdog_tall", None)
        if tall is None or len(tall) != len(res.img_list):
            tall = [False] * len(res.img_list)
        lines = list(res.img_list)
        for group in (False, True):
            members = [i for i, t in enumerate(tall) if t == group]
            if _page_upside_down([res.cls_res[i] for i in members]):
                for i in members:
                    lines[i] = cv2.rotate(lines[i], cv2.ROTATE_180)
        res.img_list = lines
        return lines, res

    RapidOCR.detect_and_crop = detect_and_crop_noting_tall
    RapidOCR.cls_and_rotate = cls_and_rotate_by_page
    RapidOCR._watchdog_page_orientation = True


# Where Tesseract's installers put the program. An app started from the Finder or the Start menu
# does not inherit a shell's PATH, so Homebrew's folder is not on it.
_TESSERACT_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", r"C:\Program Files\Tesseract-OCR")


def _tesseract_program() -> str | None:
    """The installed `tesseract` program, or None."""
    found = shutil.which("tesseract")
    for folder in _TESSERACT_DIRS:
        found = found or shutil.which("tesseract", path=folder)
    return found


def _tesseract_languages() -> list[str]:
    """The languages Tesseract has data for here, through its binding or its program."""
    try:
        import tesserocr
        return [lang for lang in tesserocr.get_languages()[1] if lang != "osd"]
    except Exception:  # noqa: BLE001
        program = _tesseract_program()
        return _tesseract_program_languages(program) if program else []


def _tesseract_program_languages(program: str) -> list[str]:
    """The languages the `tesseract` program has data for, orientation data aside."""
    try:
        out = subprocess.run([program, "--list-langs"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    # The first line is a heading ("List of available languages in …").
    return [line.strip() for line in out.splitlines()[1:] if line.strip() and line.strip() != "osd"]


def _make_tesseract_opts(force_ocr: bool, *, required: bool = False):
    """Tesseract's options when it is ready, else OcrAutoOptions. Through its Python binding
    (`tesserocr`) when that imports; otherwise through the installed `tesseract` program, which is
    how the desktop app reaches it, since the app ships no binding. With `required` (the
    `tesseract` setting rather than `auto`), Tesseract is used whenever it is installed, so a
    missing language pack fails with Tesseract's own message, and a Tesseract that is not
    installed fails the conversion: neither silently reads the document with another engine."""
    try:
        import tesserocr  # noqa: F401
        ready = required or _tesseract_ready()
    except ImportError:
        ready = False
    if ready:
        from docling.datamodel.pipeline_options import TesseractOcrOptions
        return TesseractOcrOptions(force_full_page_ocr=force_ocr)
    program = _tesseract_program()
    langs = _tesseract_program_languages(program) if program else []
    if program and (langs or required):
        from docling.datamodel.pipeline_options import TesseractCliOcrOptions
        opts = TesseractCliOcrOptions(force_full_page_ocr=force_ocr, tesseract_cmd=program)
        if langs:
            # Docling asks for four languages by default; most installs have English only.
            opts.lang = [lang for lang in opts.lang if lang in langs] or langs
        return opts
    if required:
        raise RuntimeError("The OCR engine is set to Tesseract, but Tesseract isn't installed on "
                           "this computer. Install it, or choose another OCR engine in Settings.")
    from docling.datamodel.pipeline_options import OcrAutoOptions
    return OcrAutoOptions(force_full_page_ocr=force_ocr)


def _load_models(converter, fmt) -> None:
    """Load the pipeline's models now, inside the OS trust store (D358). With no `artifacts_path`
    Docling fetches them from the Hugging Face hub into its cache the first time a document is
    converted, and a network that re-signs TLS fails that fetch unless it is verified the way the
    rest of Watchdog's downloads are. Best effort: a failure is raised again, as the conversion's
    own error, by `convert()`."""
    from watchdog.tls import os_trust_store
    try:
        with os_trust_store():
            converter.initialize_pipeline(fmt)
    except Exception:  # noqa: BLE001
        pass


def build_converter(force_ocr: bool, *, load_models: bool = True, ocr_scale: float | None = None,
                    ocr_lang: list[str] | None = None, device: str = "cpu"):
    """Build a Docling DocumentConverter with the configured OCR engine.

    `device` is where Docling runs its models: `cpu`, or `mps` for the Mac's GPU (see
    `docling_device`). `ocr_scale` sets a forced-OCR conversion's OCR (and render) scale, in pixels per point; unset,
    Docling's default (3) stands. `ocr_lang` is the engine's own language codes for a page read
    again in its language (D383, `language.ocr_codes`); unset, the engine reads as configured.

    Engine selection (auto mode, D373):
      1. Apple Vision (macOS only, requires ocrmac) — fast, hardware-accelerated
      2. RapidOCR, everywhere else — ships with the engine, no system install
      3. Tesseract, when RapidOCR is missing and Tesseract finds language data
      4. Docling's own pick (OcrAutoOptions) — the last resort
    """
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.pipeline_options import (
        PdfPipelineOptions, AcceleratorOptions, AcceleratorDevice,
    )
    from docling.datamodel.base_models import InputFormat

    engine    = _config_get("ocr_engine", "auto")
    do_tables = _config_get("table_structure", True)
    ocr_opts  = None

    if engine in ("auto", "apple_vision"):
        if sys.platform == "darwin":
            try:
                import ocrmac as _ocrmac  # noqa: F401
                from docling.datamodel.pipeline_options import OcrMacOptions
                ocr_opts = OcrMacOptions(lang=_ocr_languages(), force_full_page_ocr=force_ocr)
            except Exception:
                if engine == "apple_vision":
                    sys.exit("Error: apple_vision OCR requires macOS and the ocrmac package.")
        elif engine == "apple_vision":
            sys.exit("Error: apple_vision OCR is only available on macOS.")

    if ocr_opts is None:
        if engine == "easyocr":
            # Docling's own `auto` would pick Apple Vision or RapidOCR first, so EasyOCR is named.
            from importlib.util import find_spec
            if find_spec("easyocr") is None:
                raise RuntimeError("The OCR engine is set to EasyOCR, but EasyOCR isn't installed "
                                   "on this computer. Choose another OCR engine in Settings.")
            from docling.datamodel.pipeline_options import EasyOcrOptions
            ocr_opts = EasyOcrOptions(force_full_page_ocr=force_ocr)
        elif engine == "rapidocr" or (engine == "auto" and _rapidocr_installed()):
            from docling.datamodel.pipeline_options import RapidOcrOptions
            ocr_opts = RapidOcrOptions(force_full_page_ocr=force_ocr)
            _orient_rapidocr_by_page()
        else:  # tesseract, or auto without RapidOCR
            ocr_opts = _make_tesseract_opts(force_ocr, required=engine == "tesseract")
    # An older Docling without the option always reads at 3x.
    has_scale = "scale" in type(ocr_opts).model_fields
    if force_ocr and ocr_scale and has_scale:
        ocr_opts.scale = ocr_scale
    if ocr_lang:
        ocr_opts.lang = list(ocr_lang)

    # Never AUTO: the device is chosen by `docling_device`, which falls back to the CPU for good
    # when the Mac's GPU fails (#682, D229). Docling keeps TableFormer on the CPU itself.
    pipeline_options = PdfPipelineOptions(
        do_ocr=True,
        do_table_structure=do_tables,
        ocr_options=ocr_opts,
        accelerator_options=AcceleratorOptions(
            device=AcceleratorDevice.MPS if device == "mps" else AcceleratorDevice.CPU),
        **_keep_parsed_pages(PdfPipelineOptions),
    )
    backend = _pdf_backend()
    if not backend and force_ocr and has_scale:
        backend = _ocr_render_scale(PdfFormatOption, ocr_opts.scale)
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options, **backend)}
    )
    if load_models:
        _load_models(converter, InputFormat.PDF)
    return converter


# The Mac's GPU (Metal, "MPS") for Docling's layout model. D229 turned it off because the layout
# model computed a position embedding in float64, which MPS cannot hold, and every PDF failed
# (#682); later `transformers` compute it in float32 on MPS. An older stack still fails, so a
# conversion that fails on MPS is converted again on the CPU, and the versions that failed are
# written to this file in Watchdog's folder so later files go straight to the CPU until one of
# them changes.
MPS_FAILED_FILE = "docling-mps-failed.json"
_mps_failed_here = False


def _stack_versions() -> dict:
    from importlib.metadata import PackageNotFoundError, version
    out = {}
    for name in ("docling", "transformers", "torch"):
        try:
            out[name] = version(name)
        except PackageNotFoundError:
            out[name] = None
    return out


def docling_device() -> str:
    """`mps` on a Mac whose PyTorch can use the GPU and where it has not failed with these
    versions of Docling, transformers and torch; `cpu` everywhere else."""
    if sys.platform != "darwin" or _mps_failed_here:
        return "cpu"
    try:
        import torch
        if not torch.backends.mps.is_available():
            return "cpu"
    except Exception:  # noqa: BLE001 — no usable PyTorch: Docling cannot use the GPU either
        return "cpu"
    try:
        failed = json.loads((user_config.home() / MPS_FAILED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        failed = None
    return "cpu" if failed == _stack_versions() else "mps"


def _is_mps_failure(error: BaseException) -> bool:
    return "mps" in str(error).lower()


def _remember_mps_failed() -> None:
    """Stop using the GPU in this process, and in later ones while the versions stay the same."""
    global _mps_failed_here
    _mps_failed_here = True
    try:
        home = user_config.home()
        home.mkdir(parents=True, exist_ok=True)
        (home / MPS_FAILED_FILE).write_text(json.dumps(_stack_versions()), encoding="utf-8")
    except OSError:
        pass


def load_pdf_models() -> None:
    """Build the PDF converter and load its models, raising if they cannot be fetched. Setup's
    Docling step: the models land in the cache conversion reads (D358)."""
    from docling.datamodel.base_models import InputFormat
    build_converter(False, load_models=False).initialize_pipeline(InputFormat.PDF)


def pdf_ocr_scale(path: Path) -> float:
    """The scale a forced-OCR conversion of this PDF renders at (D364): the resolution of the
    largest image on its sharpest page, within OCR_SCALE_MIN..OCR_SCALE_MAX.

    A screen capture's smallest text sits at the edge of what an OCR engine reads at 216 DPI: one
    saved as a PDF at 322 DPI had its footer address misread at 3x and read correctly from 3.5x
    up, by Apple Vision through Docling. Reading the image at its own resolution gives the engine
    every pixel the document has. One scale serves the whole file, since a conversion has one;
    the slices are cut so that pages of like resolution share one (`_ocr_slices`)."""
    return max(pdf_page_ocr_scales(path), default=OCR_SCALE_MIN)


def pdf_page_ocr_scales(path: Path) -> list[float]:
    """Each page's OCR scale (D364): its largest image's pixels per point, within
    OCR_SCALE_MIN..OCR_SCALE_MAX; the floor for a page with no image to measure (text drawn as
    shapes) or one that cannot be read. Empty when the file cannot be opened."""
    try:
        import pypdf
        reader = pypdf.PdfReader(str(path))
        pages = list(reader.pages)
    except Exception:  # noqa: BLE001 — an unreadable file is converted at the default
        return []
    scales = []
    for page in pages:
        try:
            native = _page_image_scale(page, reader) or 0.0
        except Exception:  # noqa: BLE001 — one damaged page does not lower the others
            native = 0.0
        scales.append(min(max(native, OCR_SCALE_MIN), OCR_SCALE_MAX))
    return scales


def _page_image_scale(page, reader) -> float | None:
    """Pixels per point of the largest image drawn on a pypdf page (the one covering the most of
    it). None for a page that draws no image."""
    images = _page_images(page, reader)
    return max(images)[1] if images else None


def _page_image_share(page, reader) -> float:
    """The share of a pypdf page its images cover, 0 to 1. Their areas are added up, since some
    scanners store a page as strips. 0 for a page with no image or one that can't be measured."""
    try:
        box = page.cropbox
        area = abs(float(box.width) * float(box.height))
        return min(1.0, sum(a for a, _ in _page_images(page, reader)) / area) if area else 0.0
    except Exception:  # noqa: BLE001 — an unmeasured page keeps its text layer, as before
        return 0.0


def _page_images(page, reader) -> list[tuple[float, float]]:
    """(area in points, pixels per point) of each image drawn on a pypdf page, from the
    transformation in force where it is drawn. The drawing operations are walked
    rather than the text extracted: text extraction starts each form XObject from an identity
    matrix, and decodes fonts it does not need. Each form applies its own /Matrix and resolves
    names in its own resources."""
    import math
    from pypdf.generic import ContentStream

    def mul(m, n):   # m then n, PDF's row-vector convention
        a, b, c, d, e, f = m
        A, B, C, D, E, F = n
        return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D,
                e * A + f * C + E, e * B + f * D + F)

    found: list[tuple[float, float]] = []

    def walk(content, resources, ctm, depth):
        xobjects = (resources or {}).get("/XObject")
        xobjects = xobjects.get_object() if xobjects is not None else {}
        stack = []
        for operands, op in content.operations:
            if op == b"q":
                stack.append(ctm)
            elif op == b"Q":
                ctm = stack.pop() if stack else ctm
            elif op == b"cm" and len(operands) == 6:
                ctm = mul(tuple(float(x) for x in operands), ctm)
            elif op == b"Do" and operands and operands[0] in xobjects:
                obj = xobjects[operands[0]].get_object()
                if obj.get("/Subtype") == "/Image":
                    # An image fills the unit square: its placed width and height are the lengths
                    # of the matrix's two rows.
                    area = math.hypot(ctm[0], ctm[1]) * math.hypot(ctm[2], ctm[3])
                    if area > 0:
                        found.append((area, math.sqrt(int(obj["/Width"]) * int(obj["/Height"]) / area)))
                elif obj.get("/Subtype") == "/Form" and depth < 8:
                    matrix = tuple(float(x) for x in obj.get("/Matrix", (1, 0, 0, 1, 0, 0)))
                    walk(ContentStream(obj, reader), obj.get("/Resources") or resources,
                         mul(matrix, ctm), depth + 1)

    content = page.get_contents()
    if content is None:
        return found
    walk(content if isinstance(content, ContentStream) else ContentStream(content, reader),
         page.get("/Resources"), (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), 0)
    return found


def _pdf_backend() -> dict:
    """`backend` naming pypdfium2 where docling-parse isn't installed: it has no current build for an
    Intel Mac, so that engine leaves it out (gui/scripts/lock-engine.mjs). Docling's own PDF reader
    everywhere else."""
    from importlib.util import find_spec
    if find_spec("docling_parse") is not None:
        return {}
    from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
    return {"backend": PyPdfiumDocumentBackend}


def _ocr_render_scale(format_option_cls, scale: float) -> dict:
    """`backend_options` that render each page at the OCR's scale, where this Docling's default PDF
    backend is the threaded docling-parse one. That backend renders every page once at
    `render_scale` (72 DPI by default) and enlarges that image when OCR asks for 216 DPI, so the
    engine reads a blurred page: on full-page screen captures most words came out wrong (D352).
    Only forced-OCR conversions get it: rendering text pages at 3x costs memory per parallel slice
    and changed nothing measurable. Another backend renders on request and needs nothing."""
    try:
        from docling.backend.docling_parse_backend import ThreadedDoclingParseDocumentBackend
        from docling.datamodel.backend_options import ThreadedDoclingParseBackendOptions
        default_backend = format_option_cls.model_fields["backend"].default
    except Exception:
        return {}
    if (default_backend is not ThreadedDoclingParseDocumentBackend
            or "render_scale" not in ThreadedDoclingParseBackendOptions.model_fields):
        return {}
    return {"backend_options": ThreadedDoclingParseBackendOptions(render_scale=scale)}


def _keep_parsed_pages(options_cls) -> dict:
    """`generate_parsed_pages=True` where this Docling has the option: it keeps each page's text
    cells, with their boxes, after conversion, which is where the OCR'd lines' positions are read
    from (D289). An older Docling without it converts as before and saves no positions."""
    fields = getattr(options_cls, "model_fields", None) or {}
    return {"generate_parsed_pages": True} if "generate_parsed_pages" in fields else {}


def _ocr_engine_name(converter) -> str:
    """The configured OCR engine's kind (`auto`, `rapidocr`, `ocrmac`, `tesseract`...), recorded
    with the positions; `auto` names the choice, not what Docling picked at run time."""
    try:
        from docling.datamodel.base_models import InputFormat
        opts = converter.format_to_options[InputFormat.PDF].pipeline_options.ocr_options
        return str(getattr(opts, "kind", None) or "unknown")
    except Exception:
        return "unknown"


# Docling's OCR model classes, by the name the `ocr_engine` setting uses for each.
_OCR_MODEL_NAMES = {
    "OcrMacModel": "ocrmac", "RapidOcrModel": "rapidocr", "EasyOcrModel": "easyocr",
    "TesseractOcrModel": "tesseract", "TesseractOcrCliModel": "tesseract",
    "NemotronOcrModel": "nemotron",
}
# The package each engine is installed as, for its version.
_OCR_PACKAGES = {"ocrmac": "ocrmac", "rapidocr": "rapidocr", "easyocr": "easyocr",
                 "tesseract": "tesserocr", "nemotron": "nemotron-ocr"}


def ocr_engine_used(converter) -> str:
    """The OCR engine a conversion actually used (D372), read from the OCR model Docling built:
    with `auto`, Docling picks one when the pipeline starts and keeps it as the auto model's
    `_engine`. `none` when the conversion's pipeline has no OCR model (a Word file, a
    spreadsheet), `unknown` when no pipeline was built or Docling's internals have moved."""
    try:
        pipelines = list((getattr(converter, "initialized_pipelines", None) or {}).values())
    except Exception:  # noqa: BLE001
        return "unknown"
    if not pipelines:
        return "unknown"
    for pipeline in pipelines:
        model = getattr(pipeline, "ocr_model", None)
        if model is None:
            continue
        model = getattr(model, "_engine", None) or model
        return _OCR_MODEL_NAMES.get(type(model).__name__, "unknown")
    return "none"


def _package_version(name: str | None) -> str | None:
    if not name:
        return None
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:  # noqa: BLE001
        return None


def ocr_provenance(engine: str) -> dict:
    """What read a document's text, for its metadata (D372): the engine that ran, the setting
    as written, the engine's and Docling's versions, and the platform."""
    out = {"ocr_engine": engine, "ocr_engine_configured": str(_config_get("ocr_engine", "auto")),
           "platform": sys.platform}
    for key, value in (("ocr_engine_version", _package_version(_OCR_PACKAGES.get(engine))),
                       ("docling_version", _package_version("docling"))):
        if value:
            out[key] = value
    return out


def build_image_converter(ocr_lang: list[str] | None = None):
    """The converter for an image file: the configured OCR engine, as for a scanned PDF page
    (D477), plus the parsed pages kept so the OCR'd lines' positions can be read (D289). With
    `ocr_lang` (an image read again in its language, D383), the engine is given those codes."""
    from docling.document_converter import DocumentConverter
    from docling.datamodel.base_models import InputFormat
    converter = None
    try:
        from docling.document_converter import ImageFormatOption
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        keep = _keep_parsed_pages(PdfPipelineOptions)
    except ImportError:   # an older Docling: its own defaults read the image
        if ocr_lang:
            raise
    else:
        # Outside the fallback: an engine the reporter chose that isn't installed stops the file
        # with its message, as it does a PDF, rather than another engine reading it.
        pdf = build_converter(True, load_models=False, ocr_lang=ocr_lang)
        ocr = pdf.format_to_options[InputFormat.PDF].pipeline_options.ocr_options
        converter = DocumentConverter(format_options={
            InputFormat.IMAGE: ImageFormatOption(
                pipeline_options=PdfPipelineOptions(ocr_options=ocr, **keep))})
    converter = converter or DocumentConverter()
    _load_models(converter, InputFormat.IMAGE)
    return converter


def _run_slice_subprocess(slice_path: Path, page_numbers: list[int], force_ocr: bool,
                          ocr_lang: list[str] | None = None) -> dict:
    """Process one slice PDF in a subprocess and return results renumbered to
    the original document's pages.

    The child is told the verdict rather than left to re-derive it (#605):
    pdf_extract_pages rewrites the slice through pypdf, which need not preserve
    the font resources the CMap signal reads, so a child scoring the slice for
    itself could reach a different answer than the parent reached on the intact
    file. The parent has already scored every page; its decision is the one
    that counts.
    """
    cmd = [sys.executable, "-m", "watchdog.pipeline.preprocess", str(slice_path),
           "--force-ocr" if force_ocr else "--no-force-ocr"]
    if ocr_lang:
        cmd += ["--ocr-lang", ",".join(ocr_lang)]
    try:
        with _timed("slice_processes"):
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=_config_get("chunk_timeout", CHUNK_TIMEOUT))
        if not r.stdout.strip():
            return {"error": f"Empty output from chunk subprocess: {r.stderr[:200]}"}
        result = json.loads(r.stdout)
        if "error" in result:
            return result
        _merge_timings(result.pop("timings", None))
        positions = result.get("text_positions")
        if isinstance(positions, dict) and positions.get("pages"):
            renumbered = _text_positions.renumber(positions["pages"], page_numbers)
            if renumbered is None:
                return {"error": "Slice returned text positions for a page it does not have"}
            positions["pages"] = renumbered
        # Renumber to position in the original document. A page number the slice
        # can't account for is a bug, not a page to guess at: a silently wrong
        # page number is worse than a failed file, which at least gets retried.
        for page in result.get("pages", []):
            index = page["page"] - 1
            if not 0 <= index < len(page_numbers):
                return {"error": f"Slice returned page {page['page']} of {len(page_numbers)}"}
            page["page"] = page_numbers[index] + 1
        meta = result.get("metadata") or {}
        result["ocr_unsure"] = [page_numbers[n - 1] + 1 for n in meta.get("ocr_unsure_pages") or []
                                if 0 < n <= len(page_numbers)]
        return result
    except subprocess.TimeoutExpired:
        timeout = _config_get("chunk_timeout", CHUNK_TIMEOUT)
        return {"error": f"Chunk timed out after {timeout}s"}
    except Exception as e:
        return {"error": str(e)}


def process_pdf_slices(path: Path, slices: list[tuple[list[int], bool]],
                       ocr_lang: list[str] | None = None) -> dict:
    """Convert each slice in a parallel subprocess and merge into one page list. `ocr_lang` reads
    every slice in those languages (D383).

    Returns {"pages": [...]} in page order, or {"error": ...}. Metadata is the
    caller's to assemble: the parent made the OCR decision, so a child's report
    of what it did says nothing the parent doesn't already know (#605).
    """
    chunk_workers = _config_get("chunk_workers", CHUNK_WORKERS)
    if chunk_workers == "auto":
        chunk_workers = CHUNK_WORKERS

    def process_one(pages: list[int], force: bool) -> dict:
        try:
            slice_path = pdf_extract_pages(path, pages)
        except Exception as e:
            return {"error": f"Failed to extract pages {_page_range(pages)}: {e}"}
        try:
            return _run_slice_subprocess(slice_path, pages, force, ocr_lang)
        finally:
            if slice_path.exists():
                slice_path.unlink()

    results: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=chunk_workers) as pool:
        futures = {pool.submit(process_one, pages, force): n
                   for n, (pages, force) in enumerate(slices)}
        for future in as_completed(futures):
            results[futures[future]] = future.result()

    # Any failed slice fails the whole document — a silent page gap is worse than
    # a failed file, since a failed file gets retried (#251).
    all_pages, failed = [], []
    positions: dict[str, dict] = {}
    engine = None
    engines: set[str] = set()
    devices: set[str] = set()
    unsure: list[int] = []
    for n, (pages, _force) in enumerate(slices):
        r = results[n]
        if "error" in r:
            failed.append(f"pages {_page_range(pages)}: {r['error']}")
            continue
        all_pages.extend(r.get("pages", []))
        unsure.extend(r.get("ocr_unsure") or [])
        used = (r.get("metadata") or {}).get("ocr_engine")
        if used and used not in ("none", "unknown"):
            engines.add(used)
        if (r.get("metadata") or {}).get("docling_device"):
            devices.add(r["metadata"]["docling_device"])
        tp = r.get("text_positions")
        if isinstance(tp, dict) and isinstance(tp.get("pages"), dict):
            positions.update(tp["pages"])
            engine = engine or tp.get("engine")

    if failed:
        return {"error": f"Chunk(s) failed: {'; '.join(failed)}"}

    # Sorted, not concatenated: slices are grouped by OCR verdict, so their
    # pages interleave in the original document.
    out = {"pages": sorted(all_pages, key=lambda p: p["page"]),
           "ocr_engine": "+".join(sorted(engines)) or "unknown"}
    if unsure:
        out["ocr_unsure"] = sorted(unsure)
    if devices:
        out["docling_device"] = "+".join(sorted(devices))
    block = _text_positions.block(positions, engine or "unknown")
    if block:
        out["text_positions"] = block
    return out


def _page_range(pages: list[int]) -> str:
    """Human 1-indexed label for a slice's pages, for error messages."""
    if not pages:
        return "(none)"
    if pages == list(range(pages[0], pages[-1] + 1)):
        return f"{pages[0] + 1}-{pages[-1] + 1}"
    return f"{pages[0] + 1}-{pages[-1] + 1} ({len(pages)} pages)"


def _docling_result(path: Path, pages: list[dict], page_count: int, *,
                    ocr_used: bool, garbled: bool, ocr_pages: list[int] | None = None,
                    chunk_count: int | None = None, text_positions: dict | None = None,
                    ocr_engine: str = "unknown", docling_device: str | None = None,
                    ocr_unsure: list[int] | None = None) -> dict:
    metadata = {
        "ocr_used": ocr_used,
        "garbled_detected": garbled,
        "source_type": "docling",
        "chunked": chunk_count is not None,
        **ocr_provenance(ocr_engine),
    }
    if chunk_count is not None:
        metadata["chunk_count"] = chunk_count
    if docling_device:
        metadata["docling_device"] = docling_device   # where Docling's models ran: cpu, mps
    # Named only when OCR was page-scoped (#605) — that is the one case the
    # booleans above can't describe, since `ocr_used` alone can't tell "OCR'd
    # two scanned inserts" from "OCR'd all 202 pages".
    if ocr_pages:
        metadata["ocr_pages"] = [i + 1 for i in ocr_pages]
    # Pages of the file that gave no text (blank, a photograph, or missed), so a gap is stated
    # rather than left for the reader to notice (D474).
    have = {p["page"] for p in pages if (p.get("markdown") or "").strip()}
    if have and (missing := [n for n in range(1, page_count + 1) if n not in have]):
        metadata["pages_without_text"] = missing
    if ocr_unsure:
        metadata["ocr_unsure_pages"] = sorted(ocr_unsure)
    out = {
        "filename": path.name,
        "sha256": sha256_file(path),
        "page_count": page_count,
        "pages": pages,
        "metadata": metadata,
    }
    if text_positions:
        out["text_positions"] = text_positions
    return out


def _ocr_unsure_pages(conversion) -> list[int]:
    """The 1-indexed pages whose OCR'd lines the engine was unsure of on average (D474), from
    Docling's per-page confidence; none where this Docling reports no such score."""
    try:
        scores = {n: float(p.ocr_score) for n, p in conversion.confidence.pages.items()}
    except Exception:  # noqa: BLE001 — a missing score is nothing to report
        return []
    return sorted(n for n, score in scores.items() if score < OCR_UNSURE_BELOW)   # NaN: no OCR


_PAGE_BREAK = "\n\n<!-- page-break -->\n\n"


def _markdown_pages(doc) -> list[dict]:
    """Export a Docling document to per-page markdown using the native API."""
    try:
        from docling_core.types.doc.document import ContentLayer, ImageRefMode
        layers     = {ContentLayer.BODY, ContentLayer.FURNITURE}
        # Images become a "[image]" placeholder, never embedded base64: the extraction prompt is
        # a text field, so an embedded data URI would reach the model as text, not vision — pure
        # token cost with no visual gain. Image-as-evidence is handled by an on-demand page
        # render to a vision model instead (#183).
        image_mode = ImageRefMode.PLACEHOLDER
    except ImportError:
        layers     = None
        image_mode = None

    kwargs = dict(
        page_break_placeholder=_PAGE_BREAK,
        image_placeholder="[image]",
        traverse_pictures=True,
        included_content_layers=layers,
    )
    if image_mode is not None:
        kwargs["image_mode"] = image_mode

    # Docling HTML-escapes "&" to "&amp;" in some cells/paragraphs even though markdown doesn't
    # require it there — a converter artifact, not something the source document actually
    # contains (#560: it broke quote-locator matching on any "X & Y" phrase, and would otherwise
    # show up verbatim in both the model's extraction input and the rendered morgue note).
    # Neither `_PAGE_BREAK` nor the `[image]` placeholder contain "&", so this can't touch them.
    # One export per page, of that page's own items (#816, D377). Splitting a single export at its
    # page-break placeholders filed a list or table that crosses a page break entirely under the
    # page where it starts: Docling puts the placeholder only between top-level items, so a group
    # is printed whole before it, though each item's provenance names its own page. A document
    # with no pages (a Word file, a spreadsheet) still exports whole.
    page_nos = sorted(getattr(doc, "pages", None) or {})
    if page_nos:
        pages = []
        for n in page_nos:
            part = html.unescape(doc.export_to_markdown(page_no=n, **kwargs)).replace(_PAGE_BREAK, "").strip()
            if part:
                pages.append({"page": n, "markdown": part})
        if pages:
            return pages

    md = html.unescape(doc.export_to_markdown(**kwargs))
    parts = [p.strip() for p in md.split(_PAGE_BREAK)]
    pages = [
        {"page": i + 1, "markdown": part}
        for i, part in enumerate(parts)
        if part
    ]
    return pages or [{"page": 1, "markdown": md.strip()}]


def pdf_ocr_plan(path: Path, total_pages: int) -> tuple[list[int], list[int]]:
    """Return (force_pages, garbled_pages) as 0-indexed page numbers (D192).

    `is_page_garbled()` turns several signals into one page's verdict; this turns the per-page
    verdicts into the document's plan. A page is forced when it has no text layer, or when its text
    layer reads garbled or is a poor OCR of the scan (D476); only the second counts as
    `garbled_detected`. A scan with just a stamp typed over it is forced too (D475): its own few
    words would otherwise pass for the page's text layer. Forcing a page with no text
    layer costs nothing — Docling's full-page OCR only destroys an existing text layer — and catches
    content Docling's own OCR skips (text drawn as vector paths, a small scanned annotation). If the
    text layer can't be read at all, every page is forced."""
    samples = pdf_page_samples(path)
    if len(samples) != total_pages:
        return list(range(total_pages)), []

    force_pages, garbled_pages = [], []
    for i, sample in enumerate(samples):
        if not sample.text.strip():
            force_pages.append(i)
        elif is_page_garbled(sample) or is_poor_ocr(sample):
            force_pages.append(i)
            garbled_pages.append(i)
        elif is_stamped_scan(sample):
            force_pages.append(i)
    return force_pages, garbled_pages


def _ocr_slices(total_pages: int, force_pages: list[int], chunk_size: int,
                force_all: bool = False,
                scales: list[float] | None = None) -> list[tuple[list[int], bool]]:
    """Group pages by OCR verdict, then split each group into slices of at most
    chunk_size pages. Returns (0-indexed page numbers, force_ocr) per slice.

    Grouped by verdict rather than into contiguous runs (#605). Slicing builds a
    temp PDF either way, so contiguity buys nothing — and grouping bounds the
    pathological case: a document alternating scanned and born-digital pages
    would otherwise become one slice, and one Docling subprocess start-up, per
    page. By class it is two.

    A document whose pages all agree yields one group of contiguous pages, which
    is exactly the chunking that existed before this change.

    With `scales` (each page's OCR scale, D364), forced pages are sorted by scale and cut so a
    slice holds no more pixels than chunk_size pages at Docling's 3x: a slice renders every page
    at its sharpest page's scale, and its memory and time grow with the pixels.
    """
    forced = set(force_pages)
    if force_all or not forced:
        groups = [(list(range(total_pages)), bool(force_all))]
    else:
        groups = [
            ([i for i in range(total_pages) if i not in forced], False),
            (sorted(forced), True),
        ]

    out = []
    for pages, force in groups:
        if force and scales:
            out.extend((cut, True) for cut in _budget_slices(pages, scales, chunk_size))
        else:
            out.extend((pages[i:i + chunk_size], force) for i in range(0, len(pages), chunk_size))
    return out


def _ocr_cost(scale: float) -> float:
    """One page's pixels at `scale`, in pages at Docling's 3x."""
    return (scale / OCR_SCALE_MIN) ** 2


def _budget_slices(pages: list[int], scales: list[float], budget: int) -> list[list[int]]:
    """Forced pages in ascending scale, cut where one more page would take the slice past
    `budget` pages' worth of 3x pixels (each page counted at the slice's highest scale, the one
    its conversion renders at). A page over the budget alone is a slice of its own."""
    def scale(i):
        return scales[i] if i < len(scales) else OCR_SCALE_MIN

    cuts: list[list[int]] = []
    for i in sorted(pages, key=lambda i: (scale(i), i)):
        if cuts and (len(cuts[-1]) + 1) * _ocr_cost(scale(i)) <= budget:
            cuts[-1].append(i)
        else:
            cuts.append([i])
    return [sorted(c) for c in cuts]


def process_with_docling(path: Path, force_ocr: bool = False, detect: bool = True,
                         ocr_lang: list[str] | None = None) -> dict:
    """Convert a document to per-page markdown.

    force_ocr forces OCR on every page and skips detection; detect=False says
    the caller has already decided and no page needs it (see
    _run_slice_subprocess). ocr_lang is the OCR engine's language codes for a
    slice read again in its language (D383).
    """
    is_pdf = path.suffix.lower() == ".pdf"
    total_pages = pdf_page_count(path) if is_pdf else 0
    force_pages: list[int] = []
    garbled_pages: list[int] = []

    # For PDFs: score every page to decide which of them need OCR (#605).
    if is_pdf and detect and not force_ocr:
        if total_pages == 0:
            # pypdf can't read the file at all, so nothing can be said about its
            # text layer, page by page or otherwise. Same verdict the
            # document-wide `empty` path reached before #605.
            force_ocr = True
        else:
            with _timed("plan"):
                force_pages, garbled_pages = pdf_ocr_plan(path, total_pages)
            if len(force_pages) == total_pages:
                force_ocr, force_pages = True, []   # every page — no need to split

    # PDFs needing more than one conversion: mixed verdicts (force_pages), or
    # simply too large for one pass. Split into slices and run them in parallel
    # subprocesses; no docling needed in the parent.
    chunk_size = _config_get("chunk_size", CHUNK_SIZE)
    # Each page's OCR scale (D364), for cutting slices of OCR'd pages by their pixels. A file
    # converted whole renders every page at its sharpest page's scale.
    scales = pdf_page_ocr_scales(path) if is_pdf and (force_ocr or force_pages) else []
    too_many_pixels = (force_ocr and total_pages > 1 and scales
                       and total_pages * _ocr_cost(max(scales)) > chunk_size)
    if is_pdf and total_pages and (force_pages or total_pages > chunk_size or too_many_pixels):
        slices = _ocr_slices(total_pages, force_pages, chunk_size, force_all=force_ocr,
                             scales=scales)
        result = process_pdf_slices(path, slices)
        if "error" in result:
            # Fallback: clean the whole file with qpdf/gs and retry, mirroring
            # the small-PDF fallback path below.
            try:
                cleaned = pdf_preprocess(path)
            except Exception:
                cleaned = None
            if cleaned is None:
                return result
            try:
                # Re-decide against the cleaned file: Ghostscript rewrites the
                # text layer and can change the page count, so page indices from
                # the original may not describe this file at all.
                cleaned_pages = pdf_page_count(cleaned) or total_pages
                if detect and not force_ocr:
                    force_pages, garbled_pages = pdf_ocr_plan(cleaned, cleaned_pages)
                    if len(force_pages) == cleaned_pages:
                        force_ocr, force_pages = True, []
                total_pages = cleaned_pages
                retry_slices = _ocr_slices(total_pages, force_pages, chunk_size,
                                           force_all=force_ocr,
                                           scales=pdf_page_ocr_scales(cleaned))
                result = process_pdf_slices(cleaned, retry_slices)
            finally:
                cleaned.unlink(missing_ok=True)
            if "error" in result:
                return result
            slices = retry_slices
        return _docling_result(
            path, result["pages"], total_pages,
            ocr_used=force_ocr or bool(force_pages),
            garbled=bool(garbled_pages),
            ocr_pages=force_pages,
            chunk_count=len(slices),
            text_positions=result.get("text_positions"),
            ocr_engine=result.get("ocr_engine") or "unknown",
            docling_device=result.get("docling_device"),
            ocr_unsure=result.get("ocr_unsure"),
        )

    # Small PDFs and all other formats: single Docling conversion
    try:
        from docling.document_converter import DocumentConverter
    except ImportError:
        return {"error": "Docling is not installed. Open Settings → Setup and choose Repair or reinstall the engine."}
    device = docling_device() if is_pdf else None

    def pdf_converter(on: str):
        with _timed("models"):
            scale = pdf_ocr_scale(path) if force_ocr else None
            return _cached_converter(
                ("pdf", force_ocr, scale, tuple(ocr_lang or ()), on),
                lambda: build_converter(force_ocr, ocr_scale=scale, ocr_lang=ocr_lang, device=on))

    if is_pdf:
        try:
            converter = pdf_converter(device)
        except Exception as e:
            return {"error": f"Failed to build converter: {e}"}
    elif path.suffix.lower() in IMAGE_SUFFIXES:
        try:
            with _timed("models"):
                converter = _cached_converter(("image",), build_image_converter)
        except Exception as e:
            return {"error": f"Failed to build converter: {e}"}
    else:
        converter = _cached_converter(("other",), DocumentConverter)

    def convert(target: Path):
        """Convert, and on a failure the Mac's GPU caused, once more on the CPU."""
        nonlocal converter, device
        try:
            with _timed("convert"):
                return converter.convert(str(target))
        except Exception as err:
            if device != "mps" or not _is_mps_failure(err):
                raise
        _remember_mps_failed()
        device = "cpu"
        converter = pdf_converter(device)
        with _timed("convert"):
            return converter.convert(str(target))

    try:
        result = convert(path)
    except Exception as first_err:
        if not is_pdf:
            return {"error": f"Docling conversion failed: {first_err}"}
        # Fallback: decrypt + re-render, then retry
        try:
            cleaned = pdf_preprocess(path)
        except Exception:
            cleaned = None
        if cleaned is None:
            return {"error": f"Docling conversion failed: {first_err}"}
        try:
            result = convert(cleaned)
        except Exception as second_err:
            return {"error": f"Docling conversion failed after preprocessing: {second_err}"}
        finally:
            if cleaned.exists():
                cleaned.unlink()

    _add_docling_timings(result)
    doc = result.document
    pages = _markdown_pages(doc)
    # The file's own count: a last page with no text still counts (D474).
    page_count = max(total_pages, *(p["page"] for p in pages))

    # Positions only where the page's text is the OCR's (D289): a PDF converted with full-page
    # OCR (every page of this conversion), or an image. A page that kept its own text layer is
    # found through that layer.
    positions = None
    if (is_pdf and force_ocr) or path.suffix.lower() in IMAGE_SUFFIXES:
        positions = _text_positions.block(_text_positions.from_conversion(result),
                                          _ocr_engine_name(converter))

    out = _docling_result(path, pages, page_count,
                          ocr_used=force_ocr, garbled=bool(garbled_pages),
                          text_positions=positions, ocr_engine=ocr_engine_used(converter),
                          ocr_unsure=_ocr_unsure_pages(result))
    if device:
        out["metadata"]["docling_device"] = device
    return out


# Converters this process has built, with their models loaded, by what they were built for. A
# worker reading many files (`serve`, D430) builds each kind once; a forced-OCR conversion's scale
# varies with its file, so the oldest is dropped past a few rather than every model kept.
_CONVERTERS: dict = {}
_CONVERTERS_MAX = 4


def _cached_converter(key: tuple, build):
    converter = _CONVERTERS.pop(key, None)
    if converter is None:
        converter = build()
    _CONVERTERS[key] = converter   # most recently used last
    while len(_CONVERTERS) > _CONVERTERS_MAX:
        _CONVERTERS.pop(next(iter(_CONVERTERS)))
    return converter


def _ocr_engine_of(result: dict) -> str:
    """The engine that read a result's OCR'd pages (the first, where slices differed)."""
    engine = str((result.get("metadata") or {}).get("ocr_engine") or "unknown")
    return engine.split("+")[0]


def _scanned_pages(path: Path, result: dict) -> list[int]:
    """The 1-indexed pages whose text is OCR's: an image, a PDF's forced pages, or all of them."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return [1]
    meta = result.get("metadata") or {}
    if not meta.get("ocr_used"):
        return []
    return list(meta.get("ocr_pages") or range(1, (result.get("page_count") or 0) + 1))


def _language_codes(result: dict, code: str) -> tuple[list[str] | None, str | None]:
    """The OCR engine's codes for reading `code` plus English, or (None, why not)."""
    engine = _ocr_engine_of(result)
    return _language.ocr_codes(engine, code, _tesseract_languages() if engine == "tesseract" else None)


def _read_pages(path: Path, pages: list[int], ocr_lang: list[str]) -> dict:
    """OCR the 1-indexed `pages` of a PDF, or an image, again with `ocr_lang`: {"pages",
    "text_positions"} or {"error"}."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        try:
            with _timed("models"):
                converter = build_image_converter(ocr_lang)
            with _timed("convert"):
                conv = converter.convert(str(path))
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        _add_docling_timings(conv)
        return {"pages": _markdown_pages(conv.document),
                "text_positions": _text_positions.block(_text_positions.from_conversion(conv),
                                                        _ocr_engine_name(converter))}
    chunk_size = _config_get("chunk_size", CHUNK_SIZE)
    slices = [(cut, True) for cut in _budget_slices([p - 1 for p in pages], pdf_page_ocr_scales(path),
                                                    chunk_size)]
    return process_pdf_slices(path, slices, ocr_lang=ocr_lang)


def _merge_reading(result: dict, fresh: dict) -> None:
    """Put a reread's pages and their text positions in place of the first reading's. A page the
    reread found no text on keeps its first reading."""
    new = {p["page"]: p for p in fresh.get("pages") or [] if (p.get("markdown") or "").strip()}
    have = {p["page"] for p in result.get("pages") or []}
    pages = [new.get(p["page"], p) for p in result.get("pages") or []]
    pages += [p for n, p in new.items() if n not in have]
    result["pages"] = sorted(pages, key=lambda p: p["page"])
    meta = result.get("metadata") or {}
    if missing := [n for n in meta.pop("pages_without_text", None) or [] if n not in new]:
        meta["pages_without_text"] = missing
    tp = fresh.get("text_positions")
    if isinstance(tp, dict) and tp.get("pages"):
        old = result.get("text_positions") or tp
        result["text_positions"] = {**old, "pages": {**(old.get("pages") or {}), **tp["pages"]}}


def reread(path: Path, result: dict, by_lang: dict[str, list[int]]) -> dict:
    """Read the scanned pages in `by_lang` (language -> 1-indexed pages) again, each in its
    language plus English, in place in `result` (D383). Returns {"reread": {language: pages}} for
    the pages read again, and "notes" for any that could not be: an engine that can't read the
    language, missing language data, a failed conversion. Nothing is downloaded."""
    done: dict[str, list[int]] = {}
    notes: list[str] = []
    for code, pages in sorted(by_lang.items()):
        codes, why = _language_codes(result, code)
        if codes is None:
            if why:
                notes.append(why)
            continue
        if _ocr_engine_of(result) == "ocrmac" and codes[0] in _ocr_languages():
            continue   # the OCR languages setting already read it in this language
        fresh = _read_pages(path, pages, codes)
        if "error" in fresh:
            notes.append(f"Its {_language.name(code)} pages could not be read again in "
                         f"{_language.name(code)} ({fresh['error']}), so they keep their first reading.")
            continue
        _merge_reading(result, fresh)
        done[code] = sorted(pages)
    return {"reread": done, "notes": notes}


def apply_language(path: Path, result: dict, declared: str | None = None) -> None:
    """Detect the document's language and record it in `metadata.language` (D383): `code` (ISO
    639-1, None when no page could be judged), `source` (`detected`, `sidecar` for a document's
    `language:`, which skips detection, or `undetermined`), `mixed`, `pages` (page numbers by
    language), and, for a scan, `reread` (pages read again in their language, with no question:
    the document is mostly that language), `ask` (a mixed document's other-language scanned pages,
    which the reporter is asked about before processing) and `notes` (why pages could not be)."""
    pages = result.get("pages") or []
    if declared:
        decision = {"code": declared, "mixed": False, "pages": {p["page"]: declared for p in pages}}
        source = "sidecar"
    else:
        try:
            decision = _language.decide({p["page"]: _language.page_language(p.get("markdown") or "")
                                         for p in pages})
        except ImportError:   # an engine installed before py3langid: read as configured
            decision = _language.decide({})
        source = "detected" if decision["code"] else "undetermined"
    now, ask = _language.reread_plan(decision, _scanned_pages(path, result))
    by_lang: dict[str, list[int]] = {}
    for p, code in decision["pages"].items():
        by_lang.setdefault(code, []).append(p)
    info: dict = {"code": decision["code"], "source": source, "mixed": decision["mixed"],
                  "pages": by_lang}
    notes: list[str] = []
    if now:
        done = reread(path, result, now)
        notes += done["notes"]
        if done["reread"]:
            info["reread"] = done["reread"]
    offer = {}
    for code, codes_pages in ask.items():
        codes, why = _language_codes(result, code)
        if codes is not None:
            offer[code] = codes_pages
        elif why:
            notes.append(why)
    if offer:
        info["ask"] = offer
    if notes:
        info["notes"] = notes
    result.setdefault("metadata", {})["language"] = info


def main() -> None:
    parser = argparse.ArgumentParser(description="Watchdog document preprocessor")
    parser.add_argument("file", help="Path to the document")
    ocr = parser.add_mutually_exclusive_group()
    ocr.add_argument("--force-ocr", action="store_true",
                     help="Force full-page OCR on every page")
    ocr.add_argument("--no-force-ocr", action="store_true",
                     help="Skip garble detection and never force OCR — for a slice whose "
                          "verdict the parent process already made")
    parser.add_argument("--chunk-workers", type=int, metavar="N",
                        help="Override chunk_workers config for this run")
    parser.add_argument("--language", metavar="CODE",
                        help="The document's language from its sidecar (D383), which skips detection")
    parser.add_argument("--ocr-lang", metavar="CODES",
                        help="A slice read again in its language: the OCR engine's own codes, "
                             "comma-separated (D383)")
    args = parser.parse_args()
    ocr_lang = [c for c in (args.ocr_lang or "").split(",") if c] or None
    if args.chunk_workers is not None:
        _config_force("chunk_workers", args.chunk_workers)
    result = convert_file(Path(args.file), force_ocr=args.force_ocr, no_force_ocr=args.no_force_ocr,
                          language=args.language, ocr_lang=ocr_lang)
    if "error" in result:
        print(json.dumps(result))
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False))


def convert_file(path: Path, *, force_ocr: bool = False, no_force_ocr: bool = False,
                 language: str | None = None, ocr_lang: list[str] | None = None) -> dict:
    """Read one file into the result `main()` prints: pages, metadata, file metadata and step
    timings, or {"error": ...}. Shared by a one-file process (`main`) and a pre-processing worker
    that reads many (`serve`)."""
    with _TIMINGS_LOCK:
        _TIMINGS.clear()
    started = time.monotonic()
    # A slice is told its OCR verdict; only the whole document is read for its language.
    whole = not (force_ocr or no_force_ocr)

    path = Path(path).resolve()
    if not path.exists():
        return {"error": f"File not found: {path}"}

    suffix = path.suffix.lower()

    if suffix in DIRECT_TEXT_SUFFIXES:
        result = process_direct_text(path)
    elif suffix in MEDIA_SUFFIXES:
        _transcribe.os_environ_quiet()
        with _timed("transcribe"):
            result = _transcribe.process_media(path, emit=_transcribe.stderr_emitter)
    elif suffix in CONVERT_OR_REFUSE:
        result = process_with_docling(path)
        if "error" in result:
            return {"error": f"This {CONVERT_OR_REFUSE[suffix]} file could not be read. Open it in "
                             f"the program it came from, save it as a PDF, and add that copy."}
    elif suffix in DOCLING_SUFFIXES:
        _enable_docling_timings()
        result = process_with_docling(path, force_ocr=force_ocr,
                                      detect=not no_force_ocr, ocr_lang=ocr_lang)
    else:
        # An unknown suffix is read as text when it is text, whatever its encoding; anything else
        # is Docling's to recognize or refuse.
        result = process_direct_text(path)
        text = result["pages"][0]["markdown"]
        if _text_encoding.is_binary(text):
            _enable_docling_timings()
            result = process_with_docling(path, force_ocr=force_ocr,
                                          detect=not no_force_ocr)
        elif is_garbled(text):
            result["metadata"]["garbled_detected"] = True

    if "error" in result:
        return result

    if whole and suffix not in MEDIA_SUFFIXES:
        with _timed("language"):
            apply_language(path, result, _language.normalize(language))

    # Embedded file metadata (#369) — always read from the ORIGINAL source path, never a
    # Ghostscript-cleaned or chunk temp file: pdf_preprocess() re-renders problem PDFs through
    # Ghostscript, which strips DocumentInfo, so reading from a cleaned file would silently
    # return nothing.
    from watchdog.pipeline import file_metadata
    result["file_metadata"] = file_metadata.extract(path)
    result["timings"] = {**timings_snapshot(), "total": round(time.monotonic() - started, 2)}

    # The corpus search index is built at ingest, not chew: write_vault embeds each
    # document's passages with a contextual prefix (title, type, the entities it names),
    # which only exists after extraction. See embed.add_document / DECISIONS D43.
    return result


def serve() -> None:
    """A pre-processing worker (`--serve`, D430): reads one JSON request a line on stdin (`file`,
    and optionally `chunk_workers` and `language`) and answers each with one line of the result
    `convert_file` returns, until stdin closes. Docling's models stay loaded between files
    (`_cached_converter`), which a process per file paid for every time.

    Answers go to a private copy of stdout; the process's own stdout is pointed at stderr before
    anything is imported, so a library printing to stdout (TableFormer's logger does, see
    `_run_isolated_stdout`) can never break a line of the protocol."""
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            if request.get("chunk_workers") is not None:
                _config_force("chunk_workers", int(request["chunk_workers"]))
            result = convert_file(Path(request["file"]), language=request.get("language"))
        except Exception as e:  # noqa: BLE001 — one bad file never ends the worker
            result = {"error": f"Pre-processing failed: {e}"}
        answers.write(json.dumps(result, ensure_ascii=False) + "\n")
        answers.flush()


def _run_isolated_stdout() -> None:
    """Runs main() with stdout captured, then writes only its last printed line to the real
    stdout. `preprocess_one`/`_run_slice_subprocess` treat this subprocess's entire stdout as
    one JSON payload — but docling-ibm-models' TableFormer defaults its own logger's stream to
    sys.stdout (`docling_ibm_models/tableformer/settings.py`), so a table-structure warning
    (e.g. "orphan pdf_cell recovered") interleaves with it and breaks that contract with
    `json.loads`'s "Extra data" error, on an otherwise successful conversion. main()'s own
    print(json.dumps(...)) is always its last output, so isolating stdout and keeping only the
    final line recovers the real payload regardless of what any library wrote before it."""
    import io
    captured = io.StringIO()
    real_stdout = sys.stdout
    sys.stdout = captured
    exit_code = 0
    try:
        main()
    except SystemExit as e:
        exit_code = e.code or 0
    finally:
        sys.stdout = real_stdout
    output = captured.getvalue().strip()
    if output:
        real_stdout.write(output.rsplit("\n", 1)[-1] + "\n")
    sys.exit(exit_code)


if __name__ == "__main__":
    if sys.argv[1:] == ["--serve"]:
        serve()
    else:
        _run_isolated_stdout()
