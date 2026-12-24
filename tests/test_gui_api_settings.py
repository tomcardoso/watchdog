"""`settings.*`, `auth.*`, `skills.*` and `setup.check` handlers."""

import json
import stat
import sys

import pytest

from watchdog import skills_catalog
from watchdog import settings as settings_mod

from tests.gui_support import call, call_error
from tests.keys_support import stored

pytest_plugins = ["tests.gui_support"]   # the rich_vault / wdg_home fixtures


def config(home):
    path = home / "config.json"
    return json.loads(path.read_text()) if path.exists() else {}


def creds(home):
    path = home / "credentials.json"
    return json.loads(path.read_text()) if path.exists() else {}


def write_creds(home, mode, keys=None):
    (home / "credentials.json").write_text(json.dumps({"mode": mode, "keys": stored(**(keys or {}))}))


def is_private(path) -> bool:
    """Only its owner can read it. Windows has no such mode bits; its folders do this instead."""
    return sys.platform == "win32" or stat.S_IMODE(path.stat().st_mode) == 0o600


# ── settings.schema ──────────────────────────────────────────────────────────────

def test_schema_lists_the_plain_settings_then_the_advanced_ones(wdg_home):
    s = call("settings.schema")
    plain, advanced = settings_mod.SECTIONS, settings_mod.ADVANCED_SECTIONS
    assert [(sec["title"], sec.get("advanced", False)) for sec in s["sections"]] == [
        *((t, False) for t, _, _ in plain), *((t, True) for t, _, _ in advanced), ("Step models", False)]
    assert s["sections"][-1]["hidden"] is True
    keys = [k["key"] for sec in s["sections"] for k in sec["keys"]]
    assert sorted(keys) == sorted(set(settings_mod.SETTINGS) - set(settings_mod.UNLISTED)) and len(keys) == len(set(keys))
    assert s["sections"][0]["keys"][0]["key"] == "projects_dir"
    json.dumps(s)


def test_an_unlisted_setting_is_shown_only_while_it_has_its_own_value(wdg_home):
    """D527: a value set before the setting was unlisted still applies, so it stays in sight."""
    def changed():
        return [k["key"] for sec in call("settings.schema")["sections"]
                if sec["title"] == "Changed on this computer" for k in sec["keys"]]
    call("settings.set", key="shingle_size", value="3")          # the default, stored
    assert changed() == []
    call("settings.set", key="shingle_size", value="5")
    assert changed() == ["shingle_size"]
    call("settings.set", key="shingle_size", value="3")
    assert changed() == []


def keyed(schema):
    return {k["key"]: k for sec in schema["sections"] for k in sec["keys"]}


def test_schema_kinds_and_choices(wdg_home):
    k = keyed(call("settings.schema"))
    assert k["auto_approve"]["kind"] == "bool" and k["extract_concurrency"]["kind"] == "int"
    assert k["dup_threshold"]["kind"] == "float" and k["projects_dir"]["kind"] == "path"
    assert k["ocr_engine"]["kind"] == "choice" and k["ocr_engine"]["choices"][0] == "auto"
    assert k["extractor_effort"]["kind"] == "effort"
    assert k["extractor_effort"]["choices"] == ["low", "medium", "high", "xhigh", "max"]
    assert k["extractor_model"]["kind"] == "model" and k["extractor_model"]["choices"] is None
    assert k["finalizer_writing_model"]["kind"] == "model"
    assert k["wayback_secret_key"]["kind"] == "secret"
    assert k["chew_workers"]["kind"] == "text" and k["ocr_languages"]["kind"] == "text"
    assert k["embed_model"]["kind"] == "text"       # a Hugging Face id, not a Watchdog model value
    assert all(v["choices"] is None for key, v in k.items() if v["kind"] not in ("choice", "effort"))


def test_schema_current_default_and_display(wdg_home):
    (wdg_home / "config.json").write_text(json.dumps({
        "extract_concurrency": 7, "extractor_model": "sonnet-5.6", "wayback_secret_key": "hunter2",
        "auto_approve": True}))
    k = keyed(call("settings.schema"))
    assert k["extract_concurrency"]["current"] == 7 and k["extract_concurrency"]["display"] == "7"
    assert k["extract_concurrency"]["default"] == 20 and k["extract_concurrency"]["is_set"] is True
    assert k["extractor_model"]["current"] == "sonnet-5.6" and k["extractor_model"]["default"] == "haiku"
    assert k["dup_threshold"]["current"] is None and k["dup_threshold"]["display"] == "0.85"
    assert k["dup_threshold"]["is_set"] is False
    assert k["auto_approve"]["display"] == "true"
    assert k["classifier_model"]["display"] == "haiku"
    assert k["finalizer_writing_model"]["display"] == "(not set)"


def test_schema_never_returns_a_secret(wdg_home):
    (wdg_home / "config.json").write_text(json.dumps({"wayback_secret_key": "hunter2"}))
    secret = keyed(call("settings.schema"))["wayback_secret_key"]
    assert secret["current"] is None and "hunter2" not in json.dumps(call("settings.schema"))
    assert "set" in secret["display"] and secret["is_set"] is True


def test_schema_has_no_ansi(wdg_home):
    s = call("settings.schema")
    text = json.dumps(s)
    assert "\\u001b" not in text and "\x1b" not in text


def test_schema_help_is_dedented(wdg_home):
    help_text = keyed(call("settings.schema"))["ocr_engine"]["help"]
    assert help_text.startswith("OCR engine used") and "\n  " not in help_text and "tesseract:" in help_text


def test_schema_with_a_corrupt_config(wdg_home):
    (wdg_home / "config.json").write_text("{nope")
    assert call_error("settings.schema")["code"] == "config_corrupt"


# ── settings.set ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key, value, stored, display", [
    ("extract_concurrency", "5", 5, "5"),
    ("garbled_threshold", "0.75", 0.75, "0.75"),
    ("auto_approve", "yes", True, "true"),
    ("telemetry", "off", False, "false"),
    ("ocr_engine", "auto", "auto", "auto"),
    ("chew_workers", "auto", "auto", "auto"),
    ("chew_workers", "4", 4, "4"),
    ("extractor_effort", "high", None, None),
    ("extractor_model", "openai:gpt-5-mini", "openai:gpt-5-mini", "openai:gpt-5-mini"),
    ("ocr_languages", "en-US, fr-FR", ["en-US", "fr-FR"], "en-US, fr-FR"),
])
def test_set_stores_the_coerced_value(wdg_home, key, value, stored, display):
    r = call("settings.set", key=key, value=value)
    if key == "extractor_effort":
        stored, display = "high", "high"
    assert r == {"key": key, "value": stored, "display": display}
    assert config(wdg_home)[key] == stored
    assert is_private(wdg_home / "config.json")


@pytest.mark.parametrize("key, value, message", [
    ("extract_concurrency", "0", "'extract_concurrency' must be >= 1"),
    ("extract_concurrency", "many", "'extract_concurrency' must be a whole number"),
    ("garbled_threshold", "7", "'garbled_threshold' must be <= 1.0"),
    ("garbled_threshold", "nan", "'garbled_threshold' must be a finite number (e.g. 0.85)"),
    ("auto_approve", "maybe", "'auto_approve' must be true or false"),
    ("ocr_engine", "magic", "'ocr_engine' must be one of: auto, apple_vision, tesseract, easyocr, rapidocr"),
    ("chew_workers", "-1", "'chew_workers' must be >= 1"),
])
def test_set_rejects_bad_values_with_the_cli_message(wdg_home, key, value, message):
    err = call_error("settings.set", key=key, value=value)
    assert err["message"] == message and err["code"] == "bad_value"
    assert key not in config(wdg_home)


def test_set_unknown_key(wdg_home):
    assert call_error("settings.set", key="nonsense", value="1")["code"] == "unknown_key"


def test_set_projects_dir_creates_the_folder(wdg_home, tmp_path):
    target = tmp_path / "cases" / "here"
    r = call("settings.set", key="projects_dir", value=str(target))
    assert target.is_dir() and r["value"] == str(target.resolve())
    assert call_error("settings.set", key="projects_dir", value="")["code"] == "bad_value"


def test_projects_dir_default_is_a_folder_reset_can_send(wdg_home, tmp_path, monkeypatch):
    """"Reset to default" sends the shown default; with none it sent "" and was refused."""
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    default = keyed(call("settings.schema"))["projects_dir"]["default"]
    assert default == str(tmp_path / "Investigations")
    r = call("settings.set", key="projects_dir", value=default)
    assert (tmp_path / "Investigations").is_dir() and r["value"] == default


def test_set_empty_clears_a_text_or_model_setting(wdg_home):
    call("settings.set", key="extractor_model", value="sonnet-5.6")
    r = call("settings.set", key="extractor_model", value="")
    assert r["value"] is None and "extractor_model" not in config(wdg_home)
    call("settings.set", key="default_skill", value="general-records")
    assert call("settings.set", key="default_skill", value=None)["value"] is None
    assert "default_skill" not in config(wdg_home)
    assert call_error("settings.set", key="extract_concurrency", value="")["code"] == "bad_value"


def test_set_keeps_other_settings_and_never_echoes_a_secret(wdg_home):
    (wdg_home / "config.json").write_text(json.dumps({"extractor_model": "sonnet-5.6"}))
    r = call("settings.set", key="wayback_secret_key", value="hunter2")
    assert r["value"] is None and "hunter2" not in json.dumps(r) and "set" in r["display"]
    # A secret setting is kept with the keys (D341), not in config.json.
    assert config(wdg_home) == {"extractor_model": "sonnet-5.6"}
    assert creds(wdg_home)["secrets"] == {"wayback_secret_key": "hunter2"}
    assert is_private(wdg_home / "credentials.json")
    assert keyed(call("settings.schema"))["wayback_secret_key"]["is_set"] is True


def test_set_with_a_corrupt_config_refuses_to_overwrite_it(wdg_home):
    (wdg_home / "config.json").write_text("{nope")
    assert call_error("settings.set", key="telemetry", value="off")["code"] == "config_corrupt"
    assert (wdg_home / "config.json").read_text() == "{nope"


# ── settings.models ──────────────────────────────────────────────────────────────

def test_models(wdg_home):
    r = call("settings.models")
    assert r["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    by_value = {m["value"]: m for m in r["models"]}
    sonnet = by_value["sonnet"]
    assert sonnet["provider"] == "anthropic" and sonnet["backend"] is None
    assert sonnet["label"] == "Claude Sonnet 5.6" and sonnet["id"] == "claude-sonnet-5-6"
    assert sonnet["input_per_mtok"] == pytest.approx(2.0) and sonnet["output_per_mtok"] == pytest.approx(10.0)
    assert sonnet["context_window"] and sonnet["efforts"] == [e for e in r["efforts"] if e in sonnet["efforts"]]
    assert by_value["haiku"]["efforts"] == r["efforts"]
    assert "sonnet-5.6" not in by_value   # the first alias is what a setting stores (D310)
    assert by_value["gemini:gemini-helium"]["efforts"] == ["low", "medium", "high", "xhigh"]
    non_claude = [m for m in r["models"] if m["provider"] != "anthropic"]
    assert non_claude and all(m["value"] == f"{m['provider']}:{m['id']}" and m["backend"] == m["provider"]
                              for m in non_claude)
    assert len({m["value"] for m in r["models"]}) == len(r["models"])
    assert all(isinstance(m["notes"], (str, type(None))) for m in r["models"])


# ── auth.status ──────────────────────────────────────────────────────────────────

def test_status_unconfigured(wdg_home):
    s = call("auth.status")
    assert s["claude"]["mode"] is None and s["claude"]["logged_in"] is False
    assert "isn't set up" in s["claude"]["reason"]
    assert [x["stage"] for x in s["stages"]] == ["classifier", "extractor", "housekeeping", "writing"]
    assert s["stages"][1] == {"stage": "extractor", "config_key": "extractor_model", "value": "haiku",
                              "set": False, "provider": "anthropic", "ready": False, "paid_with": None,
                              "billing": None}
    assert s["stages"][2]["config_key"] == "finalizer_housekeeping_model" and s["stages"][2]["value"] == "haiku"
    assert s["keys"] == []
    assert s["base_urls"] == [{"provider": "openrouter", "url": "https://openrouter.ai/api/v1"}]   # its default
    assert {p["provider"] for p in s["providers"]} == {"anthropic", "openai", "deepseek", "gemini",
                                                      "local", "openrouter"}


def test_status_subscription(wdg_home):
    write_creds(wdg_home, "subscription")
    s = call("auth.status")
    assert s["claude"] == {"mode": "subscription", "logged_in": True, "reason": None,
                           "session_mode": "subscription", "session_mode_own": False, "signed_in": True,
                           "session_reason": None, "env_key_set": False,
                           "key_masked": None, "key_source": None, "key_label": None,
                           "session_key_id": None}
    assert all(x["ready"] and x["billing"] == "subscription" for x in s["stages"])


def test_status_subscription_still_reports_a_stored_anthropic_key(wdg_home):
    """Switching a toggle to API key uses the key under Provider keys rather than asking again."""
    write_creds(wdg_home, "subscription", {"anthropic": "sk-ant-abcdefghijklmnop"})
    c = call("auth.status")["claude"]
    assert c["mode"] == "subscription" and c["reason"] is None
    assert c["key_masked"] == "sk-ant-abc…mnop" and c["key_source"] == "stored"


def test_status_subscription_without_a_login_or_with_an_env_key(wdg_home, monkeypatch):
    write_creds(wdg_home, "subscription")
    monkeypatch.setattr("watchdog.auth.claude_code_logged_in", lambda: False)
    c = call("auth.status")["claude"]
    assert c["logged_in"] is False and "not signed in" in c["reason"]
    monkeypatch.setattr("watchdog.auth.claude_code_logged_in", lambda: True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-envenvenvenv1234")
    c = call("auth.status")["claude"]
    assert c["env_key_set"] is True and "ANTHROPIC_API_KEY" in c["reason"] and "billed" in c["reason"]


def test_status_a_console_account_sign_in_is_not_signed_in_to_the_subscription(wdg_home, monkeypatch):
    """A Console account's sign-in leaves a login on the computer but bills the Console account
    (#872, D407): Settings says so and keeps the sign-in offered."""
    from watchdog import auth
    write_creds(wdg_home, "subscription")
    monkeypatch.setattr("watchdog.auth.claude_code_logged_in", lambda: True)
    monkeypatch.setattr(auth, "_run_auth_status", lambda: {"loggedIn": True, "authMethod": "oauth_token"})
    c = call("auth.status")["claude"]
    assert c["signed_in"] is False and c["logged_in"] is False and "Console account" in c["reason"]


def test_status_subscription_names_any_variable_that_bypasses_the_login(wdg_home, monkeypatch):
    """A bearer token, another endpoint or a cloud provider is reported by Claude Code like the
    login itself, so Settings names it before a run can start (#872)."""
    write_creds(wdg_home, "subscription")
    monkeypatch.setattr("watchdog.auth.claude_code_logged_in", lambda: True)
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "0")
    assert call("auth.status")["claude"]["reason"] is None
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    assert "CLAUDE_CODE_USE_BEDROCK" in call("auth.status")["claude"]["reason"]
    monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "token")
    c = call("auth.status")["claude"]
    assert "ANTHROPIC_AUTH_TOKEN" in c["reason"] and c["env_key_set"] is False


def test_status_api_key_mode_masks_and_never_returns_a_key(wdg_home):
    write_creds(wdg_home, "api-key", {"anthropic": "sk-ant-abcdefghijklmnop", "openai": "sk-openai-secret-123456"})
    s = call("auth.status")
    assert s["claude"]["mode"] == "api-key" and s["claude"]["logged_in"] is True
    assert s["claude"]["key_masked"] == "sk-ant-abc…mnop" and s["claude"]["key_source"] == "stored"
    assert s["stages"][0]["billing"] == "api-key"
    assert {k["provider"]: k for k in s["keys"]} == {
        "anthropic": {"provider": "anthropic", "masked": "sk-ant-abc…mnop", "in_use": "in use",
                      "detail": "in use", "source": "stored"},
        "openai": {"provider": "openai", "masked": "sk-openai-…3456", "in_use": "unused",
                   "detail": "unused", "source": "stored"}}
    text = json.dumps(s)
    assert "abcdefghijklmnop" not in text and "secret-123456" not in text


def test_status_inactive_anthropic_key_and_routed_providers(wdg_home, monkeypatch):
    write_creds(wdg_home, "subscription", {"anthropic": "sk-ant-abcdefghijklmnop"})
    (wdg_home / "config.json").write_text(json.dumps({"extractor_model": "openai:gpt-5-mini",
                                                      "local_base_url": "http://localhost:11434/v1"}))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env-1234567890")
    s = call("auth.status")
    keys = {k["provider"]: k for k in s["keys"]}
    assert keys["anthropic"]["in_use"] == "inactive" and keys["anthropic"]["detail"] == "inactive — subscription mode"
    assert keys["openai"]["in_use"] == "in use" and keys["openai"]["source"] == "env"
    ext = s["stages"][1]
    assert ext["provider"] == "openai" and ext["ready"] is True and ext["billing"] is None
    assert {"provider": "local", "url": "http://localhost:11434/v1"} in s["base_urls"]
    providers = {p["provider"]: p for p in s["providers"]}
    assert providers["local"]["base_url"] == "http://localhost:11434/v1" and providers["local"]["requires_key"] is False
    assert providers["local"]["ready"] is True and providers["openrouter"]["ready"] is False


# ── auth mutations ───────────────────────────────────────────────────────────────

def test_session_mode_splits_ask_claude_from_processing(wdg_home):
    """An API key for the documents, the subscription for Ask Claude (D318)."""
    write_creds(wdg_home, "api-key", {"anthropic": "sk-ant-abcdefghijklmnop"})
    r = call("auth.setSessionMode", mode="subscription")
    c = r["claude"]
    assert c["mode"] == "api-key" and c["session_mode"] == "subscription" and c["session_mode_own"] is True
    assert c["logged_in"] is True and c["signed_in"] is True and c["reason"] is None and c["session_reason"] is None
    assert creds(wdg_home)["session_mode"] == "subscription"
    assert all(x["billing"] == "api-key" for x in r["stages"])     # processing is unchanged
    # Following processing again removes the setting.
    r = call("auth.setSessionMode", mode=None)
    assert r["claude"]["session_mode"] == "api-key" and r["claude"]["session_mode_own"] is False
    assert "session_mode" not in creds(wdg_home)


def test_session_mode_reports_what_stops_ask_claude(wdg_home, monkeypatch):
    write_creds(wdg_home, "api-key", {"anthropic": "sk-ant-abcdefghijklmnop"})
    monkeypatch.setattr("watchdog.auth.claude_code_logged_in", lambda: False)
    c = call("auth.setSessionMode", mode="subscription")["claude"]
    assert c["reason"] is None and "not signed in" in c["session_reason"]
    write_creds(wdg_home, "subscription")
    c = call("auth.setSessionMode", mode="api-key")["claude"]
    assert "no key is stored" in c["session_reason"]


def test_session_mode_on_its_own_key_keeps_the_anthropic_key_active(wdg_home):
    write_creds(wdg_home, "subscription", {"anthropic": "sk-ant-abcdefghijklmnop"})
    s = call("auth.setSessionMode", mode="api-key")
    assert {k["provider"]: k for k in s["keys"]}["anthropic"]["detail"] != "inactive — subscription mode"
    assert s["claude"]["key_masked"] == "sk-ant-abc…mnop" and s["claude"]["session_reason"] is None


def test_session_mode_rejects_an_unknown_mode(wdg_home):
    assert call_error("auth.setSessionMode", mode="cheap")["code"] == "bad_params"


def test_set_anthropic_mode_subscription_tunes_concurrency(wdg_home):
    r = call("auth.setAnthropicMode", mode="subscription")
    assert r["claude"]["mode"] == "subscription" and r["warning"] is None
    assert creds(wdg_home)["mode"] == "subscription" and is_private(wdg_home / "credentials.json")
    assert config(wdg_home)["extract_concurrency"] == 3
    # A value the user chose is left alone.
    (wdg_home / "config.json").write_text(json.dumps({"extract_concurrency": 9}))
    call("auth.setAnthropicMode", mode="subscription")
    assert config(wdg_home)["extract_concurrency"] == 9


def test_set_anthropic_mode_subscription_skips_the_tune_when_extraction_is_elsewhere(wdg_home):
    """Only extraction on Claude shares one session's rate limit (#493)."""
    (wdg_home / "config.json").write_text(json.dumps({"extractor_model": "deepseek:deepseek-flash"}))
    call("auth.setAnthropicMode", mode="subscription")
    assert "extract_concurrency" not in config(wdg_home)


def test_set_anthropic_mode_api_key_leaves_a_chosen_concurrency(wdg_home):
    (wdg_home / "config.json").write_text(json.dumps({"extract_concurrency": 9}))
    call("auth.setAnthropicMode", mode="api-key", key="sk-ant-abcdefghijklmnop")
    assert config(wdg_home)["extract_concurrency"] == 9


def test_set_anthropic_mode_api_key_stores_the_key_and_restores_concurrency(wdg_home):
    call("auth.setAnthropicMode", mode="subscription")
    r = call("auth.setAnthropicMode", mode="api-key", key="  sk-ant-abcdefghijklmnop ")
    assert r["claude"]["mode"] == "api-key" and r["claude"]["key_masked"] == "sk-ant-abc…mnop"
    assert creds(wdg_home) == {"mode": "api-key", "keys": stored(anthropic="sk-ant-abcdefghijklmnop")}
    assert "extract_concurrency" not in config(wdg_home)
    assert "abcdefghijklmnop" not in json.dumps(r)


def test_set_anthropic_mode_without_a_key_reports_it(wdg_home):
    r = call("auth.setAnthropicMode", mode="api-key")
    assert r["claude"]["mode"] == "api-key" and r["claude"]["logged_in"] is False
    assert "no key" in r["claude"]["reason"]


def test_a_key_the_provider_refuses_is_not_saved(wdg_home, monkeypatch):
    from watchdog import key_check
    call("auth.setAnthropicMode", mode="subscription")
    call("auth.setKey", provider="openai", key="sk-good-1234567890")
    before = creds(wdg_home)
    monkeypatch.setattr(key_check, "check", lambda provider, key: "refused")
    for method, params in (("auth.setAnthropicMode", {"mode": "api-key"}), ("auth.setKey", {"provider": "openai"}),
                           ("auth.addKey", {"provider": "openai", "label": "Work"})):
        err = call_error(method, key="sk-wrong-1234567890", **params)
        assert err["code"] == "key_refused" and "did not accept this key" in err["message"]
        assert "wrong" not in err["message"]
    assert creds(wdg_home) == before


def test_a_key_that_cannot_be_checked_is_saved_with_a_note(wdg_home, monkeypatch):
    from watchdog import key_check
    monkeypatch.setattr(key_check, "check", lambda provider, key: "unchecked")
    r = call("auth.setKey", provider="openai", key="sk-good-1234567890")
    assert "could not confirm with OpenAI" in r["warning"] and "sk-" not in r["warning"]
    assert call("auth.setKey", provider="local", key="anything")["warning"] is None


def test_set_anthropic_mode_warns_on_an_odd_unchecked_key_but_stores_it(wdg_home, monkeypatch):
    from watchdog import key_check
    monkeypatch.setattr(key_check, "check", lambda provider, key: "unchecked")
    r = call("auth.setAnthropicMode", mode="api-key", key="not-an-anthropic-key")
    assert "sk-ant-" in r["warning"] and creds(wdg_home)["keys"]["anthropic"]["items"][0]["key"] == "not-an-anthropic-key"


def test_set_anthropic_mode_validation(wdg_home):
    assert call_error("auth.setAnthropicMode", mode="free")["code"] == "bad_params"
    assert not (wdg_home / "credentials.json").exists()


def test_set_key_and_delete_key(wdg_home):
    r = call("auth.setKey", provider="openai", key=" sk-openai-abcdef123456 ")
    assert {k["provider"]: k["masked"] for k in r["keys"]} == {"openai": "sk-openai-…3456"}
    assert creds(wdg_home)["keys"] == stored(openai="sk-openai-abcdef123456")
    assert is_private(wdg_home / "credentials.json")
    assert r["warning"] is None
    assert call("auth.setKey", provider="openai", key="odd")["warning"] is None    # the provider took it
    assert call("auth.setKey", provider="gemini", key="any-format-works")["warning"] is None
    r = call("auth.deleteKey", provider="openai")
    assert [k["provider"] for k in r["keys"]] == ["gemini"] and "openai" not in creds(wdg_home)["keys"]
    call("auth.deleteKey", provider="openai")          # deleting what isn't there is a no-op
    assert [k["provider"] for k in call("auth.status")["keys"]] == ["gemini"]


def test_set_key_does_not_touch_the_mode(wdg_home):
    write_creds(wdg_home, "subscription")
    call("auth.setKey", provider="deepseek", key="sk-deepseek-1234567890")
    assert creds(wdg_home)["mode"] == "subscription"


def test_key_validation(wdg_home):
    assert call_error("auth.setKey", provider="skynet", key="x")["code"] == "bad_params"
    assert call_error("auth.setKey", provider="openai", key="   ")["code"] == "bad_params"
    assert call_error("auth.deleteKey", provider="skynet")["code"] == "bad_params"
    assert not (wdg_home / "credentials.json").exists()


def test_set_base_url(wdg_home):
    r = call("auth.setBaseUrl", provider="local", url="http://localhost:11434/v1/")
    assert config(wdg_home)["local_base_url"] == "http://localhost:11434/v1"
    assert {"provider": "local", "url": "http://localhost:11434/v1"} in r["base_urls"]
    assert {p["provider"]: p["ready"] for p in r["providers"]}["local"] is True
    r = call("auth.setBaseUrl", provider="local", url="")
    assert "local_base_url" not in config(wdg_home)
    assert [b["provider"] for b in r["base_urls"]] == ["openrouter"]
    assert is_private(wdg_home / "config.json")


def test_set_base_url_keeps_other_settings_and_validates(wdg_home):
    (wdg_home / "config.json").write_text(json.dumps({"extractor_model": "sonnet-5.6"}))
    call("auth.setBaseUrl", provider="openrouter", url="https://openrouter.example/api/v1")
    assert config(wdg_home) == {"extractor_model": "sonnet-5.6",
                                "openrouter_base_url": "https://openrouter.example/api/v1"}
    for bad in ("not a url", "ftp://host/x", "localhost:11434"):
        assert call_error("auth.setBaseUrl", provider="local", url=bad)["code"] == "bad_params"
    assert call_error("auth.setBaseUrl", provider="openai", url="https://x")["code"] == "bad_params"
    assert call_error("auth.setBaseUrl", provider="skynet", url="https://x")["code"] == "bad_params"


def test_auth_status_after_a_corrupt_credentials_file(wdg_home):
    (wdg_home / "credentials.json").write_text("{nope")
    err = call_error("auth.status")
    assert "corrupt" in err["message"] and not err["message"].startswith("Error")


# ── skills ───────────────────────────────────────────────────────────────────────

def test_skills_list_package_and_user(wdg_home):
    user_dir = skills_catalog.USER_SKILLS_DIR
    user_dir.mkdir(parents=True)
    (user_dir / "my-skill.md").write_text("---\ndescription: My own records\n---\n# Mine\n")
    (user_dir / "general-records.md").write_text("# Override\n\nAn override of the bundled skill.\n")
    r = call("skills.list")
    assert r["user_dir"] == str(user_dir)
    by_name = {s["name"]: s for s in r["skills"]}
    assert by_name["my-skill"] == {"name": "my-skill", "description": "My own records", "source": "user"}
    assert by_name["general-records"]["source"] == "user"          # a user skill overrides the bundled one
    assert by_name["general-records"]["description"] == "An override of the bundled skill"
    package = [s for s in r["skills"] if s["source"] == "package"]
    assert package and all(s["description"] for s in package)
    assert "_template" not in by_name
    assert [s["name"] for s in r["skills"]] == sorted(by_name)


def test_skills_read(wdg_home):
    r = call("skills.read", name="general-records")
    assert r["name"] == "general-records" and len(r["text"]) > 100
    assert call("skills.read", name="general-records.md")["name"] == "general-records"
    for bad in ("nope", "../../etc/passwd", "", "_template"):
        assert call_error("skills.read", name=bad)["code"] == "not_found"


# ── setup.check ──────────────────────────────────────────────────────────────────

def test_setup_check(wdg_home, monkeypatch, tmp_path):
    from watchdog.gui.api import settings as api
    from watchdog.pipeline import capture
    present = {"qpdf"}
    monkeypatch.setattr("shutil.which", lambda b: f"/usr/bin/{b}" if b in present else None)
    monkeypatch.setattr(capture, "render_available", lambda: True)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    r = call("setup.check")
    assert [d["label"] for d in r["deps"]] == [label for _b, label in api._HELPERS]
    qpdf = r["deps"][0]
    assert qpdf == {"label": "qpdf", "ok": True, "hint": None, "required": False}
    gs = r["deps"][1]
    assert gs["ok"] is False and gs["hint"] is None      # Settings explains each helper itself
    assert r["playwright"] is True and r["gliner_model"] is False
    assert r["config_exists"] is False and r["projects_dir"] is None


def test_setup_check_reads_config_and_the_model_cache(wdg_home, monkeypatch, tmp_path):
    (wdg_home / "config.json").write_text(json.dumps({"projects_dir": "/cases"}))
    hub = tmp_path / "hf" / "hub" / "models--urchade--gliner_multi-v2.1"
    hub.mkdir(parents=True)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    from watchdog.pipeline import capture
    monkeypatch.setattr(capture, "render_available", lambda: (_ for _ in ()).throw(RuntimeError("no browser")))
    r = call("setup.check")
    assert r["config_exists"] is True and r["projects_dir"] == "/cases"
    assert r["gliner_model"] is True and r["playwright"] is False      # a failing probe reads as absent


# ── labelled keys and the investigation's choice (#690, D290) ────────────────────

def test_add_rename_default_and_delete_labelled_keys(wdg_home):
    write_creds(wdg_home, "api-key", {"openai": "sk-personal-1234567890"})
    r = call("auth.addKey", provider="openai", label="Globe", key="sk-globe-1234567890")
    gid = r["id"]
    rows = r["key_sets"]["openai"]
    assert [(k["label"], k["default"]) for k in rows] == [("Default", True), ("Globe", False)]
    assert all("1234567890" not in k["masked"] for k in rows)
    assert "sk-globe-1234567890" not in json.dumps(r)
    r = call("auth.renameKey", provider="openai", id="default", label="Personal")
    assert [k["label"] for k in r["key_sets"]["openai"]] == ["Personal", "Globe"]
    r = call("auth.setDefaultKey", provider="openai", id=gid)
    assert [k["label"] for k in r["key_sets"]["openai"] if k["default"]] == ["Globe"]
    r = call("auth.setKey", provider="openai", id=gid, key="sk-globe-new-0987654321")
    assert creds(wdg_home)["keys"]["openai"]["items"][1]["key"] == "sk-globe-new-0987654321"
    r = call("auth.deleteKey", provider="openai", id=gid)
    assert [k["label"] for k in r["key_sets"]["openai"]] == ["Personal"]
    assert is_private(wdg_home / "credentials.json")


def test_labelled_key_errors_are_plain(wdg_home):
    write_creds(wdg_home, "api-key", {"openai": "sk-personal-1234567890"})
    assert call_error("auth.addKey", provider="openai", label="default", key="sk-x-1234567890")["code"] == "bad_params"
    assert call_error("auth.renameKey", provider="openai", id="nope", label="X")["code"] == "bad_params"
    assert call_error("auth.addKey", provider="openai", label="Work", key=" ")["code"] == "bad_params"


def test_investigation_choice_and_delete_warning(wdg_home, rich_vault):
    from tests.gui_support import register
    register(wdg_home, rich_vault)
    write_creds(wdg_home, "api-key", {"anthropic": "sk-ant-personal-1234567890"})
    gid = call("auth.addKey", provider="anthropic", label="Globe", key="sk-ant-globe-1234567890")["id"]
    k = call("auth.investigationKeys", vault=str(rich_vault))
    anth = next(p for p in k["providers"] if p["provider"] == "anthropic")
    assert anth["chosen"] is None and anth["resolved_label"] == "Default" and anth["used"]
    k = call("auth.chooseKey", vault=str(rich_vault), provider="anthropic", id=gid)
    anth = next(p for p in k["providers"] if p["provider"] == "anthropic")
    assert anth["chosen"] == {"id": gid, "label": "Globe"} and anth["source"] == "chosen"
    settings = (rich_vault / ".watchdog" / "settings.json").read_text()
    assert "sk-ant" not in settings
    users = next(x for x in call("auth.status")["key_sets"]["anthropic"] if x["id"] == gid)["users"]
    assert users == ["Rich Case"]
    pf = call("ingest.preflight", vault=str(rich_vault))
    assert pf["billing"][0]["label"] == "Globe" and pf["billing"][0]["missing"] is False
    call("auth.deleteKey", provider="anthropic", id=gid)
    pf = call("ingest.preflight", vault=str(rich_vault))
    assert pf["billing"][0]["missing"] is True and "Globe" in pf["billing"][0]["message"]
    k = call("auth.chooseKey", vault=str(rich_vault), provider="anthropic", id=None)
    assert not (rich_vault / ".watchdog" / "settings.json").read_text().count("anthropic\": {")


def test_first_key_moves_unset_steps_off_a_provider_that_cant_run(wdg_home):
    """D347: with no Claude set up, adding an OpenAI key points every step still on its default
    at OpenAI's recommended model; a step the reporter chose is left alone, and once Claude can
    run nothing moves."""
    (wdg_home / "config.json").write_text(json.dumps({"extractor_model": "gemini:gemini-helium"}))
    r = call("auth.setKey", provider="openai", key="sk-proj-abcdefghijklmnop")
    assert sorted(r["adopted"]) == ["classifier_model", "finalizer_model"]
    cfg = config(wdg_home)
    assert cfg["classifier_model"] == cfg["finalizer_model"] == "openai:gpt-6-luna"
    assert cfg["extractor_model"] == "gemini:gemini-helium"
    paid = {x["stage"]: x["paid_with"] for x in r["stages"]}
    assert paid["classifier"] == "Default" and paid["extractor"] is None
    (wdg_home / "config.json").write_text("{}")
    write_creds(wdg_home, "subscription", {"openai": "sk-proj-abcdefghijklmnop"})
    assert call("auth.addKey", provider="openai", label="Work", key="sk-proj-zyxwvutsrqponmlk")["adopted"] == []


def test_first_anthropic_key_sets_claude_to_api_key_only_when_unchosen(wdg_home):
    """D347: the first Anthropic key, before any choice of how Claude bills, makes Claude bill it;
    a subscription the reporter chose stays."""
    assert call("auth.status")["claude"]["mode"] is None
    r = call("auth.setKey", provider="anthropic", key="sk-ant-api03-abcdefghijklmnop")
    assert r["claude"]["mode"] == "api-key"
    write_creds(wdg_home, "subscription", {})
    r = call("auth.addKey", provider="anthropic", label="Globe", key="sk-ant-api03-zyxwvutsrqponmlk")
    assert r["claude"]["mode"] == "subscription"


def test_ask_claude_can_pay_with_its_own_anthropic_key(wdg_home):
    """D348: Ask Claude and Research can bill a stored Anthropic key other than the default, which
    the steps keep using; deleting that key sends them back to the default."""
    from watchdog import auth
    call("auth.setKey", provider="anthropic", key="sk-ant-api03-defaultdefault1111")
    pid = call("auth.addKey", provider="anthropic", label="Personal", key="sk-ant-api03-personalperso2222")["id"]
    r = call("auth.setSessionMode", mode="api-key", id=pid)
    assert r["claude"]["session_key_id"] == pid
    assert auth.resolve_auth("anthropic", session=True)["key"] == "sk-ant-api03-personalperso2222"
    assert auth.resolve_auth("anthropic")["key"] == "sk-ant-api03-defaultdefault1111"
    assert "No stored Anthropic key" in call_error("auth.setSessionMode", mode="api-key", id="k-nope")["message"]
    call("auth.deleteKey", provider="anthropic", id=pid)
    assert auth.resolve_auth("anthropic", session=True)["key"] == "sk-ant-api03-defaultdefault1111"


def test_a_keys_spending_limit_counts_what_it_paid_and_stops(wdg_home):
    """D347: a limit on one stored key counts what that key paid since the limit was set, in any
    investigation, and says so once reached; deleting the key drops its limit."""
    from watchdog import key_spend
    write_creds(wdg_home, "api-key", {"openai": "sk-proj-abcdefghijklmnop"})
    kid = creds(wdg_home)["keys"]["openai"]["items"][0]["id"]
    r = call("auth.setKeyLimit", provider="openai", id=kid, usd="$5")
    lim = r["key_sets"]["openai"][0]["limit"]
    assert lim["usd"] == 5.0 and lim["spent"] == 0 and lim["reached"] is False
    key_spend.record("openai", "Default", 3.0, auth_mode="api-key")
    key_spend.record("openai", "Default", 9.0, auth_mode="subscription")   # never counted
    key_spend.record("openai", "Default", 2.5, auth_mode="api-key")
    lim = call("auth.status")["key_sets"]["openai"][0]["limit"]
    assert lim["spent"] == 5.5 and lim["reached"] is True
    assert "reached its spending limit" in key_spend.check_key("openai", "sk-proj-abcdefghijklmnop")
    assert call_error("auth.setKeyLimit", provider="openai", id=kid, usd="lots")["code"] == "bad_params"
    call("auth.resetKeyLimit", provider="openai", id=kid)
    assert call("auth.status")["key_sets"]["openai"][0]["limit"]["spent"] == 0
    call("auth.deleteKey", provider="openai", id=kid)
    assert "key_limits" not in config(wdg_home)

