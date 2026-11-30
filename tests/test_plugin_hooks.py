"""What a plugin reports to the core instead of the core knowing it: its endpoints (``api_router``), the chats it
keeps under a channel name of their own (``side_channels``), the texts of its own refusals (``UserError`` with
``catalog``), and how a speaking channel answers the calibration gate (``send_reply`` with ``calibration_gate``)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.testclient import TestClient

from aifred.lib import config, message_processor, plugin_registry
from aifred.lib.api.app import api_app, mount_plugin_routers
from aifred.lib.envelope import InboundMessage, OutboundMessage, ReplyPart
from aifred.lib.plugin_base import SideChannel
from aifred.lib.user_error import Invalid, UserError
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel, FreeEchoChannel_instance, _devices, tts_reply

# ── api_router: a plugin's endpoints, mounted behind its switch ──────────────────────────────────────────────────


def _router(path: str, reached: list[str]) -> APIRouter:
    router = APIRouter()

    @router.get(path)
    async def endpoint() -> dict[str, bool]:
        reached.append(path)
        return {"ok": True}

    return router


class _ChannelWithEndpoints:
    def __init__(self, router: APIRouter | None) -> None:
        self.api_router = router


class _ToolWithEndpoints:
    name = "calculator"     # a real tool plugin's name: its refusal names it from its own i18n.json

    def __init__(self, router: APIRouter) -> None:
        self.api_router = router


class _ToolWithout:
    name = "translator"


@pytest.fixture
def mounted(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, list[str], dict[str, bool]]:
    """A fresh app with the routers of one channel and one tool plugin mounted; ``on`` holds their switches."""
    reached: list[str] = []
    on = {"echo": True, "calculator": True}
    channels: dict[str, Any] = {"echo": _ChannelWithEndpoints(_router("/echo-only", reached)), "quiet": _ChannelWithEndpoints(None)}
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: channels)
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channels.get(name))
    monkeypatch.setattr(plugin_registry, "plugin_label", lambda channel: "Echo")
    monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: on.get(name, False))
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off",
                        lambda: [_ToolWithEndpoints(_router("/tool-only", reached)), _ToolWithout()])
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: on.get(name, False))
    app = FastAPI()

    @app.exception_handler(UserError)
    async def refusal(_request: Request, error: UserError) -> JSONResponse:
        return JSONResponse({"detail": error.message("en")}, status_code=error.status)

    mount_plugin_routers(app)
    return TestClient(app), reached, on


def test_each_plugin_reports_its_own_endpoints_and_they_serve_while_it_is_on(mounted) -> None:
    client, reached, _on = mounted
    assert client.get("/echo-only").json() == {"ok": True}
    assert client.get("/tool-only").json() == {"ok": True}
    assert reached == ["/echo-only", "/tool-only"]


def test_a_channel_that_is_off_answers_409_before_its_endpoint_runs(mounted) -> None:
    client, reached, on = mounted
    on["echo"] = False
    response = client.get("/echo-only")
    assert response.status_code == 409 and "Echo" in response.json()["detail"]
    assert reached == []
    on["echo"] = True       # switched on again: it serves at once, no restart
    assert client.get("/echo-only").status_code == 200


def test_a_tool_plugin_that_is_off_answers_409_before_its_endpoint_runs(mounted) -> None:
    client, reached, on = mounted
    on["calculator"] = False
    assert client.get("/tool-only").status_code == 409
    assert reached == []


def test_the_announce_endpoints_are_the_echo_channels_own(
    monkeypatch: pytest.MonkeyPatch, channels_on: Callable[..., None],
) -> None:
    """``/api/audio/announce`` keeps its path; the code behind it is the plugin's, mounted through its report."""
    from aifred.plugins.channels.freeecho2_channel import announce_api

    assert FreeEchoChannel_instance.api_router is announce_api.router
    channels_on("freeecho2")
    monkeypatch.setenv("ANNOUNCE_API_TOKEN", "t")
    monkeypatch.setattr(announce_api, "announce_rooms", lambda target: ["from-the-plugin"])
    response = TestClient(api_app).get("/audio/announce/rooms", headers={"Authorization": "Bearer t"})
    assert response.json() == {"rooms": ["from-the-plugin"]}


def test_the_announce_endpoints_refuse_while_the_channel_is_off_even_without_a_token(channels_on: Callable[..., None]) -> None:
    """The switch is checked first: while the channel is off, the endpoint is not there for anyone."""
    channels_on()
    client = TestClient(api_app)
    assert client.get("/audio/announce/rooms").status_code == 409
    assert client.post("/audio/announce", json={"room": "x", "text": "y", "speaker": "z"}).status_code == 409


def test_the_core_routers_of_tool_plugins_are_reported_by_their_plugins() -> None:
    """Vision, audio player and narrator still have their endpoints in the core: their plugins report them."""
    from aifred.lib.api.app import audio_player_api, narrator_api, vision_api

    reported = {plugin.name: getattr(plugin, "api_router", None) for plugin in plugin_registry.tool_plugins_on_or_off()}
    assert reported["vision"] is vision_api
    assert reported["audio_player"] is audio_player_api
    assert reported["narrator"] is narrator_api


def test_a_tool_plugin_that_fails_to_import_does_not_keep_the_others_endpoints_away(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building the API imports every tool plugin, on or off: a broken one is logged and left out (plugin atomicity)."""
    working = _ToolWithout()

    def load(name: str) -> Any:
        if name == "broken":
            raise ImportError("a dependency of a switched-off plugin is missing")
        return working

    monkeypatch.setattr(plugin_registry, "_plugin_dirs", lambda kind: [Path("broken"), Path("translator")])
    monkeypatch.setattr(plugin_registry, "get_tool_plugin_on_or_off", load)
    assert plugin_registry.tool_plugins_on_or_off() == [working]


# ── side_channels: a chat of a plugin under a channel name of its own ────────────────────────────────────────────


class _ChannelWithASideChat:
    name = "rooms"
    side_channels = [SideChannel("rooms-chat", "🛎️", "rooms_chat_label")]


def test_the_emoji_of_a_side_channel_comes_from_its_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _ChannelWithASideChat()
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: {"rooms": owner})
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: owner if name == "rooms" else None)
    assert message_processor.channel_emoji("rooms-chat") == "🛎️"


def test_the_intercom_chat_is_the_echo_plugins_side_channel_not_a_core_channel() -> None:
    assert "intercom" not in config.NON_PLUGIN_CHANNEL_EMOJIS
    assert [side.name for side in FreeEchoChannel_instance.side_channels] == ["intercom"]
    assert message_processor.channel_emoji("intercom") == "📣"
    assert message_processor.channel_display_label("intercom") == "Durchsagen"   # the plugin's own text (ui_language de)


# ── UserError with catalog: a plugin's refusal, worded in its own i18n.json ──────────────────────────────────────


def test_a_plugins_refusal_is_worded_from_its_own_catalog(tmp_path: Path) -> None:
    (tmp_path / "i18n.json").write_text(json.dumps({"error_row_taken": {"de": "„{name}“ gibt es schon.", "en": "“{name}” exists already."}}))
    refusal = Invalid("row_taken", catalog=tmp_path, name="orc")
    assert refusal.message("de") == "„orc“ gibt es schon."
    assert str(refusal) == "“orc” exists already."            # logs read in English
    assert refusal.values == {"name": "orc"}                  # the catalog is no value of the text


def test_the_echo_plugins_refusals_are_worded_by_the_plugin() -> None:
    from aifred.plugins.channels.freeecho2_channel.voice_routes import validate_voice_route

    with pytest.raises(Invalid) as refused:
        validate_voice_route("orc", {"label": "Agent-Orc"})
    assert refused.value.message("de") == "Sprach-Weiche „orc“: Es fehlen url, token_file, timeout_seconds."


# ── calibration_gate: every channel gets the refusal, a speaking one answers it in its own way ───────────────────


class _SpeakingChannel:
    def __init__(self) -> None:
        self.sent: list[OutboundMessage] = []

    def build_reply_metadata(self, message: InboundMessage) -> dict[str, Any]:
        return {}

    async def send_reply(self, outbound: OutboundMessage, original: InboundMessage) -> None:
        self.sent.append(outbound)


def test_the_calibration_refusal_goes_to_every_channel_the_echo_too(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import calibration_gate

    channel = _SpeakingChannel()
    monkeypatch.setattr(calibration_gate, "is_calibration_active", lambda: True)
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channel)
    message = InboundMessage(channel="freeecho2", channel_id="buero", sender="buero", text="Hallo", timestamp=datetime.now())
    reply = asyncio.run(message_processor.process_inbound(message))
    assert reply is not None and reply.metadata["sent"] is True
    assert [outbound.metadata["calibration_gate"] for outbound in channel.sent] == [True]


def test_the_echo_answers_the_calibration_refusal_with_its_tone_and_speaks_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    _devices.clear()
    _devices["buero"] = MagicMock(closed=False)
    orc = MagicMock()
    orc.play_notification = AsyncMock()
    audio_channel = MagicMock()
    audio_channel.get_orchestrator = MagicMock(return_value=orc)
    speech = AsyncMock()
    monkeypatch.setattr(tts_reply, "start_speech_stream", speech)
    refusal = OutboundMessage(
        channel="freeecho2", channel_id="buero", recipient="buero", text="AIfred is calibrating", media=None,
        metadata={"calibration_gate": True, "session_id": None}, parts=[ReplyPart("aifred", "AIfred is calibrating")],
    )
    original = InboundMessage(channel="freeecho2", channel_id="buero", sender="buero", text="", timestamp=datetime.now())
    try:
        with patch("aifred.lib.audio_channels.resolve", return_value=audio_channel):
            asyncio.run(FreeEchoChannel().send_reply(refusal, original))
    finally:
        _devices.clear()
    orc.play_notification.assert_awaited_once_with(None, start_tone=True, end_tone=False)
    speech.assert_not_awaited()     # speech would take the GPU the calibration holds
