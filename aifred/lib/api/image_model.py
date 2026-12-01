"""This machine's image model as the settings page shows it (``lib/image_model.py``): which one it is (the Vision-LLM
of the main settings), how it stays (on demand or always loaded), whether its space on the cards is held, and why.

Core, not part of a plugin: the chat's images are described with every plugin switched off too.
"""

import asyncio

from pydantic import BaseModel, ConfigDict, Field

from ..logging_utils import log_message
from .app import api_app
from .schemas import ChoiceOption

MODE_LABELS = {"on-demand": "image_model_mode_on_demand", "live": "image_model_mode_live"}


class ImageModelState(BaseModel):
    model: str = Field(description="The Vision-LLM of the main settings ('' = none set)")
    mode: str = Field(description="on-demand: loads when asked; live: stays loaded while its space is held")
    modes: list[ChoiceOption]
    reserve: bool = Field(description="Hold its space on the cards although no plugin that is on needs it")
    held: bool = Field(description="Its space is held now: the reserve, or a plugin that is on needs it")
    needed_by: list[str] = Field(description="The plugins that are on and need it, by the names the user reads")


class ImageModelChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str | None = None
    reserve: bool | None = None


def _state() -> ImageModelState:
    from ..i18n import t
    from ..image_model import MODES, image_model, plugins_needing_it
    from ..plugin_registry import plugin_label
    from ..prompt_loader import get_language
    from ..vision_prewarm import get_active_vlm_model

    lang = get_language()
    setting = image_model()
    needing = [plugin_label(plugin) for plugin in plugins_needing_it()]
    return ImageModelState(
        model=get_active_vlm_model() or "",
        mode=setting.mode,
        modes=[ChoiceOption(id=mode, label=t(MODE_LABELS[mode], lang=lang)) for mode in MODES],
        reserve=setting.reserve,
        held=setting.reserve or bool(needing),
        needed_by=needing,
    )


@api_app.get("/image-model", response_model=ImageModelState, tags=["Describers"])
async def image_model_state() -> ImageModelState:
    """The image model's setting, with what holds its space."""
    return await asyncio.to_thread(_state)


@api_app.patch("/image-model", response_model=ImageModelState, tags=["Describers"])
async def image_model_change(change: ImageModelChange) -> ImageModelState:
    """Change the mode or the reserve: a change that lets live take effect loads the model at once; 422 for a mode
    the setting does not know."""
    from ..image_model import change as change_setting

    changes = change.model_dump(exclude_none=True)
    await change_setting(**changes)
    log_message(f"🖼️ Image model: {sorted(changes)} changed")
    return await asyncio.to_thread(_state)
