"""This machine's image model as a setting of the core (``settings.json`` under :data:`SETTINGS_KEY`): how it stays
(on demand or always loaded), whether its space on the cards is held, and the Ollama side channel's host, keep-alive
and context. Which model it is, is not set here: the Vision-LLM of the main settings
(``vision_prewarm.get_active_vlm_model``).

Its space is held (the calibration plans the main model beside it, the ``-vlm-<key>`` variants) when this setting asks
for it (``reserve``) or a tool plugin that is on needs the image model at any moment (``needs_image_model``, e.g. a tool
that looks at a camera in the middle of an answer): one rule, no second switch for the same thing. Always loaded
(``live``) takes effect only while the space is held: it loads at the server's start and when it is switched on.

For every interface (the settings page of Vue): the setting as it stands and a change of its mode or reserve.
"""

from __future__ import annotations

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


def parse(stored: dict[str, Any]) -> ImageModel:
    """The setting as ``stored`` holds it; what it does not hold has its default. A mode not in :data:`MODES` or a field
    not in :data:`FIELDS` is an error (ValueError), not a default."""
    unknown = sorted(set(stored) - set(FIELDS))
    if unknown:
        raise ValueError(f"{SETTINGS_KEY} has unknown fields {unknown}")
    mode = str(stored.get("mode", MODES[0]))
    if mode not in MODES:
        raise ValueError(f"{SETTINGS_KEY}.mode must be one of {MODES}, is {mode!r}")
    return ImageModel(
        mode=mode,
        reserve=bool(stored.get("reserve", False)),
        host=stored.get("host") or None,
        keep_alive=str(stored.get("keep_alive", VISION_VLM_KEEP_ALIVE_DEFAULT)),
        num_ctx=int(stored.get("num_ctx", VLM_NUM_CTX)),
    )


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

    Why a need and not a watcher: a tool that looks at a camera runs in the middle of an answer, so the describer and
    the main model must fit side by side at that moment; swapping the big main model out would take minutes. A camera
    watcher (the armed eye) needs the same slot, which the need already holds, and the mode only decides whether the
    model sits in it all the time (live) or loads on demand. The chat's images need no held space: the describer list
    takes whoever can describe right now (lib/vision_routing)."""
    return image_model().reserve or bool(plugins_needing_it())


async def change(*, mode: str | None = None, reserve: bool | None = None) -> ImageModel:
    """Change the mode or the reserve. A change that lets live take effect (switched to live, or the space newly held
    in live mode) loads the image model at once. :class:`Invalid` for a mode not in :data:`MODES` and
    :class:`NotDone` when settings.json could not be written; nothing is written then."""
    from .settings import persisted_settings, update_settings

    if mode is not None and mode not in MODES:
        raise Invalid("unknown_mode", value=mode)
    before, held_before = image_model(), space_held()
    stored = dict(persisted_settings().get(SETTINGS_KEY) or {})
    if mode is not None:
        stored["mode"] = mode
    if reserve is not None:
        stored["reserve"] = reserve
    if not update_settings({SETTINGS_KEY: stored}):
        raise NotDone("settings_not_saved")
    after = image_model()
    if after.mode == "live" and space_held() and not (before.mode == "live" and held_before):
        from .vision_prewarm import prewarm_vlm

        await prewarm_vlm()
    return after
