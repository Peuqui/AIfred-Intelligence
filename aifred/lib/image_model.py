"""This machine's image model as a setting of the core (``settings.json`` under :data:`SETTINGS_KEY`): how it stays
(on demand or always loaded), whether its space on the cards is held, and the Ollama side channel's host, keep-alive
and context. Which model it is, is not set here: the Vision-LLM of the main settings
(``vision_prewarm.get_active_vlm_model``).

Its space is held (the calibration plans the main model beside it, the ``-vlm-<key>`` variants) when this setting asks
for it (``reserve``) or a tool plugin that is on needs the image model at any moment (``needs_image_model``, e.g. a tool
that looks at a live picture in the middle of an answer): one rule, no second switch for the same thing. Always loaded
(``live``) takes effect only while the space is held (:func:`live_in_effect`): it loads at the server's start and when
it comes into effect, and it is unloaded when it goes out of effect (:func:`follow_live`, after a change of the setting
and after every plugin switch).

For every interface (the settings page of Vue): the setting as it stands and a change of its mode or reserve.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .config import VISION_VLM_KEEP_ALIVE_DEFAULT, VLM_NUM_CTX
from .user_error import Invalid, NotDone

if TYPE_CHECKING:
    from .plugin_base import ToolPlugin

logger = logging.getLogger(__name__)

SETTINGS_KEY = "image_model"   # in settings.json: {"mode", "reserve", "host", "keep_alive", "num_ctx"}
MODES = ("on-demand", "live")


@dataclass(frozen=True)
class ImageModel:
    mode: str               # on-demand: loads when asked; live: stays loaded while its space is held
    reserve: bool           # hold its space on the cards although no plugin that is on needs it
    host: str | None        # the Ollama side channel's host; None: config.resolve_vlm_host()
    keep_alive: str         # how long Ollama keeps it after a call in on-demand mode
    num_ctx: int            # the context of a call over the Ollama side channel

    def ollama_num_ctx(self) -> int:
        """The context of an Ollama call, at most ``VLM_NUM_CTX``: the VLM's reserve was measured at that context, a
        bigger one lets Ollama take more KV cache than the calibration left free (eviction, CPU offload). Clamped
        with a warning."""
        if self.num_ctx > VLM_NUM_CTX:
            logger.warning("image_model.num_ctx %d exceeds the calibrated ceiling %d: clamped (the reserve was "
                           "measured at that context)", self.num_ctx, VLM_NUM_CTX)
            return VLM_NUM_CTX
        return self.num_ctx

    def call_keep_alive(self) -> str | int:
        """Ollama's keep_alive for a call: -1 (stays loaded; an int, Ollama reads the string "-1" as a duration and
        fails) in live mode, else :attr:`keep_alive`."""
        return -1 if self.mode == "live" else self.keep_alive


FIELDS = ("mode", "reserve", "host", "keep_alive", "num_ctx")


def _invalid(name: str, rule: str, value: object) -> ValueError:
    """The error for one field: its name, what it must be and the type it has, never the value (a host may be a
    private address)."""
    return ValueError(f"{SETTINGS_KEY}.{name} must be {rule}, is a {type(value).__name__}")


def parse(stored: dict[str, Any]) -> ImageModel:
    """The setting as ``stored`` holds it; what it does not hold has its default. A field not in :data:`FIELDS`, a
    value of the wrong type, a mode not in :data:`MODES` or a context below 1 is an error (ValueError, without the
    value), not a default."""
    unknown = sorted(set(stored) - set(FIELDS))
    if unknown:
        raise ValueError(f"{SETTINGS_KEY} has unknown fields {unknown}")
    mode = stored.get("mode", MODES[0])
    if not isinstance(mode, str) or mode not in MODES:
        raise _invalid("mode", f"one of {MODES}", mode)
    reserve = stored.get("reserve", False)
    if not isinstance(reserve, bool):
        raise _invalid("reserve", "true or false", reserve)
    host = stored.get("host")
    if host is not None and not isinstance(host, str):
        raise _invalid("host", "a text or null", host)
    keep_alive = stored.get("keep_alive", VISION_VLM_KEEP_ALIVE_DEFAULT)
    if not isinstance(keep_alive, str):
        raise _invalid("keep_alive", "a text (a duration such as \"30m\")", keep_alive)
    num_ctx = stored.get("num_ctx", VLM_NUM_CTX)
    # a bool is an int to Python, never a context
    if isinstance(num_ctx, bool) or not isinstance(num_ctx, int) or num_ctx < 1:
        raise _invalid("num_ctx", "a whole number of at least 1", num_ctx)
    return ImageModel(mode=mode, reserve=reserve, host=host or None, keep_alive=keep_alive, num_ctx=num_ctx)


def image_model() -> ImageModel:
    """The stored setting (:func:`parse` of settings.json's :data:`SETTINGS_KEY`)."""
    from .settings import persisted_settings

    return parse(persisted_settings().get(SETTINGS_KEY) or {})


def plugins_needing_it() -> list[ToolPlugin]:
    """The tool plugins that are on and report that they need the image model at any moment (``needs_image_model``)."""
    from .plugin_registry import discover_tools

    return [plugin for plugin in discover_tools() if getattr(plugin, "needs_image_model", False)]


def space_held() -> bool:
    """Whether the image model's space on the cards is held: the setting asks for it or a plugin that is on needs it.

    Why a need and not a watcher: a tool that looks at a live picture runs in the middle of an answer, so the describer
    and the main model must fit side by side at that moment; swapping the big main model out would take minutes. A
    plugin's background watcher needs the same slot, which the need already holds, and the mode only decides whether the
    model sits in it all the time (live) or loads on demand. The chat's images need no held space: the describer list
    takes whoever can describe right now (lib/vision_routing)."""
    return image_model().reserve or bool(plugins_needing_it())


def live_in_effect() -> bool:
    """Whether "always loaded" takes effect now: the mode is live AND the space is held. The one rule for both
    directions (:func:`follow_live`)."""
    return image_model().mode == "live" and space_held()


async def follow_live(was_in_effect: bool) -> None:
    """Bring the image model in line after a change that may have moved :func:`live_in_effect` (the setting, a plugin
    switched on or off), given whether it was in effect before: newly in effect → load it; no longer → unload it, so
    the calibration, which then plans the main model without the ``-vlm-`` reserve, does not plan beside a model that
    still holds its card. The one place both directions are decided.

    Raises:
        ServiceControlRefused: llama-swap refused to unload (``vision_prewarm.unload_vlm_model``).
    """
    from .vision_prewarm import get_active_vlm_model, prewarm_vlm, unload_vlm_model

    in_effect = await asyncio.to_thread(live_in_effect)
    if in_effect and not was_in_effect:
        await prewarm_vlm()
    elif was_in_effect and not in_effect:
        model = await asyncio.to_thread(get_active_vlm_model)
        if model:
            await unload_vlm_model(model)


def _store(mode: str | None, reserve: bool | None) -> None:
    from .settings import edit_key

    def apply(stored: dict[str, Any]) -> None:
        if mode is not None:
            stored["mode"] = mode
        if reserve is not None:
            stored["reserve"] = reserve

    # Under the write lock: two changes at once (mode and reserve from two tabs) must not drop one of them.
    if not edit_key(SETTINGS_KEY, apply):
        raise NotDone("settings_not_saved")


async def change(*, mode: str | None = None, reserve: bool | None = None) -> ImageModel:
    """Change the mode or the reserve; the image model follows (:func:`follow_live`: loaded when live takes effect,
    unloaded when it no longer does). :class:`Invalid` for a mode not in :data:`MODES` and :class:`NotDone` when
    settings.json could not be written; nothing is written then. Reading and writing run in a thread (files, and the
    plugin registry asked for the need)."""
    if mode is not None and mode not in MODES:
        raise Invalid("unknown_mode", value=mode)
    was_in_effect = await asyncio.to_thread(live_in_effect)
    await asyncio.to_thread(_store, mode, reserve)
    await follow_live(was_in_effect)
    return await asyncio.to_thread(image_model)
