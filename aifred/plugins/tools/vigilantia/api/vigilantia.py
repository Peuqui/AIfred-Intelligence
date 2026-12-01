"""The Vigilantia page's settings: the eye (armed or not), which image model it is, face and person
detection, the image model loaded or not (``lib/vigilantia.py``); the alert rules per category
(``vision_alerts``, in the rule file of ``alert_bus``), the RTSP cameras (``lib/rtsp_cameras.py``) and the describer list (``lib/describer_list.py``). The
cameras' own settings are ``PATCH /vigilantia/cameras/{id}`` (``api/cameras.py``)."""

import asyncio
from dataclasses import asdict

from pydantic import BaseModel, ConfigDict, Field

from .....lib.api.schemas import ChoiceOption
from .....lib.logging_utils import log_message
from .....lib.user_error import Invalid
from ..config import PLUGIN_DIR
from .routers import router


class VigilantiaRow(BaseModel):
    plugin_enabled: bool = Field(description="The eye can only be armed with the Vigilantia plugin on")
    armed: bool
    model: str = Field(description="The image model of this machine: the Vision-LLM of the main settings ('' = none set)")
    face_enabled: bool
    face_continuous: bool
    person_detect: bool
    alert_types: list[ChoiceOption] = Field(description="The event types a camera can alert on")
    event_intervals: list[ChoiceOption]


class VigilantiaChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    face_enabled: bool | None = None
    face_continuous: bool | None = None
    person_detect: bool | None = None


class ArmedChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    armed: bool


class ModelState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    loaded: bool


def _row() -> VigilantiaRow:
    from .....lib.formatting import format_number
    from .....lib.i18n import TranslationManager
    from .....lib.plugin_base import plugin_text
    from .....lib.prompt_loader import get_language
    from .....lib.vision_prewarm import get_active_vlm_model
    from ..config import VISION_ALERT_TYPES, VISION_EVENT_INTERVAL_CHOICES
    from ..eye import vigilantia

    lang = get_language()
    current = vigilantia()
    fields = asdict(current)
    fields["model"] = get_active_vlm_model() or ""
    return VigilantiaRow(
        **fields,
        alert_types=[ChoiceOption(id=kind, label=plugin_text(PLUGIN_DIR, f"vision_settings_alert_type_{kind}", TranslationManager.resolve_lang(lang))) for kind in VISION_ALERT_TYPES],
        event_intervals=[ChoiceOption(id=f"{seconds:g}", label=f"{format_number(seconds, 0)} s") for seconds in VISION_EVENT_INTERVAL_CHOICES],
    )


@router.get("/vigilantia/settings", response_model=VigilantiaRow, tags=["Vigilantia"])
async def vision_settings() -> VigilantiaRow:
    """The eye and the general settings of Vigilantia, with their choices."""
    return await asyncio.to_thread(_row)


@router.patch("/vigilantia/settings", response_model=VigilantiaRow, tags=["Vigilantia"])
async def vision_settings_change(change: VigilantiaChange) -> VigilantiaRow:
    """Change some of the general settings (face and person detection)."""
    from ..eye import change as change_settings

    changes = change.model_dump(exclude_none=True)
    await change_settings(**changes)
    log_message(f"👁️ Vigilantia settings: {sorted(changes)} changed")
    return await asyncio.to_thread(_row)


@router.put("/vigilantia/armed", response_model=VigilantiaRow, tags=["Vigilantia"])
async def vision_armed(change: ArmedChange) -> VigilantiaRow:
    """Arm or disarm the eye: every camera with its background switch on starts (inside its schedule) or stops.
    409 when the Vigilantia plugin is off."""
    from ..eye import set_armed

    changed = await set_armed(change.armed)
    log_message(f"👁️ Eye {'armed' if change.armed else 'disarmed'}: {changed} watcher(s)")
    return await asyncio.to_thread(_row)


@router.get("/vigilantia/model", response_model=ModelState, tags=["Vigilantia"])
async def vision_model() -> ModelState:
    """Whether the image model is loaded, as its backend reports it."""
    from ..eye import model_loaded

    return ModelState(loaded=await model_loaded())


@router.put("/vigilantia/model", response_model=ModelState, tags=["Vigilantia"])
async def vision_model_load(state: ModelState) -> ModelState:
    """Load the image model (also in on-demand mode) or unload it; answers with what the backend reports then.
    409 without a model chosen."""
    from ..eye import load_model

    loaded = await load_model(state.loaded)
    log_message(f"👁️ Image model {'loaded' if loaded else 'not loaded'} (asked: {'load' if state.loaded else 'unload'})")
    return ModelState(loaded=loaded)


# ── Alert rules: which channels a category goes to, whether the image model describes it ──


class AlertRuleRow(BaseModel):
    category: str
    label: str
    sinks: list[str] = Field(description="The channels the category goes to")
    vlm: bool = Field(description="The image model describes the event before it goes out")


class AlertRules(BaseModel):
    channels: list[ChoiceOption] = Field(description="Every channel that is on, an alert can go through it")
    rules: list[AlertRuleRow]


class AlertRuleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sink: str | None = None
    sink_on: bool | None = None
    vlm: bool | None = None


def _rules() -> AlertRules:
    from .....lib.i18n import TranslationManager
    from .....lib.plugin_base import plugin_display_name, plugin_text
    from .....lib.plugin_registry import on_channels
    from .....lib.prompt_loader import get_language
    from ..vision_alerts import vision_rules

    lang = get_language()
    return AlertRules(
        channels=[ChoiceOption(id=name, label=plugin_display_name(channel, lang)) for name, channel in sorted(on_channels().items())],
        rules=[AlertRuleRow(category=category, label=plugin_text(PLUGIN_DIR, f"alert_cat_{category}", TranslationManager.resolve_lang(lang)), **rule)
               for category, rule in vision_rules().items()],
    )


@router.get("/vigilantia/alert-rules", response_model=AlertRules, tags=["Vigilantia"])
async def vision_alert_rules() -> AlertRules:
    return await asyncio.to_thread(_rules)


@router.patch("/vigilantia/alert-rules/{category}", response_model=AlertRules, tags=["Vigilantia"])
async def vision_alert_rule_change(category: str, change: AlertRuleChange) -> AlertRules:
    """A channel of a category on or off (``sink`` with ``sink_on``), or its description by the image model; the
    alert dispatcher reads the rules again at once. 422 for an unknown category or channel."""
    from ..vision_alerts import change_vision_rule

    if (change.sink is None) != (change.sink_on is None):
        raise Invalid("sink_needs_switch", catalog=PLUGIN_DIR)
    await asyncio.to_thread(change_vision_rule, category, sink=change.sink, sink_on=change.sink_on, vlm=change.vlm)
    log_message(f"🔔 Alert rule {category}: {change.model_dump(exclude_none=True)}")
    return await asyncio.to_thread(_rules)


# ── RTSP cameras: added, their connection changed, taken out (user and password never leave the server) ──


class RtspCamera(BaseModel):
    name: str = Field(description="The base of the source id; stays when the connection changes")
    source_id: str
    host: str
    port: int = 554
    path: str | None = None
    cred: str | None = Field(None, description="Names the credentials: RTSP_<CRED>_USER / _PASSWORD in .env")
    profile: str = "webcam"
    api_port: int | None = None
    onvif_port: int | None = None
    face_channel: int | None = None
    snap_channel: int | None = None
    channel: int | None = None
    ptz: bool | None = None
    user_set: bool
    password_set: bool


class RtspCameras(BaseModel):
    cameras: list[RtspCamera]
    profiles: list[str]


class RtspConnection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str | None = None
    port: int | None = None
    path: str | None = None
    cred: str | None = None
    profile: str | None = None
    api_port: int | None = None
    onvif_port: int | None = None
    face_channel: int | None = None
    snap_channel: int | None = None
    channel: int | None = None
    ptz: bool | None = None
    user: str = Field("", description="Empty: the stored user stays")
    password: str = Field("", description="Empty: the stored password stays")


class NewRtspCamera(RtspConnection):
    name: str


def _rtsp() -> RtspCameras:
    from ..rtsp_cameras import PROFILES, rtsp_cameras

    return RtspCameras(cameras=[RtspCamera(**camera) for camera in rtsp_cameras()], profiles=list(PROFILES))


@router.get("/vigilantia/rtsp-cameras", response_model=RtspCameras, tags=["Vigilantia"])
async def vision_rtsp_cameras() -> RtspCameras:
    return await asyncio.to_thread(_rtsp)


@router.post("/vigilantia/rtsp-cameras", response_model=RtspCameras, status_code=201, tags=["Vigilantia"])
async def vision_rtsp_camera_add(camera: NewRtspCamera) -> RtspCameras:
    """A new camera; 409 for a name another camera has, 422 for a field it cannot take."""
    from ..rtsp_cameras import add_rtsp_camera

    fields = camera.model_dump(exclude_none=True, exclude={"name", "user", "password"})
    await asyncio.to_thread(add_rtsp_camera, camera.name, fields, camera.user, camera.password)
    log_message(f"📷 RTSP camera {camera.name!r} added ({sorted(fields)})")
    return await asyncio.to_thread(_rtsp)


@router.put("/vigilantia/rtsp-cameras/{name}", response_model=RtspCameras, tags=["Vigilantia"])
async def vision_rtsp_camera_change(name: str, connection: RtspConnection) -> RtspCameras:
    """Change the connection: the fields sent go into the entry, every other stays (a field sent as "" leaves it)."""
    from ..rtsp_cameras import change_rtsp_camera

    fields = connection.model_dump(exclude_unset=True, exclude={"user", "password"})
    await asyncio.to_thread(change_rtsp_camera, name, fields, connection.user, connection.password)
    log_message(f"📷 RTSP camera {name!r} changed ({sorted(fields)})")
    return await asyncio.to_thread(_rtsp)


@router.delete("/vigilantia/rtsp-cameras/{name}", response_model=RtspCameras, tags=["Vigilantia"])
async def vision_rtsp_camera_delete(name: str) -> RtspCameras:
    """Take the camera out; its credentials leave the .env when no other camera uses them, its events stay."""
    from ..rtsp_cameras import delete_rtsp_camera

    await asyncio.to_thread(delete_rtsp_camera, name)
    log_message(f"📷 RTSP camera {name!r} taken out")
    return await asyncio.to_thread(_rtsp)
