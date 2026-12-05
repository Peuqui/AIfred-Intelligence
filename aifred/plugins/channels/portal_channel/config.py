"""Portal configuration (plugin-local): the one room, the defaults of the form and the camera as the form describes it."""

from ....lib.credential_broker import broker
from .backchannel import Camera

# The service of the plugin in the credential broker: <SERVICE>_<KEY> in the environment (PORTAL_CAMERA_HOST, ...).
SERVICE = "portal"

# The one room of the channel, the door the camera watches: what an announcement to this channel is spoken in. Its
# name is a setting of the form; this is the name when the form leaves it empty.
DEFAULT_ROOM = "Portal"

# Defaults of the form (an empty value in the form means these).
DEFAULT_PORT = "554"
DEFAULT_SPEAKER_STREAM = "h264Preview_01_main"   # the stream whose DESCRIBE offers the speaker (the ONVIF backchannel)
DEFAULT_MIC_STREAM = "h264Preview_01_sub"        # the stream whose audio track is the microphone
DEFAULT_LANGUAGE = "de"

# Silence before and after what is said: the same programme of the audio test of 05.12.2026, whose speech was heard
# loud and clear (the speaker's amplifier is not cut into the first syllable, the end is not cut off at the TEARDOWN).
LEAD_SILENCE_S = 0.5
TAIL_SILENCE_S = 0.5


def room() -> str:
    """The name of the door as a room (what announcements and jobs name as their target)."""
    return broker.get(SERVICE, "room") or DEFAULT_ROOM


def language() -> str:
    """The language the speech is synthesised in (sensitive engines need it)."""
    return broker.get(SERVICE, "language") or DEFAULT_LANGUAGE


def camera_from_settings() -> Camera:
    """The camera of the form. ``ValueError`` naming what is missing: without host, user and password nothing can be
    sent."""
    host, user, password = (broker.get(SERVICE, key) for key in ("camera_host", "camera_user", "camera_password"))
    missing = [name for name, value in (("host", host), ("user", user), ("password", password)) if not value]
    if missing:
        raise ValueError(f"Portal: the camera's {', '.join(missing)} is not set in the settings")
    return Camera(
        host, int(broker.get(SERVICE, "camera_port") or DEFAULT_PORT), user, password,
        broker.get(SERVICE, "speaker_stream") or DEFAULT_SPEAKER_STREAM,
        broker.get(SERVICE, "mic_stream") or DEFAULT_MIC_STREAM,
    )
