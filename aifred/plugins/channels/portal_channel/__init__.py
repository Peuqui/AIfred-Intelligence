"""Portal Channel Plugin — the doors: cameras at the house doors whose speakers AIfred speaks through.

A door is an RTSP camera with an ONVIF backchannel (e.g. a Reolink TrackMix); the doors are a list, a table in the
plugin's form (``doors.py``), and a door's name is a room. An announcement to this channel (the announce tool, Horarium,
alert rules) is spoken at the door it names, or at all of them: the text through the TTS service, as 8 kHz G.711 µ-law
over the backchannel of the camera's RTSP server (``backchannel.py``, one session per announcement). The speech is sent
from the first finished sentence on, while the TTS service makes the rest (``_say_at_door``).

The channel can listen at a door: ``listen`` opens the door's microphone (``microphone.py``), finds the utterances in
it (``utterances.py``) and returns what a visitor says as text (``listening.py``). The microphone is open only on request and
only inside the ``async with`` of that call (closed at its end, by an error and by a cancellation); the channel never opens it
by itself. A recording that came from another channel (an intercom message of the pucks, with its ``reply_to``) is such a
request: with the form's switch on, the door listens once for an answer after it (``visits.listen_for_reply``) and the answer,
the visitor's voice, goes back to that room as a recording. While the door speaks its microphone
is discarded (half duplex, the marker per door is set in ``_say_at_door``).

A message with people (an alert that says who is there) is never spoken: it starts a visit (``visits.py``) — the door
greets, listens and answers, one visit at a time per door, its session its own, its summary made after it and handed
inward, its session deleted once it is past the retention (``retention.py``, a privacy part of its own). A message
without people stays an announcement. The user can send AIfred to a door themselves: the tool ``portal_ask_at_door``
(``visits.ask_at_door``) speaks their agent's question at the door and returns what the door heard there.

``scripts/door_audio_test.py`` tests a camera by hand (``play``, ``listen`` and ``hear`` sound at the door or record it:
only with the owner there).
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any

from ....lib import agent_config
from ....lib.credential_broker import broker
from ....lib.envelope import PEOPLE_METADATA_KEY
from ....lib.plugin_base import (
    BackgroundPart,
    BaseChannel,
    CredentialField,
    TableColumn,
    TableSetting,
    load_tool_description,
    load_tool_parameters,
)
from ....lib.security import TIER_COMMUNICATE
from ....lib.task_utils import cancel_and_wait
from . import retention, visits
from .backchannel import SampleStream, Spoken, speak
from .config import (
    CONNECT_TIMEOUT_S,
    DEFAULT_LANGUAGE,
    DEFAULT_MIC_STREAM,
    DEFAULT_PORT,
    DEFAULT_SPEAKER_STREAM,
    DEFAULT_VISIT_AGENT,
    ECHO_TAIL_MS,
    END_TONE,
    FAREWELL,
    GREETING_KNOWN,
    GREETING_STRANGER,
    INWARD_SETTINGS,
    LEAD_SILENCE_MS,
    MICROPHONE_SETTINGS,
    REPLY_LISTEN,
    RETENTION_SETTINGS,
    SERVICE,
    START_TONE,
    TAIL_SILENCE_MS,
    TONE_OFF,
    TONES,
    VISIT_AGENT,
    VISIT_ENABLED,
    VISIT_OFF,
    VISIT_ON,
    VISIT_SETTINGS,
    field_of,
    language,
    setting_seconds,
    sound_names,
    text_field,
)
from .doors import door, door_names, door_rows, door_volume, has_complete_door, save_door_rows, speaker_room_for_address
from .inward import channel_options, inward_rows, save_rows as save_inward_rows
from .listening import Listening, Speaking
from .speech import recorded_samples, spoken_samples, tone_samples, with_tones
from .visits import VISIT_DOOR_KEY, VISIT_SUMMARY_KEY, VisitResult

if TYPE_CHECKING:
    from ....lib.envelope import InboundMessage, OutboundMessage
    from ....lib.function_calling import Tool
    from ....lib.plugin_base import PluginContext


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
        # The visit at each door as its own task (``visits.start``), and the question the tool asks there
        # (``visits.ask_at_door``): the dict is also the check that nothing starts twice at a door, and the list
        # ``on_switched_off`` cancels. What its tasks return is their callers' business (a visit's result goes to
        # ``on_visit_ended``, a question's to the tool), not the dict's — hence ``Any``.
        self._visits: dict[str, asyncio.Task[Any]] = {}
        self._paused_until: dict[str, float] = {}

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
    reads_intent = False      # a visitor's words are never read for a mode switch or an addressee; the visit
                              # names its agent itself (metadata["wake_agent"])

    def turn_language(self) -> str | None:
        """The language the channel's turns speak without intent detection: the form's (``config.language``), the
        language the speech is synthesised in."""
        return language()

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
        # The doors are the table below; the form has the language of the speech, the tones, the numbers of the
        # microphone path, then the visit conversation: its switch and agent, its limits (an empty field is its
        # default), its spoken texts (an empty field is the default of the portal's language) and the hours of the
        # delivery inward.
        return [
            CredentialField(
                env_key="PORTAL_LANGUAGE",
                label_key="portal_cred_language",
                default=DEFAULT_LANGUAGE,
                options=[("de", "Deutsch"), ("en", "English")],
            ),
            *(
                CredentialField(
                    env_key=tone.env_key, label_key=tone.label_key, default=tone.default, group="tones",
                    options=[(TONE_OFF, "portal_tone_off"), *((name, name.removesuffix(".wav")) for name in sound_names())],
                )
                for tone in TONES
            ),
            *(field_of(definition) for definition in MICROPHONE_SETTINGS),
            CredentialField(
                env_key=broker.get_env_key(SERVICE, VISIT_ENABLED), label_key="portal_cred_visit", default=VISIT_OFF,
                options=[(VISIT_OFF, "portal_visit_off"), (VISIT_ON, "portal_visit_on")],
            ),
            CredentialField(
                env_key=broker.get_env_key(SERVICE, REPLY_LISTEN), label_key="portal_cred_reply_listen", default=VISIT_ON,
                options=[(VISIT_OFF, "portal_reply_listen_off"), (VISIT_ON, "portal_reply_listen_on")],
            ),
            CredentialField(
                env_key=broker.get_env_key(SERVICE, VISIT_AGENT), label_key="portal_cred_visit_agent",
                default=DEFAULT_VISIT_AGENT,
                # Only agents without tools may stand at the door: a visitor could make even the lowest tool tier
                # read a calendar (the field's hint says why; ``visits._fit_agent`` catches a later grant).
                options=[(agent_id, agent.display_name)
                         for agent_id, agent in agent_config.selectable_agents().items() if not agent.tools],
            ),
            *(field_of(definition) for definition in VISIT_SETTINGS),
            *(text_field(key) for key in (GREETING_KNOWN, GREETING_STRANGER, FAREWELL)),
            *(field_of(definition) for definition in RETENTION_SETTINGS),
            *(field_of(definition) for definition in INWARD_SETTINGS),
        ]

    @property
    def table_settings(self) -> list[TableSetting]:
        # The doors live in a file of their own (machine-local), their passwords in the credential broker; the messages
        # a visit hands inward live in a file of their own too.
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
                    TableColumn("source", "portal_door_source", placeholder="cam/rtsp_reolink"),
                    TableColumn("user", "portal_door_user"),
                    TableColumn("password", "portal_door_password", is_password=True),
                ],
                load=door_rows,
                save=save_door_rows,
            ),
            TableSetting(
                key="inward",
                label_key="portal_inward",
                columns=[
                    TableColumn("channel", "portal_inward_channel", options=channel_options()),
                    TableColumn("target", "portal_inward_target", placeholder="portal_inward_target_placeholder"),
                ],
                load=inward_rows,
                save=save_inward_rows,
            ),
        ]

    def is_configured(self) -> bool:
        return has_complete_door()

    def apply_credentials(self, values: dict[str, str]) -> None:
        """Nothing to do: the form's values are already in the environment (``plugin_admin.save_form``), where the
        credential broker reads them (``PORTAL_<KEY>``)."""

    # ── Tools ──────────────────────────────────────────────────

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        """Provides ``portal_ask_at_door``: at the user's request their agent speaks a question at a door and gets
        what the door heard there back as the tool's result (``visits.ask_at_door``). The door speaks and listens
        through the same paths as a visit."""
        import json

        from ....lib.function_calling import Tool

        async def _execute_ask(door: str, question: str) -> str:
            result = await visits.ask_at_door(self, door, question, ctx.agent_id)
            return json.dumps({
                "door": result.door, "question": result.question, "answer": result.answer,
                "heard": result.heard, "session_id": result.session_id,
            })

        return [
            Tool(
                name="portal_ask_at_door",
                tier=TIER_COMMUNICATE,
                outbound_channel="portal",
                description=load_tool_description(__file__, "portal_ask_at_door"),
                parameters=load_tool_parameters(__file__, "portal_ask_at_door"),
                executor=_execute_ask,
            ),
        ]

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
        camera not reachable, no backchannel, speech that breaks off) raises with its reason; the caller
        (``announce_to_channel``) logs it with the traceback and reports the room as not reached.

        A message with people (an alert that says who is there) is never spoken — who the door greets is not for
        everyone standing there to hear. It starts a visit (``visits.start``), or it is dropped there with its
        reason. The reply of a visit is spoken at the door the visit's messages name (``VISIT_DOOR_KEY``), not at
        their ``channel_id`` (the visit, not a room) — but the visit's summary is not: it is written for the
        residents, its turn carries ``VISIT_SUMMARY_KEY``, and nothing of it is said at the door. The calibration
        gate's refusal (``message_processor.process_inbound``'s marker) is not said either: the speech would take
        exactly the GPU the calibration holds."""
        # The gate's refusal first: during a calibration nothing is said at the door, not even after the checks below.
        if outbound.metadata.get("calibration_gate"):
            self.channel_log(f"[Portal {outbound.channel_id}] calibration in progress — nothing is said at the door")
            return
        if PEOPLE_METADATA_KEY in outbound.metadata:
            visits.start(self, outbound)
            return
        if original.metadata.get(VISIT_SUMMARY_KEY):
            self.channel_log(f"[Portal {outbound.channel_id}] the visit's summary is not spoken at the door")
            return
        room = str(original.metadata.get(VISIT_DOOR_KEY) or outbound.channel_id)
        label = f"Portal {room}"
        await self._say_at_door(room, label, spoken_samples(outbound, label))

    async def play_recording(
        self, room: str, wav_path: str, label: str, reply_to: tuple[str, str] | None = None,
    ) -> None:
        """Play the WAV file at the door ``room``, in the same way as a spoken text: converted to 8 kHz mono, with silence
        around it, one announcement at a time per door. A recording that cannot be played (unknown door, ffmpeg fails,
        camera not reachable, no backchannel) raises with its reason.

        ``reply_to`` is the channel and the room the recording came from (an intercom message of the pucks): with the
        form's switch on (``config.reply_listen_enabled``), no calibration running and the door free, the door listens
        once for an answer afterwards (``visits.listen_for_reply``, its own task under the door's entry in ``_visits`` —
        the caller of the announcement is not held up) and the answer, the visitor's voice as a recording, goes back to
        that room. The door busy or the switch off: only the recording plays, as without ``reply_to``."""
        await self._say_at_door(room, f"{label} → Portal {room}", recorded_samples(wav_path))
        if reply_to is not None:
            visits.listen_for_reply(self, room, reply_to)

    def speaker_room_for(self, address: str) -> str | None:
        """The door whose camera ``address`` names (its host, compared without a port or a scheme), or None — the
        door's name is the room an announcement is spoken in. A page showing a camera asks the core for the address
        its camera is reached at; the door is answered from the door table here, the one place that knows the doors."""
        return speaker_room_for_address(address)

    async def _say_at_door(self, room: str, label: str, pieces: AsyncGenerator[list[int]], tones: bool = True) -> None:
        """The one way to the camera's speaker: the pieces of samples, between the start and the end tone of the form
        (``tones`` False: without them — a tone of its own, like the pong, is no announcement and gets none), at
        the door's volume, said at the door ``room`` with silence before and after, under the lock of the door. The
        backchannel is opened when the first piece is there (the start tone at once; without one the first speech, not
        before: the visitor would hear silence while the speech is made) and sends in real time what comes; a piece that
        is late is bridged with silence. A cancellation stops the sending (the thread ends after the packet it is
        sending, the session with TEARDOWN) and the production of the speech."""
        camera, volume = door(room), door_volume(room)     # before the speech: a door that is not set up needs none
        # The settings of the form, read for each announcement: a change applies from the next one.
        lead_s, tail_s = setting_seconds(LEAD_SILENCE_MS), setting_seconds(TAIL_SILENCE_MS)
        echo_tail_s, connect_timeout_s = setting_seconds(ECHO_TAIL_MS), setting_seconds(CONNECT_TIMEOUT_S)
        if tones:
            start, end = await asyncio.gather(asyncio.to_thread(tone_samples, START_TONE), asyncio.to_thread(tone_samples, END_TONE))
            pieces = with_tones(pieces, start, end)
        async with self._door_locks.setdefault(room, asyncio.Lock()):
            asked = time.monotonic()
            first = await anext(pieces)     # with_tones raises when there is nothing to say
            first_s = time.monotonic() - asked
            stream = SampleStream(lead_s, volume)
            stream.put(first)
            stop = threading.Event()
            # The door is deaf from here on: its own sound comes back into its microphone, loud. Nobody knows when the
            # sending is over (the rest of the speech is still being made), so the mark is endless until it is.
            started = time.monotonic()
            self._speaking[room] = Speaking(started, math.inf)
            sender = asyncio.ensure_future(asyncio.to_thread(speak, camera, stream, stop, connect_timeout_s))
            filling = asyncio.ensure_future(self._fill(pieces, stream, tail_s))
            try:
                await asyncio.wait({sender})        # a cancellation of this task leaves the sender running: it is stopped below
            finally:
                stop.set()                          # no effect on a sending that is over
                filling.cancel()
                await asyncio.wait({sender, filling})
                await pieces.aclose()               # ffmpeg and the speech still being made, when the filling never began
                # The echo is still on its way after the sending (the camera plays, the stream is late): the deafness
                # ends a tail after the sending, which is over now.
                self._speaking[room] = Speaking(started, time.monotonic() + echo_tail_s)
                camera_error, speech_error = sender.exception(), (None if filling.cancelled() else filling.exception())
                if camera_error is None:
                    self._log_said(label, asked, first_s, sender.result())
            if camera_error is not None:
                raise camera_error
            if speech_error is not None:
                raise speech_error

    @staticmethod
    async def _fill(pieces: AsyncGenerator[list[int]], stream: SampleStream, tail_s: float) -> None:
        """The rest of the speech into the stream as it is made; the stream ends with the speech and ``tail_s`` of silence,
        also with a failing one (what was made is said, the failure is raised after it)."""
        try:
            async for piece in pieces:
                stream.put(piece)
        finally:
            stream.close(tail_s)

    def _log_said(self, label: str, asked: float, first_s: float, spoken: Spoken) -> None:
        sent = spoken.sent
        at_door = f"{sent.first_speech - asked:.2f} s" if sent.first_speech is not None else "never"
        self.channel_log(
            f"[{label}] {'stopped' if sent.stopped else 'said'} at the door: first sound ready after {first_s:.2f} s, "
            f"backchannel opened in {spoken.open_s * 1000:.0f} ms, first sound at the door {at_door} after the request, "
            f"sent {sent.sent_s:.1f} s, bridged with silence {sent.bridged_s:.2f} s",
        )

    # ── Visits ────────────────────────────────────────────────

    async def on_visit_ended(self, result: VisitResult) -> None:
        """A visit is over; the result says whether the visitor said anything and where the visit's session is. A
        visitor who said something gets the summary of the visit made in its session and handed inward
        (``visits.summarize_and_deliver``, its own boundary) — a quiet visitor gets neither."""
        self.channel_log(f"[Portal {result.visit_id}] visit ended: {result.sentences} sentence(s) from the visitor")
        if result.said_anything:
            await visits.summarize_and_deliver(self, result)

    async def on_switched_off(self) -> None:
        """The channel's main switch went off (``plugin_admin.set_channel``): every visit running at a door ends now —
        the visitor is not answered any more, and the microphone of each visit closes with its listening (the ``async
        with`` ends); the question the tool asked at a door ends the same way, and its tool call gets the refusal that
        the channel was switched off; so does the listening for the answer after a recording from another channel
        (``visits.listen_for_reply``). The door's pause begins as with any visit's end (``visits._run_visit``); a visit
        cut off this way reaches no ``on_visit_ended``, so it makes no summary."""
        for door_name, task in list(self._visits.items()):
            self.channel_log(f"[Portal {door_name}] what runs at the door ends: the channel was switched off")
            await cancel_and_wait(task, f"Portal visit at {door_name}")

    # ── Background ────────────────────────────────────────────

    def background_parts(self) -> dict[str, BackgroundPart]:
        """The daily deletion of the visit sessions past their retention (data protection, ``retention.py``): it
        runs while the channel is off too (``privacy``). The key is not the channel's own name — that one is the
        listener's."""
        return {"portal_visit_retention": BackgroundPart(retention.visit_retention_task, privacy=True)}

    # ── Context ───────────────────────────────────────────────

    def build_context(self, message: InboundMessage) -> str:
        """Nobody speaks to the door yet, no message reaches it; what would come is shown as it is."""
        return message.text


# Module-level singleton — auto-discovered by plugin registry
PortalChannel_instance = PortalChannel()
