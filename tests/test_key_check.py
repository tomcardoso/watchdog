"""Asking a provider whether a key works, when it is saved (`watchdog.key_check`)."""

import pytest

from watchdog import key_check

check = key_check.check      # the real one; conftest replaces the module's for every test


@pytest.fixture
def answers(monkeypatch):
    seen = []

    def set_answer(status, body=""):
        def get(url, headers):
            seen.append((url, headers))
            if isinstance(status, Exception):
                raise status
            return status, body
        monkeypatch.setattr(key_check, "_get", get)
        return seen
    return set_answer


@pytest.mark.parametrize("provider, url, header", [
    ("anthropic", "https://api.anthropic.com/v1/models", ("x-api-key", "k")),
    ("openai", "https://api.openai.com/v1/models", ("Authorization", "Bearer k")),
    ("deepseek", "https://api.deepseek.com/models", ("Authorization", "Bearer k")),
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/models", ("Authorization", "Bearer k")),
    ("openrouter", "https://openrouter.ai/api/v1/key", ("Authorization", "Bearer k")),
])
def test_each_provider_is_asked_with_a_free_request(answers, wdg_home, provider, url, header):
    seen = answers(200)
    assert check(provider, "k") == "ok"
    assert seen[0][0] == url and seen[0][1][header[0]] == header[1]


def test_what_counts_as_refused(answers, wdg_home):
    answers(401, "invalid x-api-key")
    assert check("anthropic", "k") == "refused"
    answers(400, "Please pass a valid API key")
    assert check("gemini", "k") == "refused"


@pytest.mark.parametrize("status, body", [
    (401, "You have insufficient permissions. Missing scopes: api.model.read"),   # a limited key still works
    (403, "blocked"), (407, ""), (500, ""), (OSError("no network"), ""),
])
def test_anything_else_is_unchecked_not_refused(answers, wdg_home, status, body):
    answers(status, body)
    assert check("openai", "k") == "unchecked"


def test_a_server_with_no_known_page_is_not_asked(answers, wdg_home, monkeypatch):
    from watchdog import auth
    seen = answers(401)
    assert check("local", "k") == "unchecked"
    monkeypatch.setattr(auth, "get_base_url", lambda p: "https://gateway.example/v1")
    assert check("openrouter", "k") == "unchecked"
    assert seen == []


@pytest.fixture
def wdg_home(tmp_path, monkeypatch):
    from watchdog import config
    monkeypatch.setattr(config, "HOME", tmp_path / ".watchdog")
