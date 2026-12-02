"""Every plugin brings its installation in its folder (Paket 8c, Peuqui 02.12.2026): its Python packages
(``requirements.txt``, ``requirements-nodeps.txt``) and its system packages, services and checks (``install.sh``). The
core's installer (``scripts/install-all.sh``, ``scripts/setup-python.sh``) and ``requirements.txt`` collect them through
``scripts/plugin-files.sh`` and name no plugin. Before, the core's files carried every plugin's packages, SearXNG,
bubblewrap and the face recognition's checks."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from plugin_requirements import (
    CORE_REQUIREMENTS,
    PLUGIN_REQUIREMENT_FILES,
    REPO,
    core_distributions,
    distributions_of_import,
    imported_top_names,
    pins,
    plugin_distributions,
    plugin_folders,
    plugin_requirement_paths,
)

PLUGIN_FILES = REPO / "scripts" / "plugin-files.sh"
INSTALL_SCRIPT = "install.sh"


# ── The collector ──────────────────────────────────────────────────────────────────────────────────────────────────

def _collected(name: str, root: Path = REPO) -> list[str]:
    """What ``plugin_files <name>`` of scripts/plugin-files.sh lists in the tree ``root``, relative to it."""
    listed = subprocess.run(["bash", "-c", f'source "{PLUGIN_FILES}" && plugin_files "$1"', "-", name],
                            env={"PROJECT_DIR": str(root), "PATH": "/usr/bin:/bin"},
                            capture_output=True, text=True, check=True).stdout.splitlines()
    return [str(Path(path).relative_to(root)) for path in listed]


def _expected(name: str) -> list[str]:
    """Every plugin's file of that name, in the folder paths' byte order."""
    return sorted(str(path.relative_to(REPO)) for folder in plugin_folders() if (path := folder / name).exists())


def test_the_installer_collects_every_plugins_parts() -> None:
    for name in (*PLUGIN_REQUIREMENT_FILES, INSTALL_SCRIPT):
        assert _collected(name) == _expected(name), name
    assert {"aifred/plugins/tools/research/requirements.txt", "aifred/plugins/tools/vigilantia/requirements.txt",
            "aifred/plugins/channels/telegram_channel/requirements.txt"} <= set(_collected("requirements.txt"))
    assert _collected("requirements-nodeps.txt") == ["aifred/plugins/tools/vigilantia/requirements-nodeps.txt"]
    assert {"aifred/plugins/tools/research/install.sh", "aifred/plugins/tools/sandbox/install.sh",
            "aifred/plugins/tools/vigilantia/install.sh"} <= set(_collected(INSTALL_SCRIPT))


def test_the_collector_takes_a_plugin_as_the_registry_does(tmp_path: Path) -> None:
    """A package folder whose name does not start with "_" (lib/plugin_registry._plugin_dirs); a helper folder and a
    folder without __init__.py are no plugin, their files are not installed."""
    for folder, package in (("tools/zeta", True), ("channels/alpha_channel", True), ("tools/_helper", True),
                            ("tools/loose", False)):
        path = tmp_path / "aifred" / "plugins" / folder
        path.mkdir(parents=True)
        (path / "requirements.txt").write_text("x==1\n", encoding="utf-8")
        if package:
            (path / "__init__.py").write_text("", encoding="utf-8")
    assert _collected("requirements.txt", tmp_path) == [
        "aifred/plugins/channels/alpha_channel/requirements.txt", "aifred/plugins/tools/zeta/requirements.txt"]


def test_the_core_has_no_requirements_of_a_plugin_left() -> None:
    """The file the core's installer read beside requirements.txt held only a plugin's packages."""
    assert not (REPO / "requirements-nodeps.txt").exists()


# ── The requirements ───────────────────────────────────────────────────────────────────────────────────────────────

def _all_requirement_files() -> list[Path]:
    return [CORE_REQUIREMENTS, *(path for folder in plugin_folders() for path in plugin_requirement_paths(folder))]


def test_every_package_is_pinned_and_once_per_version() -> None:
    """Every line is ``name==version``; a package two plugins need carries the same pin in both (pip installs them in
    one run and would refuse two pins), and no plugin pins again what the core brings."""
    versions: dict[str, set[str]] = defaultdict(set)
    unpinned: list[str] = []
    for path in _all_requirement_files():
        for name, version in pins(path):
            versions[name].add(version)
            if not version:
                unpinned.append(f"{path.relative_to(REPO)}: {name}")
    assert unpinned == []
    assert {name: found for name, found in versions.items() if len(found) > 1} == {}
    core = core_distributions()
    assert {plugin: sorted(names & core) for plugin, names in plugin_distributions().items() if names & core} == {}


def _third_party_imports(files: list[Path]) -> set[str]:
    return {name for path in files for name in imported_top_names(ast.parse(path.read_text(encoding="utf-8")))
            if name not in sys.stdlib_module_names and name != "aifred"}


def _core_files() -> list[Path]:
    return sorted(path for path in (REPO / "aifred").rglob("*.py")
                  if path.relative_to(REPO / "aifred").parts[0] != "plugins")


def test_the_core_requirements_carry_no_library_only_plugins_import() -> None:
    """A distribution that plugins import and the core does not belongs to those plugins' requirements."""
    core_imported = {distribution for name in _third_party_imports(_core_files())
                     for distribution in distributions_of_import(name)}
    plugin_imported = {distribution for folder in plugin_folders()
                       for name in _third_party_imports(sorted(folder.rglob("*.py")))
                       for distribution in distributions_of_import(name)}
    assert sorted((plugin_imported - core_imported) & core_distributions()) == []


def test_every_direct_import_has_its_own_pin() -> None:
    """A package the core's code imports has a pin in the core's requirements, one a plugin imports in the core's or
    the plugin's own: none rests on what another package happens to pull (aiohttp came with chromadb's kubernetes, lxml
    with python-docx), nor on another plugin's packages."""
    core = core_distributions()
    missing = {"core": sorted(name for name in _third_party_imports(_core_files())
                              if not distributions_of_import(name) & core)}
    for folder in plugin_folders():
        own = core | plugin_distributions()[folder.name]
        missing[folder.name] = sorted(name for name in _third_party_imports(sorted(folder.rglob("*.py")))
                                      if not distributions_of_import(name) & own)
    assert {owner: names for owner, names in missing.items() if names} == {}


# ── The plugins' install.sh ────────────────────────────────────────────────────────────────────────────────────────
# Sourced into the installer's shell (step 2g): an exit there would end the whole installation before its summary.

def test_every_install_script_is_bash_and_does_not_exit() -> None:
    scripts = [REPO / path for path in _expected(INSTALL_SCRIPT)]
    assert scripts
    for script in [*scripts, PLUGIN_FILES, REPO / "scripts" / "install-all.sh", REPO / "scripts" / "setup-python.sh"]:
        checked = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        assert checked.returncode == 0, (script, checked.stderr)
    exiting = [str(script.relative_to(REPO)) for script in scripts
               if re.search(r"^\s*exit\b", script.read_text(encoding="utf-8"), re.MULTILINE)]
    assert exiting == []
