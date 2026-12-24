"""The version lists the app installs its engine from (gui/engine-versions, D505): each holds
everything pyproject.toml asks for on its platform, at a version it allows, with fingerprints."""

import re
from pathlib import Path

import pytest

pytest.importorskip("packaging")
from packaging.requirements import Requirement  # noqa: E402
from packaging.utils import canonicalize_name  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LISTS = ROOT / "gui" / "engine-versions"
# What a marker sees on each platform the app ships for.
ENV = {
    "mac-arm64": {"sys_platform": "darwin", "platform_system": "Darwin", "platform_machine": "arm64", "os_name": "posix"},
    "mac-x64": {"sys_platform": "darwin", "platform_system": "Darwin", "platform_machine": "x86_64", "os_name": "posix"},
    "win-x64": {"sys_platform": "win32", "platform_system": "Windows", "platform_machine": "AMD64", "os_name": "nt"},
    "linux-x64": {"sys_platform": "linux", "platform_system": "Linux", "platform_machine": "x86_64", "os_name": "posix"},
}


def entries(path: Path) -> dict[str, tuple[str, str]]:
    """{name: (version, its block of text)}"""
    out = {}
    for block in re.split(r"\n(?=[A-Za-z0-9])", path.read_text(encoding="utf-8")):
        m = re.match(r"([\w.-]+)==([^\s;\\]+)", block)
        if m:
            out[canonicalize_name(m[1])] = (m[2], block)
    return out


def declared() -> list[Requirement]:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    block = re.search(r"^dependencies = \[\n(.*?)^\]", text, re.S | re.M)[1]
    return [Requirement(r) for r in re.findall(r'^\s+"([^"]+)"', block, re.M)]


@pytest.mark.parametrize("platform", ENV)
def test_the_list_covers_every_dependency_at_an_allowed_version(platform):
    pins = entries(LISTS / platform / "requirements.txt")
    env = {**ENV[platform], "python_version": "3.12", "python_full_version": "3.12.0", "extra": ""}
    wanted = [r for r in declared() if r.marker is None or r.marker.evaluate(env)]
    assert len(wanted) > 15
    for req in wanted:
        name = canonicalize_name(req.name)
        assert name in pins, f"{req.name} is not in {platform}: run gui/scripts/lock-engine.mjs"
        assert req.specifier.contains(pins[name][0], prereleases=True), (
            f"{platform} has {req.name} {pins[name][0]}, which pyproject.toml's {req} does not allow")
    assert "pip" in pins      # installs the capture browser


@pytest.mark.parametrize("path", [*(LISTS / p / "requirements.txt" for p in ENV),
                                  ROOT / "src" / "watchdog" / "gui" / "capture-requirements.txt"],
                         ids=lambda p: p.parent.name)
def test_every_library_has_fingerprints(path):
    pins = entries(path)
    assert pins
    assert [n for n, (_v, block) in pins.items() if "--hash=sha256:" not in block] == []
