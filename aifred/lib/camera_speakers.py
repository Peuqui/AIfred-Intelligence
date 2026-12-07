"""The device a channel speaks at, as the core finds it: which enabled channel answers for an address, and its room
there.

The core knows no device and keeps no table. A channel that can speak at a device (a camera with a speaker, e.g. a
door station) reports itself: ``BaseChannel.speaker_room_for`` answers with its room for the address, or None. The
core asks every enabled channel (``plugin_registry.on_channels``) and never imports a plugin; a channel that is off
offers nothing (off means off). No plugin imports another for this.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SpeakerAt:
    """The enabled channel that can speak at an address, and the room there (its name, as ``announce_rooms`` names
    it)."""

    channel: str
    room: str


def speaker_at(address: str) -> SpeakerAt | None:
    """The enabled channel that can speak at the device ``address`` names, and its room there; None when none can.

    Raises:
        RuntimeError: two such channels answer; which of them speaks must not be chance.
    """
    from .plugin_registry import on_channels

    found = [(name, room) for name, plugin in sorted(on_channels().items())
             if (room := plugin.speaker_room_for(address))]
    if len(found) > 1:
        raise RuntimeError(f"more than one channel speaks at {address!r}: {', '.join(name for name, _ in found)}")
    return SpeakerAt(channel=found[0][0], room=found[0][1]) if found else None
