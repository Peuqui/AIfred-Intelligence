"""The voice belongs to the sender: an announcement whose bubble names an agent speaks in that agent's voice, one with
no agent as sender (the announce API, an intercom feedback, an alert) in the announcement voice of the audio page
(``tts_voices.ANNOUNCE_VOICE``), AIfred's own where none is set (the default). The channel here is a recording one that
reads the outbound parts through the real speech stream against a fake TTS service."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fake_tts_service import FakeTTSService, audio_frame, catalog_row, install_fake_service, summary_frame
from starlette.testclient import TestClient

from aifred.lib import message_processor, plugin_registry, session_storage, session_trash, speech_synthesis
from aifred.lib.api.app import api_app
from aifred.lib.envelope import OutboundMessage
from aifred.lib.agent_config import agent_display_name
from aifred.lib.tts_voices import ANNOUNCE_VOICE, Sender
from aifred.plugins.channels.freeecho2_channel import announce_api

TOKEN = "test-announce-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class _SpeakingChannel:
    """A speaking channel: reads what ``announce_to_channel`` hands it through the speech stream."""

    emoji = "🔊"

    async def send_reply(self, outbound: OutboundMessage, original: Any) -> None:
        buffer = await speech_synthesis.start_speech_stream(outbound.parts, 0, "de", "test")
        assert buffer is not None and buffer.producer is not None
        await buffer.producer


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, channels_on: Callable[..., None]) -> tuple[TestClient, FakeTTSService, dict]:
    channels_on("freeecho2")
    monkeypatch.setenv("ANNOUNCE_API_TOKEN", TOKEN)
    monkeypatch.setattr(announce_api, "announce_rooms", lambda target: ["buero"])
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path)
    monkeypatch.setattr(session_trash, "TRASH_DIR", tmp_path / "trash")
    session_storage._session_meta_cache.clear()
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: _SpeakingChannel())
    monkeypatch.setattr(message_processor, "_resolve_channel_recipient", lambda channel, recipient: recipient)
    monkeypatch.setattr(message_processor, "channel_display_label", lambda channel: "Echo")
    monkeypatch.setattr(message_processor, "push_hub_notification", lambda *args, **kwargs: None)

    async def raw_pcm(path: str, label: str) -> bytes:
        return Path(path).read_bytes()

    monkeypatch.setattr(speech_synthesis, "convert_to_pcm", raw_pcm)
    fake = FakeTTSService([catalog_row("edge", cloud=True, needs_gpu=False)])
    fake.script = [audio_frame(b"\x01", engine="edge") + summary_frame()]
    saved = install_fake_service(
        monkeypatch, tmp_path, fake, listed=["edge"],
        agent_voices={"edge": {"aifred": {"voice": "Alice", "speed": "1.0", "pitch": "1.0"}}},
    )
    return TestClient(api_app), fake, saved


def _announce_through_the_api(client: TestClient) -> None:
    response = client.post("/audio/announce", headers=AUTH, json={"room": "buero", "text": "Hallo Welt", "speaker": "Codine"})
    assert response.status_code == 200


def test_without_an_announcement_voice_the_api_speaks_in_aifreds_voice(world: tuple[TestClient, FakeTTSService, dict]) -> None:
    client, fake, _saved = world
    _announce_through_the_api(client)
    assert fake.speaks[0]["voices"] == {"edge": {"voice": "Alice", "speed": 1.0, "pitch": 1.0}}


def test_the_api_speaks_in_the_configured_announcement_voice(world: tuple[TestClient, FakeTTSService, dict]) -> None:
    client, fake, saved = world
    saved["tts_agent_voices_per_engine"]["edge"][ANNOUNCE_VOICE] = {"voice": "Conrad", "speed": "1.25x", "pitch": "0.9"}
    _announce_through_the_api(client)
    assert fake.speaks[0]["voices"] == {"edge": {"voice": "Conrad", "speed": 1.25, "pitch": 0.9}}


def test_an_announcement_of_an_agent_speaks_in_the_voice_of_that_agent(world: tuple[TestClient, FakeTTSService, dict]) -> None:
    _client, fake, saved = world
    saved["tts_agent_voices_per_engine"]["edge"][ANNOUNCE_VOICE] = {"voice": "Conrad"}
    saved["tts_agent_voices_per_engine"]["edge"]["sokrates"] = {"voice": "Guy"}
    asyncio.run(message_processor.announce_into_rooms("freeecho2", ["buero"], "Von innen", Sender.of_agent("sokrates"), {}))
    assert fake.speaks[0]["voices"]["edge"]["voice"] == "Guy"


def test_an_announcement_without_an_agent_as_sender_speaks_in_the_announcement_voice(
    world: tuple[TestClient, FakeTTSService, dict],
) -> None:
    _client, fake, saved = world
    saved["tts_agent_voices_per_engine"]["edge"][ANNOUNCE_VOICE] = {"voice": "Conrad"}
    asyncio.run(message_processor.announce_into_rooms("freeecho2", ["buero"], "Von außen", Sender("Durchsagen", None), {}))
    assert fake.speaks[0]["voices"]["edge"]["voice"] == "Conrad"


def test_the_sender_names_the_voice_owner() -> None:
    assert Sender("AIfred", "aifred").voice == "aifred"
    assert Sender("Hal", "hal").voice == "hal"
    assert Sender("Codine", None).voice == ANNOUNCE_VOICE      # no agent: the row "Ansagen"
    assert Sender.of_agent("hal") == Sender(agent_display_name("hal"), "hal")
