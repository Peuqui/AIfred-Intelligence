"""Audio sinks: the interface (``base.py``) and the sinks the channel plugins report.

Public API:

    from aifred.lib.audio_channels import AudioOutputChannel, ResolvedSource, channel_sinks

A channel plugin with speakers of its own reports its sink itself (``BaseChannel.audio_output``); it counts only while
the channel's main switch is on (``plugin_registry.on_channels``): off means no target, no playing. It is asked on
every call, so switching acts at once, without registering and unregistering. Whoever plays (a tool plugin with its
own sinks) asks here for the channels' sinks; the core plays nothing itself.
"""

from __future__ import annotations

from .. import plugin_registry
from .base import ALLOWED_EXTENSIONS, AudioFormat, AudioOutputChannel, ResolvedSource, TargetInfo

__all__ = [
    "ALLOWED_EXTENSIONS",
    "AudioFormat",
    "AudioOutputChannel",
    "ResolvedSource",
    "TargetInfo",
    "channel_sinks",
]


def channel_sinks() -> list[AudioOutputChannel]:
    """The sinks of the channel plugins that are on, in the order of the channels."""
    return [sink for channel in plugin_registry.on_channels().values() if (sink := channel.audio_output) is not None]
