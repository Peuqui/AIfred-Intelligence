"""Where the player plays and how it goes on: the target of a call, a resolved track routed to its sink, and resuming
a saved track with its pre-roll. One place for the tools (audio_play, audio_resume) and for the core's media library
(``library.py``: a channel's command to go on)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ....lib.logging_utils import log_message
from .player_settings import build_configured_resolver, load_player_settings

if TYPE_CHECKING:
    from ....lib.audio_channels import ResolvedSource
    from ....lib.plugin_base import PluginContext


def resolve_target(ctx: PluginContext, requested: str | None) -> str:
    """Determine output target.

    Priority:
      1. Explicit `requested` from the LLM ('local', 'browser:<id>', ...)
      2. Plugin config default if not 'auto'
      3. Auto from PluginContext.source
    """
    cfg = load_player_settings()
    default = str(cfg.get("targets", {}).get("default", "auto"))

    if requested:
        return requested

    if default != "auto":
        return default

    # Auto-routing from request origin. session_id/metadata sind
    # Pflichtfelder des PluginContext — keine getattr-Defensive.
    if ctx.source == "browser":
        return f"browser:{ctx.session_id}"
    if ctx.source == "freeecho2":
        # Room aus PluginContext.metadata (set by freeecho2_channel
        # process_inbound).
        room = str(ctx.metadata.get("room", ""))
        if room:
            return f"freeecho2:{room}"
        # Sollte nicht vorkommen (Channel setzt room immer) — sichtbar
        # machen statt still am Server-mpv zu landen.
        log_message("player: freeecho2 request without room metadata — routing to 'local'", "warning")
        return "local"
    if ctx.source in ("discord", "email", "telegram"):
        # Text channels — server-side mpv is the only option
        return "local"
    return "local"


async def route_play(
    ctx: PluginContext,
    src: ResolvedSource,
    target: str | None,
    start_pos_sec: float | None,
) -> dict[str, Any]:
    """Route a resolved audio source to the sink that ``can_handle()`` the resolved target_id and delegate
    ``play()`` to it. Single source of truth shared by audio_play and resuming."""
    from . import sinks

    target_id = resolve_target(ctx, target)
    channel = sinks.resolve(target_id)
    if channel is None:
        return {
            "success": False,
            "target": target_id,
            "error": (
                f"No output channel can handle target '{target_id}'. "
                f"Available channels: {[c.name for c in sinks.all_channels()]}"
            ),
        }

    # mpv-Save-Interval beim Local-Channel synchronisieren — die anderen
    # Channels haben keinen mpv-State.
    if channel.name == "local":
        from .audio_manager import audio_manager
        settings = load_player_settings()
        interval = settings.get("resume", {}).get("position_save_interval_sec", 60)
        audio_manager.configure_save_interval(int(interval))

    return await channel.play(src, target_id, start_pos_sec, ctx)


async def resume_saved(ctx: PluginContext, item: str | None, target: str | None, pre_roll_sec: float) -> dict[str, Any]:
    """Load ``item`` (else the most recently played unfinished track) from its saved position, ``pre_roll_sec``
    earlier where that makes sense (not for streams unless the settings ask for it, not for short files), routed to
    ``target`` (else the target of the call)."""
    from .audio_state import audio_state

    resume_cfg = load_player_settings().get("resume", {})
    pre_roll_streams = bool(resume_cfg.get("pre_roll_for_streams", False))
    min_dur_for_pre_roll = float(resume_cfg.get("min_audio_duration_for_pre_roll_sec", 60))

    key = item or audio_state.last_played_key()
    if not key:
        return {
            "success": False,
            "error": "no paused playback and no unfinished audio in state",
        }

    entry = audio_state.get(key)
    if not entry:
        return {"success": False, "error": f"no saved position for '{key}'"}

    saved_pos = float(entry.get("pos_sec", 0))
    duration = entry.get("duration_sec")

    # Resolve the state_key against the source registry so we get a
    # proper ResolvedSource (with label, is_stream, uri, …) — same
    # path audio_play takes. This is what makes browser routing work.
    try:
        resolver = build_configured_resolver()
        src = resolver.resolve(key)
    except ValueError as exc:
        return {"success": False, "error": f"cannot resolve '{key}': {exc}"}

    apply_pre_roll = pre_roll_sec > 0 and not (src.is_stream and not pre_roll_streams)
    if apply_pre_roll and duration is not None and duration < min_dur_for_pre_roll:
        apply_pre_roll = False
    start_pos = max(0.0, saved_pos - pre_roll_sec) if apply_pre_roll else saved_pos

    result = await route_play(ctx, src, target, start_pos)
    if not result.get("success"):
        return result

    # Augment the play-result with resume-specific bookkeeping
    started_pos = float(result.get("resumed_at_sec", 0.0))
    result.update({
        "method": "saved-position",
        "saved_pos_sec": saved_pos,
        "started_pos_sec": started_pos,
        "pre_roll_applied_sec": max(0.0, saved_pos - started_pos),
        "silent_reply": True,
    })
    return result
