"""Announce API: token guard, room list, 404 / 422, one text or several paragraphs, no length limit."""

from collections.abc import Callable

import pytest
from starlette.testclient import TestClient

from aifred.lib.api.app import api_app
from aifred.lib.read_mark import BubbleRef
from aifred.lib.routing_table import VoiceRoute
from aifred.lib.tts_voices import ANNOUNCE_VOICE
from aifred.plugins.channels.freeecho2_channel import announce_api

TOKEN = "test-announce-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, channels_on: Callable[..., None]) -> TestClient:
    channels_on("freeecho2")
    monkeypatch.setenv("ANNOUNCE_API_TOKEN", TOKEN)
    monkeypatch.setattr(announce_api, "announce_rooms",
                        lambda target: ["wohnzimmer"] if target in ("*", "wohnzimmer") else [])
    delivered: list[tuple] = []
    recorded: list[tuple] = []
    order: list[str] = []
    voices: list[str] = []

    async def fake_announce(channel, room, text, *, sender, session_id, bubble, metadata):
        delivered.append((channel, room, text, session_id, metadata))
        voices.append(sender.voice)
        order.append("announce")
        return True

    def fake_record(channel, room, title, text, *, sender, speaker, voice_route):
        assert sender.voice == ANNOUNCE_VOICE    # the bubble is read again with the voice its announcement spoke in
        recorded.append((channel, room, title, text, speaker, voice_route))
        order.append("record")
        return BubbleRef(f"session-{room}", f"t-{room}")

    # Die Session-Dokumentation nicht in echte Sessions schreiben
    from aifred.lib import message_processor
    monkeypatch.setattr(message_processor, "announce_to_channel", fake_announce)
    monkeypatch.setattr(message_processor, "record_autonomous_turn", fake_record)
    monkeypatch.setattr(announce_api, "load_voice_routes", lambda: {"orc": {"label": "Agent-Orc", "url": "http://x"}})
    test_client = TestClient(api_app)
    test_client.delivered = delivered  # type: ignore[attr-defined]
    test_client.recorded = recorded  # type: ignore[attr-defined]
    test_client.order = order  # type: ignore[attr-defined]
    test_client.voices = voices  # type: ignore[attr-defined]
    return test_client


def _post(client: TestClient, **body):
    return client.post("/audio/announce", headers=AUTH, json={"room": "wohnzimmer", "speaker": "Codine", **body})


def test_rooms_need_the_token(client: TestClient) -> None:
    assert client.get("/audio/announce/rooms").status_code == 403
    assert client.get("/audio/announce/rooms", headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert client.get("/audio/announce/rooms", headers=AUTH).json() == {"rooms": ["wohnzimmer"]}


def test_missing_server_token_is_503(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANNOUNCE_API_TOKEN")
    assert client.get("/audio/announce/rooms", headers=AUTH).status_code == 503


def test_announce_leaves_the_tones_to_the_plugin_setting(client: TestClient) -> None:
    response = _post(client, text="Hallo")
    assert response.status_code == 200
    assert response.json() == {"success": True, "rooms": ["wohnzimmer"]}
    channel, room, text, session_id, metadata = client.delivered[0]  # type: ignore[attr-defined]
    # the room's session: the puck's audio is kept on the bubble recorded there
    assert (channel, room, text, session_id) == ("freeecho2", "wohnzimmer", "Hallo", "session-wohnzimmer")
    # no tone flags from the caller: the Echo plugin's setting decides
    assert metadata == {"audio_type": "notification", "proactive": True, "paragraph_pause_ms": announce_api.ANNOUNCE_PAUSE_MS}


def test_the_announcement_is_read_in_the_announcement_voice(client: TestClient) -> None:
    _post(client, text="Hallo")
    assert client.voices == [ANNOUNCE_VOICE]  # type: ignore[attr-defined]


def test_several_paragraphs_are_one_announcement(client: TestClient) -> None:
    response = _post(client, texts=["Erster Absatz.", "Zweiter Absatz."], pause_ms=700)
    assert response.status_code == 200
    assert len(client.delivered) == 1  # type: ignore[attr-defined]
    _, _, text, _, metadata = client.delivered[0]  # type: ignore[attr-defined]
    # one stream: the paragraphs travel together as one text, divided where the service cuts and pauses;
    # tones are not the caller's business
    assert text == "Erster Absatz.\n\nZweiter Absatz."
    assert metadata["paragraph_pause_ms"] == 700  # reaches the speech request as paragraph_pause_ms
    assert "start_tone" not in metadata and "end_tone" not in metadata


def test_the_announcement_is_documented_in_the_rooms_session(client: TestClient) -> None:
    _post(client, texts=["Erster Absatz.", "Zweiter."], speaker="Whisper")
    assert client.recorded == [  # type: ignore[attr-defined]
        # Bubble: Sprecher nur in der Kopfzeile; das Modell sieht „Nachricht von <Sprecher>“
        ("freeecho2", "wohnzimmer", "Whisper", "Erster Absatz.\n\nZweiter.", "Whisper", None),  # None: the room's own
    ]
    # the bubble first, so a short announcement cannot be spoken before it exists
    assert client.order == ["record", "announce"]  # type: ignore[attr-defined]


def test_an_announcement_with_a_route_is_documented_in_that_routes_session(client: TestClient) -> None:
    response = _post(client, text="Hallo", route="orc", speaker="Hal")
    assert response.status_code == 200
    # the route with the name of its service, from the plugin's table: the core reads no route table
    assert client.recorded == [("freeecho2", "wohnzimmer", "Hal", "Hallo", "Hal", VoiceRoute("orc", "Agent-Orc"))]  # type: ignore[attr-defined]
    assert len(client.delivered) == 1  # type: ignore[attr-defined]


def test_an_unknown_route_is_404_with_its_name_and_nothing_is_recorded_or_spoken(client: TestClient) -> None:
    response = _post(client, text="Hallo", route="gibtsnicht")
    assert response.status_code == 404
    assert "gibtsnicht" in response.json()["detail"]
    assert client.recorded == [] and client.delivered == []  # type: ignore[attr-defined]


def test_an_empty_route_name_is_refused(client: TestClient) -> None:
    assert _post(client, text="Hallo", route="").status_code == 422


def test_an_announcement_without_speaker_is_refused(client: TestClient) -> None:
    response = client.post("/audio/announce", headers=AUTH, json={"room": "wohnzimmer", "text": "Hallo"})
    assert response.status_code == 422
    assert client.delivered == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("body", [{}, {"text": "a", "texts": ["b"]}, {"texts": []}, {"texts": [""]}])
def test_exactly_one_of_text_and_texts(client: TestClient, body) -> None:
    assert _post(client, **body).status_code == 422
    assert client.delivered == []  # type: ignore[attr-defined]


def test_pause_has_no_upper_limit(client: TestClient) -> None:
    assert _post(client, texts=["a"], pause_ms=60_000).status_code == 200
    assert _post(client, texts=["a"], pause_ms=-1).status_code == 422


def test_unknown_room_is_404(client: TestClient) -> None:
    response = client.post("/audio/announce", headers=AUTH, json={"room": "keller", "text": "Hallo", "speaker": "Codine"})
    assert response.status_code == 404
    assert client.delivered == []  # type: ignore[attr-defined]


def test_long_text_is_read_whole(client: TestClient) -> None:
    long_text = "Ein langer Absatz. " * 2000
    assert _post(client, text=long_text).status_code == 200
    assert _post(client, texts=[long_text, long_text, long_text]).status_code == 200
    assert len(client.delivered) == 2  # type: ignore[attr-defined]


def test_channel_off_is_409_for_rooms_and_announce(client: TestClient, channels_on: Callable[..., None]) -> None:
    channels_on()  # freeecho2 off
    assert client.get("/audio/announce/rooms", headers=AUTH).status_code == 409
    assert _post(client, text="Hallo").status_code == 409
    assert client.delivered == []  # type: ignore[attr-defined]
