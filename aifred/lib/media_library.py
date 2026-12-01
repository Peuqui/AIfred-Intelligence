"""The library media are played from, as the core offers it to everyone else: where a track stands, and going on
with the last one.

The core plays nothing and keeps no positions. A tool plugin that plays media from a library reports it as its
``media_library`` (an object of :class:`MediaLibrary`); the core finds it among the enabled plugins and never imports
a plugin. A plugin that is off or missing offers none: ``media_library()`` is None, and whoever asks gets nothing (off
means off). Who asks: a channel plugin whose audio sink (``BaseChannel.audio_output``) plays a track on its own
devices reports how far it got and when it ended; the channel's own command to go on resumes the last unfinished
track on its device. No plugin imports another for this.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .plugin_base import PluginContext


@dataclass(frozen=True)
class ResumeResult:
    """How going on with the last track went. ``success``: it plays, from ``started_pos_sec`` (``pre_roll_applied_sec``
    before the saved position). Otherwise ``nothing_unfinished`` (no track to go on with: an ordinary case, not a
    failure) or ``error`` says why (its source gone, no sink for the target)."""

    success: bool
    nothing_unfinished: bool = False
    error: str = ""
    state_key: str = ""
    started_pos_sec: float = 0.0
    pre_roll_applied_sec: float = 0.0


class MediaLibrary(Protocol):
    def track_progress(self, state_key: str, uri: str, pos_sec: float, duration_sec: float | None) -> None:
        """Where a track stands now (``duration_sec`` None keeps the length known so far)."""
        ...

    def track_completed(self, state_key: str) -> None:
        """The track was played to its end."""
        ...

    def set_last_position(self, pos_sec: float) -> str | None:
        """The position of the track played last (the newest unfinished one) set to ``pos_sec``, its source and length
        kept: a device that buffers ahead knows better where the listener is than the decoder. Its key, or None when
        there is none."""
        ...

    async def resume_last(self, target_id: str, ctx: PluginContext, pre_roll_sec: float) -> ResumeResult:
        """Play the last unfinished track on ``target_id`` from its saved position, ``pre_roll_sec`` earlier where
        that makes sense."""
        ...


def media_library() -> MediaLibrary | None:
    """The library of the enabled, available tool plugin that reports one; None when none does.

    Raises:
        RuntimeError: two such plugins report one; which of them a channel reaches must not be chance.
    """
    from .plugin_registry import discover_tools

    offering = [(plugin.name, library) for plugin in discover_tools()
                if (library := getattr(plugin, "media_library", None)) is not None and plugin.is_available()]
    if len(offering) > 1:
        raise RuntimeError(f"more than one plugin reports a media library: {', '.join(name for name, _ in offering)}")
    return offering[0][1] if offering else None
