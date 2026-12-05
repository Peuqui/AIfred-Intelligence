"""Listening at a door without a camera: the microphone as a script of pieces (``fake_portal_microphone``) and the speech
recognition as a stand-in, and the microphone's own process handling with a stand-in for ffmpeg (a Python process)."""

import asyncio
import sys
import time

import pytest
from fake_portal_microphone import (
    DETECTOR,
    END_SILENCE_S,
    install_microphone,
    install_recognition,
    short_end_silence,
    stream,
    use_setting,
)

from aifred.plugins.channels.portal_channel import config, listening, microphone
from aifred.plugins.channels.portal_channel.backchannel import Camera
from aifred.plugins.channels.portal_channel.listening import Listening, Speaking
from aifred.plugins.channels.portal_channel.microphone import Microphone, Piece


@pytest.fixture(autouse=True)
def _short_end_silence(monkeypatch: pytest.MonkeyPatch) -> None:
    short_end_silence(monkeypatch)

CAMERA = Camera("camera.test", 554, "user", "secret", "main", "sub")
BACKGROUND, SPEECH = -50.0, -30.0
WARMUP = (BACKGROUND, DETECTOR.noise_warmup_s + 0.5)
ONE_WORD = [WARMUP, (SPEECH, 1.0), (BACKGROUND, 2.0)]
# Far enough back that the arrival times of a script lie before "now": the text of an utterance is there after its end.
LONG_AGO = time.monotonic() - 1000.0


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


def never_speaking() -> Speaking | None:
    return None


async def next_text(speaking=never_speaking, timeout_s: float = 5.0):
    async with Listening("Portal", CAMERA, speaking) as door_listening:
        return await door_listening.next_utterance(timeout_s)


# ---- text from the microphone ---------------------------------------------------------------------------------


def test_an_utterance_comes_back_as_text_with_its_times(monkeypatch) -> None:
    install_microphone(monkeypatch, stream(ONE_WORD, LONG_AGO))
    recognition = install_recognition(monkeypatch, "  Hallo, ist jemand da?  ")
    heard = run(next_text())
    assert heard is not None and heard.text == "Hallo, ist jemand da?"
    assert heard.device == "cpu" and heard.stt_s >= 0
    assert heard.delay_s == heard.text_at - heard.utterance.ended and heard.delay_s > 900     # the script is 1000 s old
    assert heard.utterance.reason == "silence" and 1.9 < heard.utterance.duration_s < 2.5
    (asked,) = recognition.asked
    # the utterance reached the service as the WAV file it is: 16 kHz mono 16-bit, the language of the channel
    assert (asked["rate"], asked["channels"], asked["width"], asked["suffix"]) == (config.MIC_RATE, 1, 2, ".wav")
    assert asked["frames"] == heard.utterance.pcm and asked["language"] == "de" and asked["log_result"] is False


def test_the_language_of_the_form_is_the_language_of_the_recognition(monkeypatch) -> None:
    monkeypatch.setenv("PORTAL_LANGUAGE", "en")
    install_microphone(monkeypatch, stream(ONE_WORD, LONG_AGO))
    recognition = install_recognition(monkeypatch, "Hello")
    run(next_text())
    assert recognition.asked[0]["language"] == "en"


def test_an_utterance_with_no_text_is_not_one_and_the_next_is_awaited(monkeypatch) -> None:
    pause = (BACKGROUND, END_SILENCE_S * 2)
    install_microphone(monkeypatch, stream([WARMUP, (SPEECH, 1.0), pause, (SPEECH, 1.0), (BACKGROUND, 2.0)], LONG_AGO))
    recognition = install_recognition(monkeypatch, "  ", "Zweiter Satz")
    heard = run(next_text())
    assert heard is not None and heard.text == "Zweiter Satz" and len(recognition.asked) == 2


def test_nothing_said_is_none_when_the_time_is_up(monkeypatch) -> None:
    install_microphone(monkeypatch, stream([WARMUP], LONG_AGO))
    recognition = install_recognition(monkeypatch)
    assert run(next_text(timeout_s=0.3)) is None and recognition.asked == []


def test_the_log_names_the_utterance_and_the_recognition_but_not_what_was_said(monkeypatch) -> None:
    lines: list[str] = []
    monkeypatch.setattr(listening, "log_message", lambda message, category="info": lines.append(message))
    install_microphone(monkeypatch, stream(ONE_WORD, LONG_AGO))
    install_recognition(monkeypatch, "Geheimer Satz")
    run(next_text())
    text = "\n".join(lines)
    assert "microphone open" in text and "utterance of" in text and "dBFS" in text and "speech recognition" in text
    assert "13 characters" in text and "Geheimer" not in text and "secret" not in text


# ---- half duplex ---------------------------------------------------------------------------------------------


def test_what_arrives_while_the_door_speaks_is_discarded(monkeypatch) -> None:
    script = stream(ONE_WORD, LONG_AGO)
    install_microphone(monkeypatch, script)
    recognition = install_recognition(monkeypatch, "Echo")
    echo = Speaking(script[0].arrived, script[-1].arrived + 1.0)
    assert run(next_text(speaking=lambda: echo, timeout_s=0.5)) is None and recognition.asked == []


def test_the_same_sound_after_the_deaf_time_is_heard(monkeypatch) -> None:
    script = stream(ONE_WORD, LONG_AGO)
    install_microphone(monkeypatch, script)
    install_recognition(monkeypatch, "Besucher")
    over = Speaking(script[0].arrived - 5.0, script[0].arrived - 1.0)       # the door was done speaking before the sound
    heard = run(next_text(speaking=lambda: over))
    assert heard is not None and heard.text == "Besucher"


def test_an_utterance_begun_before_the_door_spoke_does_not_count(monkeypatch) -> None:
    script = stream(ONE_WORD, LONG_AGO)
    install_microphone(monkeypatch, script)
    recognition = install_recognition(monkeypatch, "halb")
    speech_start = script[round(WARMUP[1] / config.MIC_CHUNK_S)].arrived
    cut = Speaking(speech_start + 0.5, script[-1].arrived + 1.0)            # the door starts to speak half way through
    assert run(next_text(speaking=lambda: cut, timeout_s=0.5)) is None and recognition.asked == []


def test_the_deaf_time_covers_its_start_and_not_its_end() -> None:
    marker = Speaking(10.0, 12.0)
    assert [marker.covers(moment) for moment in (9.99, 10.0, 11.0, 11.99, 12.0)] == [False, True, True, True, False]


# ---- opening and closing ---------------------------------------------------------------------------------------


def test_the_microphone_is_closed_when_the_listening_is_left(monkeypatch) -> None:
    opened = install_microphone(monkeypatch, stream([WARMUP], LONG_AGO))

    async def scenario() -> None:
        async with Listening("Portal", CAMERA, never_speaking):
            assert [mic.closed for mic in opened] == [False]
        assert [mic.closed for mic in opened] == [True]

    run(scenario())
    assert opened[0].camera == CAMERA


def test_a_microphone_that_delivers_nothing_is_an_error_and_is_closed_again(monkeypatch) -> None:
    opened = install_microphone(monkeypatch, [], failure="401 Unauthorized")
    with pytest.raises(RuntimeError, match="delivers nothing: 401 Unauthorized"):
        run(next_text())
    assert [mic.closed for mic in opened] == [True]


def test_a_stream_that_ends_without_a_close_is_an_error_for_the_listener(monkeypatch) -> None:
    opened = install_microphone(monkeypatch, stream([WARMUP], LONG_AGO))

    async def scenario() -> None:
        async with Listening("Portal", CAMERA, never_speaking) as door_listening:
            on_end = opened[0].on_end
            assert on_end is not None
            on_end("ffmpeg ended (code 1): Connection refused")
            await door_listening.next_utterance(5.0)

    with pytest.raises(RuntimeError, match="microphone of Portal ended: ffmpeg ended .code 1.: Connection refused"):
        run(scenario())


# ---- the microphone process ---------------------------------------------------------------------------------


def python_stream(body: str) -> list[str]:
    return [sys.executable, "-c", "import sys, time, signal\nsys.stdout.reconfigure(line_buffering=False)\n" + body]


PIECE = "b'\\x01\\x00' * 320"       # one 20 ms piece (640 bytes)


@pytest.fixture
def stand_in_ffmpeg(monkeypatch):
    """``microphone.command`` as a Python process whose program is the test's."""
    def use(body: str) -> None:
        monkeypatch.setattr(microphone, "command", lambda cam: python_stream(body))

    return use


def collect():
    pieces: list[Piece] = []
    ended: list[str] = []
    return pieces, ended, (lambda piece: pieces.append(piece)), ended.append


def test_ffmpeg_gets_the_microphone_stream_of_the_camera_as_16_khz_mono_samples() -> None:
    argv = microphone.command(CAMERA)
    assert argv[0] == "ffmpeg" and "-nostdin" in argv and argv[argv.index("-ar") + 1] == "16000" and "-vn" in argv
    assert "rtsp://user:secret@camera.test:554/sub" in argv and argv[-1] == "-"


def test_the_microphone_delivers_pieces_with_their_arrival_and_ends_with_the_process_on_close(stand_in_ffmpeg) -> None:
    stand_in_ffmpeg(f"sys.stdout.buffer.write({PIECE} * 5)\nsys.stdout.buffer.flush()\ntime.sleep(60)")
    pieces, ended, on_piece, on_end = collect()
    before = time.monotonic()
    mic = Microphone(CAMERA, on_piece, on_end)
    mic.wait_for_first_piece(10)
    deadline = time.monotonic() + 5
    while len(pieces) < 5 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(pieces) == 5 and all(len(piece.pcm) == config.MIC_CHUNK_BYTES for piece in pieces)
    assert before <= pieces[0].arrived <= time.monotonic()
    assert mic.process.poll() is None
    started = time.monotonic()
    mic.close()
    assert time.monotonic() - started < 3
    assert mic.process.poll() is not None                                  # no process left, none left unreaped
    assert not mic._reader.is_alive() and not mic._error_reader.is_alive()
    assert ended == []                                                     # a close is not a lost stream


def test_a_process_that_ignores_the_terminate_is_killed_and_it_is_logged(stand_in_ffmpeg, monkeypatch) -> None:
    stand_in_ffmpeg(f"signal.signal(signal.SIGTERM, signal.SIG_IGN)\nsys.stdout.buffer.write({PIECE})\nsys.stdout.buffer.flush()\ntime.sleep(60)")
    monkeypatch.setattr(microphone, "CLOSE_WAIT_S", 0.5)
    lines: list[str] = []
    monkeypatch.setattr(microphone, "log_message", lambda message, category="info": lines.append(message))
    mic = Microphone(CAMERA, lambda piece: None)
    mic.wait_for_first_piece(10)
    mic.close()
    assert mic.process.poll() == -9 and any("did not end" in line and "killed" in line for line in lines)


def test_a_stream_that_ends_by_itself_is_reported_with_the_words_of_ffmpeg(stand_in_ffmpeg, monkeypatch) -> None:
    stand_in_ffmpeg(f"sys.stdout.buffer.write({PIECE} * 2)\nsys.stdout.buffer.flush()\nsys.stderr.write('Connection reset by peer\\n')\nsys.exit(3)")
    monkeypatch.setattr(microphone, "log_message", lambda message, category="info": None)
    pieces, ended, on_piece, on_end = collect()
    mic = Microphone(CAMERA, on_piece, on_end)
    deadline = time.monotonic() + 10
    while not ended and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(pieces) == 2 and len(ended) == 1
    assert "code 3" in ended[0] and "Connection reset by peer" in ended[0]
    mic.close()


def test_a_stream_that_never_starts_is_an_error_with_the_words_of_ffmpeg(stand_in_ffmpeg) -> None:
    stand_in_ffmpeg("sys.stderr.write('401 Unauthorized\\n')\nsys.exit(1)")
    mic = Microphone(CAMERA, lambda piece: None)
    with pytest.raises(RuntimeError, match="delivers nothing: 401 Unauthorized"):
        mic.wait_for_first_piece(10)
    mic.close()


def test_a_stream_that_stays_silent_is_an_error_when_the_time_is_up(stand_in_ffmpeg) -> None:
    stand_in_ffmpeg("time.sleep(60)")
    mic = Microphone(CAMERA, lambda piece: None)
    with pytest.raises(RuntimeError, match="delivers nothing"):
        mic.wait_for_first_piece(0.3)
    mic.close()
    assert mic.process.poll() is not None


def test_a_listener_that_fails_stops_the_stream_and_leaves_its_reason_in_the_log(stand_in_ffmpeg, monkeypatch) -> None:
    stand_in_ffmpeg(f"sys.stdout.buffer.write({PIECE} * 3)\nsys.stdout.buffer.flush()\ntime.sleep(60)")
    logged: list[str] = []
    monkeypatch.setattr(microphone, "log_message", lambda message, category="info": logged.append(message))
    monkeypatch.setattr(microphone, "log_exception", lambda message, error: logged.append(f"{message}: {error!r}"))
    ended: list[str] = []

    def broken(piece: Piece) -> None:
        raise ValueError("loop is closed")

    mic = Microphone(CAMERA, broken, ended.append)
    deadline = time.monotonic() + 10
    while not ended and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(ended) == 1 and "loop is closed" in ended[0] and any("loop is closed" in line for line in logged)
    mic.close()
    assert mic.process.poll() is not None


def test_the_end_silence_of_the_form_ends_an_utterance(monkeypatch) -> None:
    """The form's field decides how long a pause ends an utterance: a pause just shorter keeps the sentence together."""
    use_setting(monkeypatch, config.END_SILENCE_MS, 2000)
    pause = (BACKGROUND, 1.5)        # longer than the tests' usual end silence, shorter than the form's
    install_microphone(monkeypatch, stream([WARMUP, (SPEECH, 1.0), pause, (SPEECH, 1.0), (BACKGROUND, 3.0)], LONG_AGO))
    recognition = install_recognition(monkeypatch, "Ein Satz mit Pause")
    heard = run(next_text())
    assert heard is not None and len(recognition.asked) == 1 and heard.utterance.duration_s > 3.5


def test_without_a_value_in_the_form_the_end_silence_is_the_pucks(monkeypatch) -> None:
    monkeypatch.delenv("PORTAL_END_SILENCE_MS", raising=False)
    assert config.setting_seconds(config.END_SILENCE_MS) == 3.0


# ---- the other settings of the form ---------------------------------------------------------------------------


QUIET_SPEECH = BACKGROUND + 8           # 8 dB over the background: under the default start threshold (12 dB), over 6 dB
QUIET_WORD = [WARMUP, (QUIET_SPEECH, 1.0), (BACKGROUND, 2.0)]


def test_the_distance_to_the_background_that_begins_speech_is_the_forms(monkeypatch) -> None:
    install_microphone(monkeypatch, stream(QUIET_WORD, LONG_AGO))
    recognition = install_recognition(monkeypatch, "leise")
    assert run(next_text(timeout_s=0.5)) is None and recognition.asked == []         # the default: not speech
    use_setting(monkeypatch, config.START_DB, 6)
    heard = run(next_text())
    assert heard is not None and heard.text == "leise" and abs(heard.utterance.floor_db - BACKGROUND) < 0.2


def test_a_change_of_the_form_applies_when_the_microphone_opens_not_before_and_not_during(monkeypatch) -> None:
    install_microphone(monkeypatch, stream(QUIET_WORD, LONG_AGO))
    install_recognition(monkeypatch, "leise")

    async def scenario() -> None:
        door_listening = Listening("Portal", CAMERA, never_speaking)      # asked for, not opened yet
        use_setting(monkeypatch, config.START_DB, 6)
        async with door_listening:
            use_setting(monkeypatch, config.START_DB, 30)                 # while it is open: no effect on this conversation
            heard = await door_listening.next_utterance(5.0)
        assert heard is not None and heard.text == "leise"

    run(scenario())


def test_the_time_to_wait_for_the_first_sound_is_the_forms(monkeypatch) -> None:
    opened = install_microphone(monkeypatch, stream([WARMUP], LONG_AGO))
    run(next_text(timeout_s=0.1))
    assert opened[0].waited_s == 10.0                                  # the default
    use_setting(monkeypatch, config.MIC_TIMEOUT_S, 2.5)
    run(next_text(timeout_s=0.1))
    assert opened[1].waited_s == 2.5
