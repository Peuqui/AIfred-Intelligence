"""The eye of Vigilantia and its general settings, for every interface (the Vigilantia page of Vue): armed or not with its consequence (every background watcher started or stopped),
the face and person detection, the image model loaded or not
(how long events are kept is the Vigilantia plugin's settings form, ``vision_cleanup``). Everything lives in the plugin's ``settings.json`` (``vision_settings``).

The image model itself is not chosen here: it is the Vision-LLM of the main settings (``vision_prewarm.get_active_vlm_model``);
how it stays (on demand or always loaded) is a setting of the core (``image_model``).
Face and person detection act at a watcher's next start.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ....lib.user_error import Conflict
from .config import PLUGIN_DIR, VIGILANTIA_PLUGIN
from .vision_settings import load_vision_settings, update_vision_settings


@dataclass(frozen=True)
class Vigilantia:
    plugin_enabled: bool      # the eye can only be armed with the Vigilantia plugin on
    armed: bool
    face_enabled: bool
    face_continuous: bool     # faces looked for all the time, not only on motion
    person_detect: bool       # persons looked for on motion


def vigilantia() -> Vigilantia:
    """The stored settings."""
    from ....lib.plugin_registry import is_plugin_enabled

    settings = load_vision_settings()
    faces = settings.get("face_recognition") or {}
    watch = settings.get("watch") or {}
    return Vigilantia(
        plugin_enabled=is_plugin_enabled(VIGILANTIA_PLUGIN),
        armed=bool(settings.get("vigilantia_armed", False)),
        face_enabled=bool(faces.get("enabled", True)),
        face_continuous=bool(faces.get("continuous", False)),
        person_detect=bool(watch.get("run_person_detect_on_motion", False)),
    )


def _write(change: dict[str, Any]) -> None:
    """Merge ``change`` (top level, one level deep for the sections) into the plugin's settings."""
    def apply(settings: dict[str, Any]) -> None:
        for key, value in change.items():
            if isinstance(value, dict):
                settings[key] = {**(settings.get(key) or {}), **value}
            else:
                settings[key] = value

    update_vision_settings(apply)


async def set_armed(armed: bool) -> int:
    """Arm or disarm the eye: every background watcher of a camera with its background switch on starts (inside
    its schedule) or stops. Returns how many changed. Arming needs the Vigilantia plugin (ValueError)."""
    from .vision_autostart import (
        start_all_background_watchers,
        stop_all_background_watchers,
    )

    if armed and not vigilantia().plugin_enabled:
        raise Conflict("eye_needs_plugin", catalog=PLUGIN_DIR)
    _write({"vigilantia_armed": armed})
    return await (start_all_background_watchers() if armed else stop_all_background_watchers())


async def change(
    *, face_enabled: bool | None = None, face_continuous: bool | None = None, person_detect: bool | None = None,
) -> Vigilantia:
    """Change some of the general settings (see the module)."""
    faces = {key: value for key, value in (("enabled", face_enabled), ("continuous", face_continuous)) if value is not None}
    update: dict[str, Any] = {}
    if faces:
        update["face_recognition"] = faces
    if person_detect is not None:
        update["watch"] = {"run_person_detect_on_motion": person_detect}
    _write(update)
    return vigilantia()


async def model_loaded() -> bool:
    from ....lib.vision_prewarm import get_active_vlm_model, is_vlm_loaded

    model = get_active_vlm_model()
    return model is not None and await is_vlm_loaded(model)


async def load_model(load: bool) -> bool:
    """Load the image model (also in on-demand mode, with the keep-alive of the core's setting ``image_model``) or
    unload it; returns whether it is loaded afterwards, as the backend reports it, never as the call answered."""
    from ....lib.image_model import image_model
    from ....lib.vision_prewarm import (
        get_active_vlm_model,
        prewarm_vlm,
        unload_vlm_model,
    )

    model = get_active_vlm_model()
    if not model:
        raise Conflict("no_image_model", catalog=PLUGIN_DIR)
    if load:
        await prewarm_vlm(keep_alive_override=image_model().keep_alive)
    else:
        await unload_vlm_model(model)
    return await model_loaded()
