"""FreeEcho.2 Durchsage: der Wake-Agent ``intercom`` schickt die Aufnahme des Nutzers in andere Räume, ohne Sprachmodell.

Echte Sitzungsablage, echte Routing-Tabelle (eine eigene Datei), echter Debug-Bus; gefälscht sind nur Spracherkennung,
Umwandlung ins Puck-PCM, Alarm-Queue (``enqueue_alert``), die Ansage der Rückmeldung und der Websocket.
"""

from __future__ import annotations

import asyncio
import os
import time
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import aifred.lib.message_processor as mp
from aifred.lib import audio_processing, plugin_registry, routing_table, session_events, speech_synthesis
from aifred.lib.api.sessions import _summary_of
from aifred.lib.audio_processing import Transcription
from aifred.lib.config import MESSAGE_HUB_OWNER
from aifred.plugins.channels.freeecho2_channel.config import (
    FREEECHO2_INTERCOM_SPEECH_LEAD_S as LEAD,
    FREEECHO2_INTERCOM_SPEECH_TRAIL_S as TRAIL,
)
from aifred.lib.plugin_base import BaseChannel
from aifred.lib.name_matching import cologne, name_similarity
from aifred.lib.routing_table import RoutingTable
from aifred.lib.session_storage import list_sessions, load_session
from aifred.lib.speech_synthesis import SpokenReading
from aifred.lib.tts_voices import ANNOUNCE_VOICE
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel, _shared, intercom, pipeline
from aifred.plugins.channels.freeecho2_channel._shared import PendingWake
from aifred.plugins.channels.freeecho2_channel.intercom import Target, parse_address, trim_to_speech

CALLER = "Büro"
RATE = 16000
PCM = b"\x00\x01" * (2 * RATE)   # the puck's recording: 2 s of 16 kHz mono 16 bit
SPEECH = (0.5, 1.0)             # where the service finds the speech in it
CONVERTED = b"\x07\x00" * 4800   # was convert_to_pcm made of the recording (48 kHz)
THRESHOLD = 0.75


# ── Ziel erkennen ────────────────────────────────────────────────────

def test_cologne_gives_a_spelling_and_its_misspelling_the_same_code() -> None:
    assert cologne("Küche") == cologne("Kuche") == "44"
    assert name_similarity("Kuche", 1, "Küche") == 1.0
    assert name_similarity("Essen", 1, "Küche") < THRESHOLD


@pytest.mark.parametrize(("text", "target", "room", "message"), [
    ("Küche das Essen ist fertig", Target.ROOM, "Küche", "das Essen ist fertig"),
    ("an Küche, das Essen ist fertig", Target.ROOM, "Küche", "das Essen ist fertig"),
    ("An Küche das Essen ist fertig", Target.ROOM, "Küche", "das Essen ist fertig"),
    ("Kuche das Essen ist fertig", Target.ROOM, "Küche", "das Essen ist fertig"),   # misheard
    ("alle Essen ist fertig", Target.ALL, None, "Essen ist fertig"),
    ("an alle, Essen ist fertig", Target.ALL, None, "Essen ist fertig"),
    ("Antwort ich komme gleich", Target.REPLY, None, "ich komme gleich"),
    ("Buero Puck 2 komm mal her", Target.ROOM, "Buero-Puck-2", "komm mal her"),   # a room of three words
])
def test_the_target_is_found_at_the_start_of_the_text(text, target, room, message) -> None:
    address = parse_address(text, ["Küche", "Buero-Puck-2", "Bad"], "de", THRESHOLD)
    assert (address.target, address.room, address.message) == (target, room, message)


def test_an_unknown_room_names_what_was_heard() -> None:
    address = parse_address("Keller das Essen ist fertig", ["Küche", "Bad"], "de", THRESHOLD)
    assert address.target is None and address.heard == "Keller"


def test_the_leading_words_come_from_the_language() -> None:
    skipped = parse_address("to kitchen dinner", ["kitchen"], "en", THRESHOLD)
    assert (skipped.room, skipped.heard, skipped.message) == ("kitchen", "kitchen", "dinner")
    # the German "an" is no leading word of English: it stays part of what was heard
    assert parse_address("an kitchen dinner", ["kitchen"], "en", THRESHOLD).heard == "an kitchen"


# ── Die Durchsage im Kanal ───────────────────────────────────────────

class World:
    def __init__(self, table: RoutingTable) -> None:
        self.table = table
        self.played: list[tuple[str, str, bytes, bool, bool]] = []
        self.converted_seconds: list[float] = []   # length of the recording when it is converted for playing
        self.spoken = AsyncMock(return_value=True)
        self.process_inbound = AsyncMock(return_value=None)
        self.forwarded = AsyncMock()


def connect(monkeypatch: pytest.MonkeyPatch, room: str, *, answers: bool = True) -> None:
    """A puck of ``room`` registered: connected and known; its PONG follows every PING when ``answers``."""
    ws = MagicMock()
    ws.ping = AsyncMock(side_effect=(lambda: _shared.signal_pong(room)) if answers else None)
    monkeypatch.setitem(_shared._devices, room, ws)
    _shared._known_rooms.add(room)


def disconnect(monkeypatch: pytest.MonkeyPatch, room: str) -> None:
    """The puck is off: gone from ``_devices``, still a known room."""
    monkeypatch.delitem(_shared._devices, room)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[World]:
    # The plugin's live settings (settings.json, loaded into the environment) must not decide a test: the defaults
    # hold, and a test sets what it needs (30.11.2026: the playback mode "voice" saved in the UI failed 9 tests).
    # Both ways in: settings loaded by an earlier test's plugin discovery, and a discovery during this test.
    for key in [key for key in os.environ if key.startswith("FREEECHO2_")]:
        monkeypatch.delenv(key)
    monkeypatch.setattr(BaseChannel, "load_settings_to_env", lambda self: None)
    table = RoutingTable(tmp_path / "routing.db")
    monkeypatch.setattr(routing_table, "routing_table", table)
    monkeypatch.setattr(mp, "routing_table", table)
    monkeypatch.setattr(mp, "push_hub_notification", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "channel_language", lambda: "de")
    # a voice route of the same machine must not matter: the intercom is no voice route
    monkeypatch.setattr(pipeline, "load_voice_routes", dict)
    w = World(table)
    monkeypatch.setattr(mp, "process_inbound", w.process_inbound)
    monkeypatch.setattr(pipeline, "forward_voice", w.forwarded)
    monkeypatch.setattr(mp, "announce_to_channel", w.spoken)

    async def fake_enqueue(room: str, audio_type: str, pcm: bytes, *, start_tone: bool, end_tone: bool) -> None:
        w.played.append((room, audio_type, pcm, start_tone, end_tone))

    async def fake_convert(path: str, label: str) -> bytes:
        assert Path(path).read_bytes().startswith(b"RIFF"), "the puck's recording as a WAV"
        with wave.open(path, "rb") as recording:
            w.converted_seconds.append(recording.getnframes() / recording.getframerate())
        return CONVERTED

    monkeypatch.setattr(intercom, "enqueue_alert", fake_enqueue)
    monkeypatch.setattr(speech_synthesis, "convert_to_pcm", fake_convert)
    known: set[str] = set()
    for module in (_shared, intercom, pipeline):
        monkeypatch.setattr(module, "_known_rooms", known)
    for room in (CALLER, "Küche"):
        connect(monkeypatch, room)
    monkeypatch.setattr(_shared, "_last_intercom_caller", {})
    monkeypatch.setattr(intercom, "_last_intercom_caller", _shared._last_intercom_caller)
    yield w
    session_events._home_loop = None


def speak(
    text: str, *, agent: str = "intercom", room: str = CALLER, speech: tuple[float, float] | None = SPEECH,
) -> AsyncMock:
    """The recording of ``room`` (wake agent ``agent``) with the recognized ``text``; returns ``send_done``, what the
    puck is told to close the round."""
    channel = FreeEchoChannel()
    send_done = AsyncMock(return_value=True)
    channel.send_done = send_done  # type: ignore[method-assign]
    channel._run_stt = AsyncMock(return_value=Transcription(text, 0.1, "cpu", speech))  # type: ignore[method-assign]
    _shared._pending_wake[room] = PendingWake(agent, "hallo durchsage")
    ws = MagicMock()
    ws.send_str = AsyncMock()
    asyncio.run(channel._handle_audio(ws, PCM, room))
    return send_done


def spoken_feedback(w: World) -> tuple[str, str]:
    w.spoken.assert_awaited_once()
    call = w.spoken.await_args
    assert call is not None
    assert call.args[0] == "freeecho2" and call.kwargs["session_id"] is None   # spoken only, no bubble in a room's chat
    sender = call.kwargs["sender"]   # the feedback comes from no agent: the voice of the row "Ansagen" speaks it
    assert sender.agent is None and sender.voice == ANNOUNCE_VOICE and sender.name == mp.channel_display_label("intercom")
    return call.args[1], call.args[2]


def intercom_session() -> dict[str, Any] | None:
    route = routing_table.routing_table.get_route("intercom", "rooms")
    return load_session(route.session_id) if route else None


@pytest.mark.parametrize("text", ["Küche das Essen ist fertig", "an Küche, das Essen ist fertig", "Kuche das Essen ist fertig"])
def test_a_message_to_a_room_plays_the_recording_there_only_and_confirms_in_the_callers_room(world: World, text: str) -> None:
    send_done = speak(text)

    assert [(room, kind, pcm) for room, kind, pcm, _, _ in world.played] == [("Küche", "notification", CONVERTED)]
    assert spoken_feedback(world) == (CALLER, "an Küche gesendet")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")
    world.process_inbound.assert_not_awaited()   # no model
    world.forwarded.assert_not_awaited()          # no voice route


def test_the_message_is_played_with_the_start_and_end_tone_of_an_announcement(world: World) -> None:
    speak("Küche Essen")
    (_, _, _, start_tone, end_tone), = world.played
    assert start_tone is True and end_tone is True


def test_alle_reaches_every_other_room(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    connect(monkeypatch, "Bad")
    send_done = speak("an alle, Essen ist fertig")
    assert sorted(room for room, *_ in world.played) == ["Bad", "Küche"]   # not the caller itself
    assert spoken_feedback(world) == (CALLER, "an alle gesendet")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")


def test_alle_without_another_room_says_so(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _shared._known_rooms.discard("Küche")
    send_done = speak("alle Essen")
    assert world.played == []
    assert spoken_feedback(world) == (CALLER, "Kein anderer Raum bekannt")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_no_other_room")


def test_antwort_goes_back_to_the_last_caller_within_the_window(world: World) -> None:
    speak("Küche Essen ist fertig")                  # Büro → Küche
    world.played.clear()
    world.spoken.reset_mock()
    send_done = speak("Antwort ich komme gleich", room="Küche")
    assert [room for room, *_ in world.played] == [CALLER]
    assert spoken_feedback(world) == ("Küche", "an Büro gesendet")
    send_done.assert_awaited_once_with("Küche", reason="intercom_sent")


def test_antwort_after_the_window_says_there_is_nothing_to_answer(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(_shared._last_intercom_caller, "Küche", (CALLER, time.monotonic() - 11 * 60))   # window: 10 minutes
    send_done = speak("Antwort ich komme gleich", room="Küche")
    assert world.played == []
    assert spoken_feedback(world) == ("Küche", "Es gibt nichts zu beantworten")
    send_done.assert_awaited_once_with("Küche", reason="intercom_nothing_to_answer")


def test_the_reply_window_is_a_setting(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_REPLY_MINUTES", "30")
    monkeypatch.setitem(_shared._last_intercom_caller, "Küche", (CALLER, time.monotonic() - 11 * 60))
    speak("Antwort ich komme gleich", room="Küche")
    assert [room for room, *_ in world.played] == [CALLER]


def test_antwort_without_any_message_before_says_there_is_nothing_to_answer(world: World) -> None:
    send_done = speak("Antwort hallo")
    assert world.played == []
    send_done.assert_awaited_once_with(CALLER, reason="intercom_nothing_to_answer")


def test_an_unknown_room_is_said_with_what_was_heard_and_nothing_is_played(world: World) -> None:
    send_done = speak("Keller das Essen ist fertig")
    assert world.played == []
    assert spoken_feedback(world) == (CALLER, "Raum Keller nicht gefunden")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_room_not_found")
    world.process_inbound.assert_not_awaited()
    session = intercom_session()
    assert session is None or session["data"]["chat_history"] == []   # nothing documented


def test_a_known_room_whose_puck_is_off_is_not_reachable(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    disconnect(monkeypatch, "Küche")
    send_done = speak("Küche das Essen ist fertig")
    assert world.played == []
    assert spoken_feedback(world) == (CALLER, "Küche nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_unreachable")
    assert _shared._last_intercom_caller == {}   # nobody to answer to
    session = intercom_session()
    assert session is None or session["data"]["chat_history"] == []


def test_a_connected_puck_that_does_not_answer_is_not_reachable(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aifred.plugins.channels.freeecho2_channel.config.FREEECHO2_PROBE_TIMEOUT_S", 0.05)
    connect(monkeypatch, "Küche", answers=False)   # the half open socket
    send_done = speak("Küche das Essen ist fertig")
    assert world.played == []
    assert spoken_feedback(world) == (CALLER, "Küche nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_unreachable")


def test_alle_plays_only_where_a_puck_answers_and_names_the_rest(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    connect(monkeypatch, "Bad")
    disconnect(monkeypatch, "Bad")
    send_done = speak("alle Essen ist fertig")
    assert [room for room, *_ in world.played] == ["Küche"]
    assert spoken_feedback(world) == (CALLER, "an alle gesendet, Bad nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")
    session = intercom_session()
    assert session is not None and "Büro → alle" in session["data"]["chat_history"][0]["agent_display_name"]
    assert "Bad" not in _shared._last_intercom_caller


def test_alle_with_no_puck_answering_names_all_rooms(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    connect(monkeypatch, "Bad")
    disconnect(monkeypatch, "Bad")
    disconnect(monkeypatch, "Küche")
    send_done = speak("alle Essen")
    assert world.played == []
    assert spoken_feedback(world) == (CALLER, "Bad, Küche nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_unreachable")


def test_antwort_to_a_caller_who_has_disconnected_is_not_reachable(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    speak("Küche Essen ist fertig")                  # Büro → Küche
    world.played.clear()
    world.spoken.reset_mock()
    disconnect(monkeypatch, CALLER)
    send_done = speak("Antwort ich komme gleich", room="Küche")
    assert world.played == []
    assert spoken_feedback(world) == ("Küche", "Büro nicht erreichbar")
    send_done.assert_awaited_once_with("Küche", reason="intercom_unreachable")


def test_the_caller_cannot_address_its_own_room(world: World) -> None:
    speak("Büro das Essen")
    assert world.played == []


def test_other_wake_agents_still_go_through_the_model(world: World) -> None:
    speak("Küche das Essen ist fertig", agent="aifred")
    assert world.played == []
    world.process_inbound.assert_awaited_once()


def test_the_message_is_one_entry_in_the_one_intercom_chat_with_the_recording_and_not_in_any_model_history(world: World) -> None:
    speak("an Küche, das Essen ist fertig")
    speak("alle Kaffee ist da", room="Küche")

    session = intercom_session()
    assert session is not None and session["channel"] == "intercom"
    data = session["data"]
    first, second = data["chat_history"]
    assert first["role"] == "user" and first["content"] == "das Essen ist fertig"
    assert "Büro → Küche" in first["agent_display_name"]
    assert "Küche → alle" in second["agent_display_name"] and second["content"] == "Kaffee ist da"
    assert first["has_audio"] and len(first["metadata"]["audio_urls"]) == 1   # the user's voice, to listen to again
    assert data.get("llm_history", []) == []   # no model sees it
    # one chat for all rooms, none of the rooms has a chat of its own
    assert world.table.get_route("freeecho2", CALLER) is None
    assert world.table.get_route("freeecho2", "Küche") is None


def test_the_intercom_chat_shows_its_own_symbol_and_name_in_the_session_list(world: World) -> None:
    speak("Küche Essen")
    route = world.table.get_route("intercom", "rooms")
    assert route is not None
    entry = next(e for e in list_sessions(owner=MESSAGE_HUB_OWNER) if e["session_id"] == route.session_id)
    summary = _summary_of(entry)
    assert summary.channel_emoji == "📣"
    assert summary.channel_label == "Durchsagen"
    assert summary.title == "Durchsagen"


# ── Zuschnitt auf die Sprache ────────────────────────────────────────

def write_wav(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(b"\x00\x01" * round(seconds * RATE))


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as recording:
        return recording.getnframes() / recording.getframerate()


def test_trim_keeps_the_speech_with_lead_and_trail(tmp_path: Path) -> None:
    wav = tmp_path / "a.wav"
    write_wav(wav, 10.0)
    trim_to_speech(str(wav), (2.0, 5.0), "test")
    assert wav_seconds(wav) == pytest.approx(5.0 - 2.0 + LEAD + TRAIL)


def test_trim_is_limited_to_the_file(tmp_path: Path) -> None:
    wav = tmp_path / "a.wav"
    write_wav(wav, 3.0)
    trim_to_speech(str(wav), (0.05, 2.9), "test")
    assert wav_seconds(wav) == pytest.approx(3.0)   # neither before the start nor behind the end


def test_trim_keeps_the_audio_format_and_starts_at_the_right_sample(tmp_path: Path) -> None:
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(b"".join(n.to_bytes(2, "little") for n in range(RATE)))   # 1 s, sample n has the value n
    trim_to_speech(str(wav), (0.5, 0.5), "test")
    with wave.open(str(wav), "rb") as trimmed:
        assert (trimmed.getnchannels(), trimmed.getsampwidth(), trimmed.getframerate()) == (1, 2, RATE)
        assert int.from_bytes(trimmed.readframes(1), "little") == round((0.5 - LEAD) * RATE)


def test_the_recording_is_trimmed_to_the_speech_before_it_is_played(world: World) -> None:
    speak("Küche das Essen ist fertig")
    assert world.converted_seconds == [pytest.approx(SPEECH[1] - SPEECH[0] + LEAD + TRAIL)]


def test_a_message_not_sent_leaves_the_recording_alone(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    trimmed: list[str] = []
    monkeypatch.setattr(pipeline, "trim_to_speech", lambda path, speech, label: trimmed.append(path))
    speak("Keller das Essen ist fertig")   # unknown room
    assert trimmed == []


def test_text_without_a_speech_span_is_an_error(world: World) -> None:
    send_done = speak("Küche das Essen ist fertig", speech=None)
    assert world.played == []
    send_done.assert_awaited_once()
    assert send_done.await_args is not None and send_done.await_args.kwargs["reason"] == "error"


# ── Wie die Durchsage im Zielraum läuft ──────────────────────────────

def spoken_calls(w: World) -> list[Any]:
    return w.spoken.await_args_list


def test_in_voice_mode_the_target_room_speaks_the_text_in_the_announcement_voice(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    send_done = speak("Küche das Essen ist fertig")

    assert world.played == [] and world.converted_seconds == []   # no recording played, not even converted
    to_room, feedback = spoken_calls(world)
    assert to_room.args[:3] == ("freeecho2", "Küche", "Durchsage aus Büro: das Essen ist fertig")
    assert to_room.kwargs["sender"].voice == ANNOUNCE_VOICE
    # what the room speaks is kept on the entry of the chat "Durchsagen"
    session = intercom_session()
    assert session is not None
    (entry,) = session["data"]["chat_history"]
    assert (to_room.kwargs["session_id"], to_room.kwargs["bubble"]) == (session["session_id"], entry["timestamp"])
    # like every announcement into a room: a notification with the tones of the plugin setting, via the alert queue
    assert to_room.kwargs["metadata"] == {"audio_type": "notification", "proactive": True}
    assert feedback.args[:3] == ("freeecho2", CALLER, "an Küche gesendet")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")


def rooms_that_speak(w: World) -> list[str]:
    """``announce_to_channel`` as the puck channel acts: a room that is given the entry keeps what it spoke there
    (``speech_synthesis.keep_spoken_audio``, as ``send_reply`` does after its reading); returns those rooms."""
    keeping: list[str] = []

    async def deliver(channel: str, room: str, text: str, *, sender: Any, session_id: str | None,
                      bubble: str | None = None, metadata: dict | None = None) -> bool:
        if bubble is not None:
            keeping.append(room)
            url = audio_processing.store_tts_audio(f"TTS {room}".encode(), "audio/wav", sender.voice, "edge")
            await speech_synthesis.keep_spoken_audio(SpokenReading(audio_urls=[url]), bubble, "de", "test", session_id)
        return True

    w.spoken.side_effect = deliver
    return keeping


def kept_audio(entry: dict[str, Any]) -> bytes:
    url: str
    (url,) = entry["metadata"]["audio_urls"]
    return (audio_processing.SESSION_AUDIO_DIR / url.removeprefix("/_upload/audio/")).read_bytes()


def test_in_voice_mode_the_entry_carries_the_spoken_version_not_the_recording(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Live 30.11.2026, 21:34: the speaker button of the entry played the recording, not what the room heard."""
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    rooms_that_speak(world)
    speak("Küche das Essen ist fertig")
    session = intercom_session()
    assert session is not None
    (entry,) = session["data"]["chat_history"]
    assert kept_audio(entry) == "TTS Küche".encode()         # the spoken version, not the puck's recording (RIFF …)
    assert entry["content"] == "das Essen ist fertig" and entry["voice"] == ANNOUNCE_VOICE
    assert _shared._last_intercom_caller["Küche"][0] == CALLER   # "Antwort" still works


def test_in_voice_mode_alle_keeps_one_spoken_version_on_the_entry(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every room reads the text for itself; only one of them keeps it on the entry."""
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    connect(monkeypatch, "Bad")
    keeping = rooms_that_speak(world)
    speak("an alle, Essen ist fertig")
    session = intercom_session()
    assert session is not None
    (entry,) = session["data"]["chat_history"]
    assert keeping == ["Bad"]                          # the first room reached, alone
    assert kept_audio(entry) == b"TTS Bad"


def test_in_recording_mode_the_entry_keeps_the_recording_and_names_no_voice(world: World) -> None:
    speak("Küche das Essen ist fertig")
    session = intercom_session()
    assert session is not None
    (entry,) = session["data"]["chat_history"]
    assert kept_audio(entry).startswith(b"RIFF") and "voice" not in entry
    assert all(call.kwargs["session_id"] is None for call in spoken_calls(world))   # only the feedback speaks, without entry


def test_in_voice_mode_the_recording_is_still_trimmed_to_the_speech(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    trimmed: list[float] = []

    def trim_and_measure(wav_path: str, speech: tuple[float, float], label: str) -> None:
        trim_to_speech(wav_path, speech, label)
        trimmed.append(wav_seconds(Path(wav_path)))

    monkeypatch.setattr(pipeline, "trim_to_speech", trim_and_measure)
    speak("Küche Essen")
    assert trimmed == [pytest.approx(SPEECH[1] - SPEECH[0] + LEAD + TRAIL)]   # what the chat keeps, as in recording mode


def test_in_voice_mode_alle_speaks_in_every_other_room(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    connect(monkeypatch, "Bad")
    speak("an alle, Essen ist fertig")
    *to_rooms, feedback = spoken_calls(world)
    assert sorted(call.args[1] for call in to_rooms) == ["Bad", "Küche"]
    assert {call.args[2] for call in to_rooms} == {"Durchsage aus Büro: Essen ist fertig"}
    assert feedback.args[1:3] == (CALLER, "an alle gesendet")


def test_in_voice_mode_sent_counts_only_where_it_was_delivered(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    connect(monkeypatch, "Bad")

    async def deliver(channel: str, room: str, text: str, **kwargs: Any) -> bool:
        return room != "Bad"          # the speech of Bad does not arrive

    world.spoken.side_effect = deliver
    send_done = speak("alle Essen ist fertig")
    feedback = spoken_calls(world)[-1]
    assert feedback.args[1:3] == (CALLER, "an alle gesendet, Bad nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")
    assert "Bad" not in _shared._last_intercom_caller


def test_in_voice_mode_a_text_that_arrives_nowhere_is_not_sent(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")

    async def deliver(channel: str, room: str, text: str, **kwargs: Any) -> bool:
        return room == CALLER          # only the feedback arrives

    world.spoken.side_effect = deliver
    send_done = speak("Küche das Essen ist fertig")
    assert spoken_calls(world)[-1].args[1:3] == (CALLER, "Küche nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_unreachable")
    # The entry was made before the text went out (its spoken version is kept on it): it stays, without audio.
    session = intercom_session()
    assert session is not None
    (entry,) = session["data"]["chat_history"]
    assert not entry["metadata"].get("audio_urls")
    assert _shared._last_intercom_caller == {}


def test_the_spoken_text_follows_the_household_language(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    monkeypatch.setattr(pipeline, "channel_language", lambda: "en")
    _shared._known_rooms.update({"kitchen"})
    connect(monkeypatch, "kitchen")
    speak("kitchen dinner is ready")
    assert spoken_calls(world)[0].args[2] == "Announcement from Büro: dinner is ready"


@pytest.mark.parametrize("setting", ["", "recording"])
def test_recording_mode_is_the_default_and_plays_the_recording(world: World, monkeypatch: pytest.MonkeyPatch, setting: str) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", setting)
    speak("Küche das Essen ist fertig")
    assert [(room, pcm) for room, _, pcm, _, _ in world.played] == [("Küche", CONVERTED)]
    assert len(spoken_calls(world)) == 1      # only the feedback speaks


def test_an_unknown_playback_mode_is_a_loud_error(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "flüstern")
    with pytest.raises(ValueError, match="FREEECHO2_INTERCOM_PLAYBACK"):
        _shared.intercom_playback_mode()
    send_done = speak("Küche das Essen ist fertig")
    assert world.played == []
    send_done.assert_awaited_once_with(CALLER, reason="error")    # like any error of the pipeline: loud, round closed


# ── Räume anderer Kanäle (die Türen): nur mit ihrem Namen, nie mit „alle“ ───────────────────────────

class OtherChannel:
    """Ein Stellvertreter für einen anderen Kanal, der in Räumen spricht und Aufnahmen abspielt (die Türen); der Test
    kennt kein echtes Plugin dieser Art, der Kern auch nicht. ``played``: (Raum, Länge der Aufnahme in s) je Aufruf;
    ``replies``: woher die Aufnahme kam (``reply_to`` des Kerns); ``on``: sein Hauptschalter; ``probed``: die Räume,
    deren Puck die Durchsage geprobt hat (nie ein Raum dieses Kanals)."""

    speaks_in_rooms = True
    plays_recordings = True

    def __init__(self, rooms: list[str]) -> None:
        self.rooms = rooms
        self.played: list[tuple[str, float]] = []
        self.labels: list[str] = []
        self.replies: list[tuple[str, str] | None] = []
        self.error: Exception | None = None
        self.on = True
        self.probed: list[str] = []

    def announce_rooms(self, target: str) -> list[str]:
        return self.rooms if target in ("", "*") else [room for room in self.rooms if room == target]

    async def play_recording(
        self, room: str, wav_path: str, label: str, reply_to: tuple[str, str] | None = None,
    ) -> None:
        if self.error is not None:
            raise self.error
        self.played.append((room, wav_seconds(Path(wav_path))))    # read now: the file is gone after the round
        self.labels.append(label)
        self.replies.append(reply_to)


@pytest.fixture
def doors(world: World, monkeypatch: pytest.MonkeyPatch) -> Iterator[OtherChannel]:
    """Ein anderer Kanal „doors“ mit den Räumen Portal und Garten, an; kein Puck-Raum heißt so, und die Probe der Pucks
    darf für diese Räume nie laufen."""
    channel = OtherChannel(["Portal", "Garten"])
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: {"doors": channel})
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channel if name == "doors" else None)
    monkeypatch.setattr(plugin_registry, "plugin_label", lambda plugin: "Haustüren")
    monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: name == "doors" and channel.on)
    real_probe = pipeline.probe_room

    async def probe(room: str) -> bool:
        channel.probed.append(room)
        return await real_probe(room)

    monkeypatch.setattr(pipeline, "probe_room", probe)
    yield channel


def test_a_message_to_a_door_plays_the_trimmed_recording_there_and_nowhere_else(world: World, doors: OtherChannel) -> None:
    send_done = speak("an Portal, ich komme gleich")

    assert doors.played == [("Portal", pytest.approx(SPEECH[1] - SPEECH[0] + LEAD + TRAIL))]
    assert doors.labels == ["FreeEcho.2 Büro"]
    assert world.played == []                                # no puck plays it
    assert doors.probed == []                                # the probe is the pucks'
    assert spoken_feedback(world) == (CALLER, "an Portal gesendet")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")
    session = intercom_session()
    assert session is not None
    (entry,) = session["data"]["chat_history"]
    assert "Büro → Portal" in entry["agent_display_name"] and entry["content"] == "ich komme gleich"
    assert kept_audio(entry).startswith(b"RIFF")
    assert _shared._last_intercom_caller == {}               # a door cannot answer


def test_in_voice_mode_a_door_speaks_only_the_message_not_the_room_it_comes_from(
    world: World, doors: OtherChannel, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")
    send_done = speak("an Portal, ich komme gleich")

    assert doors.played == [] and world.played == [] and doors.probed == []
    to_door, feedback = spoken_calls(world)
    assert to_door.args[:3] == ("doors", "Portal", "ich komme gleich")      # no "Durchsage aus Büro: "
    assert "Büro" not in to_door.args[2]
    assert to_door.kwargs["sender"].voice == ANNOUNCE_VOICE
    session = intercom_session()
    assert session is not None
    (entry,) = session["data"]["chat_history"]
    # the door was the first room reached: it carries the entry like a puck would
    assert (to_door.kwargs["session_id"], to_door.kwargs["bubble"]) == (session["session_id"], entry["timestamp"])
    assert feedback.args[:3] == ("freeecho2", CALLER, "an Portal gesendet")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")


@pytest.mark.parametrize("mode", ["recording", "voice"])
def test_alle_never_reaches_a_door(world: World, doors: OtherChannel, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", mode)
    connect(monkeypatch, "Bad")
    send_done = speak("an alle, Essen ist fertig")

    assert doors.played == [] and sorted(doors.probed) == ["Bad", "Küche"]       # only the pucks were probed
    assert all(call.args[0] == "freeecho2" for call in spoken_calls(world))       # nothing to the doors' channel
    assert sorted(room for room, *_ in world.played) == ([] if mode == "voice" else ["Bad", "Küche"])
    assert spoken_feedback_of(world) == (CALLER, "an alle gesendet")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")


def spoken_feedback_of(w: World) -> tuple[str, str]:
    """The feedback to the caller: the last announcement (in voice mode the rooms' texts come before it)."""
    call = w.spoken.await_args_list[-1]
    return call.args[1], call.args[2]


@pytest.mark.parametrize("mode", ["recording", "voice"])
def test_a_room_name_a_puck_has_stays_the_pucks_and_not_the_doors(
    world: World, doors: OtherChannel, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", mode)
    doors.rooms.append("Küche")
    send_done = speak("an Küche, das Essen ist fertig")

    assert doors.played == []
    if mode == "recording":
        assert [room for room, *_ in world.played] == ["Küche"]
    else:
        assert spoken_calls(world)[0].args[:3] == ("freeecho2", "Küche", "Durchsage aus Büro: das Essen ist fertig")
    assert doors.probed == ["Küche"]                          # the puck was probed: its name is the puck's
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")
    assert _shared._last_intercom_caller["Küche"][0] == CALLER


def test_a_door_that_does_not_play_is_named_as_not_reached_and_leaves_no_entry(world: World, doors: OtherChannel) -> None:
    doors.error = ConnectionRefusedError("camera.test:554")
    send_done = speak("an Portal, ich komme gleich")

    assert world.played == []
    assert spoken_feedback(world) == (CALLER, "Portal nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_unreachable")
    session = intercom_session()
    assert session is None or session["data"]["chat_history"] == []


def test_in_voice_mode_a_door_that_does_not_speak_is_named_as_not_reached(
    world: World, doors: OtherChannel, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FREEECHO2_INTERCOM_PLAYBACK", "voice")

    async def deliver(channel: str, room: str, text: str, **kwargs: Any) -> bool:
        return channel == "freeecho2"          # the door's channel fails, only the feedback arrives

    world.spoken.side_effect = deliver
    send_done = speak("an Portal, ich komme gleich")
    assert spoken_calls(world)[-1].args[1:3] == (CALLER, "Portal nicht erreichbar")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_unreachable")


def test_a_door_whose_channel_is_off_is_no_room(world: World, doors: OtherChannel) -> None:
    doors.on = False
    send_done = speak("an Portal ich komme gleich")
    assert doors.played == []
    assert spoken_feedback(world) == (CALLER, "Raum Portal nicht gefunden")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_room_not_found")


def test_the_second_door_is_found_by_its_name(world: World, doors: OtherChannel) -> None:
    speak("Garten, Essen ist fertig")
    assert [room for room, _ in doors.played] == ["Garten"]


# ── Hin und her: die Tür hört zu und antwortet in den Raum ───────────


def test_a_message_to_a_door_names_the_room_it_came_from(world: World, doors: OtherChannel) -> None:
    speak("an Portal, ich komme gleich")
    assert doors.replies == [("freeecho2", CALLER)]           # the door can give its answer back to this room


def play_at_a_puck(room: str, wav: Path, label: str, reply_to: tuple[str, str] | None = None) -> None:
    """Die Aufnahme eines anderen Kanals im Puck-Raum ``room`` abspielen (``FreeEchoChannel.play_recording``)."""
    asyncio.run(FreeEchoChannel().play_recording(room, str(wav), label, reply_to=reply_to))


def test_the_channel_plays_a_foreign_recording_in_a_room_and_remembers_its_origin(
    world: World, tmp_path: Path,
) -> None:
    wav = tmp_path / "answer.wav"
    write_wav(wav, 1.0)
    play_at_a_puck(CALLER, wav, "Portal", reply_to=("portal", "Portal"))

    assert [(room, kind, pcm) for room, kind, pcm, _, _ in world.played] == [(CALLER, "notification", CONVERTED)]
    assert _shared._last_intercom_caller[CALLER][0] == "Portal"    # "Antwort" at the puck goes back to the door


def test_a_foreign_recording_without_an_origin_leaves_no_caller(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    wav = tmp_path / "speech.wav"
    write_wav(wav, 1.0)
    play_at_a_puck(CALLER, wav, "someone")
    assert _shared._last_intercom_caller == {}                # nobody to answer to


def test_a_room_answers_the_door_that_answered_it(world: World, doors: OtherChannel, tmp_path: Path) -> None:
    wav = tmp_path / "answer.wav"
    write_wav(wav, 1.0)
    play_at_a_puck(CALLER, wav, "Portal", reply_to=("portal", "Portal"))     # the door's answer plays in the room
    world.played.clear()
    send_done = speak("Antwort ich komme gleich")             # the room answers the door

    assert world.played == []                                 # nothing in a puck room
    assert doors.played == [("Portal", pytest.approx(SPEECH[1] - SPEECH[0] + LEAD + TRAIL))]
    assert doors.replies == [("freeecho2", CALLER)]           # the door listens again for this room
    assert spoken_feedback(world) == (CALLER, "an Portal gesendet")
    send_done.assert_awaited_once_with(CALLER, reason="intercom_sent")
