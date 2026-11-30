"""Die Übersicht der verbundenen Pucks im Einstellungsdialog und die Zahlenfelder des FreeEcho.2-Plugins.

Der Register-Frame hält fest, von welcher Adresse und seit wann ein Puck verbunden ist; das Plugin meldet das als
Status-Liste (``status_tables``), die Kern-API ``GET /plugins/freeecho2/status`` liefert sie angemeldeten Benutzern.
Ein Port oder eine Zahl, die keine ist (der Passwort-Manager des Browsers schrieb den Login-Namen in den Port), wird beim
Speichern mit Begründung abgelehnt.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import WSMsgType
from starlette.testclient import TestClient

from aifred.lib import plugin_admin
from aifred.lib.user_error import Invalid
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel, _devices, _shared, connection
from aifred.plugins.channels.freeecho2_channel._shared import DeviceConnection, connected_device_rows

SINCE = datetime.fromisoformat("2026-11-30T20:15:00+01:00")


@pytest.fixture
def pucks(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Two connected pucks; the kitchen's round is running, the living room's is done."""
    running = MagicMock()
    running.done.return_value = False
    finished = MagicMock()
    finished.done.return_value = True
    monkeypatch.setattr(_shared, "_device_connections", {
        "kueche": DeviceConnection("192.168.0.43", SINCE),
        "wohnzimmer": DeviceConnection("192.168.0.42", SINCE),
    })
    monkeypatch.setattr(_shared, "_pipeline_tasks", {"kueche": running, "wohnzimmer": finished})
    return {}


def test_a_row_per_puck_with_its_address_since_when_and_whether_its_round_runs(pucks: dict[str, Any]) -> None:
    assert connected_device_rows() == [
        {"room": "kueche", "address": "192.168.0.43", "since": SINCE.isoformat(), "busy": True},
        {"room": "wohnzimmer", "address": "192.168.0.42", "since": SINCE.isoformat(), "busy": False},
    ]


def test_no_puck_no_row(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_shared, "_device_connections", {})
    assert connected_device_rows() == []


class _FakeWS:
    def __init__(self, messages: list[MagicMock]) -> None:
        self._messages = list(messages)
        self.close = AsyncMock()

    async def prepare(self, request: Any) -> None:
        return None

    def __aiter__(self) -> _FakeWS:
        return self

    async def __anext__(self) -> MagicMock:
        if self._messages:
            return self._messages.pop(0)
        raise StopAsyncIteration


def test_register_keeps_address_and_time_of_the_connection_and_the_disconnect_drops_them() -> None:
    register = MagicMock()
    register.type = WSMsgType.TEXT
    register.data = '{"type":"register","room":"buero"}'
    request = MagicMock()
    request.remote = "192.168.0.44"
    seen: list[dict[str, DeviceConnection]] = []
    channel = FreeEchoChannel()

    async def look(_ws: Any, _data: dict, _room: str) -> None:
        seen.append(dict(_shared._device_connections))

    before = datetime.now().astimezone()
    with (
        patch("aiohttp.web.WebSocketResponse", return_value=_FakeWS([register])),
        patch.object(connection, "_required_auth_token", return_value=""),      # no token configured on this machine matters here
        patch.dict(_devices, clear=True),
        patch.object(channel, "_handle_text", look),      # the frame after the register is handled while connected
        patch.object(channel, "channel_log"),
    ):
        asyncio.run(channel._handle_ws(request))
    (during,) = seen
    assert list(during) == ["buero"] and during["buero"].remote == "192.168.0.44"
    assert before <= during["buero"].connected_at <= datetime.now().astimezone()
    assert "buero" not in _shared._device_connections


# ── Reachability: probe, ping/pong and the silent disconnect ─────────────────────────────────────────────────────────

def _puck(pong_after_ping: bool) -> MagicMock:
    ws = MagicMock()
    ws.ping = AsyncMock(side_effect=(lambda: _shared.signal_pong("buero")) if pong_after_ping else None)
    return ws


def test_the_probe_is_true_when_the_puck_answers_with_a_pong() -> None:
    ws = _puck(True)
    with patch.dict(_devices, {"buero": ws}, clear=True):
        assert asyncio.run(_shared.probe_room("buero")) is True
    ws.ping.assert_awaited_once()
    assert _shared._probe_pongs == {}


def test_the_probe_is_false_without_a_pong_after_the_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aifred.plugins.channels.freeecho2_channel.config.FREEECHO2_PROBE_TIMEOUT_S", 0.05)
    with patch.dict(_devices, {"buero": _puck(False)}, clear=True):
        assert asyncio.run(_shared.probe_room("buero")) is False
    assert _shared._probe_pongs == {}


def test_the_probe_of_a_room_that_is_not_connected_does_not_ping() -> None:
    with patch.dict(_devices, clear=True):
        assert asyncio.run(_shared.probe_room("buero")) is False


def test_a_ping_that_fails_counts_as_not_reachable() -> None:
    ws = MagicMock()
    ws.ping = AsyncMock(side_effect=ConnectionResetError("gone"))
    with patch.dict(_devices, {"buero": ws}, clear=True):
        assert asyncio.run(_shared.probe_room("buero")) is False
    assert _shared._probe_pongs == {}


def test_two_probes_of_one_room_at_the_same_time_share_one_pong() -> None:
    async def run() -> list[bool]:
        ws = MagicMock()
        ws.ping = AsyncMock()
        with patch.dict(_devices, {"buero": ws}, clear=True):
            probes = asyncio.gather(_shared.probe_room("buero"), _shared.probe_room("buero"))
            await asyncio.sleep(0.01)
            _shared.signal_pong("buero")   # ONE pong of the puck
            return list(await probes)

    assert asyncio.run(run()) == [True, True]


class _SilentWS(_FakeWS):
    """A puck that went quiet: after its messages the read runs into the receive timeout."""

    def __init__(self, messages: list[MagicMock]) -> None:
        super().__init__(messages)
        self.pong = AsyncMock()
        self.ping = AsyncMock()

    async def __anext__(self) -> MagicMock:
        if self._messages:
            return self._messages.pop(0)
        raise TimeoutError


def _frame(kind: WSMsgType, data: Any) -> MagicMock:
    frame = MagicMock()
    frame.type = kind
    frame.data = data
    return frame


def _run_connection(ws: _SilentWS, messages_seen: list[Any] | None = None) -> None:
    request = MagicMock()
    request.remote = "192.168.0.44"
    channel = FreeEchoChannel()
    with (
        patch("aiohttp.web.WebSocketResponse", return_value=ws) as factory,
        patch.object(connection, "_required_auth_token", return_value=""),
        patch.object(channel, "channel_log"),
    ):
        asyncio.run(channel._handle_ws(request))
    factory.assert_called_once_with(autoping=False, receive_timeout=30.0)


_REGISTER = '{"type":"register","room":"buero"}'


def test_a_ping_of_the_puck_is_answered_with_a_pong() -> None:
    ws = _SilentWS([_frame(WSMsgType.PING, b"hb")])
    with patch.dict(_devices, clear=True):
        _run_connection(ws)
    ws.pong.assert_awaited_once_with(b"hb")


def test_a_pong_of_the_puck_resolves_the_probe_of_its_room() -> None:
    async def run() -> bool:
        ws = _SilentWS([_frame(WSMsgType.TEXT, _REGISTER)])
        request = MagicMock()
        request.remote = "192.168.0.44"
        channel = FreeEchoChannel()
        probes: list[asyncio.Task[bool]] = []

        async def look(_ws: Any, _data: dict, _room: str) -> None:
            # the probe runs beside the loop, which has to read the pong (a handler that waits would block it)
            probes.append(asyncio.create_task(_shared.probe_room("buero")))
            await asyncio.sleep(0.01)
            ws._messages.append(_frame(WSMsgType.PONG, b""))   # the next read delivers the pong

        with (
            patch("aiohttp.web.WebSocketResponse", return_value=ws),
            patch.object(connection, "_required_auth_token", return_value=""),
            patch.object(channel, "_handle_text", look),
            patch.object(channel, "channel_log"),
        ):
            await channel._handle_ws(request)
        return await probes[0]

    with patch.dict(_devices, clear=True):
        assert asyncio.run(run()) is True


def test_a_silent_puck_is_dropped_from_the_devices_but_stays_a_known_room_and_the_socket_is_closed_after_that() -> None:
    ws = _SilentWS([_frame(WSMsgType.TEXT, _REGISTER)])
    seen: dict[str, Any] = {}

    async def close_when_gone(*_args: Any, **_kwargs: Any) -> None:
        seen["devices_at_close"] = dict(_devices)

    ws.close = AsyncMock(side_effect=close_when_gone)
    with patch.dict(_devices, clear=True), patch.object(_shared, "_known_rooms", set()):
        with patch.object(connection, "_known_rooms", _shared._known_rooms):
            _run_connection(ws)
        assert "buero" not in _devices and "buero" not in _shared._device_connections
        assert _shared._known_rooms == {"buero"}
    ws.close.assert_awaited_once()
    assert seen["devices_at_close"] == {}   # cleaned up first, then closed


# ── The settings form and the page's API (the real plugin) ────────────────────────────────────────────────────────


def test_the_port_and_the_intercom_numbers_are_number_fields() -> None:
    bounds = {field.key: field.number for field in plugin_admin.form("freeecho2", "de").fields}
    assert (bounds["FREEECHO2_PORT"].minimum, bounds["FREEECHO2_PORT"].maximum, bounds["FREEECHO2_PORT"].integer) == (1, 65535, True)  # type: ignore[union-attr]
    assert bounds["FREEECHO2_INTERCOM_REPLY_MINUTES"] is not None and bounds["FREEECHO2_INTERCOM_ROOM_SIMILARITY"] is not None
    assert bounds["FREEECHO2_AUTH_TOKEN"] is None and bounds["FREEECHO2_LANGUAGE"] is None


def test_the_intercom_playback_is_a_choice_whose_options_and_label_are_visible_text() -> None:
    field = next(f for f in plugin_admin.form("freeecho2", "de").fields if f.key == "FREEECHO2_INTERCOM_PLAYBACK")
    assert [value for value, _ in field.options] == ["recording", "voice"]
    assert "Ansagen" in dict(field.options)["voice"] and "Aufnahme" in dict(field.options)["recording"]   # not a tooltip
    assert field.label == "Durchsage im Zielraum abspielen als"


@pytest.mark.parametrize(("field", "value"), [
    ("FREEECHO2_PORT", "peuqui"),
    ("FREEECHO2_PORT", "99999"),
    ("FREEECHO2_INTERCOM_REPLY_MINUTES", "bald"),
    ("FREEECHO2_INTERCOM_REPLY_MINUTES", "-3"),
    ("FREEECHO2_INTERCOM_ROOM_SIMILARITY", "2"),
])
def test_saving_a_wrong_number_is_refused_before_anything_is_written(field: str, value: str) -> None:
    with pytest.raises(Invalid) as refused:
        asyncio.run(plugin_admin.save_form("freeecho2", {field: value}))
    assert value in refused.value.message("de")


def test_the_page_refuses_the_port_peuqui_with_a_visible_reason() -> None:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    with TestClient(api_app) as client:
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        refused = client.put("/plugins/freeecho2/form", json={"values": {"FREEECHO2_PORT": "peuqui"}})
    assert refused.status_code == 422 and "peuqui" in refused.json()["detail"] and "keine Zahl" in refused.json()["detail"]


def test_the_status_endpoint_lists_the_connected_pucks_for_a_logged_in_user_only(pucks: dict[str, Any]) -> None:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    with TestClient(api_app) as client:
        assert client.get("/plugins/freeecho2/status").status_code == 403
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        (devices,) = client.get("/plugins/freeecho2/status").json()
        shown_in_form = client.get("/plugins/freeecho2/form").json()["status"]
    assert devices["key"] == "devices" and [column["key"] for column in devices["columns"]] == ["room", "address", "since", "busy"]
    assert [column["is_time"] for column in devices["columns"]] == [False, False, True, False]
    assert devices["label"] and devices["hint"] and devices["empty"]
    assert [(row["room"], row["address"], row["busy"]) for row in devices["rows"]] == [("kueche", "192.168.0.43", True), ("wohnzimmer", "192.168.0.42", False)]
    assert shown_in_form == [devices]
