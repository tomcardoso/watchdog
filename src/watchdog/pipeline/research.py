"""Web research capture — the deterministic egress gate for /watchdog-research (D45, I5).

The research skill curates URLs; this module turns each into a sanitized file under `incoming/`,
so web findings go through chew and dig like any other document.

- **URLs are validated before any connection**: http/https only, and no host that resolves to
  private, loopback or link-local space, re-checked on every redirect. Fetched HTML is sanitized
  — a rendered, script-stripped capture when Playwright is installed (`pipeline/capture.py`),
  otherwise an nh3-cleaned fetch.
- **Each deposit is written as soon as it is fetched**, and file names are a stable hash of the
  URL, so `deposit_many` can re-run a worklist safely.

Provenance goes in the `.yml` sidecar (`pipeline.sidecar`, D121)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import nh3
import yaml

from watchdog.pipeline import sidecar
from watchdog.pipeline.json_io import _read_json
from watchdog.pipeline.preprocess import DIRECT_TEXT_SUFFIXES, DOCLING_SUFFIXES, MEDIA_SUFFIXES
from watchdog.pipeline.write_vault import slugify
from watchdog.vault_paths import incoming_dir


class ResearchError(Exception):
    """A URL was rejected or a fetch failed — nothing is written when this is raised."""


class HttpRefused(ResearchError):
    """The server answered with an error status, which the capture browser may get past."""

    def __init__(self, status: int, url: str, retry_after: str | None = None):
        super().__init__(f"refused: HTTP {status} for {url}")
        self.status = status
        self.url = url
        self.retry_after = retry_after      # the server's Retry-After header, when it sent one


_ALLOWED_SCHEMES = {"http", "https"}
_MAX_BYTES_DEFAULT = 20 * 1024 * 1024  # 20 MiB — caps both the network read and the deposited file
_MAX_REDIRECTS = 5
_TIMEOUT = 30

# What a website is told about who is asking (D502). By default an ordinary browser: a site being
# looked into keeps a log, and a name of Watchdog's own there says an investigation is under way.
# The reporter can choose to be named instead (`identify_downloads`).
_NAMED_AGENT = "watchdog-research/1.0 (+https://github.com/tomcardoso/watchdog)"
# The Internet Archive is a service the reporter signs in to, not a site being looked into.
_ARCHIVE_AGENT = "watchdog-research/1.0"
# Chrome's main version when the app doesn't say (it passes its own Chromium's, which is current).
_BROWSER_VERSION = "152"
_PLATFORMS = {"darwin": "Macintosh; Intel Mac OS X 10_15_7", "win32": "Windows NT 10.0; Win64; x64"}


def user_agent() -> str:
    """The `User-Agent` for downloads and data queries: Chrome's on this system, or Watchdog's own
    name when the reporter chose `identify_downloads`."""
    from watchdog import config
    if config.get("identify_downloads") is True:
        return _NAMED_AGENT
    version = os.environ.get("WATCHDOG_BROWSER_VERSION", "")
    system = _PLATFORMS.get(sys.platform, "X11; Linux x86_64")
    return (f"Mozilla/5.0 ({system}) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{version if version.isdigit() else _BROWSER_VERSION}.0.0.0 Safari/537.36")


def _headers() -> dict[str, str]:
    """The headers of a plain download. A browser always sends the last two, and some sites turn
    away a request without them."""
    return {"User-Agent": user_agent(), "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


_SUPPORTED_SUFFIXES = DIRECT_TEXT_SUFFIXES | DOCLING_SUFFIXES | MEDIA_SUFFIXES
_HTML_EXTS = {".html", ".htm", ".xhtml"}

# Content-Type → extension, restricted to suffixes chew already understands (preprocess.py).
_CONTENT_TYPE_EXT = {
    "text/html": ".html",
    "application/xhtml+xml": ".xhtml",
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "text/markdown": ".md",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/tiff": ".tiff",
    "image/bmp": ".bmp",
    "image/webp": ".webp",
}


# ── URL validation (SSRF guard) ───────────────────────────────────────────────

def _check_host_public(host: str) -> None:
    """Reject a host that resolves to any non-public address. Run before every fetch and on
    each redirect target, so a URL can never reach localhost, RFC1918, or link-local space."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise ResearchError(f"refused: cannot resolve host {host!r}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ResearchError(f"refused: {host!r} resolves to non-public address {ip}")


def validate_url(url: str) -> str:
    """Return `url` if it is a fetchable public http(s) URL; raise ResearchError otherwise."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        got = f"{scheme}://" if scheme else "scheme-less"
        raise ResearchError(f"refused: only http/https URLs allowed (got {got} URL)")
    if not parts.hostname:
        raise ResearchError("refused: URL has no host")
    _check_host_public(parts.hostname)
    return url


# ── Fetch ─────────────────────────────────────────────────────────────────────

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Surface 3xx as HTTPError so we validate each redirect target ourselves."""

    def redirect_request(self, *args, **kwargs):  # noqa: D401
        return None


def _ssl_context() -> ssl.SSLContext:
    """TLS verified against the operating system's trust store, minus `VERIFY_X509_STRICT`.

    The OS store (macOS Keychain, Windows certificate store, Linux system bundle, via `truststore`)
    is where a newsroom's IT installs the root of its TLS-inspecting proxy; Python's own default
    store doesn't see it, so every fetch failed with "self-signed certificate in certificate chain"
    on such a machine. The model clients already verify this way (D122).

    Corporate TLS-inspecting proxies — common on newsroom-managed machines — re-sign every
    connection with a CA that is often not RFC 5280-strict (e.g. missing the keyUsage extension),
    which strict mode rejects even though browsers, curl, and pip all accept it. Clearing the
    strict bit restores the pre-3.13 posture: full chain validation and hostname checking stay
    on; only the extension-conformance check that mainstream clients don't enforce is dropped.
    Without this, every intercepted HTTPS fetch fails and research/fetch is unusable on such
    machines (#243)."""
    import truststore
    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


_opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_ssl_context()))
# Wayback submissions (below) share the relaxed context but keep default redirect handling —
# archive.org may bounce the SPN2 endpoint, and those hops need no SSRF re-validation.
_wayback_opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_ssl_context()))


def fetch(url: str, *, max_bytes: int = _MAX_BYTES_DEFAULT, timeout: int = _TIMEOUT,
          max_redirects: int = _MAX_REDIRECTS) -> tuple[bytes, str, str]:
    """Fetch `url` with SSRF-validated redirects and a hard body-size cap.

    Returns `(body, content_type, final_url)`. Raises ResearchError on any rejection or failure.
    """
    current = validate_url(url)
    for _ in range(max_redirects + 1):
        req = urllib.request.Request(current, headers=_headers())
        try:
            resp = _opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            location = e.headers.get("Location") if e.headers else None
            if e.code in (301, 302, 303, 307, 308) and location:
                current = validate_url(urljoin(current, location))
                continue
            raise HttpRefused(e.code, current, e.headers.get("Retry-After") if e.headers else None)
        except (urllib.error.URLError, ssl.SSLError, OSError) as e:
            raise ResearchError(f"refused: could not fetch {current}: {e}")
        with resp:
            body = resp.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise ResearchError(
                    f"refused: {current} exceeds the {max_bytes // (1024 * 1024)} MiB download cap")
            return body, resp.headers.get_content_type(), current
    raise ResearchError("refused: too many redirects")


def extension_for(content_type: str, url: str) -> str:
    """Pick a chew-supported extension from the Content-Type, falling back to the URL suffix."""
    ext = _CONTENT_TYPE_EXT.get((content_type or "").split(";")[0].strip().lower())
    if ext:
        return ext
    suffix = Path(urlsplit(url).path).suffix.lower()
    if suffix in _SUPPORTED_SUFFIXES:
        return suffix
    raise ResearchError(f"refused: unsupported content type {content_type!r} for {url}")


# ── Sanitization ──────────────────────────────────────────────────────────────

def sanitize_html(text: str) -> str:
    """Strip scripts, iframes, event handlers, and other active/exfil surface from fetched HTML
    with nh3 (a Rust `ammonia` binding), while keeping document structure — headings, tables,
    links — intact for Docling. This is the fallback path's sanitizer (#200); a rendered capture
    (`pipeline/capture.py`) is already script-stripped and asset-inlined by the DOM rewrite that
    produces it, so it never reaches this function.

    The address of every image goes too, or opening the saved page would ask the site for it and
    show its owner that someone is looking again (D502)."""
    return nh3.clean(text, attribute_filter=lambda tag, attr, value: None if attr == "src" else value)


def _has_content(body: bytes, ext: str) -> bool:
    """False for a download with nothing to read: an empty body, or HTML whose text, once every
    tag (and script and style content) is dropped, is blank."""
    if not body.strip():
        return False
    if ext in _HTML_EXTS:
        return bool(nh3.clean(body.decode("utf-8", "replace"), tags=set()).strip())
    return True


def neutralize(value: str) -> str:
    """Defang wikilink and frontmatter-delimiter injection in a sidecar value.

    The sidecar reaches the extractor as `notes` context, and some values (the URL, the page
    title) are attacker-influenced. `yaml.safe_dump` already quotes YAML-special characters, so
    this is belt-and-suspenders: break `[[ ]]` so a crafted title can't forge a wikilink, and
    collapse whitespace so a value can't introduce a stray `---` frontmatter break. An image is
    broken up too (`no_images`)."""
    return " ".join(no_images(value).replace("[[", "[ [").replace("]]", "] ]").split())


_IMAGE_TAG = re.compile(r"<(?=/?(?:img|image|picture|source|svg|iframe|embed|object|video|audio|link|style|input)\b)",
                        re.IGNORECASE)


def no_images(text: str) -> str:
    """`text` with Markdown images turned into plain links and HTML that loads something broken up.
    Watchdog's own screens show no outside image, but Obsidian loads one as soon as a note is open:
    a document could plant an address in a summary that reports back when it is read (D502)."""
    return _IMAGE_TAG.sub("< ", text.replace("![", "["))


def build_sidecar(*, source: str, title: str, source_type: str, relevance: str,
                  obtained: str, archived: str = "", capture: str = "",
                  retrieved_by: str = "research-mode") -> str:
    """Render the provenance `.yml` sidecar. `source`/`obtained` are stamped deterministically at
    ingest; `retrieved_by`/`source_type`/`title`/`relevance` reach the extractor as notes.
    `retrieved_by` records how the source was acquired (`research-mode` vs `fetch`). When the source
    was saved to the Wayback Machine (#201), `archived` carries the snapshot URL. `capture` (#200)
    records how an HTML body was obtained — `rendered` (Playwright/Chromium snapshot) or `plain`
    (nh3-sanitized fetch fallback); omitted for non-HTML deposits."""
    data = {
        "source": source,
        "obtained": obtained,
        "retrieved_by": retrieved_by,
        "source_type": neutralize(source_type) if source_type else "unverified",
        "title": neutralize(title) if title else "",
        "relevance": neutralize(relevance) if relevance else "",
    }
    if archived:
        data["archived"] = archived
    if capture:
        data["capture"] = capture
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


# ── Wayback Machine — Save Page Now (#201) ─────────────────────────────────────
# Optional, off by default, gated on archive.org S3 keys set via Settings. A best-effort
# provenance win: alongside the local deposit, ask the Wayback Machine to archive the source so a
# citable public snapshot survives even if the original is later changed or taken down. The snapshot
# URL is recorded in the `.yml` sidecar's `archived:` field. Never fails a deposit — archiving is a
# bonus, not a gate.

_WAYBACK_SAVE_URL = "https://web.archive.org/save"
_WAYBACK_TIMEOUT = 30


def save_to_wayback(url: str, access_key: str, secret_key: str, *,
                    timeout: int = _WAYBACK_TIMEOUT, opener=_wayback_opener.open) -> str | None:
    """Submit `url` to the Wayback Machine's Save Page Now (SPN2) API and return a citable snapshot
    URL, or None if the submission didn't succeed. Best-effort: catches every error and returns None
    rather than raising, so archiving never sinks a deposit. Fires the save and records the
    latest-capture URL (`…/web/<url>`, which resolves to the newest snapshot once the async job
    completes) — it does not poll for the timestamped permalink, keeping the download loop fast."""
    try:
        data = urllib.parse.urlencode({"url": url}).encode("utf-8")
        req = urllib.request.Request(
            _WAYBACK_SAVE_URL, data=data,
            headers={
                "Accept": "application/json",
                "Authorization": f"LOW {access_key}:{secret_key}",
                "User-Agent": _ARCHIVE_AGENT,
            },
        )
        with opener(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, ssl.SSLError, OSError, ValueError):
        return None
    if not isinstance(body, dict) or not body.get("job_id"):
        return None  # no job accepted (bad keys, rate limit) — record nothing rather than a dead link
    return f"https://web.archive.org/web/{url}"


# ── Deposit ───────────────────────────────────────────────────────────────────

@dataclass
class Deposit:
    url: str
    path: Path | None
    error: str | None = None


def _deposit_name(url: str, title: str) -> str:
    """A filesystem-safe, stable-per-URL stem: `<slug>-<sha1[:8]>`. Stability makes re-pulling a
    worklist idempotent (a re-pull overwrites the same incoming file rather than duplicating)."""
    base = slugify(title) or slugify(Path(urlsplit(url).path).stem) or "web-source"
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
    return f"{base[:60]}-{digest}"


def deposit_one(vault: Path, url: str, *, title: str = "", source_type: str = "",
                relevance: str = "", max_bytes: int = _MAX_BYTES_DEFAULT,
                obtained: str | None = None, fetcher=fetch,
                wayback: tuple[str, str] | None = None,
                retrieved_by: str = "research-mode", browser_factory=None) -> Path:
    """Validate, fetch, sanitize, and write a source document + its `.yml` sidecar to
    `incoming/`. Returns the deposited document path; raises ResearchError on rejection. HTML
    deposits first try a rendered Chromium capture (`pipeline/capture.py`, #200) — script-stripped,
    assets inlined as data URIs; when Playwright isn't installed or the render fails for any reason,
    falls back to the plain, nh3-sanitized fetch body. Either way the sidecar's `capture` field
    records which path was taken (`rendered` / `plain`). When `wayback` (access_key, secret_key) is
    given, best-effort-archives the source to the Wayback Machine and records the snapshot URL in
    the sidecar (#201). `retrieved_by` records the acquisition path in the sidecar (`research-mode`
    vs `fetch`). `browser_factory` (from `capture.browser_session()`) lets `deposit_many` share one
    Chromium instance across a batch instead of `capture.try_render` launching its own per call."""
    obtained = obtained or date.today().isoformat()
    try:
        body, content_type, final_url = fetcher(url, max_bytes=max_bytes)
    except HttpRefused as refused:
        body = _render_instead(refused.url, refused, max_bytes, browser_factory, status=refused.status)
        content_type, final_url = _RENDERED, refused.url
    else:
        if not body.strip():
            # A site that turns away automated downloads can answer 2xx with nothing at all.
            empty = ResearchError(f"refused: {final_url} returned an empty response "
                                  "(the site may block automated downloads)")
            body = _render_instead(final_url, empty, max_bytes, browser_factory)
            content_type = _RENDERED
    ext = extension_for(content_type, final_url)
    capture_mode = ""
    if content_type == _RENDERED:
        capture_mode = "rendered"
    elif ext in _HTML_EXTS:
        from watchdog.pipeline import capture
        rendered = capture.try_render(final_url, max_bytes=max_bytes, browser_factory=browser_factory)
        if rendered is not None:
            body = rendered
            capture_mode = "rendered"
        else:
            body = sanitize_html(body.decode("utf-8", "replace")).encode("utf-8")
            capture_mode = "plain"
    if not _has_content(body, ext):
        # Saved, a page with no text only resurfaced later as a pre-processing skip with no hint
        # of the cause.
        raise ResearchError(f"refused: {final_url} returned a page with no text "
                            "(the site may block automated downloads)")

    archived = save_to_wayback(final_url, wayback[0], wayback[1]) or "" if wayback else ""

    incoming = incoming_dir(vault)
    incoming.mkdir(parents=True, exist_ok=True)
    name = _deposit_name(final_url, title)
    doc_path = incoming / f"{name}{ext}"
    doc_path.write_bytes(body)
    (incoming / f"{name}{ext}.yml").write_text(
        build_sidecar(source=final_url, title=title, source_type=source_type,
                      relevance=relevance, obtained=obtained, archived=archived,
                      capture=capture_mode, retrieved_by=retrieved_by),
        encoding="utf-8",
    )
    return doc_path


# The content type `deposit_one` gives a page only the capture browser could load.
_RENDERED = "text/html; rendered"
# Statuses a browser cannot change: the page is missing, not withheld.
_GONE = {404, 410}


def _render_instead(url: str, failure: ResearchError, max_bytes: int, browser_factory,
                    status: int | None = None) -> bytes:
    """The page at `url`, loaded in the capture browser after the plain fetch was refused (a site
    that turns away non-browsers answers 403, 429 or 503) or came back empty. The browser runs a
    bot check's script as any browser does. Raises `failure` when that cannot help: a missing
    page, an address naming a file that is not a web page, or no capture browser or no page from
    it (`capture` refuses a page whose final status is not 2xx)."""
    suffix = Path(urlsplit(url).path).suffix.lower()
    if status in _GONE or (suffix in _SUPPORTED_SUFFIXES and suffix not in _HTML_EXTS):
        raise failure
    from watchdog.pipeline import capture
    rendered = capture.try_render(url, max_bytes=max_bytes, browser_factory=browser_factory)
    if rendered is None:
        raise ResearchError(f"{failure}; the capture browser could not load it either, or is not installed")
    return rendered


def parse_worklist(text: str) -> list[dict]:
    """Parse a TSV worklist: `url[<TAB>title[<TAB>source_type[<TAB>relevance]]]` per line.
    Blank lines, `#` comments and a column-header row (`url<TAB>title…`, which a research session
    sometimes writes) are skipped."""
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cols = line.split("\t")
        if cols[0].strip().lower() == "url":
            continue
        entries.append({
            "url": cols[0].strip(),
            "title": cols[1].strip() if len(cols) > 1 else "",
            "source_type": cols[2].strip() if len(cols) > 2 else "",
            "relevance": cols[3].strip() if len(cols) > 3 else "",
        })
    return entries


def deposit_many(vault: Path, entries: list[dict], *, max_bytes: int = _MAX_BYTES_DEFAULT,
                 fetcher=fetch, wayback: tuple[str, str] | None = None,
                 retrieved_by: str = "research-mode", on_progress=None) -> list[Deposit]:
    """Deposit every entry, continuing past individual failures so one bad URL can't lose the
    rest of the list. Idempotent: re-pulling overwrites same-named deposits. `wayback` credentials,
    when given, archive each source to the Wayback Machine (#201). `retrieved_by` records the
    acquisition path (`research-mode` vs `fetch`) in each sidecar. `on_progress(index, total, url)`,
    when given, is called just before each entry starts — the caller's hook for printing a line per
    source, since a batch otherwise runs silently until the whole thing finishes.

    Every HTML entry in the batch shares one Chromium instance (`capture.browser_session()`) rather
    than each relaunching its own — relaunching per URL was slow and silent, and repeated
    launch/teardown within one run could leave Playwright's driver mid-shutdown when the batch
    ended, printing a spurious asyncio warning after results were already reported."""
    from watchdog.pipeline import capture

    results = []
    with capture.browser_session() as browser_factory:
        for i, e in enumerate(entries, 1):
            if on_progress:
                on_progress(i, len(entries), e["url"])
            try:
                path = deposit_one(vault, e["url"], title=e.get("title", ""),
                                   source_type=e.get("source_type", ""), relevance=e.get("relevance", ""),
                                   max_bytes=max_bytes, fetcher=fetcher, wayback=wayback,
                                   retrieved_by=retrieved_by, browser_factory=browser_factory)
                results.append(Deposit(e["url"], path))
            except ResearchError as ex:
                results.append(Deposit(e["url"], None, str(ex)))
    return results


# ── Durable worklist store (#196) ──────────────────────────────────────────────
# The pending-download list is the one URL-specific piece of state: a queued URL has no file yet,
# so — unlike a pending PDF, which is tracked by its presence in incoming/ — it needs an explicit
# store. It lives under `.watchdog/research/` (durable), not `.watchdog/tmp/` (swept by setup), so a
# crashed session's queued URLs survive. Once downloaded a URL becomes an incoming/ file and is
# tracked like any pending document; once ingested it lands in documents.json `source`. There is no
# separate "done" ledger — done-ness is derived from those artifacts (see `seen_urls`).

QUEUE_REL = Path(".watchdog") / "research" / "queue.tsv"


def queue_path(vault: Path) -> Path:
    return vault / QUEUE_REL


def read_queue_text(vault: Path) -> str | None:
    """Return the worklist text, or None when no worklist exists."""
    path = queue_path(vault)
    return path.read_text(encoding="utf-8") if path.exists() else None


def pending_count(vault: Path) -> int:
    """Count queued URLs not yet tried, the ones the Overview offers to download. A URL whose
    download failed stays queued for a retry but is not counted (D346): Web research lists it."""
    text = read_queue_text(vault)
    if not text:
        return 0
    failed = read_failures(vault)
    return sum(1 for e in parse_worklist(text) if e["url"] not in failed)


def serialize_worklist(entries: list[dict]) -> str:
    """Inverse of `parse_worklist`: render entries back to TSV, trimming trailing empty columns."""
    lines = []
    for e in entries:
        cols = [e.get("url", ""), e.get("title", ""), e.get("source_type", ""), e.get("relevance", "")]
        while len(cols) > 1 and not cols[-1]:
            cols.pop()
        lines.append("\t".join(cols))
    return "\n".join(lines) + "\n" if lines else ""


@contextmanager
def _worklist_lock(vault: Path):
    """Held around every read-then-write of the worklist: two research sessions, a download and
    the reporter's own Remove can all change it at once (D460)."""
    from watchdog.pipeline.write_vault import _registry_lock
    reg = vault / ".watchdog" / "registry"
    reg.mkdir(parents=True, exist_ok=True)
    with _registry_lock(reg, ".research-lock"):
        yield


def _write_worklist(vault: Path, entries: list[dict]) -> None:
    """Replace the worklist whole; delete it when empty. Call it holding the lock."""
    from watchdog.pipeline.page_notes import _write_atomic
    path = queue_path(vault)
    if entries:
        _write_atomic(path, serialize_worklist(entries))
    else:
        path.unlink(missing_ok=True)


def queue_sources(vault: Path, sources: list[dict], *, again: bool = False) -> dict:
    """Add a research session's sources to the end of the worklist, leaving every row already
    there. A URL already waiting is skipped, as is one already captured unless `again` (the
    reporter asked to check it for updates). Returns `{added, already_queued, already_captured,
    refused: [{url, error}], waiting}`. The host is checked when the source is downloaded."""
    captured = set() if again else seen_urls(vault)
    out: dict = {"added": [], "already_queued": [], "already_captured": [], "refused": []}
    with _worklist_lock(vault):
        entries = parse_worklist(read_queue_text(vault) or "")
        waiting = {e["url"] for e in entries}
        for src in sources:
            # A tab or line break inside a value would split it into another column or row.
            row = {k: " ".join(str(src.get(k) or "").split())
                   for k in ("url", "title", "source_type", "relevance")}
            url = row["url"]
            try:
                parts = urlsplit(url)
                ok = parts.scheme.lower() in _ALLOWED_SCHEMES and bool(parts.hostname) and " " not in url
            except ValueError:
                ok = False
            if not ok:
                out["refused"].append({"url": url, "error": "not a full http:// or https:// address"})
            elif url in waiting:
                out["already_queued"].append(url)
            elif url in captured:
                out["already_captured"].append(url)
            else:
                entries.append(row)
                waiting.add(url)
                out["added"].append(url)
        if out["added"]:
            _write_worklist(vault, entries)
    out["waiting"] = len(entries)
    return out


def remove_queued(vault: Path, urls) -> int:
    """Take URLs off the worklist, leaving every other row, including any added since the caller
    last read it. Returns how many were removed."""
    drop = set(urls)
    with _worklist_lock(vault):
        entries = parse_worklist(read_queue_text(vault) or "")
        keep = [e for e in entries if e["url"] not in drop]
        if len(keep) < len(entries):
            _write_worklist(vault, keep)
    return len(entries) - len(keep)


# Why a queued URL failed to download, kept beside the queue (D346): `{url: {"error", "attempts",
# "last"}}`. The queue itself stays a plain TSV; this only lets Web research
# tell a source never tried from one that failed, so a failure isn't shown as "queued" forever.
FAILURES_REL = Path(".watchdog") / "research" / "failed.json"


def read_failures(vault: Path) -> dict:
    from watchdog.pipeline.json_io import _read_json_or
    data = _read_json_or(vault / FAILURES_REL, {})
    return data if isinstance(data, dict) else {}


def record_attempts(vault: Path, results: list) -> None:
    """After a download pass: count each failure against its URL, and forget URLs that downloaded
    or are no longer queued."""
    import datetime
    queued = {e["url"] for e in parse_worklist(read_queue_text(vault) or "")}
    data = {u: v for u, v in read_failures(vault).items() if u in queued}
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for r in results:
        if r.path:
            data.pop(r.url, None)
        elif r.url in queued:
            prev = data.get(r.url) or {}
            data[r.url] = {"error": r.error or "", "attempts": int(prev.get("attempts") or 0) + 1, "last": now}
    path = vault / FAILURES_REL
    if data:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
        tmp.replace(path)
    else:
        path.unlink(missing_ok=True)


def dismiss(vault: Path, urls: list[str]) -> int:
    """Take URLs off the queue (the reporter gave up on them) and forget their failures."""
    removed = remove_queued(vault, urls)
    record_attempts(vault, [])
    return removed


def seen_urls(vault: Path) -> set[str]:
    """URLs already captured — so research can skip re-fetching them. Derived, not stored: the
    union of every ingested document's `source` (documents.json), every in-flight
    `incoming/**.yml` sidecar `source` (fetched, not yet chewed), and every chewed-but-not-yet-
    ingested queue entry's embedded sidecar `source`. The last of those exists because chew
    deletes the `.yml` once it's filtered into the queue JSON (D121) — there is no file left in
    `incoming/` for that state, only the queue's own copy. Mirrors how chew dedups against the
    registry."""
    urls: set[str] = set()

    docs_file = vault / ".watchdog" / "registry" / "documents.json"
    if docs_file.exists():
        try:
            for entry in _read_json(docs_file).values():
                src = entry.get("source") if isinstance(entry, dict) else None
                if src:
                    urls.add(str(src))
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

    incoming = incoming_dir(vault)
    if incoming.is_dir():
        for sidecar_path in incoming.rglob("*.yml"):
            try:
                data = yaml.safe_load(sidecar_path.read_text(encoding="utf-8"))
            except (OSError, yaml.YAMLError):
                continue
            if isinstance(data, dict) and data.get("source"):
                urls.add(str(data["source"]))

    queue_dir = vault / ".watchdog" / "queue"
    if queue_dir.is_dir():
        for queue_file in queue_dir.glob("*.json"):
            try:
                entry = _read_json(queue_file)
            except (OSError, json.JSONDecodeError):
                continue
            src = sidecar.provenance(entry.get("sidecar")).get("source")
            if src:
                urls.add(str(src))

    return urls
