"""Utterances in the stream of a door microphone (``utterances.py``): pure logic, tested with pieces of a given level.
The levels are those of the device test of 05.12.2026: background -50 dBFS, speech -28 to -38 dBFS."""

from fake_portal_microphone import pcm_at, stream

from aifred.plugins.channels.portal_channel import config
from aifred.plugins.channels.portal_channel.config import MIC_CHUNK_BYTES, MIC_CHUNK_S
from aifred.plugins.channels.portal_channel.utterances import Utterance, UtteranceDetector, mean_square, to_dbfs

BACKGROUND = -50.0
SPEECH = -30.0
WARMUP = (BACKGROUND, config.NOISE_WARMUP_S + 0.5)


def level_dbfs(pcm: bytes) -> float:
    return to_dbfs(mean_square(pcm))


def detect(segments: list[tuple[float, float]]) -> list[Utterance]:
    detector = UtteranceDetector()
    return [found for piece in stream(segments) if (found := detector.feed(piece)) is not None]


def lead_bytes() -> int:
    return round(config.UTTERANCE_LEAD_S / MIC_CHUNK_S) * MIC_CHUNK_BYTES


# ---- the level ------------------------------------------------------------------------------------------------


def test_the_level_is_the_rms_in_dbfs() -> None:
    assert abs(level_dbfs(pcm_at(-30.0)) - -30.0) < 0.05
    assert abs(level_dbfs(pcm_at(-3.0)) - -3.0) < 0.05
    assert level_dbfs(bytes(MIC_CHUNK_BYTES)) == config.SILENCE_DBFS and level_dbfs(b"") == config.SILENCE_DBFS


# ---- finding utterances ---------------------------------------------------------------------------------------


def test_nothing_but_the_background_is_no_utterance() -> None:
    assert detect([(BACKGROUND, 30.0)]) == []


def test_a_burst_of_speech_is_one_utterance_with_the_lead_before_it_and_the_silence_after_it() -> None:
    (found,) = detect([WARMUP, (SPEECH, 1.0), (BACKGROUND, 2.0)])
    assert found.reason == "silence"
    lead = lead_bytes()
    assert level_dbfs(found.pcm[:lead]) < BACKGROUND + 1       # the lead is the background just before the speech
    assert level_dbfs(found.pcm[lead:lead + MIC_CHUNK_BYTES]) > SPEECH - 1   # the speech follows at once
    expected = config.UTTERANCE_LEAD_S + 1.0 + config.UTTERANCE_END_SILENCE_S
    assert expected - 0.05 <= found.duration_s <= expected + 0.15      # the smoothing delays the recognised end a little
    assert abs(found.floor_db - BACKGROUND) < 0.2 and SPEECH - 1 < found.peak_db <= SPEECH
    assert abs((found.ended - found.started) - (found.duration_s - MIC_CHUNK_S)) < 1e-6


def test_a_pause_shorter_than_the_end_silence_keeps_the_utterance_together() -> None:
    pause = config.UTTERANCE_END_SILENCE_S / 2
    found = detect([WARMUP, (SPEECH, 1.0), (BACKGROUND, pause), (SPEECH, 1.0), (BACKGROUND, 2.0)])
    assert len(found) == 1 and found[0].duration_s > 2.0 + pause


def test_a_pause_longer_than_the_end_silence_makes_two_utterances() -> None:
    found = detect([WARMUP, (SPEECH, 1.0), (BACKGROUND, config.UTTERANCE_END_SILENCE_S * 2), (SPEECH, 1.0), (BACKGROUND, 2.0)])
    assert len(found) == 2 and found[0].ended < found[1].started


def test_a_burst_shorter_than_the_minimum_duration_is_no_utterance() -> None:
    assert detect([WARMUP, (SPEECH, config.UTTERANCE_START_MIN_S / 5), (BACKGROUND, 3.0)]) == []


def test_a_burst_of_the_minimum_duration_and_more_is() -> None:
    assert len(detect([WARMUP, (SPEECH, config.UTTERANCE_START_MIN_S * 2), (BACKGROUND, 3.0)])) == 1


def test_a_level_below_the_start_threshold_is_no_utterance() -> None:
    assert detect([WARMUP, (BACKGROUND + config.UTTERANCE_START_DB - 3, 3.0), (BACKGROUND, 3.0)]) == []


def test_speech_that_goes_on_is_cut_at_the_maximum_duration_and_goes_on_as_the_next() -> None:
    found = detect([WARMUP, (SPEECH, config.UTTERANCE_MAX_S + 5.0), (BACKGROUND, 2.0)])
    assert [item.reason for item in found] == ["max_duration", "silence"]
    assert abs(found[0].duration_s - config.UTTERANCE_MAX_S) < 1e-6


def test_nothing_is_found_before_the_background_is_known() -> None:
    assert detect([(SPEECH, 0.5), (BACKGROUND, 3.0)]) == []


def test_the_threshold_follows_a_background_that_rises() -> None:
    quiet_then_burst = [WARMUP, (BACKGROUND, 1.0), (BACKGROUND + 16, 1.0), (BACKGROUND, 2.0)]
    assert len(detect(quiet_then_burst)) == 1                      # +16 dB over a background of -50: speech
    noisier = BACKGROUND + 8                                       # below the start threshold, no utterance by itself
    rose = [WARMUP, (noisier, config.NOISE_WINDOW_S + 1.0), (BACKGROUND + 16, 1.0), (noisier, 2.0)]
    assert detect(rose) == []                                      # the same sound is +8 dB over the background now


def test_the_background_does_not_follow_a_long_speech() -> None:
    long_speech = config.NOISE_WINDOW_S * 3
    (found,) = detect([WARMUP, (SPEECH, long_speech), (BACKGROUND, 2.0)])       # not ended by "the background is loud now"
    assert found.reason == "silence" and found.duration_s > long_speech and abs(found.floor_db - BACKGROUND) < 0.2


def test_a_reset_forgets_the_utterance_in_progress_but_not_the_background() -> None:
    detector = UtteranceDetector()
    pieces = stream([WARMUP, (SPEECH, 1.0), (BACKGROUND, 2.0)])
    cut = round(WARMUP[1] / MIC_CHUNK_S) + round(0.6 / MIC_CHUNK_S)      # 0.6 s into the speech: an utterance is in progress
    assert [found for piece in pieces[:cut] if (found := detector.feed(piece))] == []
    detector.reset()
    assert detector.floor_db is not None                                # the background stayed: no new warm-up
    # what is left of the speech (0.4 s) begins a new utterance; the first 0.6 s are no part of it
    (found,) = [found for piece in pieces[cut:] if (found := detector.feed(piece))]
    assert found.duration_s < 0.4 + config.UTTERANCE_END_SILENCE_S + 0.2 and found.started >= pieces[cut].arrived


def test_the_background_is_known_after_the_warm_up_only() -> None:
    detector = UtteranceDetector()
    pieces = stream([(BACKGROUND, 3.0)])
    warmup_pieces = round(config.NOISE_WARMUP_S / MIC_CHUNK_S)
    for number, piece in enumerate(pieces):
        detector.feed(piece)
        assert (detector.floor_db is None) == (number + 1 < warmup_pieces)
    assert detector.floor_db is not None and abs(detector.floor_db - BACKGROUND) < 0.2
