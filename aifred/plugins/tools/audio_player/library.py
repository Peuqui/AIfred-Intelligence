"""The player's library as the core offers it to the channels (``lib/media_library.py``): the plugin reports it as
its ``media_library``, so a channel's sink saves its positions here and the channel's command to go on resumes the
last track, without importing the player. While the player is off the core offers nothing."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ....lib.plugin_base import PluginContext


class PlayerLibrary:
    def track_progress(self, state_key: str, uri: str, pos_sec: float, duration_sec: float | None) -> None:
        from .audio_state import audio_state

        audio_state.update(key=state_key, uri=uri, pos_sec=pos_sec, duration_sec=duration_sec)

    def track_completed(self, state_key: str) -> None:
        from .audio_state import audio_state

        audio_state.mark_completed(state_key)

    def set_last_position(self, pos_sec: float) -> str | None:
        from .audio_state import audio_state

        key = audio_state.last_played_key()
        entry = audio_state.get(key) if key else None
        if key is None or entry is None:
            return None
        audio_state.update(key=key, uri=str(entry.get("uri", "")), pos_sec=pos_sec, duration_sec=entry.get("duration_sec"))
        return key

    async def resume_last(self, target_id: str, ctx: PluginContext, pre_roll_sec: float) -> dict[str, Any]:
        from .playback import resume_saved

        return await resume_saved(ctx, None, target_id, pre_roll_sec)


PLAYER_LIBRARY = PlayerLibrary()
