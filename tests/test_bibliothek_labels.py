"""The Bibliothek labels a hit by what the plugins bring (Paket 8a, 02.12.2026): a plugin with documents of its own
labels them in its folder (``source_labels.json``), the Bibliothek reads only the files of the plugins switched on.
Before, ``deploy/bibliothek/source_labels.json`` held the labels of the Bible and Judaica in the core."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from aifred.lib import plugin_registry

ROOT = Path(__file__).resolve().parent.parent


def _bibliothek() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bibliothek_server_under_test", ROOT / "scripts" / "bibliothek_server.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def plugins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(plugin_registry, "_plugins_root", lambda: tmp_path)
    for name, patterns in {"psalter": [["psalmen/", "Psalmen"], ["psalmen/alt/", "Psalmen (alt)"]],
                           "codex": [["codex/", "Codex"]], "plain": None}.items():
        folder = tmp_path / "tools" / name
        folder.mkdir(parents=True)
        (folder / "__init__.py").touch()
        if patterns is not None:
            (folder / "source_labels.json").write_text(json.dumps({"patterns": patterns}), encoding="utf-8")
    return tmp_path / "tools"


def test_only_the_plugins_switched_on_bring_their_files(plugins: Path) -> None:
    assert plugin_registry.files_of_tool_plugins_on("source_labels.json") == [
        plugins / "codex" / "source_labels.json", plugins / "psalter" / "source_labels.json"]
    (plugins / "codex" / plugin_registry.DISABLED_MARKER).touch()
    assert plugin_registry.files_of_tool_plugins_on("source_labels.json") == [plugins / "psalter" / "source_labels.json"]


def test_the_bibliothek_labels_by_the_plugins_on(plugins: Path) -> None:
    bibliothek = _bibliothek()
    hits = bibliothek._enrich_hits([{"filename": "psalmen/alt/23.txt"}, {"filename": "psalmen/neu/1.txt"},
                                    {"filename": "codex/a.txt"}, {"filename": "notizen/x.txt"}])
    assert [hit["display_source"] for hit in hits] == ["Psalmen (alt)", "Psalmen", "Codex", "notizen/x.txt"]
    (plugins / "codex" / plugin_registry.DISABLED_MARKER).touch()
    assert bibliothek._enrich_hits([{"filename": "codex/a.txt"}])[0]["display_source"] == "codex/a.txt"


def test_the_labels_live_in_the_plugins() -> None:
    assert not (ROOT / "deploy" / "bibliothek" / "source_labels.json").exists()
    owners = {path.parent.name for path in (ROOT / "aifred" / "plugins" / "tools").glob("*/source_labels.json")}
    assert owners == {"bible", "judaica"}
