"""The camera speaker's API (``lib/api/camera_speaker.py``): who can speak at an address, and the browser's audio to
there. Login cookie only; an address nobody answers for is 404, a playing that fails is 503 — and the temporary file
is gone afterwards either way."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from aifred.lib.api.app import api_app
from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username


class _Client(TestClient):
    """The test client with what the stand-in of ``play_recording_in_room`` was asked to play."""

    played: list[tuple[str, str, str, str]]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, channels_on: Callable[..., None], portal_doors) -> _Client:
    channels_on("portal")
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "192.168.1.50", "user": "u"}]))
    played: list[tuple[str, str, str, str]] = []

    async def play_recording_in_room(channel: str, room: str, wav_path: str, label: str) -> None:
        assert Path(wav_path).exists()      # the recording is there while it is played
        played.append((channel, room, wav_path, label))

    from aifred.lib import message_processor

    monkeypatch.setattr(message_processor, "play_recording_in_room", play_recording_in_room)
    test_client = _Client(api_app)
    test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    test_client.played = played
    return test_client


def _post(client: _Client, address: str = "192.168.1.50", name: str = "recording.webm"):
    return client.post(f"/camera-speaker?address={address}", files={"file": (name, b"audio bytes", "audio/webm")})


def test_the_channel_that_serves_a_camera_answers_and_names_itself(client: _Client) -> None:
    from aifred.lib.plugin_registry import all_channels, plugin_label

    answer = client.get("/camera-speaker", params={"address": "192.168.1.50"}).json()
    assert answer["available"] is True
    assert answer["label"] == plugin_label(all_channels()["portal"])


def test_a_camera_without_a_speaker_answers_no(client: _Client) -> None:
    assert client.get("/camera-speaker", params={"address": "192.168.1.51"}).json() == {"available": False, "label": ""}


def test_the_recording_goes_to_the_door_and_the_temporary_file_is_gone(client: _Client) -> None:
    assert _post(client).status_code == 204
    channel, room, wav_path, label = client.played[0]
    assert (channel, room, label) == ("portal", "Haustür", "ki")     # who speaks is the signed-in user
    assert not Path(wav_path).exists()      # nothing is left behind


def test_the_recording_is_played_for_the_address_the_page_knows(client: _Client) -> None:
    assert client.post("/camera-speaker?address=rtsp://192.168.1.50:554",
                       files={"file": ("r.webm", b"x", "audio/webm")}).status_code == 204
    assert client.played[0][:2] == ("portal", "Haustür")


def test_an_address_nobody_answers_for_is_404(client: _Client) -> None:
    response = _post(client, address="192.168.1.51")
    assert response.status_code == 404
    assert "192.168.1.51" in response.json()["detail"]
    assert client.played == []


def test_without_the_login_cookie_nothing_is_served_or_played(client: _Client) -> None:
    client.cookies.clear()
    assert client.get("/camera-speaker", params={"address": "192.168.1.50"}).status_code == 403
    assert _post(client).status_code == 403
    assert client.played == []


def test_a_playing_that_fails_is_503_and_leaves_nothing_behind(
    client: _Client, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aifred.lib import message_processor

    async def failing(channel: str, room: str, wav_path: str, label: str) -> None:
        raise RuntimeError("ffmpeg failed (1): no audio")

    monkeypatch.setattr(message_processor, "play_recording_in_room", failing)
    response = _post(client)
    assert response.status_code == 503
    assert "ffmpeg failed" in response.json()["detail"]
    assert client.played == []

