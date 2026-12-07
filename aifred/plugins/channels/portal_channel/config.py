"""Portal configuration (plugin-local): the service in the credential broker, the defaults of a door's cells, the language of
the speech and the settings of the form (the one list ``SETTINGS``). The doors themselves (a list) are in ``doors.py``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ....lib.config import SESSION_TRASH_RETENTION_DAYS
from ....lib.credential_broker import broker
from ....lib.plugin_base import CredentialField, NumberRange, plugin_i18n_text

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


# Before the door speaks, its attention tone, and after it, the tone that says it is over, and when a visitor's
# sentence has been heard, the tone before AIfred's answer: the defaults are the puck's (``notification_wav``,
# ``notification_end_wav`` and ``pong.wav`` of FreeEchoDot2, Peuqui 06.12.2026: "genauso wie bei FreeEcho").
START_TONE = Tone("start_tone", "portal_cred_start_tone", "Dong-Ding.wav")
END_TONE = Tone("end_tone", "portal_cred_end_tone", "Ding-Dong.wav")
HEARD_TONE = Tone("heard_tone", "portal_cred_heard_tone", "pong.wav")
TONES = (START_TONE, END_TONE, HEARD_TONE)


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

Unit = Literal["ms", "s", "dB", "%", "hour", "day", "count"]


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


def field_of(definition: Setting) -> CredentialField:
    """The form field of a setting: its key, text, default, bounds and group (an empty field is the default)."""
    return CredentialField(
        env_key=definition.env_key, label_key=definition.label_key, default=definition.default_text,
        number=definition.number, group=definition.group,
    )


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

# The conversation at the door: the switch and the agent (read with ``visit_enabled`` / ``visit_agent``), when a
# stranger is spoken to, what one visit costs and how long its session is kept, and when its summary is handed inward.
STRANGER_FROM_HOUR = "stranger_from_hour"
STRANGER_TO_HOUR = "stranger_to_hour"
VISIT_PAUSE_S = "visit_pause_s"
VISIT_MAX_SENTENCES = "visit_max_sentences"
VISIT_MAX_DURATION_S = "visit_max_duration_s"
VISIT_ANSWER_WAIT_S = "visit_answer_wait_s"
VISIT_RETENTION_DAYS = "visit_retention_days"
INWARD_FROM_HOUR = "inward_from_hour"
INWARD_TO_HOUR = "inward_to_hour"

MICROPHONE_SETTINGS: tuple[Setting, ...] = (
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

VISIT_SETTINGS: tuple[Setting, ...] = (
    # A stranger (no name, or one the door may not greet by name) is spoken to only within these hours of the day; a
    # known name is greeted at any time.
    Setting(STRANGER_FROM_HOUR, "portal_cred_stranger_from", 7, "hour", NumberRange(0, 23, integer=True), "strangers"),
    Setting(STRANGER_TO_HOUR, "portal_cred_stranger_to", 22, "hour", NumberRange(0, 23, integer=True), "strangers"),
    # What one visit costs: the pause of the door after it ends, and its limits — at most so many sentences of the
    # visitor, at most so long altogether, and when the visitor stays quiet this long, the visit ends.
    Setting(VISIT_PAUSE_S, "portal_cred_visit_pause", 180, "s", NumberRange(0, 3600), "visit"),
    Setting(VISIT_MAX_SENTENCES, "portal_cred_visit_sentences", 5, "count", NumberRange(1, 20, integer=True), "visit"),
    Setting(VISIT_MAX_DURATION_S, "portal_cred_visit_duration", 180, "s", NumberRange(10, 1800), "visit"),
    Setting(VISIT_ANSWER_WAIT_S, "portal_cred_visit_wait", 10, "s", NumberRange(2, 60), "visit"),
)

RETENTION_SETTINGS: tuple[Setting, ...] = (
    # How long a visit's session is kept before the privacy part of the plugin deletes it for good. The default is how
    # long the core keeps a deleted session in its trash.
    Setting(VISIT_RETENTION_DAYS, "portal_cred_visit_retention", SESSION_TRASH_RETENTION_DAYS, "day", NumberRange(1, 3650, integer=True)),
)

INWARD_SETTINGS: tuple[Setting, ...] = (
    # Within these hours of the day the summary of a visit is handed inward (the table "message inward"); outside them
    # the session keeps it and nothing goes out.
    Setting(INWARD_FROM_HOUR, "portal_cred_inward_from", 7, "hour", NumberRange(0, 23, integer=True), "inward"),
    Setting(INWARD_TO_HOUR, "portal_cred_inward_to", 22, "hour", NumberRange(0, 23, integer=True), "inward"),
)

# Every number the form offers and the readers take, in the order of the form's number fields.
SETTINGS: tuple[Setting, ...] = (*MICROPHONE_SETTINGS, *VISIT_SETTINGS, *RETENTION_SETTINGS, *INWARD_SETTINGS)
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


def in_hours(hour: int, from_hour: float, to_hour: float) -> bool:
    """Whether the hour of the day lies in the window ``from_hour``..``to_hour``: ``from`` inclusive, ``to``
    exclusive; a window whose ``from`` is the greater one runs over midnight (22..6); ``from == to`` means all day.
    The one check of the form's hour fields."""
    if from_hour == to_hour:
        return True
    if from_hour < to_hour:
        return from_hour <= hour < to_hour
    return hour >= from_hour or hour < to_hour


# ── What is fixed: the formats and protocols, no setting ───────────────────────────────────────────────────────────

MIC_RATE = 16000                 # what ffmpeg delivers of the microphone (the stream's own rate: nothing is resampled up)
MIC_CHUNK_S = _PIECE_MS / 1000   # a piece of the microphone as the detection takes it: 20 ms (the unit of every duration there)
MIC_CHUNK_BYTES = int(MIC_RATE * MIC_CHUNK_S) * 2    # 16-bit mono
MIC_STDERR_LINES = 10            # the last lines of ffmpeg's error output that an unexpected end reports (a log length)
SILENCE_DBFS = -100.0            # the level of a piece that is digital silence (log10 of zero has no value)


def language() -> str:
    """The language the speech is synthesised in (sensitive engines need it)."""
    return broker.get(SERVICE, "language") or DEFAULT_LANGUAGE


# ── The visit conversation: the switch, the agent, the spoken texts ────────────────────────────────────────────────

VISIT_ENABLED = "visit_enabled"
VISIT_OFF = "off"        # what the form's dropdown sends for switched off (the labels are its i18n: portal_visit_off/on)
VISIT_ON = "on"
VISIT_AGENT = "visit_agent"
# The switch next to the visit's: the door listens once for an answer after a recording that came from another channel
# (an intercom message of the pucks) and gives the answer back there (``visits.listen_for_reply``). Its dropdown sends
# the same two values as the visit's (``VISIT_OFF`` / ``VISIT_ON``), but an empty field is ON.
REPLY_LISTEN = "reply_listen"
DEFAULT_VISIT_AGENT = "tuerdienst"    # the agent of the door (created with the visitor conversation, no tools)
GREETING_KNOWN = "greeting_known"     # with ``{name}`` where the visitor's name goes
GREETING_STRANGER = "greeting_stranger"
FAREWELL = "farewell"

_DEFAULT_TEXT_KEYS = {
    GREETING_KNOWN: "portal_visit_greeting_known",
    GREETING_STRANGER: "portal_visit_greeting_stranger",
    FAREWELL: "portal_visit_farewell",
}


def _default_text(key: str) -> str:
    """The default of a spoken text, in the language the portal speaks (the plugin's i18n.json holds it)."""
    return plugin_i18n_text(PLUGIN_DIR, _DEFAULT_TEXT_KEYS[key], language())


def text_field(key: str) -> CredentialField:
    """The form field of a spoken text (``portal_cred_<key>`` is its text): its placeholder shows the default, an empty
    field is the default that the reader of the key returns."""
    return CredentialField(env_key=broker.get_env_key(SERVICE, key), label_key=f"portal_cred_{key}", placeholder=_default_text(key))


def visit_enabled() -> bool:
    """Whether the door speaks to a visitor at all (the form's switch); an empty field is off."""
    return (broker.get(SERVICE, VISIT_ENABLED) or VISIT_OFF) == VISIT_ON


def reply_listen_enabled() -> bool:
    """Whether the door listens once for an answer after a recording that came from another channel (the form's
    switch); an empty field is on."""
    return (broker.get(SERVICE, REPLY_LISTEN) or VISIT_ON) == VISIT_ON


def visit_agent() -> str:
    """The id of the agent a visit speaks with; an empty field is the default."""
    return broker.get(SERVICE, VISIT_AGENT) or DEFAULT_VISIT_AGENT


def greeting_known() -> str:
    """The greeting of a visitor the door knows by name, ``{name}`` where their name goes; an empty field is the default."""
    return broker.get(SERVICE, GREETING_KNOWN) or _default_text(GREETING_KNOWN)


def greeting_stranger() -> str:
    """The greeting of a stranger; an empty field is the default."""
    return broker.get(SERVICE, GREETING_STRANGER) or _default_text(GREETING_STRANGER)


def farewell() -> str:
    """What the door says when a visit ends after its sentences or its time; an empty field is the default."""
    return broker.get(SERVICE, FAREWELL) or _default_text(FAREWELL)
