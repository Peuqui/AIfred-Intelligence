"""The player's settings.json: the one place it is read and written, and the source map built from it.

The internet streams (``sources``, ``type: http_stream``; added and removed on the audio page, audio_library.py), the
resume rules (``resume``), the default target (``targets``) and the sandbox new sources come from (``picker.root``). Read by the tools, the endpoints, the library and the sinks of the
plugin itself; nobody outside the plugin reads the file (a channel asks the core, ``lib/media_library.py``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ....lib.atomic_write import write_text_atomic

if TYPE_CHECKING:
    from .audio_sources import SourceResolver

SETTINGS_PATH = Path(__file__).resolve().parent / "settings.json"


def load_player_settings() -> dict[str, Any]:
    """settings.json frisch lesen (kleine Datei, kein Hot-Path).

    Fehlende Datei = normaler First-Run. Eine unlesbare oder keine JSON-Objekt-Datei
    löst aus (OSError, ValueError, TypeError): still ``{}`` zu liefern ließe Streams und
    Resume-Konfiguration verschwinden und ein Speichern die Datei überschreiben.
    """
    if not SETTINGS_PATH.exists():
        return {}
    with open(SETTINGS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise TypeError(f"{SETTINGS_PATH} is not a JSON object")
    return data


def save_player_settings(settings: dict[str, Any]) -> None:
    """Die einzige Schreibstelle der settings.json (OSError, wenn sie nicht geschrieben werden kann)."""
    write_text_atomic(SETTINGS_PATH, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")


def build_configured_source_map() -> dict[str, Any]:
    """Source-Map-SSOT: auto-discovered lokale Ordner + settings-Streams (Resolver, play_folder, Bibliothek)."""
    from . import config
    from .audio_sources import build_source_map

    streams = {
        label: src
        for label, src in load_player_settings().get("sources", {}).items()
        if src.get("type") == "http_stream"
    }
    return build_source_map(config.MEDIA_AUDIO_DIR, streams)


def build_configured_resolver() -> SourceResolver:
    """Frischer Resolver über die Source-Map-SSOT (jeder Aufruf liest die Settings neu)."""
    from .audio_sources import SourceResolver

    return SourceResolver(build_configured_source_map())
