"""FreeEcho.2: a recording becomes a chat only when it becomes a question for AIfred (pipeline._handle_audio).

Until 30.11.2026 the session was created before the speech recognition: a recording with no text left an empty
"Unbenannter Chat" behind. Real session storage, real routing
table (a file of its own) and the real debug bus; only the speech recognition, the engine and the websocket are faked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import aifred.lib.message_processor as mp
from aifred.lib import debug_bus, routing_table, session_events
from aifred.lib.config import MESSAGE_HUB_OWNER
from aifred.lib.routing_table import RoutingTable
from aifred.lib.session_storage import create_empty_session, load_session
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel, pipeline

ROOM = "buero"
PCM = b"\x00\x01" * 1600


class World:
    """What the faked surroundings of one recording saw."""

    def __init__(self, table: RoutingTable) -> None:
        self.table = table
        self.toasts: list[tuple[str, str]] = []  # (session_id, status) in the order they were written
        self.inbound_seen: list[dict[str, Any]] = []

    @property
    def toast_session(self) -> str:
        return self.toasts[0][0]

    @property
    def toast_statuses(self) -> list[str]:
        return [status for _, status in self.toasts]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[World]:
    table = RoutingTable(tmp_path / "routing.db")
    monkeypatch.setattr(routing_table, "routing_table", table)
    monkeypatch.setattr(mp, "routing_table", table)  # session_for_channel of the routed exchange
    w = World(table)
    monkeypatch.setattr(
        mp, "push_hub_notification",
        lambda session_id, title, channel, sender, status="received": w.toasts.append((session_id, status)),
    )

    async def fake_process_inbound(inbound: object) -> None:
        """The engine: by now the chat must exist, routed, and carry the lines collected during the STT."""
        route = table.get_route("freeecho2", ROOM)
        w.inbound_seen.append({
            "route": route.session_id if route else None,
            "session": load_session(route.session_id) if route else None,
        })

    monkeypatch.setattr(mp, "process_inbound", fake_process_inbound)
    yield w
    session_events._home_loop = None
    for session_id, _ in w.toasts:
        session_events._channels.pop(session_id, None)
        debug_bus.drop_pending(session_id)


def make_channel(stt_text: str | Exception) -> tuple[FreeEchoChannel, AsyncMock]:
    """The channel and its ``send_done`` (what the puck is told to close the round)."""
    channel = FreeEchoChannel()
    send_done = AsyncMock(return_value=True)
    channel.send_done = send_done  # type: ignore[method-assign]
    channel._run_stt = AsyncMock(  # type: ignore[method-assign]
        side_effect=stt_text if isinstance(stt_text, Exception) else None,
        return_value=None if isinstance(stt_text, Exception) else stt_text,
    )
    return channel, send_done


def record(channel: FreeEchoChannel) -> None:
    ws = MagicMock()
    ws.send_str = AsyncMock()
    asyncio.run(channel._handle_audio(ws, PCM, ROOM))


def debug_lines(session_id: str) -> list[str]:
    session = load_session(session_id)
    return list((session or {}).get("data", {}).get("debug_messages", []))


# ── Empty recording ──────────────────────────────────────────────────

def test_empty_recording_without_route_makes_no_chat_no_route_and_drops_the_lines(world: World) -> None:
    channel, _ = make_channel("")
    record(channel)

    session_id = world.toast_session
    assert load_session(session_id) is None  # no chat
    assert world.table.get_route("freeecho2", ROOM) is None
    assert debug_bus.pending_lines(session_id) == []  # nothing left to flush into a new file later
    assert world.toast_statuses == ["received", "empty"]


def test_empty_recording_with_a_route_leaves_that_chat_alone_and_ends_empty(world: World) -> None:
    create_empty_session("f" * 32, owner=MESSAGE_HUB_OWNER, channel="freeecho2")
    world.table.set_route("freeecho2", ROOM, "f" * 32)

    channel, _ = make_channel("")
    record(channel)

    assert world.table.get_route("freeecho2", ROOM).session_id == "f" * 32  # type: ignore[union-attr]
    assert world.toast_session == "f" * 32  # no second chat: the toast speaks of the routed one
    assert world.toast_statuses == ["received", "empty"]
    # as before: the lines of this scope land in the routed chat
    assert any("STT: no text recognized" in line for line in debug_lines("f" * 32))


def test_a_failing_recognition_without_route_makes_no_chat_either(world: World) -> None:
    channel, _ = make_channel(RuntimeError("stt down"))
    record(channel)

    session_id = world.toast_session
    assert load_session(session_id) is None
    assert world.table.get_route("freeecho2", ROOM) is None
    assert debug_bus.pending_lines(session_id) == []
    assert world.toast_statuses == ["received", "error"]


# ── Recording with text ──────────────────────────────────────────────

def test_text_without_route_creates_chat_and_route_before_the_engine_with_the_stt_lines(world: World) -> None:
    channel, send_done = make_channel("Wie wird das Wetter?")

    record(channel)

    (seen,) = world.inbound_seen
    session_id = world.toast_session
    assert seen["route"] == session_id  # routed before process_inbound ran
    assert seen["session"] is not None and seen["session"]["channel"] == "freeecho2"
    # the lines collected during the STT were flushed into the new chat when the scope ended
    assert any("STT running" in line for line in seen["session"]["data"]["debug_messages"])
    assert world.toast_statuses == ["received", "processing"]  # the final toast belongs to process_inbound
    send_done.assert_awaited_once_with(ROOM)


# ── Wake word routed to an external service ──────────────────────────

def test_voice_route_without_route_creates_the_chat_first_and_the_exchange_lands_in_it(
    world: World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The routed exchange is documented in the room's chat: it exists, routed, before ``_route_voice`` runs, so
    ``record_routed_voice_turn`` (``session_for_channel``) finds it and does not open a second one."""
    monkeypatch.setattr(pipeline, "load_voice_routes", lambda: {"Whisper": {"url": "http://x"}})
    monkeypatch.setattr(pipeline, "_pending_wake_agent", {ROOM: "Whisper"})
    monkeypatch.setattr(pipeline, "forward_voice", AsyncMock(return_value={"action": "asked", "agent": "Whisper"}))
    channel, send_done = make_channel("Whisper, committe bitte")

    record(channel)

    session_id = world.toast_session
    assert world.table.get_route("freeecho2", ROOM).session_id == session_id  # type: ignore[union-attr]
    session = load_session(session_id)
    assert session is not None and session["channel"] == "freeecho2"
    chat = session["data"]["chat_history"]
    assert [entry["role"] for entry in chat] == ["user", "assistant"]  # the words and the outcome, in THIS chat
    assert any("STT running" in line for line in session["data"]["debug_messages"])
    assert world.inbound_seen == []  # AIfred's engine never ran
    send_done.assert_awaited_once_with(ROOM, reason="routed_to_Whisper")
    # "done" twice: record_autonomous_turn (the outcome's bubble) writes its own, then the scope closes
    assert world.toast_statuses == ["received", "done", "done"]
