"""What a conversation may do on the web, and when it asks (D508).

The reporter says yes once per conversation, and Claude may then search and open what it finds.
An address nobody but Claude has written is different: whatever is in it is sent to that site. So
an address is opened without asking only when it came from a search result, from the reporter's own
message or from a page already fetched; any other asks once for its site."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit

SEARCH = "WebSearch"
FETCH = ("WebFetch", "mcp__watchdog__fetch_data")
TOOLS = (SEARCH, *FETCH)
WEB_KEY = "web"

_URL = re.compile(r"https?://[^\s\"'<>\\|`{}\[\]]+", re.IGNORECASE)
_TOKEN = re.compile(r"[^\W_]{4,}")


def normal(url: str) -> str:
    """An address as it is compared: http and https alike, no fragment, no trailing slash."""
    try:
        parts = urlsplit(url.strip())
        host = parts.netloc.lower()
    except ValueError:
        return url.strip()
    return f"{host}{parts.path.rstrip('/')}" + (f"?{parts.query}" if parts.query else "")


def address(tool_input: dict) -> str:
    """The whole address a fetch asks for, `fetch_data`'s parameters included."""
    inp = tool_input if isinstance(tool_input, dict) else {}
    url, params = str(inp.get("url") or ""), inp.get("params")
    if isinstance(params, dict) and params:
        url += ("&" if "?" in url else "?") + urlencode({k: str(v) for k, v in params.items()})
    return url


def host(url: str) -> str:
    try:
        return (urlsplit(url.strip()).hostname or "?").lower()
    except ValueError:
        return "?"


def urls(text: str) -> set[str]:
    """The addresses written in `text`, without the punctuation of the sentence around them."""
    out = set()
    for m in _URL.findall(text or ""):
        url = m.rstrip(".,;:!?*")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1].rstrip(".,;:!?*")
        out.add(url)
    return out


def _strings(value) -> list[str]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [str(value)] if value is not None else []


def found(tool: str, tool_input: dict, result: str) -> set[str]:
    """The addresses a web tool's result brought back, in `normal` form. One that Claude wrote into
    the request itself is not a find: a search repeats its query in the result, and a fetched page's
    summary can repeat what it was asked."""
    asked = "\n".join(_strings(tool_input))
    known = address(tool_input) if tool in FETCH else ""
    # The words of the request that are not part of the address already allowed.
    own = {t.casefold() for t in _TOKEN.findall(asked.replace(str((tool_input or {}).get("url") or "\0"), " "))}
    out = set()
    for url in urls(result):
        if url in asked and normal(url) != normal(known):
            continue
        if tool in FETCH:
            query = urlsplit(url).query
            values = {t.casefold() for _k, v in parse_qsl(query) for t in _TOKEN.findall(v)}
            if values & own:
                continue
        out.add(normal(url))
    return out
