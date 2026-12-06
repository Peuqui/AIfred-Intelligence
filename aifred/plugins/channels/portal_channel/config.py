"""Portal configuration (plugin-local): the service in the credential broker, the defaults of a door's cells, the language of
the speech and the settings of the form (the one list ``SETTINGS``). The doors themselves (a list) are in ``doors.py``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ....lib.credential_broker import broker
from ....lib.plugin_base import NumberRange

PLUGIN_DIR = Path(__file__).parent   # the folder of the plugin's own i18n.json (the catalog of its refusals)

# The service of the plugin in the credential broker: <SERVICE>_<KEY> in the environment (PORTAL_LANGUAGE, the settings of
# ``SETTINGS``, and the password of each door under its own service, see ``doors.password_service``).
SERVICE = "portal"

# What a door's cell means when it is left empty.
DEFAULT_PORT = 554
DEFAULT_SPEAKER_STREAM = "h264Preview_01_main"   # the stream whose DESCRIBE offers the speaker (the ONVIF backchannel)
DEFAULT_MIC_STREAM = "h264Preview_01_sub"        # the stream whose audio track is the microphone
DEFAULT_LANGUAGE = "de"

# The sounds of the plugin (copied from FreeEchoDot2 ``audio_samples/``, the ones of the pucks): the tones before and after
# whatever the door says, and the sounds of the audio test.
SOUND_FOLDER = PLUGIN_DIR / "sounds"
TONE_OFF = "off"


@dataclass(frozen=True)
class Tone:
    """A tone around everything the door says: a file of ``SOUND_FOLDER`` or ``TONE_OFF``, chosen in the form."""

    key: str             # in the credential broker
    label_key: str       # the field's text in i18n.json (``<label_key>_hint``: its explanation)
    default: str

    @property
    def env_key(self) -> str:
        return broker.get_env_key(SERVICE, self.key)


# Before the door speaks, its attention tone, and after it, the tone that says it is over: the defaults are the puck's
# (``notification_wav`` and ``notification_end_wav`` of FreeEchoDot2, Peuqui 06.12.2026: "genauso wie bei FreeEcho").
START_TONE = Tone("start_tone", "portal_cred_start_tone", "Dong-Ding.wav")
END_TONE = Tone("end_tone", "portal_cred_end_tone", "Ding-Dong.wav")
TONES = (START_TONE, END_TONE)


def sound_names() -> list[str]:
    """The files the form offers for a tone (whatever lies in ``SOUND_FOLDER``)."""
    return sorted(path.name for path in SOUND_FOLDER.glob("*.wav"))


def tone_file(tone: Tone) -> Path | None:
    """The file of the tone as the form sets it (an empty field is the default), ``None`` when it is switched off."""
    name = broker.get(SERVICE, tone.key) or tone.default
    return None if name == TONE_OFF else SOUND_FOLDER / name


# ── The settings of the form ───────────────────────────────────────────────────────────────────────────────────────
# Every number the user can change is ONE entry of ``SETTINGS``: key in the credential broker (``PORTAL_<KEY>`` in the
# environment and in settings.json), text in i18n.json, default, unit, bounds and the group whose fields stand in one row of
# the form. The form is built from the list (``PortalChannel.credential_fields``), the values are read with ``setting`` /
# ``setting_seconds`` when they are used (an announcement, the opening of the microphone, a connection): a change in the form
# applies from the next one, without a restart. An empty field is the default.
#
# Where the defaults come from: the device test of 05.12.2026 with the TrackMix (``scripts/door_audio_test.py``, report
# ``data/research/reolink_zwei_wege_audio_2026-11-30.md``). Measured there: the microphone is AAC at 16 kHz in every
# stream; the background lies at about -50 dBFS RMS, the owner's speech at -28 to -38 dBFS RMS (also turned away from the
# camera, and recognised well); a tone from the camera's own speaker came back into its microphone at -5.8 dBFS against
# -73 dBFS background, 0.43 to 0.47 s after sending.

Unit = Literal["ms", "s", "dB", "%"]


@dataclass(frozen=True)
class Setting:
    key: str             # in the credential broker; the environment variable is ``env_key``
    label_key: str       # the field's text in i18n.json (``<label_key>_hint``: its explanation)
    default: float
    unit: Unit
    number: NumberRange
    group: str = ""      # neighbours with the same group stand in one row of the form

    @property
    def env_key(self) -> str:
        return broker.get_env_key(SERVICE, self.key)

    @property
    def default_text(self) -> str:
        return format(self.default, "g")


# What a piece of the microphone lasts (``MIC_CHUNK_S``), in ms: the detection counts in whole pieces, so a duration it
# works with is at least one piece.
_PIECE_MS = 20

LEAD_SILENCE_MS = "lead_silence_ms"
TAIL_SILENCE_MS = "tail_silence_ms"
START_DB = "start_db"
START_MIN_MS = "start_min_ms"
END_SILENCE_MS = "end_silence_ms"
END_DB = "end_db"
UTTERANCE_LEAD_MS = "utterance_lead_ms"
UTTERANCE_MAX_S = "utterance_max_s"
ECHO_TAIL_MS = "echo_tail_ms"
NOISE_WINDOW_S = "noise_window_s"
NOISE_PERCENT = "noise_percent"
NOISE_WARMUP_S = "noise_warmup_s"
SMOOTHING_MS = "smoothing_ms"
MIC_TIMEOUT_S = "mic_timeout_s"
CONNECT_TIMEOUT_S = "connect_timeout_s"

SETTINGS: tuple[Setting, ...] = (
    # Silence before and after what is said: the same programme of the audio test of 05.12.2026, whose speech was heard
    # loud and clear (the speaker's amplifier is not cut into the first syllable, the end is not cut off at the TEARDOWN).
    Setting(LEAD_SILENCE_MS, "portal_cred_lead_silence", 500, "ms", NumberRange(0, 5000, integer=True), "announcement"),
    Setting(TAIL_SILENCE_MS, "portal_cred_tail_silence", 500, "ms", NumberRange(0, 5000, integer=True), "announcement"),
    # An utterance begins when the level has been START_DB above the background for START_MIN_MS: +12 dB over -50 dBFS is
    # -38 dBFS, the quiet end of the measured speech; 200 ms keeps a click or a bang out. The level is averaged
    # (SMOOTHING_MS), so a burst of 0.12 s at +20 dB already reaches the 200 ms.
    Setting(START_DB, "portal_cred_start_db", 12, "dB", NumberRange(1, 60), "start"),
    Setting(START_MIN_MS, "portal_cred_start_min", 200, "ms", NumberRange(_PIECE_MS, 2000, integer=True), "start"),
    # It ends after END_SILENCE_MS below background + END_DB (-44 dBFS on that background, under the dips of speech). The
    # default silence is the puck's (the form of FreeEcho.2 offers 3000 ms): 0.8 s cut a visitor who paused to think in the
    # middle of a sentence (Peuqui, 06.12.2026).
    Setting(END_SILENCE_MS, "portal_cred_end_silence", 3000, "ms", NumberRange(_PIECE_MS, 30000, integer=True), "end"),
    Setting(END_DB, "portal_cred_end_db", 6, "dB", NumberRange(1, 40), "end"),
    # What lies before the beginning belongs to the utterance (the first syllable is quieter than the threshold); what goes
    # on and on (a monologue, steady noise) is cut at the maximum and handed over in parts, not held without end (the
    # default is as long as the puck's longest utterance).
    Setting(UTTERANCE_LEAD_MS, "portal_cred_utterance_lead", 300, "ms", NumberRange(_PIECE_MS, 5000, integer=True), "utterance"),
    Setting(UTTERANCE_MAX_S, "portal_cred_utterance_max", 30, "s", NumberRange(1, 600), "utterance"),
    # Half duplex: while the door speaks, and this long after the sending ended, its microphone is discarded. The echo is
    # loud (-5.8 dBFS) and arrives 0.47 s after sending; the speaker's own sound dies away within the rest.
    Setting(ECHO_TAIL_MS, "portal_cred_echo_tail", 800, "ms", NumberRange(0, 5000, integer=True)),
    # The background is the NOISE_PERCENT quantile of the levels of the last NOISE_WINDOW_S while nobody speaks: a low
    # quantile stays at the background although speech fills a part of the window. Nothing is detected before
    # NOISE_WARMUP_S of background has been seen; the bounds see to it that the warm-up always fits into the window (2 s
    # and more against 2 s and less). The level of a piece is the power mean of the last SMOOTHING_MS: single pieces of
    # speech dip far below its average (plosives, gaps between syllables), and speech at -38 dBFS lies close to the start
    # threshold.
    Setting(NOISE_WINDOW_S, "portal_cred_noise_window", 5, "s", NumberRange(2, 60), "noise"),
    Setting(NOISE_PERCENT, "portal_cred_noise_percent", 20, "%", NumberRange(1, 99, integer=True), "noise"),
    Setting(NOISE_WARMUP_S, "portal_cred_noise_warmup", 1, "s", NumberRange(0.1, 2), "noise"),
    Setting(SMOOTHING_MS, "portal_cred_smoothing", 100, "ms", NumberRange(_PIECE_MS, 1000, integer=True), "noise"),
    # How long opening the microphone waits for the stream's first sound (login, DESCRIBE, SETUP), and how long the
    # connection to the camera's RTSP server (TCP connect and every read of its answers) waits.
    Setting(MIC_TIMEOUT_S, "portal_cred_mic_timeout", 10, "s", NumberRange(1, 120), "timeouts"),
    Setting(CONNECT_TIMEOUT_S, "portal_cred_connect_timeout", 10, "s", NumberRange(1, 120), "timeouts"),
)
_BY_KEY = {definition.key: definition for definition in SETTINGS}


def setting(key: str) -> float:
    """The value of the setting ``key`` in its own unit (ms, s, dB or %); an empty field is the default. The one read."""
    return float(broker.get(SERVICE, key) or _BY_KEY[key].default)


def setting_seconds(key: str) -> float:
    """The setting ``key``, a duration (in ms or s), in seconds; the one place that converts."""
    unit = _BY_KEY[key].unit
    if unit not in ("ms", "s"):
        raise ValueError(f"The setting {key} is in {unit}, not a duration")
    return setting(key) / 1000 if unit == "ms" else setting(key)


# ── What is fixed: the formats and protocols, no setting ───────────────────────────────────────────────────────────

MIC_RATE = 16000                 # what ffmpeg delivers of the microphone (the stream's own rate: nothing is resampled up)
MIC_CHUNK_S = _PIECE_MS / 1000   # a piece of the microphone as the detection takes it: 20 ms (the unit of every duration there)
MIC_CHUNK_BYTES = int(MIC_RATE * MIC_CHUNK_S) * 2    # 16-bit mono
MIC_STDERR_LINES = 10            # the last lines of ffmpeg's error output that an unexpected end reports (a log length)
SILENCE_DBFS = -100.0            # the level of a piece that is digital silence (log10 of zero has no value)


def language() -> str:
    """The language the speech is synthesised in (sensitive engines need it)."""
    return broker.get(SERVICE, "language") or DEFAULT_LANGUAGE
