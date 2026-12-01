"""The machinery behind a plugin's tools lives in the plugin (Paket 6a, Peuqui 01.12.2026: the core can do little more
than chat): the web search's pipeline (search APIs, ranking, scraper) lies in the plugin ``research``. Switched off or
missing, nothing of it is left in the core. Checked by what only that machinery needs: no module of ``aifred/lib``
imports its libraries."""

from __future__ import annotations

import ast
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "aifred" / "lib"

# Library → the plugin whose machinery alone uses it, as the reason.
PLUGIN_ONLY_LIBRARIES = {
    "trafilatura": "research: the scraper of the web search",
}


def _imported_top_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_no_core_module_imports_the_machinery_of_a_plugin() -> None:
    found = sorted(
        f"{path.relative_to(LIB)}: {name} ({PLUGIN_ONLY_LIBRARIES[name]})"
        for path in sorted(LIB.rglob("*.py"))
        for name in _imported_top_names(ast.parse(path.read_text(encoding="utf-8"))) & PLUGIN_ONLY_LIBRARIES.keys()
    )
    assert found == []
