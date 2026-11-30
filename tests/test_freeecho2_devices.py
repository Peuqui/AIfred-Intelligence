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


# ── The settings form and the page's API (the real plugin) ────────────────────────────────────────────────────────


def test_the_port_and_the_intercom_numbers_are_number_fields() -> None:
    bounds = {field.key: field.number for field in plugin_admin.form("freeecho2", "de").fields}
    assert (bounds["FREEECHO2_PORT"].minimum, bounds["FREEECHO2_PORT"].maximum, bounds["FREEECHO2_PORT"].integer) == (1, 65535, True)  # type: ignore[union-attr]
    assert bounds["FREEECHO2_INTERCOM_REPLY_MINUTES"] is not None and bounds["FREEECHO2_INTERCOM_ROOM_SIMILARITY"] is not None
    assert bounds["FREEECHO2_AUTH_TOKEN"] is None and bounds["FREEECHO2_LANGUAGE"] is None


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
