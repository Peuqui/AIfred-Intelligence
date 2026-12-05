"""Portal Channel Plugin — the door: a camera at the house door whose speaker AIfred speaks through.

The camera (an RTSP camera with an ONVIF backchannel, e.g. a Reolink TrackMix) is one room, the door. An announcement
to this channel (the announce tool, Horarium, alert rules) is spoken at the door: the text through the TTS service, as
8 kHz G.711 µ-law over the backchannel of the camera's RTSP server (``backchannel.py``, one session per announcement).
The channel hears nothing yet; the microphone is the next step.

``scripts/door_audio_test.py`` tests the camera by hand (``play`` and ``listen`` sound at the door and record it:
only with the owner there).
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from ....lib.security import TIER_COMMUNICATE
from ....lib.plugin_base import (
    PORT_NUMBER,
    BaseChannel,
    CredentialField,
)
from .backchannel import SEND_RATE, silence, speak
from .config import (
    DEFAULT_LANGUAGE,
    DEFAULT_MIC_STREAM,
    DEFAULT_PORT,
    DEFAULT_ROOM,
    DEFAULT_SPEAKER_STREAM,
    LEAD_SILENCE_S,
    SERVICE,
    TAIL_SILENCE_S,
    camera_from_settings,
    room,
)
from .speech import spoken_samples

if TYPE_CHECKING:
    from ....lib.envelope import InboundMessage, OutboundMessage


class PortalChannel(BaseChannel):
    """The door camera's speaker as a channel that speaks in one room."""

    # ── Identity ──────────────────────────────────────────────

    @property
    def name(self) -> str:
        return SERVICE

    @property
    def icon(self) -> str:
        return "door-open"  # Lucide icon

    @property
    def emoji(self) -> str:
        return "🚪"

    markdown_output = False   # the answer is spoken: no formatting rules in the prompt
    speaks_in_rooms = True    # an announcement is spoken at the door

    # ── Security ──────────────────────────────────────────────

    default_tier = TIER_COMMUNICATE
    default_rate_limit = 0

    @property
    def always_reply(self) -> bool:
        return True

    @property
    def has_allowlist(self) -> bool:
        return False    # nobody sends to this channel yet; it only speaks

    def announce_rooms(self, target: str) -> list[str]:
        """The door, for an announcement to everything (empty or ``"*"``) or to the door by name; nothing else."""
        name = room()
        return [name] if (target or "").strip() in ("", "*", name) else []

    # ── Credentials ───────────────────────────────────────────

    @property
    def credential_fields(self) -> list[CredentialField]:
        return [
            CredentialField(
                env_key="PORTAL_CAMERA_HOST",
                label_key="portal_cred_camera_host",
                placeholder="192.168.0.x",
                group="camera",
                width_ratio=3,
            ),
            CredentialField(
                env_key="PORTAL_CAMERA_PORT",
                label_key="portal_cred_camera_port",
                default=DEFAULT_PORT,
                number=PORT_NUMBER,
                group="camera",
                width_ratio=1,
            ),
            CredentialField(
                env_key="PORTAL_SPEAKER_STREAM",
                label_key="portal_cred_speaker_stream",
                default=DEFAULT_SPEAKER_STREAM,
                group="streams",
            ),
            CredentialField(
                env_key="PORTAL_MIC_STREAM",
                label_key="portal_cred_mic_stream",
                default=DEFAULT_MIC_STREAM,
                group="streams",
            ),
            CredentialField(
                env_key="PORTAL_CAMERA_USER",
                label_key="portal_cred_camera_user",
                group="login",
            ),
            CredentialField(
                env_key="PORTAL_CAMERA_PASSWORD",
                label_key="portal_cred_camera_password",
                is_password=True,
                group="login",
            ),
            CredentialField(
                env_key="PORTAL_ROOM",
                label_key="portal_cred_room",
                default=DEFAULT_ROOM,
            ),
            CredentialField(
                env_key="PORTAL_LANGUAGE",
                label_key="portal_cred_language",
                default=DEFAULT_LANGUAGE,
                options=[("de", "Deutsch"), ("en", "English")],
            ),
        ]

    def is_configured(self) -> bool:
        from ....lib.credential_broker import broker

        return all(broker.is_set(SERVICE, key) for key in ("camera_host", "camera_user", "camera_password"))

    def apply_credentials(self, values: dict[str, str]) -> None:
        """Nothing to do: the form's values are already in the environment (``plugin_admin.save_form``), where the
        credential broker reads them (``PORTAL_<KEY>``)."""

    # ── Listener ──────────────────────────────────────────────

    async def listener_loop(self) -> None:
        """The channel hears nothing yet, so there is nothing to run; the hub takes an end as the worker's own."""
        self.channel_log("Portal: speaks at the door, listens to nothing yet")

    # ── Reply ─────────────────────────────────────────────────

    async def send_reply(self, outbound: OutboundMessage, original: InboundMessage) -> None:
        """Say the text at the door. A text that cannot be said (no TTS audio, camera not reachable, no backchannel)
        raises with its reason; the caller (``announce_to_channel``) logs it with the traceback and reports the room as
        not reached."""
        label = f"Portal {outbound.channel_id}"
        camera = camera_from_settings()     # before the TTS: a camera that is not set up needs no speech
        samples = await spoken_samples(outbound, label)
        result = await asyncio.to_thread(
            speak, camera, [*silence(LEAD_SILENCE_S), *samples, *silence(TAIL_SILENCE_S)],
        )
        self.channel_log(
            f"[{label}] said at the door: backchannel opened in {result.open_s * 1000:.0f} ms, "
            f"sent {result.sent_s:.1f} s ({len(samples) / SEND_RATE:.1f} s of speech)",
        )

    # ── Context ───────────────────────────────────────────────

    def build_context(self, message: InboundMessage) -> str:
        """Nobody speaks to the door yet, no message reaches it; what would come is shown as it is."""
        return message.text


# Module-level singleton — auto-discovered by plugin registry
PortalChannel_instance = PortalChannel()
