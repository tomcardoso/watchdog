"""Whether a provider accepts an API key, asked when the key is saved.

One read-only request that no provider charges for: the list of models, or for OpenRouter, whose
model list needs no key, the key's own details. A key the provider refuses is not saved. When the
question can't be answered (no connection, a proxy, a provider fault, a server Watchdog has no
address for), the key is saved and the reader is told it was not checked.
"""

from __future__ import annotations

import ssl

TIMEOUT_S = 10

NAMES = {"anthropic": "Anthropic", "openai": "OpenAI", "deepseek": "DeepSeek", "gemini": "Google",
         "openrouter": "OpenRouter", "local": "the server"}


def _request(provider: str, key: str) -> tuple[str, dict] | None:
    """The address and headers that test `key`, or None when there is no free way to."""
    from watchdog import auth, model_client

    bearer = {"Authorization": f"Bearer {key}"}
    if provider == "anthropic":
        return "https://api.anthropic.com/v1/models", {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if provider == "openrouter":
        base = auth.get_base_url(provider)
        # Another address may be a gateway without this page; its answer would say nothing.
        if base != auth.PROVIDERS[provider]["default_base_url"]:
            return None
        return f"{base}/key", bearer
    base = model_client._OPENAI_BASE.get(provider)
    return (f"{base.rstrip('/')}/models", bearer) if base else None


def _get(url: str, headers: dict) -> tuple[int, str]:
    import httpx
    import truststore
    # The computer's own certificates, as for every model call: an office proxy's is only there.
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with httpx.Client(timeout=TIMEOUT_S, verify=context) as client:
        r = client.get(url, headers=headers)
        return r.status_code, r.text[:2000]


def check(provider: str, key: str) -> str:
    """"ok", "refused" or "unchecked". Never raises: a key that can't be checked can be saved."""
    try:
        request = _request(provider, key)
        if request is None:
            return "unchecked"
        status, body = _get(*request)
    except Exception:  # noqa: BLE001
        return "unchecked"
    text = body.lower()
    if status == 200:
        return "ok"
    # OpenAI answers 401 for a good key whose owner limited what it may do ("Missing scopes: …").
    if status == 401 and "scope" not in text:
        return "refused"
    # Google answers 400 for a key it doesn't know.
    if provider == "gemini" and status == 400 and "api key" in text:
        return "refused"
    return "unchecked"
