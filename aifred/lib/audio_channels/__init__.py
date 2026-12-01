"""Audio-Output-Channel-Registry.

Public API:

    from aifred.lib.audio_channels import resolve, all_targets, all_channels, stop_everything

Die Kern-Channels (LocalChannel, BrowserChannel) stehen fest im Register. Ein Kanal-Plugin mit eigenen
Lautsprechern meldet seine Senke selbst (``BaseChannel.audio_output``); sie zählt nur, solange der Hauptschalter
des Kanals an ist (``plugin_registry.on_channels``): aus heißt kein Ziel, kein Abspielen. Gefragt wird bei jedem
Aufruf, also wirkt ein Umschalten sofort, ohne An- und Abmelden.

``resolve(target_id)`` liefert den ersten Channel, der ``can_handle()``
True meldet — Reihenfolge: erst die Kern-Channels, dann die der Kanäle. ``None`` wenn
kein Channel passt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..logging_utils import log_message
from .. import plugin_registry
from .base import AudioFormat, AudioOutputChannel, TargetInfo
from .browser import BrowserChannel
from .local import LocalChannel

if TYPE_CHECKING:
    from ..plugin_base import PluginContext

__all__ = [
    "AudioFormat",
    "AudioOutputChannel",
    "TargetInfo",
    "all_channels",
    "all_targets",
    "resolve",
    "stop_everything",
]

_REGISTRY: list[AudioOutputChannel] = [LocalChannel(), BrowserChannel()]


def _channels() -> list[AudioOutputChannel]:
    """The core's channels, then the sinks of the channel plugins that are on."""
    reported = [sink for channel in plugin_registry.on_channels().values() if (sink := channel.audio_output) is not None]
    return [*_REGISTRY, *reported]


def resolve(target_id: str) -> AudioOutputChannel | None:
    """Finde den Channel der ``target_id`` bedienen kann. None wenn keiner."""
    for ch in _channels():
        if ch.can_handle(target_id):
            return ch
    return None


def all_targets(ctx: PluginContext) -> list[TargetInfo]:
    """Sammle Live-Targets aller Channels."""
    targets: list[TargetInfo] = []
    for ch in _channels():
        try:
            targets.extend(ch.list_targets(ctx))
        except Exception as exc:  # noqa: BLE001 — one channel's discovery must not empty the list; logged
            log_message(f"⚠️ Audio targets of channel '{ch.name}' failed: {exc!r}", "warning")
    return targets


def all_channels() -> list[AudioOutputChannel]:
    """Liste aller Channels, die gerade gelten (Snapshot)."""
    return _channels()


async def stop_everything() -> None:
    """Beende die Wiedergabe des Players auf allen Channels (er wird abgeschaltet), nie die Sprachausgabe."""
    for ch in _channels():
        for target_id in ch.running_targets():
            try:
                await ch.stop_player(target_id)
            except Exception as exc:  # noqa: BLE001 — one target must not keep the others playing; logged
                log_message(f"⚠️ Audio stop of '{target_id}' failed: {exc!r}", "warning")
