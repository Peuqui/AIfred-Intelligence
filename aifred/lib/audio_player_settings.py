"""Lese-SSOT für die audio_player-Plugin-Settings (settings.json).

Die Datei GEHÖRT dem audio_player-Plugin, aber vier Konsumenten brauchen
denselben Lesepfad: die Plugin-Tools selbst, die Audio-Bibliothek (audio_library), der
TTS-Listen-Filter (audio_processing) und das Fortsetzen per Sprachbefehl eines Kanals.
Als lib-Helper, damit kein Plugin aus einem anderen importieren muss
(Plugin-Atomaritäts-Regel: Plugin→Plugin verboten, Plugin→lib erlaubt).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .atomic_write import write_text_atomic

if TYPE_CHECKING:
    from .audio_sources import SourceResolver

AUDIO_PLAYER_SETTINGS_PATH = (
    Path(__file__).parent.parent / "plugins" / "tools" / "audio_player" / "settings.json"
)


def load_audio_player_settings() -> dict[str, Any]:
    """settings.json frisch lesen (kleine Datei, kein Hot-Path).

    Fehlende Datei = normaler First-Run. Eine unlesbare oder keine JSON-Objekt-Datei
    löst aus (OSError, ValueError, TypeError): still ``{}`` zu liefern ließe Streams und
    Resume-Konfiguration verschwinden und ein Speichern die Datei überschreiben.
    """
    if not AUDIO_PLAYER_SETTINGS_PATH.exists():
        return {}
    with open(AUDIO_PLAYER_SETTINGS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise TypeError(f"{AUDIO_PLAYER_SETTINGS_PATH} is not a JSON object")
    return data


def save_audio_player_settings(settings: dict[str, Any]) -> None:
    """Die einzige Schreibstelle der settings.json (OSError, wenn sie nicht geschrieben werden kann)."""
    write_text_atomic(AUDIO_PLAYER_SETTINGS_PATH, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")


def build_configured_source_map() -> dict[str, Any]:
    """Source-Map-SSOT: auto-discovered lokale Ordner + settings-Streams.

    Genutzt vom audio_player-Plugin (Resolver, play_folder) und vom
    Fortsetzen per Sprachbefehl eines Kanals (kein Plugin→Plugin-Import).
    """
    from .audio_sources import build_source_map
    from .config import MEDIA_AUDIO_DIR
    streams = {
        label: src
        for label, src in load_audio_player_settings().get("sources", {}).items()
        if src.get("type") == "http_stream"
    }
    return build_source_map(MEDIA_AUDIO_DIR, streams)


def build_configured_resolver() -> SourceResolver:
    """Frischer Resolver über die Source-Map-SSOT (jeder Aufruf liest die Settings neu)."""
    from .audio_sources import SourceResolver
    return SourceResolver(build_configured_source_map())
