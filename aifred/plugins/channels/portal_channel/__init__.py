"""Portal Channel Plugin — the doors: cameras at the house doors whose speakers AIfred speaks through.

A door is an RTSP camera with an ONVIF backchannel (e.g. a Reolink TrackMix); the doors are a list, a table in the
plugin's form (``doors.py``), and a door's name is a room. An announcement to this channel (the announce tool, Horarium,
alert rules) is spoken at the door it names, or at all of them: the text through the TTS service, as 8 kHz G.711 µ-law
over the backchannel of the camera's RTSP server (``backchannel.py``, one session per announcement).

The channel can listen at a door: ``listen`` opens the door's microphone (``microphone.py``), finds the utterances in
it (``utterances.py``) and returns what a visitor says as text (``listening.py``). The microphone is open only on request and
only inside the ``async with`` of that call (closed at its end, by an error and by a cancellation); the channel never opens it
by itself. While the door speaks its microphone
is discarded (half duplex, the marker per door is set in ``_say_at_door``). Nobody is called with the text yet: no
conversation, no trigger.

``scripts/door_audio_test.py`` tests a camera by hand (``play``, ``listen`` and ``hear`` sound at the door or record it:
only with the owner there).
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from ....lib.plugin_base import (
    BaseChannel,
    CredentialField,
    TableColumn,
    TableSetting,
)
from ....lib.security import TIER_COMMUNICATE
from .backchannel import SEND_RATE, ffmpeg_samples, scaled, silence, speak
from .config import (
    DEFAULT_LANGUAGE,
    DEFAULT_MIC_STREAM,
    DEFAULT_PORT,
    DEFAULT_SPEAKER_STREAM,
    HALF_DUPLEX_TAIL_S,
    LEAD_SILENCE_S,
    SERVICE,
    TAIL_SILENCE_S,
)
from .doors import door, door_names, door_rows, door_volume, has_complete_door, save_door_rows
from .listening import Listening, Speaking
from .speech import spoken_samples

if TYPE_CHECKING:
    from ....lib.envelope import InboundMessage, OutboundMessage


class PortalChannel(BaseChannel):
    """The speakers of the door cameras as a channel that speaks in several rooms, one per door."""

    def __init__(self) -> None:
        super().__init__()
        # One announcement at a time per door, different doors at the same time. Two backchannel sessions at one camera
        # are untested (whether they disturb each other); the owner decided so on 05.12.2026. Held around the TTS and
        # the sending, so the second announcement's speech is made when its turn comes, not before.
        self._door_locks: dict[str, asyncio.Lock] = {}
        # When each door speaks, the one marker of half duplex: set before the sending, ended when it is over plus the
        # tail of the echo (``_say_at_door``), read by the listening of that door.
        self._speaking: dict[str, Speaking] = {}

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
    plays_recordings = True   # so is a finished recording (an intercom message another channel took)

    # ── Security ──────────────────────────────────────────────

    default_tier = TIER_COMMUNICATE
    default_rate_limit = 0

    @property
    def always_reply(self) -> bool:
        return True

    @property
    def has_allowlist(self) -> bool:
        return False    # nobody sends to this channel yet; it speaks, and listens when asked to

    def announce_rooms(self, target: str) -> list[str]:
        """Every door for an announcement to everything (empty or ``"*"``), the door for its name; nothing else."""
        names = door_names()
        target = (target or "").strip()
        if target in ("", "*"):
            return names
        return [target] if target in names else []

    # ── Credentials ───────────────────────────────────────────

    @property
    def credential_fields(self) -> list[CredentialField]:
        # The doors are the table below; the form needs one field of its own, the language of the speech.
        return [
            CredentialField(
                env_key="PORTAL_LANGUAGE",
                label_key="portal_cred_language",
                default=DEFAULT_LANGUAGE,
                options=[("de", "Deutsch"), ("en", "English")],
            ),
        ]

    @property
    def table_settings(self) -> list[TableSetting]:
        # The doors live in a file of their own (machine-local), their passwords in the credential broker.
        return [
            TableSetting(
                key="doors",
                label_key="portal_doors",
                columns=[
                    TableColumn("name", "portal_door_name", placeholder="Portal"),
                    TableColumn("host", "portal_door_host", placeholder="192.168.0.x"),
                    TableColumn("port", "portal_door_port", is_number=True, placeholder=str(DEFAULT_PORT)),
                    TableColumn("speaker_stream", "portal_door_speaker_stream", placeholder=DEFAULT_SPEAKER_STREAM),
                    TableColumn("mic_stream", "portal_door_mic_stream", placeholder=DEFAULT_MIC_STREAM),
                    TableColumn("volume", "portal_door_volume", is_number=True, placeholder="100"),
                    TableColumn("user", "portal_door_user"),
                    TableColumn("password", "portal_door_password", is_password=True),
                ],
                load=door_rows,
                save=save_door_rows,
            ),
        ]

    def is_configured(self) -> bool:
        return has_complete_door()

    def apply_credentials(self, values: dict[str, str]) -> None:
        """Nothing to do: the form's values are already in the environment (``plugin_admin.save_form``), where the
        credential broker reads them (``PORTAL_<KEY>``)."""

    # ── Listener ──────────────────────────────────────────────

    async def listener_loop(self) -> None:
        """Nothing is heard on its own yet (``listen`` is asked for), so there is nothing to run; the hub takes an end
        as the worker's own."""
        self.channel_log("Portal: speaks at the door, listens only when asked to")

    def listen(self, room: str) -> Listening:
        """The listening at the door ``room`` (use as ``async with``; ``next_utterance`` gives the text of the next
        thing said). The microphone opens with ``async with``. ``Missing`` for a name that is no door, ``Invalid`` for a
        door without a stored password."""
        return Listening(room, door(room), lambda: self._speaking.get(room))

    # ── Reply ─────────────────────────────────────────────────

    async def send_reply(self, outbound: OutboundMessage, original: InboundMessage) -> None:
        """Say the text at the door ``outbound.channel_id``. A text that cannot be said (unknown door, no TTS audio,
        camera not reachable, no backchannel) raises with its reason; the caller (``announce_to_channel``) logs it with
        the traceback and reports the room as not reached."""
        label = f"Portal {outbound.channel_id}"
        await self._say_at_door(outbound.channel_id, label, lambda: spoken_samples(outbound, label))

    async def play_recording(self, room: str, wav_path: str, label: str) -> None:
        """Play the WAV file at the door ``room``, in the same way as a spoken text: converted to 8 kHz mono, with silence
        around it, one announcement at a time per door. A recording that cannot be played (unknown door, ffmpeg fails,
        camera not reachable, no backchannel) raises with its reason."""
        await self._say_at_door(room, f"{label} → Portal {room}", lambda: asyncio.to_thread(ffmpeg_samples, ["-i", wav_path]))

    async def _say_at_door(self, room: str, label: str, make_samples: Callable[[], Awaitable[list[int]]]) -> None:
        """The one way to the camera's speaker: the samples ``make_samples`` makes, at the door's volume, said at the
        door ``room`` with silence before and after, under the lock of the door."""
        camera, volume = door(room), door_volume(room)     # before the samples: a door that is not set up needs no speech
        async with self._door_locks.setdefault(room, asyncio.Lock()):
            samples = scaled(await make_samples(), volume)
            # The door is deaf from here on: its own sound comes back into its microphone, loud. After the sending the
            # echo is still on its way (the camera plays, the stream is late), so the deafness ends a tail later.
            programme = [*silence(LEAD_SILENCE_S), *samples, *silence(TAIL_SILENCE_S)]
            started = time.monotonic()
            self._speaking[room] = Speaking(started, math.inf)
            try:
                result = await asyncio.to_thread(speak, camera, programme)
            finally:
                # At least until the planned end: a cancelled announcement leaves its thread sending to the end.
                over = max(time.monotonic(), started + len(programme) / SEND_RATE)
                self._speaking[room] = Speaking(started, over + HALF_DUPLEX_TAIL_S)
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
