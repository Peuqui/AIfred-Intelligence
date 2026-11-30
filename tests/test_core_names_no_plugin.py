"""Kern → Plugin ist verboten (CLAUDE.md, Plugin-Atomarität): Der Kern (``aifred/lib``, seine Texte in
``aifred/lib/i18n``) importiert kein Plugin und kennt keinen Sonderfall für die Kennung eines Kanals. Was ein Plugin
beiträgt, meldet es über einen Hook. Die Ausnahmen unten sind benannt und werden in ihren Paketen abgebaut; eine neue
Stelle schlägt hier an."""

from __future__ import annotations

import ast
import json
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "aifred" / "lib"
CHANNEL_PLUGINS = Path(__file__).resolve().parent.parent / "aifred" / "plugins" / "channels"

# Noch nicht abgebaut, je mit ihrem Paket (Umbau „Kern nennt kein Plugin“):
#   Paket 4: die Audio-Kanäle des Pucks (lib/audio_channels/: Stream, Orchestrator, Zugriff auf die Geräte des Plugins)
PLUGIN_IMPORTS_STILL_ALLOWED = {"audio_channels/freeecho2.py"}
CHANNEL_ID_STILL_ALLOWED = {
    "audio_channels/freeecho2.py",
    "audio_channels/_freeecho2_stream.py",
    "audio_channels/_audio_orchestrator.py",
    "audio_channels/base.py",
}
CHANNEL_ID = "freeecho2"


def _lib_modules() -> list[tuple[str, ast.Module]]:
    return [(str(path.relative_to(LIB)), ast.parse(path.read_text(encoding="utf-8"))) for path in sorted(LIB.rglob("*.py"))]


def _imported_modules(relative: str, tree: ast.Module) -> list[str]:
    """Every module an import in the file names, relative imports resolved to ``aifred.…``."""
    package = ["aifred", "lib", *Path(relative).parent.parts]
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            names.append(".".join([*base, *([node.module] if node.module else [])]))
    return names


def test_no_core_module_imports_a_plugin() -> None:
    importing = sorted(
        relative for relative, tree in _lib_modules()
        if any(name == "aifred.plugins" or name.startswith("aifred.plugins.") for name in _imported_modules(relative, tree))
    )
    assert set(importing) <= PLUGIN_IMPORTS_STILL_ALLOWED, importing


def test_the_import_check_sees_relative_imports() -> None:
    """The check above resolves ``from ..plugins…`` (the form the core used) to ``aifred.plugins``."""
    tree = ast.parse("from ..plugins.channels.freeecho2_channel import _devices\nfrom ...plugins import x\n")
    assert _imported_modules("message_processor.py", tree)[0] == "aifred.plugins.channels.freeecho2_channel"
    assert _imported_modules("api/announce.py", tree)[1] == "aifred.plugins"


def test_no_core_module_has_a_special_case_for_the_echo_channel() -> None:
    """No string in the core's code is the channel's id (a comparison, a prefix, a ``require_channel_on`` …)."""
    naming = sorted(
        relative for relative, tree in _lib_modules()
        if any(isinstance(node, ast.Constant) and isinstance(node.value, str) and CHANNEL_ID in node.value
               for node in ast.walk(tree))
    )
    assert set(naming) <= CHANNEL_ID_STILL_ALLOWED, naming


def _channel_names() -> set[str]:
    """Every channel plugin's name: its folder is ``<name>_channel`` (``BaseChannel._settings_path``)."""
    return {path.name.removesuffix("_channel") for path in CHANNEL_PLUGINS.glob("*_channel") if path.is_dir()}


def test_no_core_module_has_a_special_case_for_any_channel() -> None:
    """No string in the core's code is a channel's name: a channel's tier, owner check, rate limit and recipients
    are the channel's to report (``BaseChannel.default_tier``, ``is_owner``, ``default_rate_limit``,
    ``recipient_from_mapping``, ``fallback_recipient``), the core keeps no table keyed by channel."""
    names = _channel_names()
    assert {"email", "telegram", "discord", "ai_connect", "freeecho2"} <= names
    naming = sorted(
        relative for relative, tree in _lib_modules()
        if any(isinstance(node, ast.Constant) and node.value in names for node in ast.walk(tree))
    )
    assert set(naming) <= CHANNEL_ID_STILL_ALLOWED, naming


def test_the_core_texts_name_no_plugin() -> None:
    """The core's UI texts neither carry a plugin's own texts nor point to one (the device, its plugin)."""
    for language in ("de", "en"):
        texts: dict[str, str] = json.loads((LIB / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
        naming = sorted(key for key, text in texts.items() if any(word in text for word in ("FreeEcho", "Echo Dot", "Puck", "puck")))
        assert naming == [], (language, naming)
