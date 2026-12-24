import os
from pathlib import Path

import pytest


def _share_model_caches() -> None:
    """Point the model caches at the developer's own, once, before any test moves HOME.

    Many tests (and the demo build, `tests/demo_support.py`) run Watchdog with HOME set to a
    scratch folder, and the Hugging Face, fastembed and torch caches default to `~/.cache`, so on
    a machine with the local models installed each such test downloaded them again into its
    scratch home: about 2.2 GB for GLiNER per demo build, and several GB more in tests that
    reindex or recheck. Watchdog honours these variables (`gui/engine_setup.py`,
    `pipeline/embed.py`), so setting them here makes every test and subprocess reuse the models
    already on disk. A variable the developer already set is kept. In CI, where the models are
    not installed, nothing is downloaded either way."""
    cache = Path.home() / ".cache"
    for var, sub in (("HF_HOME", "huggingface"), ("FASTEMBED_CACHE_PATH", "fastembed"),
                     ("TORCH_HOME", "torch")):
        os.environ.setdefault(var, str(cache / sub))


_share_model_caches()


@pytest.fixture(autouse=True)
def home_on_windows(monkeypatch):
    """Windows finds the home folder in USERPROFILE and ignores HOME, so a test that moves HOME
    would read the real one there: move both."""
    if os.name == "nt":
        setenv = monkeypatch.setenv

        def both(name, value, prepend=None):
            setenv(name, value, prepend)
            if name == "HOME":
                setenv("USERPROFILE", value)
        monkeypatch.setenv = both


@pytest.fixture(autouse=True)
def reset_pipeline_config_caches():
    """Reset module-level config caches before every test to prevent cross-test pollution."""
    import watchdog.pipeline.preprocess as preprocess_mod
    import watchdog.pipeline.near_dup as near_dup_mod
    preprocess_mod._reset_config_cache()
    near_dup_mod._reset_config_cache()
    yield
    preprocess_mod._reset_config_cache()
    near_dup_mod._reset_config_cache()


from watchdog import obsidian as _obsidian  # noqa: E402

_REAL_OBSIDIAN_CONFIG_PATH = _obsidian.config_path


@pytest.fixture(autouse=True)
def isolate_obsidian_list(tmp_path, monkeypatch):
    """Point Obsidian's vault list into `tmp_path` for every test. Creating an investigation adds
    it there, and tests that create one without `wdg_home` added their scratch folders to the
    developer's real Obsidian list. A test that checks where the list lives asks for
    `real_obsidian_config_path`."""
    monkeypatch.setattr(_obsidian, "config_path", lambda: tmp_path / "obsidian-config" / "obsidian.json")


@pytest.fixture
def real_obsidian_config_path(monkeypatch):
    monkeypatch.setattr(_obsidian, "config_path", _REAL_OBSIDIAN_CONFIG_PATH)


@pytest.fixture(autouse=True)
def isolate_telemetry_db(tmp_path, monkeypatch):
    """Redirect the global telemetry store (#611) into `tmp_path` for every test, independent of
    the `wdg_home` fixtures — any test that exercises `_record_usage`/`orchestrate.run`/
    `orchestrate.finalize` against a real vault would otherwise write to the developer's actual
    `~/.watchdog/telemetry.db`, which `wdg_home` alone doesn't cover for test files (e.g.
    `test_orchestrate.py`) that build their own vault without going through it."""
    import watchdog.telemetry_db as telemetry_db_mod
    monkeypatch.setattr(telemetry_db_mod, "DB_PATH", tmp_path / "telemetry.db")
    # Recording is on for tests regardless of the developer's own `telemetry` setting; the
    # setting itself is tested against `telemetry_db.enabled` imported before this patch.
    monkeypatch.setattr(telemetry_db_mod, "enabled", lambda: True)
    yield
    telemetry_db_mod.close()


@pytest.fixture(autouse=True)
def no_ambient_provider_keys(monkeypatch):
    """Clear the provider variables a developer's shell may export, for every test: an
    environment variable overrides every stored key (`auth.resolve_key`), so a real
    `GEMINI_API_KEY` in the shell replaced the key a test had just saved and failed it
    (`test_auth.py::test_status_lists_a_routed_key_as_in_use`). A test that wants one sets it
    itself with `monkeypatch.setenv`."""
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY",
                "LOCAL_API_KEY", "OPENROUTER_API_KEY", "LOCAL_BASE_URL", "OPENROUTER_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    # And the ones that keep a subscription call off the Claude login (#872): a hosted shell
    # can set ANTHROPIC_BASE_URL, which would refuse every subscription call a test makes.
    from watchdog import auth
    for var in auth.SUBSCRIPTION_ENV_CONFLICTS:
        monkeypatch.delenv(var, raising=False)
    # Never run the real Claude Code in a test (D407): Claude Code is signed in with a Claude
    # account unless a test says otherwise, and no answer is carried over from another test.
    monkeypatch.setattr(auth, "_run_auth_status",
                        lambda: {"loggedIn": True, "authMethod": auth.SUBSCRIPTION_AUTH_METHOD})
    monkeypatch.setattr(auth, "_auth_status_cache", None)


@pytest.fixture(autouse=True)
def no_key_check(monkeypatch):
    """Saving a key asks its provider whether it works (`watchdog.key_check`); a test never does.
    The provider accepts every key unless a test says otherwise."""
    from watchdog import key_check
    monkeypatch.setattr(key_check, "check", lambda provider, key: "ok")


@pytest.fixture(autouse=True)
def isolate_machine_slots(tmp_path, monkeypatch):
    """Keep this computer's shared slots (`watchdog.machine_lock`, D420) in `tmp_path`: never the
    developer's own `~/.watchdog/locks/`, and never shared between tests running side by side,
    which would make one test's chew wait for another's."""
    from watchdog import machine_lock
    monkeypatch.setattr(machine_lock, "lock_dir", lambda: tmp_path / "machine-locks")


@pytest.fixture(autouse=True)
def isolate_job_logs(tmp_path, monkeypatch):
    """Save finished jobs (`watchdog.gui.jobs`) into `tmp_path`, never the developer's own
    `~/.watchdog/jobs/`: most job tests run without `wdg_home`."""
    from watchdog.gui import jobs
    monkeypatch.setattr(jobs, "log_dir", lambda: tmp_path / "job-logs")


@pytest.fixture(autouse=True)
def no_cached_converters(monkeypatch):
    """Converters are kept per process (D430); a fresh cache per test, so one test's stand-in
    converter never answers for another's."""
    from watchdog.pipeline import preprocess
    monkeypatch.setattr(preprocess, "_CONVERTERS", {})


@pytest.fixture(autouse=True)
def no_investigation_key_scope():
    """A run sets the process's key-choice scope to its vault (#690, D290); clear it around every
    test so one test's vault never decides which key another test's lookups resolve."""
    from watchdog import auth
    auth.use_investigation(None)
    yield
    auth.use_investigation(None)


@pytest.fixture(autouse=True)
def no_app_provided_keys(monkeypatch):
    """Keys the app hands a process live in `watchdog.keystore`'s memory (D295); clear them around
    every test, and never let a test read its keys from the suite's own stdin."""
    from watchdog import keystore
    monkeypatch.delenv(keystore.SECRETS_ENV, raising=False)
    keystore.forget()
    yield
    keystore.forget()


@pytest.fixture
def catalog_entry(monkeypatch):
    """Add a synthetic model to the catalog for one test, for behaviour no current model has (D310
    removed the last Claude model with thinking off by default, and the last OpenAI model from
    before explicit cache breakpoints). Call it with the entry's fields, as `model_catalog.yaml`
    spells them; it returns the id."""
    from watchdog import model_catalog as cat

    def add(**entry):
        mid = entry["id"]
        monkeypatch.setitem(cat._MODELS, mid, entry)
        for alias in cat._tier_aliases(entry):
            monkeypatch.setitem(cat._MODEL_IDS, alias, mid)
        if entry["provider"] == "anthropic":
            monkeypatch.setitem(cat._PRICING, mid, (float(entry["input"]), float(entry["output"]),
                                                    float(entry["cache_write"]),
                                                    float(entry["cache_read"])))
        else:
            monkeypatch.setitem(cat._OPENAI_PRICING, mid, (
                float(entry["input"]), float(entry["output"]), float(entry["cached_input"]),
                float(entry.get("cache_write", 0.0))))
        return mid
    return add


@pytest.fixture
def thinking_off_claude(catalog_entry):
    """A Claude model that ships with thinking off (`thinking: true`), shaped like Sonnet 4.6 was:
    the case `catalog_needs_thinking_param` exists for (D206)."""
    return catalog_entry(id="claude-test-thinking-off", name="Claude Test", provider="anthropic",
                         tier="test-thinking-off", input=3.0e-6, output=15.0e-6,
                         cache_write=3.75e-6, cache_read=0.30e-6, context_window=200_000,
                         max_output_tokens=128_000, effort_levels=["low", "medium", "high", "max"],
                         thinking=True)


@pytest.fixture(autouse=True)
def no_real_gliner(monkeypatch):
    """Never load or run the local GLiNER model in a test. The `gliner` package is made
    unimportable (a `None` entry in `sys.modules` makes `import gliner` raise ImportError) and the
    loaded-model singleton is cleared, so the harvest takes its "model unavailable" path (regex
    candidates only), as it does in CI, where GLiNER is not installed. A developer machine has it
    installed (it is a core dependency, D223), and without this fixture tests that extract a
    document ran the 1.1 GB model on CPU: test_orchestrate.py took 130 s with it and 22 s without.
    A test that needs the loader puts its own fake in `sys.modules["gliner"]` (test_harvest.py),
    and one that needs names replaces `harvest._load_gliner`; either overrides this."""
    import sys

    from watchdog.pipeline import harvest
    monkeypatch.setitem(sys.modules, "gliner", None)
    monkeypatch.setattr(harvest, "_gliner_model", None)


@pytest.fixture(scope="session")
def demo_build(tmp_path_factory):
    """The demo investigation, built once for the whole session (`tests/demo_support.py`).
    Returns (root, stdout): copy it with `demo_support.copy_demo(root, dest)`, never use it in
    place, since tests change the vault they are given."""
    from tests.demo_support import build_demo
    root = tmp_path_factory.mktemp("demo-build")
    return root, build_demo(root)
