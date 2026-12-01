"""Vigilantia's code reads its texts from its own i18n.json (Paket 5c-4): no module of the plugin uses the core's
``t()``, each of its refusals names the catalog that holds its text, and no text stands in both places. Its pages
(``frontend/``, Paket 5c-5) read theirs from there too; a text the core's pages share they read by the core's key
(test_plugin_i18n)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from aifred.plugins.tools.vigilantia.config import PLUGIN_DIR

CORE_TEXTS = Path(__file__).resolve().parent.parent / "aifred" / "lib" / "i18n"
REFUSALS = {"UserError", "SystemFault", "Invalid", "BadRequest", "Missing", "Conflict", "Unauthorized", "Refused",
            "Unavailable", "UpstreamFailed", "NotDone"}


def _modules() -> list[tuple[Path, ast.Module]]:
    return [(path, ast.parse(path.read_text(encoding="utf-8"))) for path in sorted(PLUGIN_DIR.rglob("*.py"))]


def _core_texts() -> dict[str, str]:
    texts: dict[str, str] = json.loads((CORE_TEXTS / "de.json").read_text(encoding="utf-8"))
    return texts


def _plugin_texts() -> dict[str, dict[str, str]]:
    texts: dict[str, dict[str, str]] = json.loads((PLUGIN_DIR / "i18n.json").read_text(encoding="utf-8"))
    return texts


def test_no_module_of_the_plugin_reads_the_core_texts_with_t() -> None:
    using = sorted(f"{path.relative_to(PLUGIN_DIR)}:{node.lineno}" for path, tree in _modules() for node in ast.walk(tree)
                   if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("lib.i18n")
                   and any(alias.name == "t" for alias in node.names))
    assert using == []


def test_every_refusal_of_the_plugin_finds_its_text_where_it_looks() -> None:
    """With ``catalog`` the plugin's i18n.json, without it the core's (the refusals both raise, e.g. number_range)."""
    core, plugin = _core_texts(), _plugin_texts()
    wrong: list[str] = []
    for path, tree in _modules():
        kinds = REFUSALS | {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
                            and any(isinstance(base, ast.Name) and base.id in REFUSALS for base in node.bases)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in kinds and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                continue
            key = f"error_{node.args[0].value}"
            in_plugin = any(keyword.arg == "catalog" for keyword in node.keywords)
            if key not in (plugin if in_plugin else core):
                wrong.append(f"{path.relative_to(PLUGIN_DIR)}:{node.lineno}: {key} ({'plugin' if in_plugin else 'core'})")
    assert wrong == []


def test_no_text_stands_in_the_core_and_in_the_plugin() -> None:
    assert sorted(_plugin_texts().keys() & _core_texts().keys()) == []
