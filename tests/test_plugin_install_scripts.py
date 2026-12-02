"""The plugins' install.sh, sourced as install-all.sh does it (step 2g), against stand-ins of docker, Playwright, the
venv's python and sudo that write down how they were called; the installer's helpers print what they found. Nothing
is installed, nothing runs in Docker."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
RESEARCH = REPO / "aifred" / "plugins" / "tools" / "research"
SANDBOX = REPO / "aifred" / "plugins" / "tools" / "sandbox"

# The installer's helpers as stand-ins: they print the outcome of each check instead of collecting it.
HELPERS = r'''
verify_step() { if bash -c "$2" &>/dev/null; then echo "OK: $1"; else echo "FAIL: $1"; fi; }
warn_step() { if bash -c "$2" &>/dev/null; then echo "OK: $1"; else echo "WARN: $1"; fi; }
install_one() { echo "INSTALL_ONE: $1"; }
docker_run() { bash -c "$*"; }
docker_check() { printf '%s' "$1"; }
RED= GREEN= YELLOW= BLUE= NC=
'''

# Each stand-in writes its arguments to calls.log. The venv's python "starts Chromium" when FAKE_CHROMIUM=ok; docker
# inspect reports the compose project FAKE_PROJECT.
STAND_INS = {
    "docker": 'echo "docker $*" >> "$CALLS"\n'
              '[ "$1" = inspect ] && echo "$FAKE_PROJECT"\n'
              'exit 0\n',
    "sudo": 'echo "sudo $*" >> "$CALLS"\nexit 0\n',
    "curl": "exit 0\n",
    "bwrap": "exit 0\n",
}


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A project folder with the stand-ins (bin/, venv/bin/) and a copy of the research plugin's searxng/ (the script
    writes its .env there)."""
    bin_dir = tmp_path / "bin"
    venv_bin = tmp_path / "venv" / "bin"
    bin_dir.mkdir()
    venv_bin.mkdir(parents=True)
    for name, body in STAND_INS.items():
        (bin_dir / name).write_text("#!/bin/bash\n" + body, encoding="utf-8")
    (venv_bin / "python").write_text('#!/bin/bash\n[ "$FAKE_CHROMIUM" = ok ]\n', encoding="utf-8")
    (venv_bin / "playwright").write_text('#!/bin/bash\necho "playwright $*" >> "$CALLS"\n', encoding="utf-8")
    for path in [*bin_dir.iterdir(), *venv_bin.iterdir()]:
        path.chmod(0o755)
    plugin = tmp_path / "research"
    shutil.copytree(RESEARCH / "searxng", plugin / "searxng", ignore=shutil.ignore_patterns(".env"))
    return tmp_path


def _source(tree: Path, script: Path, plugin_dir: Path, *, chromium: str = "ok", project: str = "aifred-searxng",
            env_file: str | None = None) -> tuple[list[str], list[str]]:
    """The checks the script reported and the calls of the stand-ins."""
    if env_file is not None:
        (plugin_dir / "searxng" / ".env").write_text(env_file, encoding="utf-8")
    calls = tree / "calls.log"
    calls.write_text("", encoding="utf-8")
    run = subprocess.run(
        ["bash", "-c", HELPERS + f'source "{script}"'], capture_output=True, text=True, check=True,
        env={"PATH": f"{tree / 'bin'}:/usr/bin:/bin", "HOME": str(tree), "PROJECT_DIR": str(tree), "PKG": "apt",
             "PLUGIN_DIR": str(plugin_dir), "CALLS": str(calls), "FAKE_CHROMIUM": chromium, "FAKE_PROJECT": project})
    checks = [line for line in run.stdout.splitlines() if line.startswith(("OK: ", "FAIL: ", "WARN: ", "INSTALL_ONE: "))]
    return checks, calls.read_text(encoding="utf-8").splitlines()


def _outcome(checks: list[str], words: str) -> str:
    return next(line.split(":")[0] for line in checks if words in line)


def test_research_starts_searxng_always_with_compose_and_checks_its_project(tree: Path) -> None:
    checks, calls = _source(tree, RESEARCH / "install.sh", tree / "research",
                            env_file="SEARXNG_SECRET=x\nSEARXNG_CONTACT_URL=mailto:a@example.org\n")
    assert "docker compose up -d" in calls
    assert _outcome(checks, "belongs to the compose project") == "OK"
    assert _outcome(checks, "SEARXNG_CONTACT_URL") == "OK"
    assert _outcome(checks, "JSON searches") == "OK"


def test_research_reports_a_searxng_of_an_older_installation(tree: Path) -> None:
    """The container of the compose project in docker/ holds the name: loud, nothing moved by the script."""
    checks, calls = _source(tree, RESEARCH / "install.sh", tree / "research", project="docker",
                            env_file="SEARXNG_SECRET=x\nSEARXNG_CONTACT_URL=mailto:a@example.org\n")
    assert _outcome(checks, "belongs to the compose project") == "FAIL"
    assert not [call for call in calls if call.startswith(("docker rm", "docker stop"))]


def test_research_generates_the_secret_and_warns_without_a_contact_address(tree: Path) -> None:
    checks, _calls = _source(tree, RESEARCH / "install.sh", tree / "research")
    env = (tree / "research" / "searxng" / ".env").read_text(encoding="utf-8")
    assert env.startswith("SEARXNG_SECRET=") and len(env.strip().split("=", 1)[1]) == 64
    assert _outcome(checks, "SEARXNG_CONTACT_URL") == "WARN"
    checks, _calls = _source(tree, RESEARCH / "install.sh", tree / "research",
                             env_file="SEARXNG_SECRET=x\nSEARXNG_CONTACT_URL=\n")
    assert _outcome(checks, "SEARXNG_CONTACT_URL") == "WARN"


@pytest.mark.parametrize("script", [RESEARCH / "install.sh", SANDBOX / "install.sh"], ids=["research", "sandbox"])
def test_chromium_is_installed_only_when_it_does_not_start(tree: Path, script: Path) -> None:
    checks, calls = _source(tree, script, tree / "research",
                            env_file="SEARXNG_SECRET=x\nSEARXNG_CONTACT_URL=mailto:a@example.org\n")
    assert not [call for call in calls if "playwright" in call]
    assert [line for line in checks if "Chromium" in line and line.startswith("FAIL")] == []
    _checks, calls = _source(tree, script, tree / "research", chromium="broken",
                             env_file="SEARXNG_SECRET=x\nSEARXNG_CONTACT_URL=mailto:a@example.org\n")
    assert [call for call in calls if "playwright" in call] == [
        "playwright install chromium", f"sudo {tree}/venv/bin/playwright install-deps chromium"]


def test_each_plugin_reports_chromium_once_with_its_own_purpose(tree: Path) -> None:
    """Both need the browser; each says once what of its own is missing without it (no twin entries)."""
    found = []
    for script in (RESEARCH / "install.sh", SANDBOX / "install.sh"):
        checks, _calls = _source(tree, script, tree / "research", chromium="broken",
                                 env_file="SEARXNG_SECRET=x\nSEARXNG_CONTACT_URL=mailto:a@example.org\n")
        found += [line for line in checks if "Chromium" in line]
    assert len(found) == 2 and len(set(found)) == 2 and all(line.startswith("FAIL") for line in found)
