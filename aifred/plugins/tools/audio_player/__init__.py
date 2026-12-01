"""Audio Player plugin — playback control with resume support.

Plays local audio files (folders mounted via NAS or local) and HTTP
streams (Internet radio). Tracks position in audio_state.json so users
can resume long audiobooks across pauses, restarts, and other media.

The LLM never sees raw paths or URLs — only labels from settings.json.
This is by design: see docs/de/architecture/audio-pipeline.md for the
SSRF/path-traversal threat model.

Output targets: local mpv, browser and the rooms of a channel's sink (see ``playback.resolve_target``). What the
plugin reports to the core: its endpoints (``api``), its library for the channels (``media_library``), the file area
its sources are chosen in (``file_areas``), its upkeep (``background_parts``).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ....lib.file_areas import ACTIONS, FileArea
from ....lib.function_calling import SILENT_REPLY, Tool
from ....lib.logging_utils import log_exception
from ....lib.plugin_base import (
    BackgroundPart,
    PluginApi,
    PluginContext,
    load_tool_description,
    load_tool_parameters,
    plugin_text,
)
from ....lib.security import TIER_READONLY, TIER_WRITE_DATA
from .api import router
from .audio_library import picker_root
from .library import PLAYER_LIBRARY, PlayerLibrary
from .player_settings import build_configured_resolver, build_configured_source_map, load_player_settings
from .playback import resolve_target, resume_saved, route_play
from .config import PLUGIN_DIR



def _finite_seconds(value: Any, field_name: str) -> tuple[float, str | None]:
    """Coerce an LLM-supplied seconds value to a finite float.

    ``json.loads`` accepts ``NaN``/``Infinity`` by default and a non-numeric
    string raises — both would reach mpv's seek unchecked. Returns (value, None)
    on success or (0.0, error_message) on invalid/non-finite input.
    """
    import math
    try:
        f = float(value)
    except (TypeError, ValueError):
        return 0.0, f"Invalid {field_name}: {value!r}"
    if not math.isfinite(f):
        return 0.0, f"{field_name} must be a finite number"
    return f, None


def _natural_key(p: str) -> list:
    """Natural-Order-Sortierschlüssel: 'CD 2' < 'CD 10' (ASCII: 10 < 2).
    Genutzt von _play_folder und dem audio_list-FS-Fallback."""
    import re as _re
    return [
        int(part) if part.isdigit() else part.lower()
        for part in _re.split(r"(\d+)", p)
    ]


@dataclass
class AudioPlayerPlugin:
    name: str = "audio_player"

    @property
    def api(self) -> PluginApi:
        # Its endpoints (api.py); the core mounts the router behind the login cookie and the plugin's switch.
        return PluginApi(router)

    @property
    def media_library(self) -> PlayerLibrary:
        # The channels' way to the positions and to going on (library.py); the core offers it only while on.
        return PLAYER_LIBRARY

    @property
    def file_areas(self) -> dict[str, FileArea]:
        # The sandbox the sources are chosen in, for the file requester (the area "audio"), curated in place —
        # folders, links to folders of the sandbox, files moved, uploaded or removed.
        return {"audio": FileArea(picker_root, ACTIONS)}

    def is_available(self) -> bool:
        return True

    def background_parts(self) -> dict[str, BackgroundPart]:
        """The player's own upkeep, while the plugin is on: the daily clean-out of finished positions and the
        index's incremental sync."""
        from .audio_index import sync_audio_index_task
        from .audio_state import cleanup_audio_state_task

        return {
            "audio_state_cleanup": BackgroundPart(cleanup_audio_state_task),
            "audio_index_sync": BackgroundPart(sync_audio_index_task),
        }

    async def on_switched_off(self) -> None:
        """Switching the player off ends what it plays."""
        from . import sinks

        await sinks.stop_everything()

    # Wer Audio STEUERN darf: wer dort ist, wo gespielt wird — der User am Bildschirm, ein Gerät mit eigenen
    # Lautsprechern (Kern-Use-Case "spiel Musik im Wohnzimmer"): Die Anfrage kommt von einer Senke, die sie als ihr
    # Ziel erkennt (``sinks.target_for``). Text-Kanäle und unbeaufsichtigte Trigger (scheduler/webhook/cron) erkennt
    # keine Senke; sie bekommen die Steuer-Tools gar nicht erst gelistet — eine Prompt-Injection aus einer Mail darf
    # kein nächtliches Audio-Blasting oder Stop-all auf beliebigen Speakern auslösen (A7). Die Tools bleiben bewusst
    # TIER_READONLY (sonst wäre der Puck auf TIER_COMMUNICATE raus) — das Gate läuft über die Herkunft, wie bei den
    # EPIM-Passwort-Writes (A8). Lese-Tools (status/list/search/targets) bleiben für alle Quellen verfügbar.

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        read_tools = [
            self._tool_status(ctx),
            self._tool_list(),
            self._tool_list_unfinished(),
            self._tool_targets(ctx),
            self._tool_search(),
        ]
        from . import sinks

        if sinks.target_for(ctx) is None:
            return read_tools
        return [
            self._tool_play(ctx),
            self._tool_play_folder(ctx),
            self._tool_pause(ctx),
            self._tool_resume(ctx),
            self._tool_stop(ctx),
            self._tool_seek(ctx),
            self._tool_skip(ctx),
            self._tool_speed(ctx),
            self._tool_index_rebuild(),
        ] + read_tools

    # ── Tool factories ───────────────────────────────────

    def _tool_play(self, ctx: PluginContext) -> Tool:
        async def _play(item: str, target: str | None = None, restart: bool = True) -> str:
            from .audio_state import audio_state
            try:
                resolver = build_configured_resolver()
                src = resolver.resolve(item)
            except ValueError as exc:
                return json.dumps({"success": False, "error": str(exc)})

            # Determine start position from saved state (unless restart).
            # Default for ``restart`` is True — Smart-Speaker convention:
            # "play X" starts from the beginning. For continue-from-saved-
            # position, the LLM either calls audio_resume() or sets
            # restart=False explicitly.
            start_pos: float | None = None
            if not restart and not src.is_stream:
                existing = audio_state.get(src.state_key)
                if existing and not existing.get("completed"):
                    start_pos = float(existing.get("pos_sec", 0)) or None

            result = await route_play(ctx, src, target, start_pos)
            # Audio startet — keine Sprach-Bestaetigung noetig (Smart-Speaker-
            # UX: User sagt "Spiele X" → X laeuft direkt, ohne dass der
            # Butler erklaert was er tut). send_reply respektiert das Flag
            # via outbound.metadata und skippt TTS-Render+Send.
            if isinstance(result, dict) and result.get("success"):
                result[SILENT_REPLY] = True
            return json.dumps(result)

        return Tool(
            name="audio_play",
            # READONLY: Audio-Wiedergabe ist operativ, nicht destruktiv —
            # ändert keine User-Daten, nur Player-State + Position-Save.
            # Ohne diesen Tier kann ein Sprach-Kanal auf TIER_COMMUNICATE (1)
            # das Tool nicht aufrufen → Voice-Steuerung wäre kaputt.
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_play")
            ),
            parameters=load_tool_parameters(__file__, "audio_play"),
            executor=_play,
        )

    def _tool_play_folder(self, ctx: PluginContext) -> Tool:
        """Sequential playback of all audio files in a folder, alphabetically."""

        async def _play_folder(
            folder: str,
            target: str | None = None,
            shuffle: bool = False,
        ) -> str:
            from ....lib.audio_channels import ALLOWED_EXTENSIONS

            # Parse "label" or "label/sub/path"
            if "/" in folder:
                label, sub = folder.split("/", 1)
                sub = sub.strip("/")
            else:
                label, sub = folder, ""

            # Resolve source — must be a local_folder, not an http_stream.
            sources = build_configured_source_map()
            cfg = sources.get(label)
            if cfg is None:
                available = list(sources.keys())
                return json.dumps({
                    "success": False,
                    "error": f"Unknown source label: '{label}'. Available: {available}",
                })
            if cfg.get("type") != "local_folder":
                return json.dumps({
                    "success": False,
                    "error": f"Source '{label}' is not a local folder (type={cfg.get('type')!r})",
                })

            root = Path(str(cfg.get("path", ""))).expanduser().resolve()
            if not root.is_dir():
                return json.dumps({
                    "success": False,
                    "error": f"Source path does not exist: {root}",
                })

            # Path-traversal guard (lib-SSOT, gleiches Muster wie der Resolver)
            from ....lib.file_browser import safe_subpath
            target_dir = safe_subpath(root, sub)
            if target_dir is None:
                return json.dumps({"success": False, "error": f"Path '{sub}' escapes source folder"})
            if not target_dir.is_dir():
                return json.dumps({
                    "success": False,
                    "error": f"Folder not found in '{label}': {sub or '(root)'}",
                })

            # Recursively gather audio files; sort with natural-order so
            # 'CD 1' < 'CD 2' < 'CD 10' (ASCII would order 1<10<2).
            files: list[str] = []
            for f in target_dir.rglob("*"):
                if not f.is_file():
                    continue
                if f.suffix.lower() not in ALLOWED_EXTENSIONS:
                    continue
                try:
                    rel = f.relative_to(root)
                except ValueError:
                    continue
                files.append(str(rel))

            files.sort(key=_natural_key)

            if shuffle:
                import random as _random
                _random.shuffle(files)

            if not files:
                return json.dumps({
                    "success": False,
                    "error": f"No audio files found in '{label}/{sub}'",
                })

            target_id = resolve_target(ctx, target)

            # Build channel-agnostic queue items. ``uri`` is the LOCAL
            # filesystem path — what mpv-based sinks (a channel's, local)
            # need directly. The browser channel transforms ``state_key``
            # to its REST endpoint internally (``/api/audio/file?key=…``).
            # Centralising the URL-form choice in each channel avoids the
            # earlier bug where the tool baked the browser-form URL for
            # every target (mpv saw "/api/..." as malformed URL → Connection
            # refused).
            queue_items: list[dict[str, str]] = []
            for rel_path in files:
                state_key = f"{label}/{rel_path}"
                local_uri = str(root / rel_path)
                queue_items.append({"state_key": state_key, "uri": local_uri})

            # audio_type fuer die ganze Queue aus dem Source ableiten
            # statt hartkodiert "music". Hoerbuecher-Folder soll als
            # "speech" laufen (richtige VU-Anzeige am Puck), Wecker-
            # Folder als "alarm" usw. Erste Datei bestimmt die Klasse —
            # ein Folder ist typisch homogen.
            from .audio_sources import resolve_audio_type
            source_default = str(cfg.get("audio_type", "music"))
            queue_audio_type = resolve_audio_type(
                label, files[0] if files else "",
                source_default=source_default,
            )

            from . import sinks
            channel = sinks.resolve(target_id)
            if channel is None:
                return json.dumps({
                    "success": False,
                    "target": target_id,
                    "error": f"No output channel can handle target '{target_id}'",
                })

            # shuffle=False: die Liste ist oben bereits (einmal) gemischt —
            # ein zweites Channel-Shuffle würde die zurückgegebene
            # files-Preview von der echten Abspielreihenfolge entkoppeln.
            result = await channel.play_queue(
                queue_items, target_id, ctx,
                audio_type=queue_audio_type,
                shuffle=False,
            )

            if not result.get("success"):
                return json.dumps({**result, "label": label, "folder": sub or "(root)"})

            return json.dumps({
                **result,
                "label": label,
                "folder": sub or "(root)",
                "files": files[:10] + (["..."] if len(files) > 10 else []),
                SILENT_REPLY: True,
            })

        return Tool(
            name="audio_play_folder",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_play_folder")
            ),
            parameters=load_tool_parameters(__file__, "audio_play_folder"),
            executor=_play_folder,
        )

    async def _dispatch_action(
        self,
        ctx: PluginContext,
        action: str,
        target: str | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Apply a Channel-method to one or many targets.

        ``action`` ist der Methoden-Name auf ``AudioOutputChannel`` (z.B.
        ``"pause"``, ``"stop"``, ``"set_speed"``).

        Target-Resolution (konsistent mit ``audio_play``):

        * ``None`` / ``""`` / ``"default"`` / ``"auto"`` → Auto-Target via
          ``resolve_target(ctx, None)``. Das ist das gleiche Target dem
          die Anfrage gilt (Wake an einem Gerät → <kanal>:<raum>; Browser-Tippeingabe
          → browser:<session>; CLI/Cron → local).
        * ``"all"`` → iteriert **alle** Channels' aktive Targets. Für
          „Stoppe alles" / „Mute everything".
        * ``"<channel>:<id>"`` (z.B. ``"<kanal>:wohnzimmer"``) → spezifisches
          Target. Channel wird per Registry resolved.
        """
        from . import sinks

        # Normalisiere Target-Strings
        if target is not None and not isinstance(target, str):
            target = str(target)
        if target is not None:
            target = target.strip()

        # "all" → alle Channels iterieren
        if target == "all":
            results: list[dict[str, Any]] = []
            for ch in sinks.all_channels():
                for tinfo in ch.list_targets(ctx):
                    method = getattr(ch, action)
                    try:
                        ok = await method(tinfo.id, **kwargs, ctx=ctx)
                    except Exception as exc:  # noqa: BLE001 — one target must not stop the others; reported and logged
                        log_exception(f"audio {action}: {tinfo.id} failed", exc)
                        results.append({"target": tinfo.id, "ok": False, "error": str(exc)})
                        continue
                    # Auch Falsy-Ergebnisse listen ("nichts lief auf diesem
                    # Target") — vorher verschwanden sie kommentarlos und
                    # "actions": [] las sich wie Erfolg.
                    results.append({"target": tinfo.id, "ok": bool(ok)})
            return {"success": True, "mode": "all", "actions": results}

        # Auto-Target — None, leer, "default", "auto" → resolve aus ctx
        if target in (None, "", "default", "auto"):
            target = resolve_target(ctx, None)

        channel = sinks.resolve(target) if target else None
        if channel is None:
            return {
                "success": False,
                "target": target,
                "error": (
                    f"No output channel for target '{target}'. "
                    f"Use audio_targets() to see valid IDs, or 'all' to "
                    f"affect every active stream."
                ),
            }
        method = getattr(channel, action)
        ok = await method(target, **kwargs, ctx=ctx)
        return {"success": True, "target": target, "ok": bool(ok)}

    def _tool_pause(self, ctx: PluginContext) -> Tool:
        async def _pause(target: str | None = None) -> str:
            return json.dumps(await self._dispatch_action(ctx, "pause", target))

        return Tool(
            name="audio_pause",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_pause")
            ),
            parameters=load_tool_parameters(__file__, "audio_pause"),
            executor=_pause,
        )

    def _tool_resume(self, ctx: PluginContext) -> Tool:
        async def _resume(item: str | None = None, target: str | None = None) -> str:
            """Smart resume — handles three cases with one call:

            1. item explicitly passed → load that specific state_key from
               saved position (with pre-roll for audiobooks) on the routed
               output target.
            2. Some channel has a paused stream (and no item passed) →
               unpause that one. Fast path, no fresh I/O.
            3. Player stopped/idle → fall back to the most recently played
               unfinished item from audio_state, with pre-roll, routed to
               the appropriate target.
            """
            from . import sinks

            # Case 2: fast path for paused stream unpause. Only when caller
            # didn't ask for a specific item. Explicit item always means
            # "load this from saved pos" — even if something else is paused,
            # that something is to be replaced.
            if not item:
                if target:
                    ch = sinks.resolve(target)
                    if ch is not None:
                        ok = await ch.resume(target, ctx=ctx)
                        if ok:
                            return json.dumps({
                                "success": True, "resumed": True,
                                "method": "unpause", "target": target,
                                SILENT_REPLY: True,
                            })
                else:
                    # Iterate all channels, unpause the first that has a paused stream
                    for ch in sinks.all_channels():
                        for tinfo in ch.list_targets(ctx):
                            try:
                                ok = await ch.resume(tinfo.id, ctx=ctx)
                            except Exception as exc:  # noqa: BLE001 — one target must not stop the next; logged
                                log_exception(f"audio_resume: {tinfo.id} failed", exc)
                                continue
                            if ok:
                                return json.dumps({
                                    "success": True, "resumed": True,
                                    "method": "unpause", "target": tinfo.id,
                                    SILENT_REPLY: True,
                                })

            # Case 1 + 3: load from saved position with pre-roll, routed
            # to the appropriate output (browser/local/a channel's room).
            pre_roll = float(load_player_settings().get("resume", {}).get("pre_roll_sec", 7))
            return json.dumps(await resume_saved(ctx, item, target, pre_roll))

        return Tool(
            name="audio_resume",
            # Audio-Wiedergabe ist operativ, nicht destruktiv. Ohne dies
            # kann ein Sprach-Kanal das Tool nicht nutzen.
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_resume")
            ),
            parameters=load_tool_parameters(__file__, "audio_resume"),
            executor=_resume,
        )

    def _tool_stop(self, ctx: PluginContext) -> Tool:
        async def _stop(target: str | None = None) -> str:
            return json.dumps(await self._dispatch_action(ctx, "stop", target))

        return Tool(
            name="audio_stop",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_stop")
            ),
            parameters=load_tool_parameters(__file__, "audio_stop"),
            executor=_stop,
        )

    def _tool_seek(self, ctx: PluginContext) -> Tool:
        async def _seek(position_sec: float, target: str | None = None) -> str:
            pos, err = _finite_seconds(position_sec, "position_sec")
            if err:
                return json.dumps({"success": False, "error": err})
            result = await self._dispatch_action(
                ctx, "seek", target, position_sec=pos, relative=False,
            )
            result["position_sec"] = pos
            return json.dumps(result)

        return Tool(
            name="audio_seek",
            tier=TIER_READONLY,
            description=load_tool_description(__file__, "audio_seek"),
            parameters=load_tool_parameters(__file__, "audio_seek"),
            executor=_seek,
        )

    def _tool_skip(self, ctx: PluginContext) -> Tool:
        async def _skip(delta_sec: float, target: str | None = None) -> str:
            delta, err = _finite_seconds(delta_sec, "delta_sec")
            if err:
                return json.dumps({"success": False, "error": err})
            result = await self._dispatch_action(
                ctx, "seek", target, position_sec=delta, relative=True,
            )
            result["delta_sec"] = delta
            return json.dumps(result)

        return Tool(
            name="audio_skip",
            tier=TIER_READONLY,
            description=load_tool_description(__file__, "audio_skip"),
            parameters=load_tool_parameters(__file__, "audio_skip"),
            executor=_skip,
        )

    def _tool_speed(self, ctx: PluginContext) -> Tool:
        async def _speed(factor: float, target: str | None = None) -> str:
            # Gleiche Lücke wie bei seek/skip: json.loads akzeptiert
            # NaN/Infinity, eine Senke reicht es roh an mpv-IPC durch.
            value, err = _finite_seconds(factor, "factor")
            if err:
                return json.dumps({"success": False, "error": err})
            result = await self._dispatch_action(
                ctx, "set_speed", target, factor=value,
            )
            result["speed"] = value
            return json.dumps(result)

        return Tool(
            name="audio_speed",
            tier=TIER_READONLY,
            description=load_tool_description(__file__, "audio_speed"),
            parameters=load_tool_parameters(__file__, "audio_speed"),
            executor=_speed,
        )

    def _tool_status(self, ctx: PluginContext) -> Tool:
        async def _status(target: str | None = None) -> str:
            from . import sinks
            if target:
                ch = sinks.resolve(target)
                if ch is None:
                    return json.dumps({"error": f"unknown target: {target}"})
                return json.dumps(await ch.status(target, ctx=ctx))
            # Sammle Status aller Channels' Targets
            statuses: list[dict[str, Any]] = []
            for ch in sinks.all_channels():
                for tinfo in ch.list_targets(ctx):
                    try:
                        st = await ch.status(tinfo.id, ctx=ctx)
                    except Exception as exc:  # noqa: BLE001 — one target must not cost the others' status; reported and logged
                        log_exception(f"audio_status: {tinfo.id} failed", exc)
                        st = {"error": str(exc)}
                    st["target"] = tinfo.id
                    statuses.append(st)
            return json.dumps({"targets": statuses})

        return Tool(
            name="audio_status",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_status")
            ),
            parameters=load_tool_parameters(__file__, "audio_status"),
            executor=_status,
        )

    def _tool_list(self) -> Tool:
        async def _list(
            source: str | None = None,
            subdir: str | None = None,
            limit: int | None = None,
        ) -> str:
            # limit=None (default) → return ALL files. The token-budget cap
            # in tool_output_cap.py protects the context if the result is huge.
            # Caller can pass an explicit limit to cap earlier.
            resolver = build_configured_resolver()
            if source is None:
                # Top-level: just list configured sources + per-source counts
                from .audio_index import audio_index
                stats = audio_index.stats()
                sources = resolver.list_sources()
                for s in sources:
                    s["indexed"] = stats["per_source"].get(s["label"], 0)
                return json.dumps({"sources": sources})

            # Prefer index lookup (fast, scales to 100k+ files); fall back
            # to filesystem rglob when index is empty for this source.
            from ....lib.audio_channels import ALLOWED_EXTENSIONS
            from .audio_index import audio_index
            stats = audio_index.stats()
            if stats["per_source"].get(source, 0) > 0:
                rows = audio_index.list_subdir(source, subdir or "", limit=limit)
                items = [r["rel_path"] for r in rows]
                return json.dumps({
                    "source": source,
                    "subdir": subdir or "",
                    "items": items,
                    "count": len(items),
                    "indexed": stats["per_source"][source],
                    "via": "index",
                })

            # Fallback: live filesystem walk (bounded by subdir if given).
            # Use the resolver (filesystem-discovery + http_streams) instead
            # of just settings.json, so we can give precise error messages:
            # - source unknown → list available sources
            # - source is http_stream → tell user it's not browsable
            available = [s["label"] for s in resolver.list_sources()]
            if source not in available:
                return json.dumps({
                    "source": source, "items": [], "count": 0,
                    "error": (
                        f"Unknown source: '{source}'. "
                        f"Available top-level sources: {available} "
                        f"(case-sensitive!). For a free-text search across "
                        f"ID3-tags (artist/album/title), filenames and "
                        f"sub-folders use audio_search(query='{source}') — "
                        f"that's case-insensitive and matches what the user "
                        f"actually meant. '{source}' may live as a sub-folder "
                        f"or genre tag inside one of the available sources."
                    ),
                })
            src_info: dict = next(
                (s for s in resolver.list_sources() if s["label"] == source),
                {},
            )
            if src_info.get("type") != "local_folder":
                return json.dumps({
                    "source": source, "items": [], "count": 0,
                    "error": (
                        f"Source '{source}' is an http_stream, not a folder. "
                        f"Use audio_play(item='{source}') to play it directly."
                    ),
                })
            from ....lib.file_browser import safe_subpath
            source_root = Path(str(src_info["target"])).expanduser().resolve()
            # Traversal-Guard über die lib-SSOT (gleiches Muster wie Resolver
            # und _play_folder — dieser FS-Fallback rglob'te früher überall hin)
            root = safe_subpath(source_root, subdir or "")
            if root is None:
                return json.dumps({
                    "source": source, "items": [], "count": 0,
                    "error": f"Path '{subdir}' escapes source folder",
                })
            if not root.is_dir():
                return json.dumps({
                    "source": source, "items": [], "count": 0,
                    "error": f"path not found: {root}",
                })
            items = [
                str(p.relative_to(root))
                for p in root.rglob("*")
                if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS
            ]
            # Erst sortieren (Natural-Order wie _play_folder: 'CD 2' vor
            # 'CD 10'), DANN limitieren — vorher brach der Walk mitten in
            # Dateisystem-Reihenfolge ab und lieferte eine willkürliche
            # Teilmenge statt der ersten N.
            items.sort(key=_natural_key)
            truncated = limit is not None and limit > 0 and len(items) > limit
            if truncated:
                items = items[:limit]
            return json.dumps({
                "source": source,
                "subdir": subdir or "",
                "items": items,
                "count": len(items),
                "truncated": truncated,
                "via": "filesystem (no index)",
            })

        return Tool(
            name="audio_list",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_list")
            ),
            parameters=load_tool_parameters(__file__, "audio_list"),
            executor=_list,
        )

    def _tool_search(self) -> Tool:
        async def _search(query: str, source: str | None = None, limit: int | None = None) -> str:
            from .audio_index import audio_index
            # limit=None → all matches. Token-budget cap in tool_output_cap.py
            # protects the context if a query yields very many hits.
            rows = audio_index.search(query=query, source=source, limit=limit)
            results = [
                {
                    "state_key": f"{r['source']}/{r['rel_path']}",
                    "source": r["source"],
                    "rel_path": r["rel_path"],
                    "filename": r["filename"],
                    "artist": r.get("artist"),
                    "album": r.get("album"),
                    "title": r.get("title"),
                    "year": r.get("year"),
                    "genre": r.get("genre"),
                    "duration_sec": r.get("duration"),
                }
                for r in rows
            ]
            return json.dumps({
                "query": query,
                "source": source,
                "count": len(results),
                "results": results,
            })

        return Tool(
            name="audio_search",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_search")
            ),
            parameters=load_tool_parameters(__file__, "audio_search"),
            executor=_search,
        )

    def _tool_index_rebuild(self) -> Tool:
        async def _rebuild(source: str | None = None, force: bool = False) -> str:
            import functools
            from . import config
            from .audio_index import audio_index
            from .audio_sources import build_source_map
            # Local folders are auto-discovered from config.MEDIA_AUDIO_DIR — the
            # settings.json "sources" block only holds http_streams (not
            # indexable). Same source map the UI rebuild uses.
            local = {
                k: v for k, v in build_source_map(config.MEDIA_AUDIO_DIR, {}).items()
                if v.get("type") == "local_folder"
            }
            if source is not None and source not in local:
                return json.dumps({
                    "error": f"Unknown local source: {source}",
                    "available": sorted(local),
                })
            targets = {source: local[source]} if source else local
            results = []
            for label, src_cfg in targets.items():
                path = src_cfg.get("path", "")
                if not path:
                    continue
                # Run scan in thread to avoid blocking the event loop
                # (NFS scan can take minutes for large mounts)
                loop = asyncio.get_running_loop()
                stats = await loop.run_in_executor(
                    None,
                    functools.partial(audio_index.scan_source, label, path, force=force),
                )
                results.append({
                    "source": label,
                    "scanned": stats.scanned,
                    "inserted": stats.inserted,
                    "updated": stats.updated,
                    "deleted": stats.deleted,
                    "errors": stats.errors,
                    "elapsed_sec": round(stats.elapsed_sec, 1),
                    "force": force,
                })
            return json.dumps({"results": results, "total_sources": len(results)})

        return Tool(
            name="audio_index_rebuild",
            tier=TIER_WRITE_DATA,
            description=(
                load_tool_description(__file__, "audio_index_rebuild")
            ),
            parameters=load_tool_parameters(__file__, "audio_index_rebuild"),
            executor=_rebuild,
        )

    def _tool_list_unfinished(self) -> Tool:
        async def _list_unfinished() -> str:
            from .audio_state import audio_state
            return json.dumps({"items": audio_state.list_unfinished()})

        return Tool(
            name="audio_list_unfinished",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "audio_list_unfinished")
            ),
            parameters=load_tool_parameters(__file__, "audio_list_unfinished"),
            executor=_list_unfinished,
        )

    def _tool_targets(self, ctx: PluginContext) -> Tool:
        async def _targets() -> str:
            from . import sinks
            targets = sinks.all_targets(ctx)
            # Browser-Target unterdrücken wenn die Anfrage nicht von einem
            # Browser kommt (sonst meldet jeder Channel-Listener das mit).
            if ctx.source != "browser":
                targets = [t for t in targets if not t.id.startswith("browser")]
            available = [
                {"id": t.id, "label": t.label, "ready": t.ready} for t in targets
            ]
            default = resolve_target(ctx, None)
            return json.dumps({"available": available, "default": default})

        return Tool(
            name="audio_targets",
            tier=TIER_READONLY,
            description=load_tool_description(__file__, "audio_targets"),
            parameters=load_tool_parameters(__file__, "audio_targets"),
            executor=_targets,
        )

    # ── ToolPlugin Protocol ──────────────────────────────

    def get_prompt_instructions(self, lang: str, granted_tools: set[str]) -> str:
        # Kein Hardcoding — atomare Fragmente in prompts/<de|en>/ beim Plugin.
        from ....lib.plugin_base import load_plugin_instructions
        return load_plugin_instructions(self, lang, granted_tools)

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        from ....lib.formatting import format_number

        def _num(value: Any, decimals: int = 0) -> str:
            # LLM-Args können Nicht-Zahlen sein; Status-Rendering darf nie werfen.
            try:
                return format_number(float(value), decimals, locale=lang)
            except (TypeError, ValueError):
                return str(value)

        if tool_name == "audio_play":
            return plugin_text(PLUGIN_DIR, "tool_audio_play", lang, item=tool_args.get("item", "?"))
        if tool_name == "audio_play_folder":
            return plugin_text(PLUGIN_DIR, "tool_audio_play_folder", lang, folder=tool_args.get("folder", "?"))
        if tool_name == "audio_pause":
            return plugin_text(PLUGIN_DIR, "tool_audio_pause", lang)
        if tool_name == "audio_resume":
            it = tool_args.get("item")
            if it:
                return plugin_text(PLUGIN_DIR, "tool_audio_resume_item", lang, item=it)
            return plugin_text(PLUGIN_DIR, "tool_audio_resume", lang)
        if tool_name == "audio_stop":
            return plugin_text(PLUGIN_DIR, "tool_audio_stop", lang)
        if tool_name == "audio_seek":
            return plugin_text(PLUGIN_DIR, "tool_audio_seek", lang, position=_num(tool_args.get("position_sec", 0)))
        if tool_name == "audio_skip":
            d = tool_args.get("delta_sec", 0)
            try:
                sign = "+" if float(d) >= 0 else ""
            except (TypeError, ValueError):
                sign = ""
            return plugin_text(PLUGIN_DIR, "tool_audio_skip", lang, delta=f"{sign}{_num(d)}")
        if tool_name == "audio_speed":
            return plugin_text(PLUGIN_DIR, "tool_audio_speed", lang, factor=_num(tool_args.get("factor", 1), 2))
        if tool_name == "audio_status":
            return plugin_text(PLUGIN_DIR, "tool_audio_status", lang)
        if tool_name == "audio_list":
            return plugin_text(PLUGIN_DIR, "tool_audio_list", lang)
        if tool_name == "audio_search":
            return plugin_text(PLUGIN_DIR, "tool_audio_search", lang, query=str(tool_args.get("query", ""))[:50])
        if tool_name == "audio_list_unfinished":
            return plugin_text(PLUGIN_DIR, "tool_audio_list_unfinished", lang)
        if tool_name == "audio_targets":
            return plugin_text(PLUGIN_DIR, "tool_audio_targets", lang)
        if tool_name == "audio_index_rebuild":
            return plugin_text(PLUGIN_DIR, "tool_audio_index_rebuild", lang)
        return ""


plugin = AudioPlayerPlugin()
