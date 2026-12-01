"""LocalChannel — Audio-Output an die Default-Soundkarte des AIfred-Servers.

Delegiert vollständig an den globalen ``audio_manager`` (mpv-Subprocess
mit JSON-IPC). Da es nur einen Server-Audio-Output gibt, wird die
``target_id`` außer für die Existenz-Prüfung ignoriert.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ....lib.audio_channels.base import AudioFormat, AudioOutputChannel, TargetInfo
from ....lib.plugin_base import plugin_text
from .config import PLUGIN_DIR

if TYPE_CHECKING:
    from ....lib.audio_channels.base import ResolvedSource
    from ....lib.plugin_base import PluginContext


class LocalChannel(AudioOutputChannel):
    """mpv → ALSA/Pulse am AIfred-Server."""

    name = "local"
    # mpv akzeptiert beliebiges Eingabe-Format, kein Resampling-Zwang
    required_format = AudioFormat()

    def can_handle(self, target_id: str) -> bool:
        return target_id == "local"

    def target_for(self, ctx: PluginContext) -> str | None:
        """No request comes from the server's speakers: they are what plays when no sink claims a request."""
        return None

    def running_targets(self) -> list[str]:
        return ["local"]

    def list_targets(self, ctx: PluginContext) -> list[TargetInfo]:
        return [
            TargetInfo(
                id="local",
                label=plugin_text(PLUGIN_DIR, "audio_target_local_speakers", ctx.lang),
                ready=True,
            ),
        ]

    async def play(
        self,
        src: ResolvedSource,
        target_id: str,
        start_pos_sec: float | None,
        ctx: PluginContext,
    ) -> dict[str, Any]:
        from .audio_manager import PLAYER_ERRORS, audio_manager
        # Streams haben keine sinnvolle Start-Position
        local_start = (
            start_pos_sec if (start_pos_sec and start_pos_sec > 0 and not src.is_stream) else None
        )
        try:
            result = await audio_manager.play(
                src.uri,
                state_key=src.state_key,
                start_pos_sec=local_start,
            )
        except PLAYER_ERRORS as exc:
            return {"success": False, "error": f"playback failed: {exc}"}

        return {
            "success": True,
            "label": src.label,
            "item": src.item,
            "uri": src.uri,
            "state_key": src.state_key,
            "is_stream": src.is_stream,
            "target": target_id,
            "resumed_at_sec": result["start_pos_sec"],
        }

    async def pause(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        from .audio_manager import audio_manager
        return await audio_manager.pause()

    async def resume(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        from .audio_manager import audio_manager
        return await audio_manager.resume()

    async def stop(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        from .audio_manager import audio_manager
        return await audio_manager.stop()

    async def stop_player(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        """``audio_manager`` plays nothing but the player's tracks: ``stop`` is already the player's stop."""
        return await self.stop(target_id, ctx)

    async def seek(
        self,
        target_id: str,
        position_sec: float,
        relative: bool = False,
        ctx: PluginContext | None = None,
    ) -> bool:
        from .audio_manager import audio_manager
        return await audio_manager.seek(float(position_sec), relative=relative)

    async def set_speed(
        self, target_id: str, factor: float, ctx: PluginContext | None = None
    ) -> bool:
        from .audio_manager import audio_manager
        try:
            return await audio_manager.set_speed(float(factor))
        except ValueError:
            return False

    async def play_queue(
        self,
        items: list[dict[str, str]],
        target_id: str,
        ctx: PluginContext,
        audio_type: str = "music",
        shuffle: bool = False,
    ) -> dict[str, Any]:
        # mpv hat keine builtin Playlist-API in unserem Wrapper — Local-
        # Channel ist primaer fuer Single-Track / Cron / Background-Tasks.
        return {
            "success": False,
            "target": target_id,
            "error": "Sequential playback not implemented for local channel",
        }

    async def status(self, target_id: str, ctx: PluginContext | None = None) -> dict[str, Any]:
        from .audio_manager import audio_manager
        return await audio_manager.status()
