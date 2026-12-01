"""What a plugin reports to the core instead of the core knowing it: its endpoints (``api``), the chats it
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
from aifred.lib.plugin_base import PluginApi, SideChannel
from aifred.lib.user_error import Invalid, UserError
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel, FreeEchoChannel_instance, _devices, tts_reply

# ── api: a plugin's endpoints, mounted behind the caller's check and its switch ─────────────────────────────────

TOKEN = "guarded-token"
BEARER = {"Authorization": f"Bearer {TOKEN}"}


def _router(path: str, reached: list[str]) -> APIRouter:
    router = APIRouter()

    @router.get(path)
    async def endpoint() -> dict[str, bool]:
        reached.append(path)
        return {"ok": True}

    return router


class _ChannelWithEndpoints:
    def __init__(self, api: PluginApi | None) -> None:
        self.api = api


class _ChannelWhoseReportFails:
    @property
    def api(self) -> PluginApi:
        raise ImportError("its endpoint module does not import")


class _ToolWithEndpoints:
    name = "calculator"     # a real tool plugin's name: its refusal names it from its own i18n.json

    def __init__(self, api: PluginApi) -> None:
        self.api = api


class _ToolWithout:
    name = "translator"


@pytest.fixture
def mounted(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, list[str], dict[str, bool]]:
    """A fresh app with the routers of two channels and one tool plugin mounted (one channel's endpoints take a
    service token, ``TOKEN``), next to a channel whose report fails; ``on`` holds their switches."""
    reached: list[str] = []
    on = {"echo": True, "calculator": True, "guarded": True}
    monkeypatch.setenv("GUARDED_API_TOKEN", TOKEN)
    channels: dict[str, Any] = {
        "broken": _ChannelWhoseReportFails(),
        "echo": _ChannelWithEndpoints(PluginApi(_router("/echo-only", reached))),
        "guarded": _ChannelWithEndpoints(PluginApi(_router("/guarded-only", reached), service_token="guarded",
                                                   privacy=_router("/guarded-stored", reached))),
        "quiet": _ChannelWithEndpoints(None),
    }
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: channels)
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channels.get(name))
    monkeypatch.setattr(plugin_registry, "plugin_label", lambda channel: "Echo")
    monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: on.get(name, False))
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off",
                        lambda: [_ToolWithEndpoints(PluginApi(_router("/tool-only", reached),
                                                              privacy=_router("/tool-stored", reached))),
                                 _ToolWithout()])
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: on.get(name, False))
    app = FastAPI()

    @app.exception_handler(UserError)
    async def refusal(_request: Request, error: UserError) -> JSONResponse:
        return JSONResponse({"detail": error.message("en")}, status_code=error.status)

    mount_plugin_routers(app)
    return TestClient(app), reached, on


def test_each_plugin_reports_its_own_endpoints_and_they_serve_while_it_is_on(mounted) -> None:
    """A channel whose report fails is left out; the others and the app start (plugin atomicity)."""
    client, reached, _on = mounted
    assert client.get("/echo-only").json() == {"ok": True}
    assert client.get("/tool-only").json() == {"ok": True}
    assert client.get("/guarded-only", headers=BEARER).json() == {"ok": True}
    assert reached == ["/echo-only", "/tool-only", "/guarded-only"]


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


def test_the_privacy_endpoints_of_a_plugin_serve_while_it_is_off(mounted) -> None:
    """Seeing and deleting a plugin's stored data stays possible with the plugin off (data protection, 5c-2b); every
    other endpoint of it answers 409."""
    client, reached, on = mounted
    on["calculator"] = on["guarded"] = False
    assert client.get("/tool-only").status_code == 409
    assert client.get("/tool-stored").json() == {"ok": True}
    assert reached == ["/tool-stored"]


def test_the_privacy_endpoints_take_the_login_cookie_not_the_plugins_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """A plugin's service token is for its callers outside the browser; its privacy endpoints are the user's, behind the
    login cookie like every page. The cookie gate lets through only the token endpoints themselves (path AND method):
    on the same path a privacy endpoint with another method must still ask for the cookie (until the fix of 5c-2b the
    path alone opened it, without cookie and without token)."""
    from aifred.lib.api.app import _require_login_cookie
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    reached: list[str] = []
    token_router, privacy_router = APIRouter(), APIRouter()

    @token_router.get("/overlap")
    async def by_token() -> dict[str, bool]:
        reached.append("token")
        return {"ok": True}

    @privacy_router.delete("/overlap")
    async def by_cookie() -> dict[str, bool]:
        reached.append("privacy")
        return {"ok": True}

    monkeypatch.setenv("OVERLAP_API_TOKEN", TOKEN)
    channel = _ChannelWithEndpoints(PluginApi(token_router, service_token="overlap", privacy=privacy_router))
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: {"overlap": channel})
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channel if name == "overlap" else None)
    monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: True)
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", list)
    app = FastAPI()
    app.middleware("http")(_require_login_cookie)
    mount_plugin_routers(app)
    client = TestClient(app)
    assert client.delete("/overlap").status_code == 403                       # no cookie: the gate refuses
    assert client.delete("/overlap", headers=BEARER).status_code == 403       # the token does not open it either
    assert client.get("/overlap", headers=BEARER).json() == {"ok": True}       # the token endpoint passes the gate
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    assert client.delete("/overlap").json() == {"ok": True}
    assert reached == ["token", "privacy"]


def test_a_token_guarded_plugin_checks_the_caller_before_its_switch(mounted) -> None:
    """Who may not call the endpoint learns nothing, not even whether its plugin is on: 403 on or off."""
    client, reached, on = mounted
    for switched_on in (True, False):
        on["guarded"] = switched_on
        assert client.get("/guarded-only").status_code == 403
        assert client.get("/guarded-only", headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert client.get("/guarded-only", headers=BEARER).status_code == 409     # the caller may: now the switch
    assert reached == []


def test_the_announce_endpoints_are_the_echo_channels_own(
    monkeypatch: pytest.MonkeyPatch, channels_on: Callable[..., None],
) -> None:
    """``/api/audio/announce`` keeps its path; the code behind it is the plugin's, mounted through its report."""
    from aifred.plugins.channels.freeecho2_channel import announce_api

    assert FreeEchoChannel_instance.api == PluginApi(announce_api.router, service_token="announce")
    channels_on("freeecho2")
    monkeypatch.setenv("ANNOUNCE_API_TOKEN", "t")
    monkeypatch.setattr(announce_api, "announce_rooms", lambda target: ["from-the-plugin"])
    response = TestClient(api_app).get("/audio/announce/rooms", headers={"Authorization": "Bearer t"})
    assert response.json() == {"rooms": ["from-the-plugin"]}


def test_the_announce_endpoints_check_the_token_before_the_channels_switch(
    monkeypatch: pytest.MonkeyPatch, channels_on: Callable[..., None],
) -> None:
    """Agent-Orc's endpoints: without the token 403 whether the channel is on or off (the switch stays hidden from
    whoever may not call them); with it 409 while the channel is off."""
    monkeypatch.setenv("ANNOUNCE_API_TOKEN", "t")
    client = TestClient(api_app)
    body = {"room": "x", "text": "y", "speaker": "z"}
    for on in ((), ("freeecho2",)):
        channels_on(*on)
        assert client.get("/audio/announce/rooms").status_code == 403
        assert client.post("/audio/announce", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 403
    channels_on()
    assert client.get("/audio/announce/rooms", headers={"Authorization": "Bearer t"}).status_code == 409
    assert client.post("/audio/announce", json=body, headers={"Authorization": "Bearer t"}).status_code == 409


def test_the_announce_endpoints_pass_the_cookie_gate_because_the_plugin_reports_their_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The core names no path of a plugin: the announce paths reach their token check without a login cookie
    because the channel reports its token (``PluginApi.service_token``), not through a list in the core."""
    from starlette.applications import Starlette

    from aifred.lib.api import app as api_module
    from aifred.lib.i18n import t

    assert not any("announce" in path for path in api_module._COOKIE_EXEMPT_PATHS)
    monkeypatch.setenv("ANNOUNCE_API_TOKEN", "t")
    server = Starlette()
    server.mount("/api", api_app)
    response = TestClient(server).get("/api/audio/announce/rooms")    # no cookie, no token
    assert (response.status_code, response.json()["detail"]) == (403, t("error_invalid_token"))   # the token's refusal
    assert TestClient(server).get("/api/health").json()["detail"] == t("error_login_required")    # a core page's


@pytest.mark.parametrize("first", [
    "aifred.plugins.channels.freeecho2_channel.announce_api",
    "aifred.plugins.channels.freeecho2_channel",
    "aifred.plugins.tools.vigilantia.api",
])
def test_a_plugin_may_import_its_endpoint_module_first_and_the_built_api_serves_it(first: str) -> None:
    """Mounting is a build step, no import: a plugin's endpoint module imports from the API package, and whichever is
    imported first, the built API has the plugins' endpoints (in a fresh process, as at a start)."""
    import os
    import subprocess
    import sys

    script = (
        f"import importlib; importlib.import_module({first!r})\n"
        "from aifred.lib.api import build_api\n"
        "paths = build_api().openapi()['paths']\n"
        "assert '/audio/announce' in paths and '/audio/announce/rooms' in paths, sorted(paths)\n"
        "assert any(path.startswith('/vigilantia/') for path in paths)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script], cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True,
        env={**os.environ, "AIFRED_CLI_MODE": "1"}, timeout=300, check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]


def test_the_plugins_endpoints_are_mounted_once_per_app(mounted) -> None:
    """A second mount on the same app is refused instead of serving every endpoint twice; building the served API
    again finds it built and leaves it as it is."""
    from aifred.lib.api import build_api

    client, _reached, _on = mounted
    routes = len(client.app.routes)
    with pytest.raises(RuntimeError, match="mounted on this app already"):
        mount_plugin_routers(client.app)
    assert len(client.app.routes) == routes
    served = len(api_app.routes)
    assert build_api() is api_app
    assert len(api_app.routes) == served


def test_the_routers_of_tool_plugins_are_reported_by_their_plugins() -> None:
    """Vigilantia, the narrator and the player have their endpoints in their own folder (api/, api.py): each plugin
    reports its router, behind the login cookie like every page; Vigilantia also its privacy router."""
    from aifred.plugins.tools.audio_player.api import router as player_router
    from aifred.plugins.tools.narrator.api import router as narrator_router
    from aifred.plugins.tools.vigilantia.api.routers import privacy_router, router as vigilantia_router

    reported = {plugin.name: getattr(plugin, "api", None) for plugin in plugin_registry.tool_plugins_on_or_off()}
    assert reported["vigilantia"] == PluginApi(vigilantia_router, privacy=privacy_router)
    assert reported["audio_player"] == PluginApi(player_router)
    assert reported["narrator"] == PluginApi(narrator_router)


def test_a_tool_plugin_that_fails_to_import_does_not_keep_the_others_endpoints_away(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building the API imports every tool plugin, on or off: a broken one is logged and left out (plugin atomicity)."""
    working = _ToolWithout()

    def load(plugin_dir: Path) -> Any:
        if plugin_dir.name == "broken":
            raise ImportError("a dependency of a switched-off plugin is missing")
        return working

    monkeypatch.setattr(plugin_registry, "_tools_on_or_off", None)
    monkeypatch.setattr(plugin_registry, "_plugin_dirs", lambda kind: [Path("broken"), Path("translator")])
    monkeypatch.setattr(plugin_registry, "_tool_plugin_in", load)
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


class _ToolWithAnAlertsChat:
    name = "doorbell"
    side_channels = [SideChannel("doorbell", "🔔", "channel_label")]


def test_a_tool_plugin_reports_the_chat_of_its_alerts(monkeypatch: pytest.MonkeyPatch) -> None:
    """An alert's producer is the channel of its session: a tool plugin names that chat itself (K4 of 5c-3), the
    core keeps no emoji or name for it."""
    owner = _ToolWithAnAlertsChat()
    monkeypatch.setattr(plugin_registry, "all_channels", dict)
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: None)
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: [owner])
    assert message_processor.channel_emoji("doorbell") == "🔔"


def test_the_chat_of_vigilantias_alerts_is_the_plugins_side_channel_not_a_core_channel() -> None:
    from aifred.plugins.tools.vigilantia import plugin as vigilantia

    assert vigilantia.name not in config.NON_PLUGIN_CHANNEL_EMOJIS
    assert [side.name for side in vigilantia.side_channels] == [vigilantia.name]
    assert message_processor.channel_emoji(vigilantia.name) == "📷"
    assert message_processor.channel_display_label(vigilantia.name) == "Vigilantia"   # the plugin's own text


def test_the_intercom_chat_is_the_echo_plugins_side_channel_not_a_core_channel() -> None:
    assert "intercom" not in config.NON_PLUGIN_CHANNEL_EMOJIS
    assert [side.name for side in FreeEchoChannel_instance.side_channels] == ["intercom"]
    assert message_processor.channel_emoji("intercom") == "📣"
    assert message_processor.channel_display_label("intercom") == "Durchsagen"   # the plugin's own text (ui_language de)


def test_the_sessions_of_a_channel_whose_plugin_is_gone_stay_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A plugin can be missing or fail to import, the core is always there: the session list still shows the
    sessions of its channels and of its side channels (a channel's or a tool plugin's, like the chat of Vigilantia's
    alerts), under the channel's id and without an emoji."""
    from aifred.lib.api.sessions import _summary_of

    monkeypatch.setattr(plugin_registry, "all_channels", dict)
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: None)
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", list)
    for channel in ("freeecho2", "intercom", "vigilantia"):
        summary = _summary_of({
            "session_id": "s", "title": "t", "last_message_at": "", "last_message_display": "", "message_count": 1,
            "channel": channel, "read_until": "", "unread": 0,
        })
        assert (summary.channel_label, summary.channel_emoji) == (channel, "")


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


@pytest.mark.parametrize(("language", "start"), [("de", "AIfred kalibriert gerade"), ("en", "AIfred is currently calibrating")])
def test_the_calibration_refusal_is_worded_in_the_ui_language(
    monkeypatch: pytest.MonkeyPatch, language: str, start: str,
) -> None:
    """The refusal a channel sends reads in the language of the interface, like the channel's name in its messages."""
    from aifred.lib import calibration_gate, i18n

    monkeypatch.setattr(calibration_gate, "is_calibration_active", lambda: True)
    monkeypatch.setattr(i18n, "get_language", lambda: language)
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: _SpeakingChannel())
    message = InboundMessage(channel="mail", channel_id="x", sender="x", text="Hallo", timestamp=datetime.now())
    reply = asyncio.run(message_processor.process_inbound(message))
    assert reply is not None and reply.text.startswith(start)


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
        channel="freeecho2", channel_id="buero", recipient="buero", text="AIfred is calibrating",
        metadata={"calibration_gate": True, "session_id": None}, parts=[ReplyPart("aifred", "AIfred is calibrating")],
    )
    original = InboundMessage(channel="freeecho2", channel_id="buero", sender="buero", text="", timestamp=datetime.now())
    try:
        with patch("aifred.plugins.channels.freeecho2_channel.audio_channel.AUDIO_CHANNEL", audio_channel):
            asyncio.run(FreeEchoChannel().send_reply(refusal, original))
    finally:
        _devices.clear()
    orc.play_notification.assert_awaited_once_with(None, start_tone=True, end_tone=False)
    speech.assert_not_awaited()     # speech would take the GPU the calibration holds


# ── one vocabulary: the audio types, the channels a job can deliver on ──────────────────────────────────────────


def test_the_tools_offer_the_cores_audio_types(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tone before an announcement is the core's word (``envelope.AUDIO_TYPES``): the Echo's tool and the Horarium
    offer exactly those, no list of their own."""
    import aifred.plugins.channels.freeecho2_channel as echo
    from aifred.plugins.tools import horarium
    from aifred.lib.plugin_base import PluginContext

    monkeypatch.setattr(echo, "AUDIO_TYPES", ("soft",), raising=False)
    monkeypatch.setattr(horarium, "AUDIO_TYPES", ("soft",), raising=False)
    [announce] = FreeEchoChannel_instance.get_tools(PluginContext(agent_id="aifred", lang="en", session_id="s"))
    assert announce.parameters["properties"]["audio_type"]["enum"] == ["soft"]
    for tool in ("horarium_create", "horarium_update"):
        assert horarium.HorariumPlugin._parameters(tool)["properties"]["audio_type"]["enum"] == ["soft"]


def test_the_horarium_offers_the_channels_switched_on_by_what_they_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Horarium names no channel: the field lists the channels switched on, those that speak in rooms marked."""
    from aifred.plugins.tools import horarium
    from aifred.lib import scheduler

    class _Rooms:
        speaks_in_rooms = True

    class _Mail:
        speaks_in_rooms = False

    channels = {"halls": _Rooms(), "post": _Mail()}
    monkeypatch.setattr(scheduler, "delivery_channels", lambda: sorted(channels.items()))
    monkeypatch.setattr(horarium, "delivery_channels", lambda: sorted(channels.items()), raising=False)
    monkeypatch.setattr(plugin_registry, "get_channel", channels.get)
    monkeypatch.setattr(horarium, "plugin_display_name", lambda channel, lang: type(channel).__name__.strip("_"),
                        raising=False)
    for tool in ("horarium_create", "horarium_update"):
        description = horarium.HorariumPlugin._parameters(tool)["properties"]["channel"]["description"]
        assert description.endswith(": halls (Rooms, spoken in rooms), post (Mail)")
        assert "freeecho2" not in json.dumps(horarium.HorariumPlugin._parameters(tool))
