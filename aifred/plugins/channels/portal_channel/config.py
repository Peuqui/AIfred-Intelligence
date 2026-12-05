"""Portal configuration (plugin-local): the service in the credential broker, the defaults of a door's cells and the
language of the speech. The doors themselves (a list) are in ``doors.py``."""

from pathlib import Path

from ....lib.credential_broker import broker

PLUGIN_DIR = Path(__file__).parent   # the folder of the plugin's own i18n.json (the catalog of its refusals)

# The service of the plugin in the credential broker: <SERVICE>_<KEY> in the environment (PORTAL_LANGUAGE, and the
# password of each door under its own service, see ``doors.password_service``).
SERVICE = "portal"

# What a door's cell means when it is left empty.
DEFAULT_PORT = 554
DEFAULT_SPEAKER_STREAM = "h264Preview_01_main"   # the stream whose DESCRIBE offers the speaker (the ONVIF backchannel)
DEFAULT_MIC_STREAM = "h264Preview_01_sub"        # the stream whose audio track is the microphone
DEFAULT_LANGUAGE = "de"

# Silence before and after what is said: the same programme of the audio test of 05.12.2026, whose speech was heard
# loud and clear (the speaker's amplifier is not cut into the first syllable, the end is not cut off at the TEARDOWN).
LEAD_SILENCE_S = 0.5
TAIL_SILENCE_S = 0.5


# ── Listening at the door ──────────────────────────────────────────────────────────────────────────────────────────
# Source of all values: the device test of 05.12.2026 with the TrackMix (``scripts/door_audio_test.py``, report
# ``data/research/reolink_zwei_wege_audio_2026-11-30.md``). Measured there: the microphone is AAC at 16 kHz in every
# stream; the background lies at about -50 dBFS RMS, the owner's speech at -28 to -38 dBFS RMS (also turned away
# from the camera, and recognised well); a tone from the camera's own speaker came back into its microphone at
# -5.8 dBFS against -73 dBFS background, 0.43 to 0.47 s after sending.

MIC_RATE = 16000                 # what ffmpeg delivers of the microphone (the stream's own rate: nothing is resampled up)
MIC_CHUNK_S = 0.02               # a piece of the microphone as the detection takes it: 20 ms
MIC_CHUNK_BYTES = int(MIC_RATE * MIC_CHUNK_S) * 2    # 16-bit mono
MIC_FIRST_PIECE_TIMEOUT_S = 10   # how long opening the microphone waits for the stream's first sound (login, DESCRIBE, SETUP)
MIC_STDERR_LINES = 10            # the last lines of ffmpeg's error output that an unexpected end reports

# The level of a piece is the power mean of the last LEVEL_SMOOTHING_S (it also stretches a short burst by that much: one of
# 0.12 s at +20 dB already reaches UTTERANCE_START_MIN_S): single pieces of speech dip far below its
# average (plosives, gaps between syllables), and speech at -38 dBFS lies close to the start threshold.
LEVEL_SMOOTHING_S = 0.1
# The background is the NOISE_QUANTILE of the levels of the last NOISE_WINDOW_S while nobody speaks: a low quantile
# stays at the background although speech fills a part of the window. Nothing is detected before NOISE_WARMUP_S of
# background has been seen.
NOISE_WINDOW_S = 5.0
NOISE_QUANTILE = 0.2
NOISE_WARMUP_S = 1.0
# An utterance begins when the level has been UTTERANCE_START_DB above the background for UTTERANCE_START_MIN_S:
# +12 dB over -50 dBFS is -38 dBFS, the quiet end of the measured speech; 200 ms keeps a click or a bang out.
UTTERANCE_START_DB = 12.0
UTTERANCE_START_MIN_S = 0.2
# It ends after the end silence (``end_silence_s``, a setting of the form) below background + UTTERANCE_END_DB (-44 dBFS
# on that background, under the dips of speech). The default is the puck's (the form of FreeEcho.2 offers 3000 ms):
# 0.8 s cut a visitor who paused to think in the middle of a sentence (Peuqui, 06.12.2026).
UTTERANCE_END_DB = 6.0
END_SILENCE_KEY = "PORTAL_END_SILENCE_MS"
DEFAULT_END_SILENCE_MS = 3000
# What lies before the beginning belongs to the utterance (the first syllable is quieter than the threshold) ...
UTTERANCE_LEAD_S = 0.3
# ... and what goes on and on (a monologue, steady noise) is cut here and handed over in parts, not held without end
# (as long as the puck's longest utterance).
UTTERANCE_MAX_S = 30.0
# Half duplex: while the door speaks, and this long after the sending ended, its microphone is discarded. The echo
# is loud (-5.8 dBFS) and arrives 0.47 s after sending; the speaker's own sound dies away within the rest.
HALF_DUPLEX_TAIL_S = 0.8
SILENCE_DBFS = -100.0            # the level of a piece that is digital silence (log10 of zero has no value)


def language() -> str:
    """The language the speech is synthesised in (sensitive engines need it)."""
    return broker.get(SERVICE, "language") or DEFAULT_LANGUAGE


def end_silence_s() -> float:
    """How long it must be quiet after speech before the utterance is over and goes to the speech recognition (the
    form's field ``END_SILENCE_KEY``, in ms; read each time the microphone opens)."""
    return int(broker.get(SERVICE, "end_silence_ms") or DEFAULT_END_SILENCE_MS) / 1000
