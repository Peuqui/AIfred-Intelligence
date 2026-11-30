"""Sprach-Weiche: Routentabelle, Weitergabe an den externen Dienst, Dokumentation in der Sitzung."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Coroutine
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from aiohttp import web

import aifred.lib.message_processor as mp
from aifred.lib.security import AUTHENTICATED_DEVICE_KEY
from aifred.plugins.channels.freeecho2_channel import _shared as shared
from aifred.plugins.channels.freeecho2_channel import commands, pipeline, voice_routes
from aifred.plugins.channels.freeecho2_channel._shared import PendingWake
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel
from aifred.plugins.channels.freeecho2_channel.voice_routes import forward_voice, load_voice_routes


def run(coro):
    return asyncio.run(coro)


# ── Routentabelle ────────────────────────────────────────────────────

def test_missing_file_means_no_routes(tmp_path: Path):
    assert load_voice_routes(tmp_path / "nope.json") == {}


def test_valid_table_is_loaded(tmp_path: Path):
    table = {"orc": {"label": "Agent-Orc", "url": "http://x/api/voice", "token_file": "/t", "timeout_seconds": 5}}
    path = tmp_path / "routes.json"
    path.write_text(json.dumps(table))
    assert load_voice_routes(path) == table


def test_incomplete_route_is_refused_loudly(tmp_path: Path):
    path = tmp_path / "routes.json"
    path.write_text(json.dumps({"orc": {"label": "Agent-Orc", "url": "http://x"}}))
    with pytest.raises(ValueError, match="token_file"):
        load_voice_routes(path)


# ── Weitergabe (echter HTTP-Server als Gegenstelle) ─────────────────

def _serve(handler) -> tuple[web.AppRunner, int]:
    async def start() -> tuple[web.AppRunner, int]:
        app = web.Application()
        app.router.add_post("/api/voice", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port: int = runner.addresses[0][1]
        return runner, port
    return run_with_loop(start())


_LOOP = asyncio.new_event_loop()


def run_with_loop[T](coro: Coroutine[Any, Any, T]) -> T:
    return _LOOP.run_until_complete(coro)


@pytest.fixture
def orc_endpoint(tmp_path: Path):
    seen: dict = {}

    async def handler(request: web.Request) -> web.Response:
        seen["auth"] = request.headers.get("Authorization")
        form = await request.post()
        seen["fields"] = {k: v for k, v in form.items() if k != "audio"}
        audio = form["audio"]
        assert isinstance(audio, web.FileField), "the audio must arrive as a file"
        seen["audio_type"] = audio.content_type
        seen["body"] = audio.file.read()
        if seen["auth"] != "Bearer geheim":
            return web.json_response({"detail": "no"}, status=401)
        return web.json_response({"action": "asked", "agent": "Whisper"})

    runner, port = _serve(handler)
    token = tmp_path / "voice-token"
    token.write_text("geheim\n")
    route = {"url": f"http://127.0.0.1:{port}/api/voice", "token_file": str(token), "timeout_seconds": 5}
    yield route, seen, token
    run_with_loop(runner.cleanup())


@pytest.fixture
def recording(tmp_path: Path) -> str:
    path = tmp_path / "aufnahme.wav"
    path.write_bytes(b"RIFF....WAVEdata")
    return str(path)


def test_the_utterance_goes_to_the_route_with_the_bearer_token(orc_endpoint, recording):
    route, seen, _ = orc_endpoint
    outcome = run_with_loop(forward_voice("orc", route, "Buero-Puck-2", "Whisper committe bitte äöü", recording, "hallo agent ork"))
    assert outcome == {"action": "asked", "agent": "Whisper"}
    assert seen["auth"] == "Bearer geheim"
    # "route": the name the target reports back with its announcements; "wake": the phrase it names in its spoken lines
    assert seen["fields"] == {
        "room": "Buero-Puck-2", "text": "Whisper committe bitte äöü", "route": "orc", "wake": "hallo agent ork",
    }
    assert seen["audio_type"] == "audio/wav"
    assert seen["body"] == b"RIFF....WAVEdata"       # the recording, unchanged


def test_a_wrong_token_is_an_error(orc_endpoint, recording):
    route, _, token = orc_endpoint
    token.write_text("falsch")
    with pytest.raises(httpx.HTTPStatusError):
        run_with_loop(forward_voice("orc", route, "buero", "x", recording, "hallo agent ork"))


def test_an_empty_token_file_is_an_error(orc_endpoint, recording):
    route, _, token = orc_endpoint
    token.write_text("  \n")
    with pytest.raises(ValueError, match="empty"):
        run_with_loop(forward_voice("orc", route, "buero", "x", recording, "hallo agent ork"))


def test_an_unreachable_route_is_an_error(orc_endpoint, recording):
    route, _, _ = orc_endpoint
    route = {**route, "url": "http://127.0.0.1:1/api/voice"}
    with pytest.raises(httpx.HTTPError):
        run_with_loop(forward_voice("orc", route, "buero", "x", recording, "hallo agent ork"))


# ── Die Weiche im Kanal ──────────────────────────────────────────────

ROUTE = {"url": "http://x/api/voice", "token_file": "/t", "timeout_seconds": 5}


@pytest.fixture
def routed(monkeypatch):
    monkeypatch.setattr(pipeline, "channel_language", lambda: "de")
    recorded: list[dict] = []
    monkeypatch.setattr(mp, "record_routed_voice_turn", lambda *a, **k: recorded.append(k))
    channel = FreeEchoChannel()
    channel.send_done = AsyncMock(return_value=True)  # type: ignore[method-assign]
    return channel, recorded


def test_success_closes_the_round_and_documents_it(routed, monkeypatch):
    channel, recorded = routed
    forward = AsyncMock(return_value={"action": "asked", "agent": "Whisper"})
    monkeypatch.setattr(pipeline, "forward_voice", forward)
    monkeypatch.setattr(pipeline, "device_metadata", lambda: {AUTHENTICATED_DEVICE_KEY: True})
    run(channel._route_voice("buero", "orc", ROUTE, "Whisper, committe bitte", "/tmp/a.wav", "hallo agent ork"))
    forward.assert_awaited_once_with(
        "orc", ROUTE, "buero", "Whisper, committe bitte", "/tmp/a.wav", "hallo agent ork",
    )  # the route names itself, the phrase travels with the request
    channel.send_done.assert_awaited_once_with("buero", reason="routed_to_orc")
    assert recorded == [{
        "sender": "buero", "text": "Whisper, committe bitte", "route_name": "orc",
        "outcome": "Rückfrage: an Whisper?", "metadata": {AUTHENTICATED_DEVICE_KEY: True},   # the puck's sign-in, for the trust
    }]


@pytest.mark.parametrize("error", [
    httpx.ConnectError("refused"), httpx.HTTPStatusError(
        "502", request=httpx.Request("POST", "http://orc.test/api/voice"), response=httpx.Response(502),
    ), ValueError("empty"),
])
def test_failure_is_loud_closes_with_route_failed_and_does_not_fall_back(routed, monkeypatch, error):
    channel, recorded = routed
    monkeypatch.setattr(pipeline, "forward_voice", AsyncMock(side_effect=error))
    run(channel._route_voice("buero", "orc", ROUTE, "hallo", "/tmp/a.wav", "hallo agent ork"))
    channel.send_done.assert_awaited_once_with("buero", reason="route_failed")
    assert recorded[0]["outcome"].startswith("Weiterleitung fehlgeschlagen: ")


# ── Der Ausgang in der Sprache des Kanals ────────────────────────────

OUTCOME_TEXTS = {
    ("asked", "de"): "Rückfrage: an Whisper?", ("asked", "en"): "asking back: to Whisper?",
    ("sent", "de"): "gesendet an Whisper", ("sent", "en"): "sent to Whisper",
    ("discarded", "de"): "verworfen", ("discarded", "en"): "discarded",
    ("which_agent", "de"): "fragt, an welchen Agenten", ("which_agent", "en"): "asking which agent",
    ("no_agent", "de"): "kein Agent erkannt", ("no_agent", "en"): "no agent recognized",
}


@pytest.mark.parametrize(("action", "language"), list(OUTCOME_TEXTS))
def test_each_known_action_is_documented_in_the_channel_language(routed, monkeypatch, action, language):
    channel, recorded = routed
    monkeypatch.setattr(pipeline, "channel_language", lambda: language)
    monkeypatch.setattr(pipeline, "forward_voice", AsyncMock(return_value={"action": action, "agent": "Whisper"}))
    run(channel._route_voice("buero", "orc", ROUTE, "hallo", "/tmp/a.wav", "hallo agent ork"))
    assert recorded[0]["outcome"] == OUTCOME_TEXTS[(action, language)]


@pytest.mark.parametrize(("language", "expected"), [
    ("de", "Weiterleitung fehlgeschlagen: ConnectError: refused"),
    ("en", "forwarding failed: ConnectError: refused"),
])
def test_a_failed_forward_names_its_reason_in_the_channel_language(routed, monkeypatch, language, expected):
    channel, recorded = routed
    monkeypatch.setattr(pipeline, "channel_language", lambda: language)
    monkeypatch.setattr(pipeline, "forward_voice", AsyncMock(side_effect=httpx.ConnectError("refused")))
    run(channel._route_voice("buero", "orc", ROUTE, "hallo", "/tmp/a.wav", "hallo agent ork"))
    assert recorded[0]["outcome"] == expected


def test_a_failure_without_a_message_names_only_its_type(routed, monkeypatch):
    channel, recorded = routed
    monkeypatch.setattr(pipeline, "forward_voice", AsyncMock(side_effect=httpx.ReadTimeout("")))
    run(channel._route_voice("buero", "orc", ROUTE, "hallo", "/tmp/a.wav", "hallo agent ork"))
    assert recorded[0]["outcome"] == "Weiterleitung fehlgeschlagen: ReadTimeout"


def test_an_unknown_action_is_shown_verbatim_and_logged_as_a_warning(routed, monkeypatch):
    channel, recorded = routed
    channel.channel_log = MagicMock()
    monkeypatch.setattr(pipeline, "forward_voice", AsyncMock(return_value={"action": "snoozed", "agent": "Whisper"}))
    run(channel._route_voice("buero", "orc", ROUTE, "hallo", "/tmp/a.wav", "hallo agent ork"))
    assert recorded[0]["outcome"] == "snoozed (Whisper)"
    warnings = [c for c in channel.channel_log.call_args_list if c.args[1:] == ("warning",)]
    assert len(warnings) == 1 and "'snoozed'" in warnings[0].args[0]


@pytest.mark.parametrize("missing_phrase", [None, ""])
def test_a_wake_frame_without_a_phrase_is_loud_closes_with_route_failed_and_sends_nothing(
    routed, monkeypatch, missing_phrase,
):
    """The target names the phrase in its spoken lines and has no other source for it: no phrase, no request."""
    channel, recorded = routed
    forward = AsyncMock()
    monkeypatch.setattr(pipeline, "forward_voice", forward)
    run(channel._route_voice("buero", "orc", ROUTE, "hallo", "/tmp/a.wav", missing_phrase))
    forward.assert_not_awaited()
    channel.send_done.assert_awaited_once_with("buero", reason="route_failed")
    assert recorded[0]["outcome"].startswith("Weiterleitung fehlgeschlagen: ValueError: the wake frame carried no phrase")


# ── Der Wake-Frame des Pucks ─────────────────────────────────────────

@pytest.fixture
def wake_frames(monkeypatch):
    """The channel's text-frame handler with the position and stop handling faked away, and a clean
    registry of pending wakes."""
    pending: dict[str, PendingWake] = {}
    monkeypatch.setattr(shared, "_pending_wake", pending)
    monkeypatch.setattr(commands, "_pending_wake", pending)
    channel = FreeEchoChannel()
    channel._handle_command_token = AsyncMock()  # type: ignore[method-assign]
    channel._override_position_with_consumed_ms = MagicMock()  # type: ignore[method-assign]
    ws = MagicMock()
    ws.send_str = AsyncMock()

    def send(frame: dict) -> None:
        run(channel._handle_text(ws, frame, "buero"))

    return send, pending, channel


def test_a_wake_frame_keeps_agent_and_phrase_together_for_the_next_audio(wake_frames):
    send, pending, _ = wake_frames
    send({"type": "wake", "room": "buero", "agent": "orc", "phrase": "hallo agent ork", "consumed_ms": 0})
    assert pending == {"buero": PendingWake(agent="orc", phrase="hallo agent ork")}


def test_a_wake_frame_without_a_phrase_is_kept_without_one(wake_frames):
    send, pending, _ = wake_frames
    send({"type": "wake", "room": "buero", "agent": "orc", "consumed_ms": 0})
    assert pending == {"buero": PendingWake(agent="orc", phrase=None)}


@pytest.mark.parametrize("token", ["_stop", "_pause"])
def test_command_tokens_are_handled_at_once_and_leave_no_pending_wake(wake_frames, token):
    send, pending, channel = wake_frames
    pending["buero"] = PendingWake(agent="orc", phrase="hallo agent ork")  # from an earlier wake without audio
    send({"type": "wake", "room": "buero", "agent": token, "consumed_ms": 0})
    channel._handle_command_token.assert_awaited_once_with(token, "buero")
    assert pending == {}


# ── Dokumentation in der Sitzung (Chat- UND LLM-History) ─────────────

class _FakeRoutingTable:
    def get_route(self, channel, channel_id):
        return None

    def set_route(self, channel, channel_id, session_id):
        return None


@pytest.fixture
def session_store(monkeypatch):
    store: dict = {"chat_history": [], "llm_history": []}

    def fake_update(session_id, chat_history, *args, llm_history=None, **kwargs):
        store["chat_history"] = chat_history
        if llm_history is not None:
            store["llm_history"] = llm_history

    monkeypatch.setattr(mp, "routing_table", _FakeRoutingTable())
    monkeypatch.setattr(voice_routes, "load_voice_routes", lambda: {"orc": {"label": "Agent-Orc"}})
    monkeypatch.setattr(mp, "create_empty_session", lambda *a, **k: None)
    monkeypatch.setattr(mp, "push_hub_notification", lambda *a, **k: None)
    monkeypatch.setattr(mp, "update_chat_data", fake_update)
    import aifred.lib.session_storage as ss
    monkeypatch.setattr(ss, "load_session", lambda sid: {"data": store})
    return store


def test_the_routed_exchange_lands_in_chat_and_llm_history(session_store):
    mp.record_routed_voice_turn(
        "freeecho2", "Buero-Puck-2", sender="Buero-Puck-2",
        text="Whisper, committe bitte", route_name="orc", outcome="asked (Whisper)",
        metadata={AUTHENTICATED_DEVICE_KEY: True},
    )
    chat = session_store["chat_history"]
    # chat: who said it (user via the puck), where it went, then what came back
    assert chat[0]["role"] == "user"
    # Shown by the service's readable name (the label), not by the route key "orc".
    assert "Buero-Puck-2" in chat[0]["content"] and "→ Agent-Orc" in chat[0]["content"]
    assert "Whisper, committe bitte" in chat[0]["content"]
    assert chat[1]["role"] == "assistant" and chat[1]["content"] == "asked (Whisper)"
    assert "Agent-Orc" in chat[1]["agent_display_name"]

    llm = session_store["llm_history"]
    assert llm[0]["role"] == "user"
    assert "<external_message" in llm[0]["content"] and "Whisper, committe bitte" in llm[0]["content"]
    assert 'trust="owner"' in llm[0]["content"]   # a puck signed in with the token is the owner's
    assert llm[1]["role"] == "assistant" and "asked (Whisper)" in llm[1]["content"]


def test_the_routes_session_is_titled_after_the_label_of_its_service_not_the_route_name(session_store, monkeypatch):
    titles: list[str] = []
    monkeypatch.setattr(mp, "create_empty_session", lambda *a, title, **k: titles.append(title))
    monkeypatch.setattr(mp, "channel_display_label", lambda channel: "FreeEcho.2")
    mp.open_routed_session("freeecho2", "buero", "sid", voice_route="orc")
    mp.open_routed_session("freeecho2", "buero", "sid")
    assert titles == ["FreeEcho.2 buero · Agent-Orc", ""]


def test_a_second_exchange_is_appended_not_replaced(session_store):
    for text in ("erstens", "zweitens"):
        mp.record_routed_voice_turn(
            "freeecho2", "buero", sender="buero", text=text, route_name="orc", outcome="sent (Hal)",
            metadata={AUTHENTICATED_DEVICE_KEY: False},
        )
    assert len(session_store["chat_history"]) == 4 and len(session_store["llm_history"]) == 4
    assert all('trust="external"' in entry["content"] for entry in session_store["llm_history"][::2])


def test_the_routed_utterance_reaches_an_open_page_like_its_outcome(session_store, monkeypatch):
    """The user's words of a routed voice turn are published as message_added, as the outcome is."""
    from aifred.lib import session_events

    published: list[tuple[str, dict]] = []
    monkeypatch.setattr(session_events, "publish", lambda sid, kind, data: published.append((kind, data)))
    mp.record_routed_voice_turn(
        "freeecho2", "buero", sender="buero", text="Hallo Orc", route_name="orc", outcome="asked (Hal)",
        metadata={AUTHENTICATED_DEVICE_KEY: True},
    )
    assert [kind for kind, _ in published] == ["message_added", "message_added"]
    spoken, outcome = (data["entry"] for _, data in published)
    assert spoken["role"] == "user" and "Hallo Orc" in spoken["content"]
    assert outcome["role"] == "assistant" and outcome["content"] == "asked (Hal)"
    assert all(data["ends_turn"] is False for _, data in published)


# ── Die Sitzung der Weiche: eine je Raum und Weiche, nicht die des Raums ──

def test_the_route_session_is_keyed_and_titled_by_room_and_route_and_the_rooms_stays_out(tmp_path, monkeypatch):
    from aifred.lib import routing_table as routing_module
    from aifred.lib.routing_table import RoutingTable
    from aifred.lib.session_storage import load_session

    table = RoutingTable(tmp_path / "routing.db")
    monkeypatch.setattr(routing_module, "routing_table", table)
    monkeypatch.setattr(mp, "routing_table", table)
    monkeypatch.setattr(mp, "push_hub_notification", lambda *a, **k: None)
    monkeypatch.setattr(voice_routes, "load_voice_routes", lambda: {"orc": {"label": "Agent-Orc"}})

    session_id = mp.record_routed_voice_turn(
        "freeecho2", "Buero-Puck-2", sender="Buero-Puck-2", text="Hallo Orc", route_name="orc",
        outcome="asked (Hal)", metadata={AUTHENTICATED_DEVICE_KEY: True},
    )
    mp.record_routed_voice_turn(
        "freeecho2", "Buero-Puck-2", sender="Buero-Puck-2", text="noch was", route_name="orc",
        outcome="sent (Hal)", metadata={AUTHENTICATED_DEVICE_KEY: True},
    )

    route = table.get_route("freeecho2", "voice:orc:Buero-Puck-2")
    assert route is not None and route.session_id == session_id  # the second exchange found the first one's session
    assert table.get_route("freeecho2", "Buero-Puck-2") is None  # the room's own session was not created
    session = load_session(session_id)
    assert session is not None and session["channel"] == "freeecho2"
    assert session["data"]["title"] == "FreeEcho.2 Buero-Puck-2 · Agent-Orc"  # keyed by the route name, titled by its service
    assert len(session["data"]["chat_history"]) == 4
