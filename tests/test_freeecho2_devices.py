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
from aifred.plugins.channels.freeecho2_channel._shared import (
    DeviceConnection,
    FirmwareVersion,
    connected_device_rows,
)

SINCE = datetime.fromisoformat("2026-11-30T20:15:00+01:00")
FIRMWARE_DATE = "2026-12-01T17:09:36+01:00"
FIRMWARE = FirmwareVersion("1.0", "e069ae6", datetime.fromisoformat(FIRMWARE_DATE), False)
# The register frame of a puck of today: with its firmware version (required since 01.12.2026).
_FIRMWARE_JSON = f'"firmware":{{"version":"1.0","commit":"e069ae6","date":"{FIRMWARE_DATE}","modified":false}}'


@pytest.fixture
def pucks(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Two connected pucks; the kitchen's round is running, the living room's is done."""
    running = MagicMock()
    running.done.return_value = False
    finished = MagicMock()
    finished.done.return_value = True
    monkeypatch.setattr(_shared, "_device_connections", {
        "kueche": DeviceConnection("192.168.0.43", SINCE, FirmwareVersion("1.0+3", "c9c6e2b", SINCE, True)),
        "wohnzimmer": DeviceConnection("192.168.0.42", SINCE, FIRMWARE),
    })
    monkeypatch.setattr(_shared, "_pipeline_tasks", {"kueche": running, "wohnzimmer": finished})
    return {}


def test_a_row_per_puck_with_its_address_since_when_whether_its_round_runs_and_its_firmware(
    pucks: dict[str, Any],
) -> None:
    assert connected_device_rows() == [
        {"room": "kueche", "address": "192.168.0.43", "since": SINCE.isoformat(), "busy": True,
         "firmware_version": "1.0+3", "firmware": "c9c6e2b", "firmware_date": SINCE.isoformat(),
         "firmware_modified": True},
        {"room": "wohnzimmer", "address": "192.168.0.42", "since": SINCE.isoformat(), "busy": False,
         "firmware_version": "1.0", "firmware": "e069ae6", "firmware_date": FIRMWARE_DATE,
         "firmware_modified": False},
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

    async def receive(self, timeout: float | None = None) -> MagicMock:
        if self._messages:
            return self._messages.pop(0)
        closed = MagicMock()
        closed.type = WSMsgType.CLOSED
        return closed


def test_register_keeps_address_and_time_of_the_connection_and_the_disconnect_drops_them() -> None:
    register = MagicMock()
    register.type = WSMsgType.TEXT
    register.data = '{"type":"register","room":"buero",' + _FIRMWARE_JSON + "}"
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


def _register_once(frame: str) -> tuple[_FakeWS, list[str]]:
    """One connection that sends ``frame`` and then closes: its socket and the channel's log lines."""
    register = MagicMock()
    register.type = WSMsgType.TEXT
    register.data = frame
    request = MagicMock()
    request.remote = "192.168.0.45"
    ws = _FakeWS([register])
    channel = FreeEchoChannel()
    seen: list[dict[str, DeviceConnection]] = []

    async def look(_ws: Any, _data: dict, _room: str) -> None:
        seen.append(dict(_shared._device_connections))

    with (
        patch("aiohttp.web.WebSocketResponse", return_value=ws),
        patch.object(connection, "_required_auth_token", return_value=""),
        patch.dict(_devices, clear=True),
        patch.dict(_shared._reject_log_last, clear=True),   # a rejection earlier in the run would mute the log line
        patch.object(channel, "_handle_text", look),
        patch.object(channel, "channel_log") as log,
    ):
        asyncio.run(channel._handle_ws(request))
    ws.seen = seen  # type: ignore[attr-defined]
    return ws, [call.args[0] for call in log.call_args_list]


def test_the_register_keeps_the_firmware_version_of_the_puck_and_logs_it() -> None:
    ws, logged = _register_once(
        '{"type":"register","room":"buero","firmware":{"version":"1.0+2","commit":"c9c6e2b",'
        '"date":"2026-12-01T00:23:17+01:00","modified":true}}'
    )
    (during,) = ws.seen  # type: ignore[attr-defined]
    assert during["buero"].firmware == FirmwareVersion(
        "1.0+2", "c9c6e2b", datetime.fromisoformat("2026-12-01T00:23:17+01:00"), True,
    )
    assert any("registered: room=buero, firmware 1.0+2 (c9c6e2b, 2026-12-01T00:23:17+01:00) modified" in line
               for line in logged)
    ws.close.assert_not_awaited()


@pytest.mark.parametrize(("frame", "reason"), [
    ('{"type":"register","room":"buero"}', "no 'firmware'"),                     # the firmware of before 01.12.2026
    ('{"type":"register","room":"buero","firmware":"e069ae6"}', "not an object"),
    # the firmware of the first version stamp (da5013c): no version number yet
    ('{"type":"register","room":"buero","firmware":{"commit":"e069ae6","date":"2026-12-01T17:09:36+01:00","modified":false}}',
     "no firmware.version"),
    ('{"type":"register","room":"buero","firmware":{"version":"","commit":"e069ae6","date":"2026-12-01T17:09:36+01:00","modified":false}}',
     "firmware.version is empty"),
    ('{"type":"register","room":"buero","firmware":{"version":1.0,"commit":"e069ae6","date":"2026-12-01T17:09:36+01:00","modified":false}}',
     "firmware.version is not a string"),
    ('{"type":"register","room":"buero","firmware":{"version":"1.0","commit":"","date":"2026-12-01T17:09:36+01:00","modified":false}}',
     "firmware.commit"),
    (('{"type":"register","room":"buero","firmware":{"version":"1.0","commit":"e069ae6","date":"gestern",'
      '"modified":false}}'), "firmware.date"),
    (('{"type":"register","room":"buero","firmware":{"version":"1.0","commit":"e069ae6",'
      '"date":"2026-12-01T17:09:36+01:00","modified":"nein"}}'), "firmware.modified"),
])
def test_a_register_without_a_valid_firmware_version_is_refused_with_a_logged_reason(frame: str, reason: str) -> None:
    # 01.12.2026: the version is a required field (no legacy). Before, such a puck was registered.
    ws, logged = _register_once(frame)
    ws.close.assert_awaited_once()
    assert ws.close.call_args.kwargs == {"code": 4426, "message": b"firmware too old"}
    assert ws.seen == []  # type: ignore[attr-defined]   # never connected, so no frame after it was handled
    (refusal,) = [line for line in logged if "rejected" in line]
    assert "192.168.0.45" in refusal and "room 'buero': firmware too old, please update the puck" in refusal
    assert reason in refusal
    assert not any(line.startswith("FreeEcho.2 registered") for line in logged)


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
    """A puck that went quiet: after its messages every read runs into its timeout, and it answers no ping."""

    def __init__(self, messages: list[MagicMock]) -> None:
        super().__init__(messages)
        self.pong = AsyncMock()
        self.ping = AsyncMock()

    async def receive(self, timeout: float | None = None) -> MagicMock:
        if self._messages:
            return self._messages.pop(0)
        await asyncio.sleep(timeout or QUIET)
        raise TimeoutError


class _WaitingWS(_SilentWS):
    """A puck that waits for a long answer: it sends nothing of its own, but answers every ping of the server with a
    pong. It closes after ``lasts`` seconds, far beyond the silence limit."""

    def __init__(self, messages: list[MagicMock], lasts: float) -> None:
        super().__init__(messages)
        self._ends_at: float | None = None
        self._lasts = lasts
        self.ping = AsyncMock(side_effect=self._answer)

    async def _answer(self, *_args: Any) -> None:
        self._messages.append(_frame(WSMsgType.PONG, b""))

    async def receive(self, timeout: float | None = None) -> MagicMock:
        loop = asyncio.get_running_loop()
        if self._ends_at is None:
            self._ends_at = loop.time() + self._lasts
        if loop.time() >= self._ends_at:
            return _frame(WSMsgType.CLOSED, None)
        return await super().receive(timeout)


# The limits in seconds, made short for the tests (the plugin's are 10 s and 30 s).
QUIET = 0.01
SILENT = 0.05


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
        patch.object(connection, "FREEECHO2_QUIET_PING_S", QUIET),
        patch.object(connection, "FREEECHO2_SILENT_DISCONNECT_S", SILENT),
        patch.object(channel, "channel_log") as log,
    ):
        asyncio.run(channel._handle_ws(request))
    factory.assert_called_once_with(autoping=False)
    if messages_seen is not None:
        messages_seen.extend(call.args[0] for call in log.call_args_list)


_REGISTER = '{"type":"register","room":"buero",' + _FIRMWARE_JSON + "}"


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
            patch.object(connection, "FREEECHO2_QUIET_PING_S", QUIET),
            patch.object(connection, "FREEECHO2_SILENT_DISCONNECT_S", SILENT),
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


def test_a_puck_waiting_for_a_long_answer_is_pinged_and_stays_connected_beyond_the_silence_limit() -> None:
    # 30.11.2026: a question that took longer than 30 s (the model loading) cut the puck off, its answer was lost.
    ws = _WaitingWS([_frame(WSMsgType.TEXT, _REGISTER)], lasts=SILENT * 6)
    logged: list[Any] = []
    known: set[str] = set()
    with (
        patch.dict(_devices, clear=True),
        patch.object(_shared, "_known_rooms", known),
        patch.object(connection, "_known_rooms", known),
    ):
        _run_connection(ws, logged)
    assert ws.ping.await_count >= 2                       # the server asked again and again while it was quiet
    assert not any("connection dead" in line for line in logged)
    ws.close.assert_not_awaited()                          # it ended by its own close, not as a dead socket


def test_a_puck_that_answers_no_ping_is_dead_after_the_silence_limit() -> None:
    ws = _SilentWS([_frame(WSMsgType.TEXT, _REGISTER)])
    logged: list[Any] = []
    known: set[str] = set()
    with (
        patch.dict(_devices, clear=True),
        patch.object(_shared, "_known_rooms", known),
        patch.object(connection, "_known_rooms", known),
    ):
        _run_connection(ws, logged)
    assert ws.ping.await_count >= 1                        # asked before it was given up
    assert any("connection dead" in line for line in logged)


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
    assert devices["key"] == "devices" and [column["key"] for column in devices["columns"]] == [
        "room", "address", "since", "busy", "firmware_version", "firmware", "firmware_date", "firmware_modified",
    ]
    assert [column["is_time"] for column in devices["columns"]] == [
        False, False, True, False, False, False, True, False,
    ]
    # translated headings from the plugin's i18n.json (an untranslated key would come back as the key itself)
    assert not any(column["label"].startswith("freeecho2_") for column in devices["columns"])
    assert devices["label"] and devices["hint"] and devices["empty"]
    assert [(row["room"], row["address"], row["busy"]) for row in devices["rows"]] == [("kueche", "192.168.0.43", True), ("wohnzimmer", "192.168.0.42", False)]
    assert shown_in_form == [devices]
