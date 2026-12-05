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


def language() -> str:
    """The language the speech is synthesised in (sensitive engines need it)."""
    return broker.get(SERVICE, "language") or DEFAULT_LANGUAGE
