"""The sinks the player plays on: its own (the server's speakers, the session's browser tabs) and the ones the
channel plugins report to the core (``audio_channels.channel_sinks``: only while a channel is on, asked on every call,
so switching acts at once).

``resolve(target_id)`` gives the first sink whose ``can_handle()`` is true: first the player's own, then the
channels'. ``None`` when none fits.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ....lib.audio_channels import AudioOutputChannel, TargetInfo, channel_sinks
from ....lib.logging_utils import log_exception
from .browser_sink import BrowserChannel
from .local_sink import LocalChannel

if TYPE_CHECKING:
    from ....lib.plugin_base import PluginContext

_OWN: list[AudioOutputChannel] = [LocalChannel(), BrowserChannel()]


def all_channels() -> list[AudioOutputChannel]:
    """Every sink that counts now (a snapshot): the player's own, then the channels' that are on."""
    return [*_OWN, *channel_sinks()]


def resolve(target_id: str) -> AudioOutputChannel | None:
    """The sink that can serve ``target_id``; None if none can."""
    for ch in all_channels():
        if ch.can_handle(target_id):
            return ch
    return None


def target_for(ctx: PluginContext) -> str | None:
    """The target the first sink claims for the request (``AudioOutputChannel.target_for``); None when none does."""
    for ch in all_channels():
        target = ch.target_for(ctx)
        if target:
            return target
    return None


def all_targets(ctx: PluginContext) -> list[TargetInfo]:
    """The live targets of every sink."""
    targets: list[TargetInfo] = []
    for ch in all_channels():
        try:
            targets.extend(ch.list_targets(ctx))
        except Exception as exc:  # noqa: BLE001 — one channel's discovery must not empty the list; logged
            log_exception(f"⚠️ Audio targets of channel '{ch.name}' failed", exc)
    return targets


async def stop_everything() -> None:
    """End the player's playback on every sink (it is switched off), never the speech output."""
    for ch in all_channels():
        for target_id in ch.running_targets():
            try:
                await ch.stop_player(target_id)
            except Exception as exc:  # noqa: BLE001 — one target must not keep the others playing; logged
                log_exception(f"⚠️ Audio stop of '{target_id}' failed", exc)
