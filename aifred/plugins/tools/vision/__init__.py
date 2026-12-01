"""Vision Tool Plugin — Snapshot/Analyze/Watch/Enroll over registered frame sources.

LLM-facing API of the vision pipeline. Heavy lifting (frame capture,
motion detection, face recognition, VLM call) lives in
``aifred.lib.frame_sources`` / ``vision_filters`` / ``vision_analyzer``
/ ``vision_watcher`` — this plugin is just the glue that wraps those
in ``Tool``-instances.

VLM-calls go via Ollama as a side-channel (independent from the active
chat backend on llama-swap) so a snapshot-analyse never swaps out the
running chat model. Settings are loaded fresh per call from
``settings.json`` so the user can tweak prompt/model/thresholds from
the plugin manager without restarting.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ....lib.bubble import ToolBubble
from ....lib.frame_sources import (
    get as get_source,
    list_all as list_all_sources,
    rescan as rescan_sources,
)
from ....lib.function_calling import Tool
from ....lib.api.app import vision_api, vision_privacy_api
from ....lib.plugin_base import BackgroundPart, CredentialField, NumberRange, PluginApi, PluginContext, load_tool_description, load_tool_parameters
from ....lib.security import TIER_READONLY, TIER_WRITE_DATA, senders_verified
from ....lib.upload_files import UploadFolder
from ....lib.vision_analyzer import (
    DEFAULT_KEEP_ALIVE,
    DEFAULT_NUM_CTX,
    analyze_sequence,
)
from ....lib.vigilantia import vision_mode
from ....lib.vision_cleanup import (
    DEFAULT_RETENTION_DAYS,
    GC_FORM_KEYS,
    RETENTION_DAYS_RANGE,
    RETENTION_FORM_KEY,
    SWITCH_VALUES,
    cleanup_form_values,
    save_cleanup_form_values,
)
from ....lib.vision_film import cluster_films
from ....lib.gpu_release import GpuReleaseItem, GpuReleaseResult
from ....lib.vision_filters import face_detect
from ....lib.vision_filters.face_detect import get_default_detector
from ....lib.vision_filters.face_worker import ITEM as FACE_WORKER_ITEM
from ....lib.vision_gpu_select import resolve_gpu_id
from ....lib.vision_settings import VISION_SETTINGS_PATH, load_vision_settings
from ....lib.vision_store import VisionStore
from ....lib.camera_utils import (
    TOOLCALL_IMAGES_DIR,
    VIGILANTIA_DIR,
    VIGILANTIA_URL,
    annotate_frame,
    jpeg_size,
    resolve_source_alias,
    resolve_source_label,
    slugify_for_filename,
    source_overlay_label,
)
from ....lib.vision_utils import (
    filename_timestamp,
    get_image_url,
    is_video_file,
    save_image_to_file,
)
from ....lib.vision_watch_types import WatchConfig
from ....lib.vision_watcher import VisionWatcher, get_default_watcher
from .bubble import tool_bubble


logger = logging.getLogger(__name__)

def _watch_config_from_settings(overrides: dict[str, Any] | None = None) -> WatchConfig:
    """``WatchConfig`` aus der Sektion ``watch`` der settings.json; was dort
    fehlt, kommt aus den ``WatchConfig``-Defaults (SSOT in config.py)."""
    merged: dict[str, Any] = dict(load_vision_settings().get("watch", {}))
    if overrides:
        merged.update(overrides)
    defaults = WatchConfig()

    def _get(key: str, default: Any) -> Any:
        value = merged.get(key)
        return default if value is None else value

    return WatchConfig(
        fps=float(_get("fps", _get("default_fps", defaults.fps))),
        motion_min_area_ratio=float(
            _get("motion_min_area_ratio", defaults.motion_min_area_ratio)
        ),
        motion_history_frames=int(
            _get("motion_history_frames", defaults.motion_history_frames)
        ),
        motion_var_threshold=float(
            _get("motion_var_threshold", defaults.motion_var_threshold)
        ),
        motion_warmup_frames=int(
            _get("motion_warmup_frames", defaults.motion_warmup_frames)
        ),
        motion_ego_shift_px=float(
            _get("motion_ego_shift_px", defaults.motion_ego_shift_px)
        ),
        min_event_interval_sec=float(
            _get("min_event_interval_sec", defaults.min_event_interval_sec)
        ),
        save_event_frames=bool(_get("save_event_frames", defaults.save_event_frames)),
        run_face_detect_on_motion=bool(
            _get("run_face_detect_on_motion", defaults.run_face_detect_on_motion)
        ),
        run_person_detect_on_motion=bool(
            _get("run_person_detect_on_motion", defaults.run_person_detect_on_motion)
        ),
        motion_gated=bool(_get("motion_gated", defaults.motion_gated)),
    )


def _store() -> VisionStore:
    return VisionStore()


def _watcher(store: VisionStore | None = None) -> VisionWatcher:
    return get_default_watcher(store or _store())


def _err(msg: str, **extra: Any) -> str:
    return json.dumps({"success": False, "error": msg, **extra})


def _ok(**payload: Any) -> str:
    return json.dumps({"success": True, **payload})


def _film_urls(source_id: str, cluster_id: str) -> dict[str, list[str]]:
    """URLs of a happening's burst films by lens ("wide", "zoom"), one per burst in time order; {} when it has none."""
    urls: dict[str, list[str]] = {}
    for clip in cluster_films(source_id, cluster_id):
        urls.setdefault(clip.lens, []).append(clip.url)
    return urls


class _FaceWorkerOnCards:
    """The face worker (InsightFace in a process of its own) as an item of the GPU release API: what it holds and
    ending it. Asks the running detector only, never builds one."""

    def holders(self) -> list[dict[str, object]]:
        detector = face_detect.running_detector()
        return detector.worker.holders() if detector is not None else []

    def release(self, *, force: bool, reason: str) -> GpuReleaseResult:
        detector = face_detect.running_detector()
        if detector is None:
            return GpuReleaseResult(FACE_WORKER_ITEM, "not_running", "nothing runs")
        return detector.worker.release(force=force, reason=reason)


@dataclass
class VisionPlugin:
    name: str = "vision"

    @property
    def upload_folders(self) -> list[UploadFolder]:
        """The camera's pictures and films (toolcall/<session>/ goes with the session's chat; a channel may send
        them) and the face crops of the recognized persons (shown side by side in a message's gallery)."""
        from ....lib.face_crop_store import FaceCropStore, get_default_store

        return [
            UploadFolder(VIGILANTIA_URL, VIGILANTIA_DIR, "vigilantia_images", True,
                         session_parent=TOOLCALL_IMAGES_DIR, sendable=True),
            UploadFolder(FaceCropStore.URL_PREFIX, get_default_store().base_dir, "face_crops", True, thumbnails=True),
        ]

    @property
    def gpu_release_items(self) -> dict[str, GpuReleaseItem]:
        """GPU-Orc frees the card of the face worker (``GET /api/gpu/holders``, ``POST /api/gpu/release``)."""
        return {FACE_WORKER_ITEM: _FaceWorkerOnCards()}

    @property
    def api(self) -> PluginApi:
        # Its endpoints still live in the core (lib/api) until its code moves here; the core mounts them through this
        # report like any plugin's, behind the login cookie and its switch. Seeing and deleting what it stored about
        # people (events, persons) stays possible with the plugin off: its privacy endpoints.
        return PluginApi(vision_api, privacy=vision_privacy_api)

    def is_available(self) -> bool:
        # Plugin is always loadable — individual tools fail gracefully
        # when no source is registered. Settings file presence is sufficient.
        return VISION_SETTINGS_PATH.exists()

    @property
    def credential_fields(self) -> list[CredentialField]:
        """The cleanup's three values (retention, delete after it, describe at night): their only place, also
        reachable with the plugin off (the daily deleting is a privacy part and runs then too)."""
        switch_options = [(value, f"vision_cleanup_switch_{value}") for value in SWITCH_VALUES]
        return [
            CredentialField(env_key=RETENTION_FORM_KEY, label_key="vision_cred_retention_days",
                            default=str(DEFAULT_RETENTION_DAYS), number=NumberRange(*RETENTION_DAYS_RANGE, integer=True)),
            CredentialField(env_key=GC_FORM_KEYS["gc_prune"], label_key="vision_cred_gc_prune",
                            default=SWITCH_VALUES[0], options=switch_options),
            CredentialField(env_key=GC_FORM_KEYS["gc_describe"], label_key="vision_cred_gc_describe",
                            default=SWITCH_VALUES[0], options=switch_options),
        ]

    def _load_settings(self) -> dict[str, str]:
        return cleanup_form_values()

    def _save_settings(self, settings: dict[str, str]) -> None:
        save_cleanup_form_values(settings)

    def background_parts(self) -> dict[str, BackgroundPart]:
        """The supervisor of the cameras' schedules, while the plugin is on; the daily garbage collection, which deletes
        the pictures and events past their retention, with the plugin off too (a privacy part; its describing step
        checks the switch itself, lib/vision_cleanup.py)."""
        from ....lib.vision_autostart import schedule_supervisor
        from ....lib.vision_cleanup import vision_gc_task

        return {
            "vision_supervisor": BackgroundPart(schedule_supervisor),
            "vision_gc": BackgroundPart(vision_gc_task, privacy=True),
        }

    async def on_switched_off(self) -> None:
        """Switching the vision off disarms the eye first: no watcher may keep watching."""
        from ....lib.vigilantia import set_armed

        await set_armed(False)

    async def on_startup(self) -> None:
        """The server starts: the background watchers of the cameras with auto_start, before the first request. Runs
        with the plugin off too and then starts nothing (start_all_background_watchers checks the plugin and the
        armed eye itself)."""
        from ....lib.vision_autostart import start_all_background_watchers

        await start_all_background_watchers()

    async def on_shutdown(self) -> None:
        """The server shuts down: every watch ends, then the shared snap and AI clients of the cameras log out
        (a Reolink logout frees the session; without it every restart left one behind and filled the camera's
        "max session" quota)."""
        from ....lib.logging_utils import log_exception

        try:
            await get_default_watcher().shutdown()
        except Exception as exc:  # noqa: BLE001 — shutting down: the camera logout below must still run
            log_exception("Shutdown: vision watcher", exc)
        from ....lib.vision_snap import close_clients

        await close_clients()

    def get_prompt_instructions(
        self, lang: str, granted_tools: set[str]
    ) -> str:
        # Kein Hardcoding — atomare Fragmente pro Tool in prompts/<de|en>/.
        from ....lib.plugin_base import load_plugin_instructions
        return load_plugin_instructions(self, lang, granted_tools)

    # Every tool of the plugin: each has a status line (i18n key ``tool_<name>``), and the plugin reads the bubble's
    # parts from their results (tool_bubble).
    _TOOLS = frozenset({
        "vision_list_sources", "vision_rescan_sources", "vision_capture", "vision_analyze", "vision_enroll_face",
        "vision_start_watch", "vision_stop_watch", "vision_list_active_watches", "vision_query_events",
    })

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        from ....lib.i18n import t
        return t(f"tool_{tool_name}", lang=lang) if tool_name in self._TOOLS else ""

    def tool_bubble(self, tool_name: str, result: str) -> ToolBubble | None:
        """The pictures, films and VLM descriptions one of its tools' results adds to the bubble (``bubble.py``)."""
        return tool_bubble(result) if tool_name in self._TOOLS else None

    # Who may see camera pictures (capture, analyze, the event chronicle): a source whose every sender is verified
    # (security.senders_verified: the user at the screen, and each channel that says so of itself — the voice puck,
    # Telegram and Discord with their numeric sender allowlist that fails closed; Peuqui 12.11.2026), so the request
    # comes from the owner as in the browser. E-mail does not get the capture tools at all: its allowlist knows "*" and
    # domains, and the sender (From) can be forged; a prompt injected by a mail must not get an eye on the cameras
    # (A2), not even when the mail claims the owner as its sender. A source gate instead of the WRITE_DATA tier,
    # because the puck runs on TIER_COMMUNICATE and would be locked out with it (pattern A7).
    # Watch/enroll control stays WRITE_DATA (browser only).

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        tools = [
            self._tool_list_sources(ctx),
            self._tool_rescan_sources(ctx),
        ]
        if senders_verified(ctx.source):
            tools += [
                self._tool_capture(ctx),
                self._tool_analyze(ctx),
                self._tool_query_events(ctx),
            ]
        tools += [
            self._tool_enroll_face(ctx),
            self._tool_start_watch(ctx),
            self._tool_stop_watch(ctx),
            self._tool_list_active_watches(ctx),
        ]
        return tools

    # ── list_sources ─────────────────────────────────────────────

    def _tool_list_sources(self, ctx: PluginContext) -> Tool:
        async def _exec() -> str:
            from ....lib.camera_utils import resolve_source_label
            sources = []
            for src in list_all_sources():
                info = src.info()
                # User-facing Anzeigename über die SSoT (Alias > display_name >
                # source_id) — der Agent sieht "Büro" statt
                # "OmniVision Technologies, Inc. USB Camera".
                sources.append({
                    "source_id": info.source_id,
                    "source_name": resolve_source_label(info.source_id),
                    "hardware_name": info.display_name,
                    "kind": info.kind,
                    "width": info.width,
                    "height": info.height,
                    "fps": info.fps,
                    "available": info.available,
                    "position": info.position,
                    "prompt_context": info.prompt_context,
                })
            return _ok(count=len(sources), sources=sources)

        return Tool(
            name="vision_list_sources",
            description=load_tool_description(__file__, "vision_list_sources"),
            parameters=load_tool_parameters(__file__, "vision_list_sources"),
            executor=_exec,
            tier=TIER_READONLY,
        )

    # ── rescan_sources ───────────────────────────────────────────

    def _tool_rescan_sources(self, ctx: PluginContext) -> Tool:
        async def _exec() -> str:
            rescan_sources()
            sources = list_all_sources()
            return _ok(
                count=len(sources),
                ids=[s.source_id for s in sources],
                available=[s.source_id for s in sources if s.is_available()],
            )

        return Tool(
            name="vision_rescan_sources",
            description=load_tool_description(__file__, "vision_rescan_sources"),
            parameters=load_tool_parameters(__file__, "vision_rescan_sources"),
            executor=_exec,
            tier=TIER_READONLY,
        )

    # ── capture ──────────────────────────────────────────────────

    def _tool_capture(self, ctx: PluginContext) -> Tool:
        async def _exec(source_id: str, duration_s: float = 0.0, interval_s: float = 0.5) -> str:
            from ....lib.user_error import Invalid, Missing
            from ....lib.vision_capture import grab_frame, output_chain
            from ....lib.vision_film import FilmEncodeError
            from ....lib.vision_recording import record_film
            from ....lib.camera_utils import resolve_source_id
            # LLMs übergeben gern den Anzeigenamen ("Büro") — auflösen wie in vision_analyze.
            source_id = resolve_source_id(source_id)
            source = get_source(source_id)
            if source is None:
                return _err(f"unknown source: {source_id}")
            if not source.is_available():
                return _err(f"source not available: {source_id}")
            if float(duration_s) > 0:
                try:
                    recording = await record_film(source_id, float(duration_s), float(interval_s))
                except Invalid as e:  # outside the limits of config.py: the model learns them from the message
                    return _err(str(e))
                except (RuntimeError, TimeoutError, FilmEncodeError, Missing) as e:  # no frame from the camera, or ffmpeg failed
                    return _err(f"recording failed: {e}")
                return _ok(
                    source_id=source_id,
                    source_name=resolve_source_label(source_id),
                    film_url=get_image_url(recording.path),
                    n_frames=recording.n_frames,
                    duration_s=round(recording.duration_s, 1),
                    fps=round(recording.fps, 2),
                )
            try:
                frame = await grab_frame(source_id)
            except (RuntimeError, TimeoutError, Missing) as e:  # no frame from the camera
                return _err(f"snapshot failed: {e}")
            # The picture goes out through the output chain (zone blackout, then the documentation overlay with name,
            # location and capture time): the same picture is what the user sees AND what vision_analyze later sends
            # to the VLM (one artifact everywhere — SSOT).
            finalized = await output_chain(source_id).finalize(frame, save=False)
            image = finalized.output
            width, height = await asyncio.to_thread(jpeg_size, image.image_bytes)
            result: dict[str, Any] = {
                "source_id": source_id,
                "source_name": resolve_source_label(source_id),
                "n_frames": 1,
                "timestamp": image.timestamp.isoformat(timespec="seconds"),
                "width": width,
                "height": height,
            }
            if ctx.session_id:
                # Filename: <kamera-alias>_<YYYY-MM-DD_HH-MM-SS_mmm>.jpg — readable date/time + ms (unique within the
                # per-session folder, no uuid). The subfolder (toolcall/) already encodes the type.
                alias = slugify_for_filename(resolve_source_alias(source_id, fallback="cam"))
                try:
                    path = save_image_to_file(
                        image.image_bytes, ctx.session_id, f"{alias}_{filename_timestamp(image.timestamp)}.jpg",
                        base_dir=TOOLCALL_IMAGES_DIR,
                    )
                    # image_urls: shown in the bubble (bubble.py); image_url: what stays in the history. No markdown echo.
                    result["image_urls"] = [get_image_url(path)]
                    result["image_url"] = get_image_url(path)
                except OSError as e:  # the picture stays out of the reply
                    logger.warning("capture save failed: %s", e)
            return _ok(**result)

        return Tool(
            name="vision_capture",
            description=load_tool_description(__file__, "vision_capture"),
            parameters=load_tool_parameters(__file__, "vision_capture"),
            executor=_exec,
            # Camera imagery → exfil vector from external channels. Gated by SOURCE in get_tools.
            tier=TIER_READONLY,
            observes=True,  # a fresh look each call (function_calling.Tool.observes)
        )

    # ── analyze ──────────────────────────────────────────────────

    def _tool_analyze(self, ctx: PluginContext) -> Tool:
        async def _exec(
            image_urls: Any,
            prompt: str | None = None,
            source_id: str | None = None,
        ) -> str:
            # LLMs übergeben gern den Anzeigenamen ("Büro") statt der
            # technischen id — auflösen, sonst werden Kamera-Briefing und
            # Event-Logging still übersprungen bzw. falsch verschlagwortet.
            if source_id:
                from ....lib.camera_utils import resolve_source_id
                source_id = resolve_source_id(source_id)
            # Separated capture/analyze: this tool does NOT take a photo. It
            # runs the VLM on ALREADY-captured images (from vision_capture, an
            # upload, or any saved image_url). A single url or a list is
            # accepted; a list is sent as a temporal sequence ("film").
            from ....lib.vision_utils import url_to_file_path
            from ....lib.frame import Frame

            if isinstance(image_urls, str):
                urls = [image_urls]
            elif isinstance(image_urls, list):
                urls = [str(u) for u in image_urls if u]
            else:
                urls = []
            if not urls:
                return _err(
                    "image_urls required — pass the image_url(s) returned by "
                    "vision_capture (capture first, then analyze)."
                )

            from ....lib.config import VISION_DESCRIBE_MAX_FRAMES
            frames: list[Frame] = []
            resolved_paths: list[Path] = []
            film_path: Path | None = None
            for u in urls[:VISION_DESCRIBE_MAX_FRAMES]:
                p = url_to_file_path(u, ctx.session_id or "")
                if p is not None and p.exists() and is_video_file(p):
                    # A film (burst film, recording): the model reads pictures, so it gets them evenly spread
                    # over the film's length, as many as a description takes (VISION_DESCRIBE_MAX_FRAMES).
                    if len(urls) != 1:
                        return _err("pass a film (.mp4) alone, not together with other image_urls")
                    from ....lib.vision_film import FilmEncodeError, film_frames
                    try:
                        jpegs = await film_frames(p, VISION_DESCRIBE_MAX_FRAMES)
                    except (FilmEncodeError, ValueError, OSError) as e:  # ffprobe/ffmpeg failed, or unreadable
                        return _err(f"cannot read film {u}: {e}")
                    frames = [
                        Frame(source_id=source_id or "", timestamp=datetime.now(), image_bytes=jpeg) for jpeg in jpegs
                    ]
                    film_path = p
                    break
                if p is None or not p.exists():
                    # A missing leading slash ("_upload/…") is normalised in
                    # url_to_file_path, so reaching here means the file really
                    # is absent or the path is genuinely wrong — not a prefix
                    # typo.
                    return _err(
                        f"image not found: {u} — the file does not exist. "
                        f"Pass an image_url under /_upload/ as returned by "
                        f"vision_capture, check the path and retry."
                    )
                try:
                    # Off the event loop — images live on disk/NAS and can be
                    # several MB each; a sync read would stall the worker.
                    import asyncio
                    data = await asyncio.to_thread(p.read_bytes)
                except OSError as e:
                    return _err(f"cannot read image {u}: {e}")
                frames.append(Frame(
                    source_id=source_id or "",
                    timestamp=datetime.now(),
                    image_bytes=data,
                ))
                resolved_paths.append(p)

            vlm_cfg = load_vision_settings().get("vlm", {})
            from ....lib.prompt_loader import load_prompt
            actual_prompt = prompt or load_prompt("vision/default_question")
            # Per-camera briefing (prompt_context) — only when the caller passes
            # the source_id from the snapshot result. Optional static context
            # ("Eingang, Tür mit Briefkasten"), prepended to the prompt. Without
            # it the analysis still runs, just without the location hint.
            if source_id:
                try:
                    from ....lib.vision_store import VisionStore
                    _info = VisionStore().get_source(source_id)
                    briefing = (_info or {}).get("prompt_context") or ""
                    if isinstance(briefing, str) and briefing.strip():
                        actual_prompt = f"{briefing.strip()}\n\n{actual_prompt}"
                except sqlite3.Error as e:  # busy database: the prompt without the briefing
                    logger.warning("analyze briefing load failed: %s", e)
            # In "live"-Mode (Türsteher/Always-On) override keep_alive auf -1,
            # damit das VLM permanent im VRAM bleibt. Muss int sein — Ollama
            # parsed strings als Duration ("30m") und scheitert an "-1".
            keep_alive: Any = -1 if vision_mode() == "live" else str(
                vlm_cfg.get("keep_alive", DEFAULT_KEEP_ALIVE)
            )
            # Wer beschreibt (SSOT vision_routing): Kamerabilder nach Regel B
            # — der Agent ruft im Auftrag des Users, darf also verdrängen;
            # hochgeladene/gespeicherte Bilder nach Regel A (Beschreiber-Liste,
            # dann das Hauptmodell, wenn es sieht, dann das Vision-LLM der
            # Haupteinstellungen).
            from ....lib.config import get_effective_model_from_settings
            from ....lib.logging_utils import log_message
            from ....lib.vision_prewarm import get_active_vlm_model
            from ....lib.vision_routing import (
                Describer, NoVisionModelError, camera_describer, describe_via, image_describer,
            )

            def pick() -> Describer:
                return (
                    camera_describer(
                        get_active_vlm_model() or "", explicit=True,
                    )
                    if source_id else image_describer(
                        get_effective_model_from_settings(ctx.agent_id)
                    )
                )

            try:
                result = await describe_via(
                    pick,
                    lambda describer: analyze_sequence(
                        frames,
                        actual_prompt,
                        while_held="wait",  # the agent's own tool call inside a turn
                        model=describer.model,
                        num_ctx=int(vlm_cfg.get("num_ctx", DEFAULT_NUM_CTX)),
                        keep_alive=keep_alive,
                        host=vlm_cfg.get("host"),
                        # Bewusster Tool-Call → volle Auflösung (kein Downscale).
                        # Der Watcher/Alert-Pfad bleibt beim 0,8-MP-Default; hier
                        # will der User echte Detailanalyse (kleiner Text, OCR).
                        max_pixels=0,
                    ),
                )
            except NoVisionModelError as e:
                return _err(f"no vision model available: {e}")
            except RuntimeError as e:
                return _err(f"VLM call failed: {e}")

            # Empty description even after analyze_sequence's internal retry
            # = the VLM produced no text (transient glitch under VRAM
            # contention, observed live with the 397B + TTS + VLM sharing
            # GPUs). Don't hand the main LLM a silent empty field — return an
            # honest error so it can retry the call or tell the user that
            # this camera couldn't be analysed.
            if not (result.text or "").strip():
                cam = resolve_source_label(source_id) if source_id else "image"
                return _err(
                    f"VLM returned no description for {cam} — likely a "
                    f"transient overload. Try vision_analyze again for this "
                    f"image; if it keeps failing, report it to the user."
                )

            # Always set by vision_analyzer (vlm_stats): the footer's one source.
            stats = result.metadata["stats"]
            payload: dict[str, Any] = {
                "source_id": source_id or "",
                "source_name": resolve_source_label(source_id) if source_id else "",
                "n_frames": result.n_frames,
                "model": result.model,
                "prompt": result.prompt,
                "duration_ms": round(result.duration_ms, 1),
                "description": result.text,
                # vlm_raw → bubble.py renders it as a <vlm_output>
                # collapsible; vlm_stats feeds the metrics footer.
                "vlm_raw": result.text,
                "vlm_stats": stats,
                # The analysed image IS the already-saved image we were given —
                # return the CANONICAL url (derived from the resolved path), not
                # the raw model input. The model often drops the leading slash
                # ("_upload/…"), which still resolves on disk but would render as
                # a relative URL → broken image in the bubble. Deriving
                # the url from the resolved path guarantees a loadable /_upload/…
                # link (true SSOT: one url source = the resolved file).
                "image_url": get_image_url(resolved_paths[-1]) if film_path is None else "",
            }
            if film_path is not None:
                # The film plays in the bubble instead of a picture (bubble.py: film_url).
                payload["film_url"] = get_image_url(film_path)
            # Persist event for query_events
            try:
                _store().add_event(
                    source_id=source_id or "",
                    event_type="vlm_analysis",
                    timestamp=datetime.now(),
                    classification={"description": result.text, "model": result.model},
                    metadata={"prompt": actual_prompt, "n_frames": result.n_frames},
                )
            except sqlite3.Error as e:  # busy database: the analysis is returned, only not logged
                logger.warning("vlm event log failed: %s", e)
            return _ok(**payload)

        return Tool(
            name="vision_analyze",
            description=load_tool_description(__file__, "vision_analyze"),
            parameters=load_tool_parameters(__file__, "vision_analyze"),
            executor=_exec,
            # VLM description of camera imagery → exfil vector from external
            # channels. Gated by SOURCE in get_tools (browser + Puck only).
            tier=TIER_READONLY,
            observes=True,  # a fresh look each call (function_calling.Tool.observes)
        )

    # ── enroll_face ──────────────────────────────────────────────

    def _tool_enroll_face(self, ctx: PluginContext) -> Tool:
        async def _exec(name: str, source_id: str, notes: str = "") -> str:
            name = name.strip()
            if not name:
                return _err("name must not be empty")
            from ....lib.camera_utils import resolve_source_id
            source_id = resolve_source_id(source_id)
            source = get_source(source_id)
            if source is None:
                return _err(f"unknown source: {source_id}")
            if not source.is_available():
                return _err(f"source not available: {source_id}")
            from ....lib.frame_hub import get_default_hub
            try:
                # FrameHub statt direktem source.snapshot() (Deadlock bei
                # laufendem Watcher, siehe vision_capture).
                frame = await get_default_hub().snapshot(source)
            except (RuntimeError, TimeoutError) as e:  # no frame from the camera
                return _err(f"snapshot failed: {e}")
            import asyncio
            detector = get_default_detector()
            detections = await asyncio.to_thread(detector.detect, frame)
            if not detections:
                return _err("no face found in current frame")
            # Pick the highest-scoring detection
            best = max(detections, key=lambda d: d.detection_score)
            store = _store()
            # Race-free (TOCTOU): check+insert in one transaction in the store
            face_id = store.get_or_create_face(
                name, notes=notes, enrolled_by=ctx.session_id or "unknown"
            )
            emb_id = store.add_embedding(
                face_id,
                best.embedding,
                quality_score=float(best.detection_score),
            )
            # Signal ALL live recognizers in the process (invalidating a
            # fresh instance would be a no-op — see bump_enrollment_epoch).
            from ....lib.vision_filters.face_recognize import bump_enrollment_epoch
            bump_enrollment_epoch()
            return _ok(
                face_id=face_id,
                name=name,
                embedding_id=emb_id,
                detection_score=float(best.detection_score),
                bbox=list(best.bbox),
            )

        return Tool(
            name="vision_enroll_face",
            description=load_tool_description(__file__, "vision_enroll_face"),
            parameters=load_tool_parameters(__file__, "vision_enroll_face"),
            executor=_exec,
            tier=TIER_WRITE_DATA,
        )

    # ── start_watch ──────────────────────────────────────────────

    def _tool_start_watch(self, ctx: PluginContext) -> Tool:
        async def _exec(
            source_id: str,
            fps: float | None = None,
            run_face_detect: bool | None = None,
        ) -> str:
            from ....lib.camera_utils import resolve_source_id
            source_id = resolve_source_id(source_id)
            record = _store().get_source(source_id) or {}
            cam_settings = record.get("settings") or {}
            overrides: dict[str, Any] = {}
            # Per-Kamera-Drossel aus den Vision-Settings übernehmen — sonst
            # ignoriert der Tool-Pfad den dort konfigurierten Wert und fällt
            # immer auf den globalen Plugin-Default zurück.
            if "min_event_interval_sec" in cam_settings:
                overrides["min_event_interval_sec"] = cam_settings["min_event_interval_sec"]
            if fps is not None:
                # Clamp: an unbounded fps (e.g. 1000) becomes a ~1ms decode
                # busy-loop that pins CPU/GPU. Cap to a sane surveillance range.
                overrides["fps"] = max(0.1, min(float(fps), 15.0))
            if run_face_detect is not None:
                overrides["run_face_detect_on_motion"] = bool(run_face_detect)
            cfg = _watch_config_from_settings(overrides)
            # Camera-profile constraints (SSoT with autostart): an ai_camera
            # detects on-device — MOG2 gating/YOLO off, edge-AI poll triggers.
            # Without this the tool path silently bypassed the profile logic.
            from ....lib.vision_autostart import profile_watch_overrides
            profile_overrides = profile_watch_overrides(
                source_id, cam_settings, load_vision_settings()
            )
            if profile_overrides:
                import dataclasses
                cfg = dataclasses.replace(cfg, **profile_overrides)
            try:
                status = await _watcher().start(source_id, cfg)
            except (ValueError, RuntimeError) as e:
                return _err(str(e))
            return _ok(
                source_id=status.source_id,
                source_name=resolve_source_label(status.source_id),
                running=status.running,
                started_at=status.started_at.isoformat(timespec="seconds"),
                fps=status.fps,
                face_detect_active=cfg.run_face_detect_on_motion,
            )

        return Tool(
            name="vision_start_watch",
            description=load_tool_description(__file__, "vision_start_watch"),
            parameters=load_tool_parameters(__file__, "vision_start_watch"),
            executor=_exec,
            tier=TIER_WRITE_DATA,
        )

    # ── stop_watch ───────────────────────────────────────────────

    def _tool_stop_watch(self, ctx: PluginContext) -> Tool:
        async def _exec(source_id: str) -> str:
            # Resolve display names ("Büro") to the real source_id — otherwise
            # stop() silently no-ops and reports success while the watch (and
            # its recording) keeps running (privacy-relevant silent fail).
            from ....lib.camera_utils import resolve_source_id
            source_id = resolve_source_id(source_id)
            stopped = await _watcher().stop(source_id)
            return _ok(
                source_id=source_id,
                source_name=resolve_source_label(source_id),
                was_running=stopped,
            )

        return Tool(
            name="vision_stop_watch",
            description=load_tool_description(__file__, "vision_stop_watch"),
            parameters=load_tool_parameters(__file__, "vision_stop_watch"),
            executor=_exec,
            tier=TIER_WRITE_DATA,
        )

    # ── list_active_watches ──────────────────────────────────────

    def _tool_list_active_watches(self, ctx: PluginContext) -> Tool:
        async def _exec() -> str:
            statuses = _watcher().list_active()
            return _ok(
                count=len(statuses),
                watches=[
                    {
                        "source_id": s.source_id,
                        "source_name": resolve_source_label(s.source_id),
                        "running": s.running,
                        "started_at": s.started_at.isoformat(timespec="seconds"),
                        "fps": s.fps,
                        "frames_seen": s.frames_seen,
                        "motion_events": s.motion_events,
                        "face_events": s.face_events,
                        "last_event_at": (
                            s.last_event_at.isoformat(timespec="seconds")
                            if s.last_event_at else None
                        ),
                    }
                    for s in statuses
                ],
            )

        return Tool(
            name="vision_list_active_watches",
            description=load_tool_description(__file__, "vision_list_active_watches"),
            parameters=load_tool_parameters(__file__, "vision_list_active_watches"),
            executor=_exec,
            tier=TIER_READONLY,
            observes=True,  # a fresh look each call (function_calling.Tool.observes)
        )

    # ── query_events ─────────────────────────────────────────────

    def _tool_query_events(self, ctx: PluginContext) -> Tool:
        async def _exec(
            source_id: str | None = None,
            event_type: str | None = None,
            since_hours: float | None = None,
            limit: int = 50,
        ) -> str:
            cfg = load_vision_settings().get("events", {})
            actual_limit = max(1, min(int(limit), 500))
            since = None
            if since_hours is not None and since_hours > 0:
                since = datetime.now() - timedelta(hours=float(since_hours))
            # On-demand: describe the whole queried window first.
            # run_bulk_describe clusters near-identical frames (CPU pHash —
            # cheap) and runs the VLM once per happening on everything still
            # undescribed, fresh events included, so the chronicle is complete.
            # The side-channel VLM is cheap even for a lot of frames; the nightly
            # run is the safety net, and it is idempotent (described events are
            # skipped).
            # "presence"/"people" = "wer war da": Vereinigung aller Personen-/
            # Gesichts-Typen, Motion ausgeschlossen. Wird ohne Store-Typ-Filter
            # geholt und nach dem Dedup auf diese Typen reduziert — so kann das
            # Personen-Event den Cluster repräsentieren, nicht ein Motion-Frame.
            _PRESENCE = {"face_unknown", "face_unsure", "face_known", "person"}
            # Wichtigkeit für die Repräsentanten-Wahl pro Cluster: ein Cluster,
            # der eine Person/ein Gesicht enthielt, MUSS als solches auftauchen —
            # nicht als Motion (Motion feuert am häufigsten und würde sonst als
            # "neuestes" Event gewinnen und die Person verstecken). Reihenfolge:
            # Fremder > Unsicher > Bekannt > Person (Körper) > VLM-Notiz > Motion.
            _SIG = {
                "face_unknown": 5, "face_unsure": 4, "face_known": 3,
                "person": 2, "vlm_analysis": 1, "motion": 0,
            }
            presence = (event_type or "").strip().lower() in ("presence", "people")
            store_event_type = None if presence else event_type

            # Algorithmisch statt modell-gesteuert: IMMER die abgefragte Spanne
            # nachbeschreiben, bevor wir antworten. run_bulk_describe ist
            # idempotent (beschriebene Events werden übersprungen) und kehrt bei
            # nichts-zu-tun nach einem günstigen Undescribed-Query sofort zurück.
            # So ist die Chronik bei JEDER Abfrage vollständig, ohne dass das
            # Modell vorher wissen müsste, ob Beschreibungen fehlen (Henne-Ei).
            # Der nächtliche vision_cleanup-Lauf bleibt das Safety-Net für alles,
            # was nie abgefragt wird.
            try:
                from ....lib.vision_bulk import run_bulk_describe
                describe_types = (
                    sorted(_PRESENCE) if presence
                    else ([store_event_type] if store_event_type else None)
                )
                # Bound the synchronous VLM work: without an explicit window a
                # windowless query would describe the ENTIRE undescribed backlog
                # inline (minutes of VLM, GPU-bound), blocking the turn. Cap the
                # on-demand describe to a recent window (configurable); the query
                # itself still scans full history (reading descriptions is cheap),
                # and the nightly cleanup covers older undescribed events.
                describe_since = since
                if describe_since is None:
                    _win_h = float(cfg.get("ondemand_describe_hours", 24))
                    describe_since = datetime.now() - timedelta(hours=_win_h)
                await run_bulk_describe(
                    source_id=source_id,
                    event_types=describe_types,
                    since=describe_since,
                    # Denselben Store wie die Abfrage selbst nutzen. Ohne
                    # das legt run_bulk_describe intern eine eigene
                    # VisionStore()-Instanz an (store or VisionStore()) —
                    # zwei Instanzen für einen Vorgang, und Aufrufer, die
                    # einen abweichenden Store setzen, werden umgangen.
                    store=_store(),
                )
            except sqlite3.Error as e:  # busy database: the events as they are
                logger.warning("on-demand describe failed: %s", e)

            # Scan the WHOLE window (no cap) so dedup can collapse clusters that
            # span it without any happening slipping through an artificial
            # limit, then return only `limit` distinct happenings.
            store = _store()
            try:
                raw = store.query_events(
                    source_id=source_id,
                    event_type=store_event_type,
                    since=since,
                    limit=None,
                )
            except sqlite3.Error as e:
                return _err(f"query failed: {e}")

            # Collapse cluster members into ONE representative per happening.
            # `raw` is newest-first. Pick the MOST SIGNIFICANT event of a cluster
            # as its representative (via _SIG), NOT merely the newest — otherwise
            # the ever-present motion frames mask a person/face the same cluster
            # detected. Ties keep the newer event (first seen). Events without a
            # cluster_id (unclustered) are kept individually.
            def _sig(ev: dict[str, Any]) -> int:
                return _SIG.get(str(ev.get("event_type") or ""), 0)

            reps: OrderedDict[str, dict[str, Any]] = OrderedDict()
            solo: list[dict[str, Any]] = []
            member_count: dict[str, int] = {}
            for ev in raw:
                cid = str(ev.get("cluster_id") or "")
                if cid:
                    member_count[cid] = member_count.get(cid, 0) + 1
                    cur = reps.get(cid)
                    if cur is None or _sig(ev) > _sig(cur):
                        reps[cid] = ev
                else:
                    solo.append(ev)
            merged = list(reps.values()) + solo
            if presence:
                merged = [
                    ev for ev in merged
                    if str(ev.get("event_type") or "") in _PRESENCE
                ]
            happenings = sorted(
                merged, key=lambda ev: ev["timestamp"], reverse=True,
            )[:actual_limit]

            # Kamera-Anzeigenamen (SSoT) für die Ausgabe — eine Query für alle
            # Quellen, dann Dict-Lookup. So nennt der Assistent dem Nutzer "Büro"
            # statt der technischen source_id.
            labels = store.source_labels()
            # Klarnamen der Identitäten: face_id → Name aus der faces-Tabelle.
            # BEWUSST über den JOIN statt classification.matched_name — beim
            # Nachtaggen (Personarium) wird nur die face_id gesetzt, der
            # classification-Snapshot bleibt auf dem Erkennungs-Stand.
            try:
                face_names = {
                    int(f["id"]): str(f["name"]) for f in store.list_faces()
                }
            except sqlite3.Error:  # busy database: events without face names
                face_names = {}

            def _out(ev: dict[str, Any]) -> dict[str, Any]:
                cid = str(ev.get("cluster_id") or "")
                fp = str(ev.get("frame_path") or "")
                sid = str(ev["source_id"])
                fid = ev["face_id"]
                # Dual-Lens-Events tragen den Tele-Snap desselben Moments in
                # der classification — als eigene URL anbieten, damit der
                # Assistent Szene (wide) UND Subjekt (zoom) einbetten kann.
                # Burst-Ereignisse haben nach dem Burst-Ende keine Einzelbilder mehr (image_url und
                # zoom_image_url leer): ihr Bild lebt in den Filmen (film_urls).
                zfp = str((ev.get("classification") or {}).get("zoom_frame_path") or "")
                return {
                    "id": ev["id"],
                    "source_id": sid,
                    "source_name": labels.get(sid, sid),
                    "timestamp": ev["timestamp"],
                    "event_type": ev["event_type"],
                    "confidence": ev["confidence"],
                    "face_id": fid,
                    # Identifizierte Person beim Namen — "" wenn unbekannt.
                    "face_name": face_names.get(int(fid), "") if fid is not None else "",
                    "classification": ev["classification"],
                    # Browser-servable URL so the assistant can embed the frame
                    # as ![…](image_url) in its reply (and re-analyze it via
                    # vision_analyze).
                    "image_url": get_image_url(Path(fp)) if fp else "",
                    # Tele-/Zoom-Ansicht desselben Moments ("" wenn keine).
                    "zoom_image_url": get_image_url(Path(zfp)) if zfp else "",
                    # How many frames this one happening spans.
                    "frames_in_cluster": member_count.get(cid, 1) if cid else 1,
                    # The burst films of the happening by lens (wide, zoom), a list per lens (one film per burst); {} when none was made. Show them
                    # with the film's URL, or hand one to vision_analyze to look at it.
                    "film_urls": _film_urls(sid, cid),
                }

            return _ok(
                count=len(happenings),
                events=[_out(ev) for ev in happenings],
                config_defaults={"limit": cfg.get("default_query_limit", 50)},
            )

        return Tool(
            name="vision_query_events",
            description=load_tool_description(__file__, "vision_query_events"),
            parameters=load_tool_parameters(__file__, "vision_query_events"),
            executor=_exec,
            # Event history incl. VLM "who was home when" descriptions →
            # exfil vector from external channels. Gated by SOURCE in
            # get_tools (browser + Puck only).
            tier=TIER_READONLY,
            observes=True,  # a fresh look each call (function_calling.Tool.observes)
        )


# Plugin instance — auto-discovered by aifred.lib.plugin_registry
plugin = VisionPlugin()
