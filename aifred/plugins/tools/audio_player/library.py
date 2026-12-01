"""The player's library as the core offers it to the channels (``lib/media_library.py``): the plugin reports it as
its ``media_library``, so a channel's sink saves its positions here and the channel's command to go on resumes the
last track, without importing the player. While the player is off the core offers nothing."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ....lib.media_library import ResumeResult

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

    async def resume_last(self, target_id: str, ctx: PluginContext, pre_roll_sec: float) -> ResumeResult:
        from .playback import resume_saved

        done = await resume_saved(ctx, None, target_id, pre_roll_sec)
        if not done.get("success"):
            return ResumeResult(False, nothing_unfinished=bool(done.get("nothing_unfinished")), error=str(done.get("error", "")))
        return ResumeResult(True, state_key=str(done["state_key"]), started_pos_sec=float(done["started_pos_sec"]),
                            pre_roll_applied_sec=float(done["pre_roll_applied_sec"]))


PLAYER_LIBRARY = PlayerLibrary()
