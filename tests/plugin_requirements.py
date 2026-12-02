"""The Python packages of the core and of every plugin, as their requirements files pin them (Paket 8c, 02.12.2026:
every plugin brings its own in its folder, scripts/setup-python.sh installs them together with the core's), and what
the installed distributions tell about them (their import names, what they pull)."""

from __future__ import annotations

import ast
import re
from functools import cache
from importlib.metadata import PackageNotFoundError, packages_distributions, requires
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGINS = REPO / "aifred" / "plugins"
CORE_REQUIREMENTS = REPO / "requirements.txt"
# A plugin's files: its packages, and those installed last without their dependency lists.
PLUGIN_REQUIREMENT_FILES = ("requirements.txt", "requirements-nodeps.txt")

_NAME = re.compile(r"[A-Za-z0-9._-]+")


def normalized(name: str) -> str:
    """A distribution's name as pip compares it (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(path: Path) -> list[tuple[str, str]]:
    """``(normalized name, version)`` of every requirement line of the file (comments and empty lines skipped); a
    line that is not ``name==version`` comes back with the version ``""``."""
    found: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        requirement = line.split("#", 1)[0].strip()
        if requirement:
            name, _, version = requirement.partition("==")
            found.append((normalized(name), version.strip()))
    return found


def plugin_folders() -> list[Path]:
    return sorted(folder for kind in ("tools", "channels") for folder in (PLUGINS / kind).iterdir()
                  if (folder / "__init__.py").exists() and not folder.name.startswith("_"))


def plugin_requirement_paths(folder: Path) -> list[Path]:
    return [folder / name for name in PLUGIN_REQUIREMENT_FILES if (folder / name).exists()]


def core_distributions() -> set[str]:
    return {name for name, _version in pins(CORE_REQUIREMENTS)}


def plugin_distributions() -> dict[str, set[str]]:
    """Plugin folder name → the distributions its requirements files name."""
    return {folder.name: {name for path in plugin_requirement_paths(folder) for name, _version in pins(path)}
            for folder in plugin_folders()}


@cache
def _distributions_by_import() -> dict[str, set[str]]:
    return {name: {normalized(distribution) for distribution in distributions}
            for name, distributions in packages_distributions().items()}


def distributions_of_import(name: str) -> set[str]:
    """The installed distributions that provide the top-level module ``name`` (none for a module of no distribution)."""
    return _distributions_by_import().get(name, set())


def import_names(distribution: str) -> set[str]:
    """The top-level modules the installed distribution provides (``python-telegram-bot`` → ``telegram``)."""
    wanted = normalized(distribution)
    return {name for name, distributions in _distributions_by_import().items()
            if wanted in distributions and name.isidentifier() and not name.startswith("__")}


def closure(distributions: set[str]) -> set[str]:
    """The distributions and everything they pull, by the installed metadata (requirements of an extra left out)."""
    seen: set[str] = set()
    todo = [normalized(name) for name in distributions]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            pulled = requires(name) or []
        except PackageNotFoundError:  # pulled only on another platform (its marker), not installed here
            continue
        todo += [normalized(match.group(0)) for requirement in pulled
                 if "extra ==" not in requirement and (match := _NAME.match(requirement))]
    return seen


def imported_top_names(tree: ast.Module) -> set[str]:
    """The top-level module of every absolute import in the tree (``import a.b``, ``from a.b import c`` → ``a``)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names
