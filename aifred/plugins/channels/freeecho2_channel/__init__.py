"""FreeEcho.2 Channel Plugin — WebSocket server for voice terminals.

FreeEcho.2 devices (Echo Dot 2nd Gen with custom firmware) connect via
WebSocket and send audio after wake word detection. AIfred processes
the audio (STT → LLM → TTS) and streams the response back.

Protocol:
  Client → Server:
    Text:   {"type":"register","room":"wohnzimmer","token":"…","capabilities":["audio_in","audio_out"],
             "firmware":{"version":"1.0","commit":"e069ae6","date":"2026-12-01T17:09:36+01:00","modified":false}}
            (firmware required: without it the connection is closed with 4426, see _shared.firmware_of)
    Text:   {"type":"wake","room":"wohnzimmer"}
    Binary: Raw PCM audio (16kHz mono int16) after recording
  Server → Client:
    Binary: TTS audio (48kHz mono int16) for playback
    Text:   {"type":"status","message":"processing"}

Modulaufteilung (Paket-Schnittstelle bleibt dieses ``__init__``):
  _shared.py     — geteilter per-room-State (_devices, Wake-Hints, …)
  alert_queue.py — proaktive Alarm-Queue + ws-Loop-Marshalling
  connection.py  — WebSocket-Server, Register/Auth, Connection-Lifecycle
  commands.py    — Text-Frames + Command-Wake-Words (_stop/_resume/…)
  pipeline.py    — reaktive Audio-Pipeline (STT → LLM → TTS)
  intercom.py    — Durchsagen zwischen Pucks (Wake-Agent intercom, ohne LLM)
  tts_reply.py   — send_reply + TTS-Engine-Handling
  ws_bridge.py   — Audio-Bus-Frame-API (send_audio_*/heartbeat/done)
  audio_channel.py      — die Audio-Senke der Pucks (``AUDIO_CHANNEL``), dem Kern als ``audio_output`` gemeldet
  audio_orchestrator.py — eine aktive Audio-Quelle je Raum (Musik, Sprache, Ansage, Alarm; Pause/Fortsetzen)
  audio_stream.py       — die mpv-Pipeline je Raum für Musik, Hörbuch und Streams
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ....lib.envelope import AUDIO_TYPES
from ....lib.security import TIER_COMMUNICATE
from ....lib.plugin_base import (
    PORT_NUMBER,
    CredentialField,
    NumberRange,
    PluginApi,
    SideChannel,
    StatusColumn,
    StatusTable,
    TableColumn,
    TableSetting,
    load_tool_description,
    load_tool_parameters,
)

from ._shared import (
    _DEFAULT_PORT,
    AUTHENTICATED_DEVICE_KEY,
    _devices,
    announce_rooms,
    connected_device_rows,
)
from .alert_queue import (
    _alert_queues,
    _alert_workers,
    _playback_done,
    enqueue_alert,
    run_on_ws_loop,
    signal_playback_done,
)
from . import audio_channel
from .announce_api import router as announce_router
from .connection import ConnectionMixin
from .config import ANNOUNCE_SERVICE
from .intercom import INTERCOM_CHANNEL, INTERCOM_EMOJI, INTERCOM_LABEL_KEY, play_in_rooms, remember_callers
from .voice_routes import save_voice_route_rows, voice_route_rows

if TYPE_CHECKING:
    from ....lib.audio_channels.base import AudioOutputChannel
    from ....lib.envelope import InboundMessage
    from ....lib.function_calling import Tool
    from ....lib.plugin_base import PluginContext

# Paket-Schnittstelle: Registry (FreeEchoChannel_instance), aifred/lib
# (_devices, run_on_ws_loop) und Tests/conftest (Alert-Queue-State).
__all__ = [
    "FreeEchoChannel",
    "FreeEchoChannel_instance",
    "_alert_queues",
    "_alert_workers",
    "_devices",
    "_playback_done",
    "enqueue_alert",
    "run_on_ws_loop",
    "signal_playback_done",
]


class FreeEchoChannel(ConnectionMixin):
    """FreeEcho.2 voice terminal channel via WebSocket."""

    # ── Identity ──────────────────────────────────────────────

    @property
    def name(self) -> str:
        return "freeecho2"

    @property
    def icon(self) -> str:
        return "radio"

    @property
    def emoji(self) -> str:
        return "🎤"

    speaker_is_user = True
    markdown_output = False   # the answer is spoken: no formatting rules in the prompt
    speaks_in_rooms = True    # an announcement is spoken in the rooms of the pucks
    plays_recordings = True   # so is a recording another channel took (the answer of a door back into a room)

    # ── Security ──────────────────────────────────────────────

    default_tier = TIER_COMMUNICATE     # the user can set a higher one in the Plugin Manager
    default_rate_limit = 0              # unlimited
    verified_senders = True             # a device in the house, signed in by its token

    def is_owner(self, sender: str, metadata: dict) -> bool:
        # The pucks stand in the owner's home and only he speaks to them (Peuqui 14.11.2026) — but only a puck
        # that signed in with the token: without it any host in the network could register as one. Speaker
        # recognition is to take this over later (several people at one puck).
        return metadata.get(AUTHENTICATED_DEVICE_KEY) is True

    def announce_rooms(self, target: str) -> list[str]:
        return announce_rooms(target)

    async def play_recording(
        self, room: str, wav_path: str, label: str, reply_to: tuple[str, str] | None = None,
    ) -> None:
        """Spielt die Aufnahme eines anderen Kanals im Raum ``room`` ab — über denselben Weg wie eine Durchsage im
        Zielraum (``intercom.play_in_rooms``: ins PCM der Pucks gebracht, in die Alarm-Queue des Raums, mit Beginn-
        und Ende-Ton laut Plugin-Einstellung). Raises, wenn das scheitert: eine Aufnahme, die nicht läuft, gilt als
        nicht gesendet. ``reply_to`` ist Kanal und Raum, aus dem die Aufnahme kam: Der Raum merkt sich ihn als letzten
        Rufer, damit „Antwort“ am Puck dorthin zurückgeht — wie nach einer Durchsage zwischen Pucks, mit demselben
        Antwortfenster (``intercom.remember_callers``)."""
        await play_in_rooms([room], wav_path, label)
        if reply_to is not None:
            remember_callers(reply_to[1], [room], time.monotonic())
            self.channel_log(f"[{label} → FreeEcho.2 {room}] the room answers to {reply_to[1]}")

    @property
    def api(self) -> PluginApi:
        # The announce endpoints: Agent-Orc reads out through them with the announce token, no login cookie.
        return PluginApi(announce_router, service_token=ANNOUNCE_SERVICE)

    @property
    def audio_output(self) -> AudioOutputChannel:
        # The pucks as targets of whoever plays (``freeecho2:<room>``), offered by the core while the channel is on.
        return audio_channel.AUDIO_CHANNEL

    @property
    def always_reply(self) -> bool:
        return True

    @property
    def has_allowlist(self) -> bool:
        return False

    @property
    def side_channels(self) -> list[SideChannel]:
        # The chat of the messages between the rooms: one for all of them, no room's own.
        return [SideChannel(INTERCOM_CHANNEL, INTERCOM_EMOJI, INTERCOM_LABEL_KEY)]

    # ── Credentials ───────────────────────────────────────────

    @property
    def credential_fields(self) -> list[CredentialField]:
        return [
            CredentialField(
                env_key="FREEECHO2_PORT",
                label_key="freeecho2_cred_port",
                placeholder="9777",
                number=PORT_NUMBER,
            ),
            CredentialField(
                env_key="FREEECHO2_AUTH_TOKEN",
                label_key="freeecho2_cred_auth_token",
                placeholder="shared secret",
                # Masked in the UI; empty field = keep stored value
                # (password semantics). Disabling auth is NOT done by
                # clearing the token but via the explicit toggle below.
                is_password=True,
            ),
            CredentialField(
                env_key="FREEECHO2_AUTH_REQUIRED",
                label_key="freeecho2_cred_auth_required",
                placeholder="true",
                # Explicit auth switch — only the literal "false" disables
                # the register-token check (fail-safe towards ON). Lives in
                # the plugin's settings.json (not a secret).
                options=[("true", "On"), ("false", "Off")],
            ),
            CredentialField(
                env_key="FREEECHO2_LANGUAGE",
                label_key="freeecho2_cred_language",
                placeholder="de",
                # Household language: STT language prior, prompt language
                # and i18n of tool replies (see channel_language()).
                options=[("de", "Deutsch"), ("en", "English")],
            ),
            CredentialField(
                env_key="FREEECHO2_NOTIFICATION_START_TONE",
                label_key="freeecho2_cred_notification_start_tone",
                placeholder="true",
                # Ob Ansagen den Beginn-Ton (Ding) anfordern; den Ton selbst legt der Puck fest.
                options=[("true", "On"), ("false", "Off")],
            ),
            CredentialField(
                env_key="FREEECHO2_NOTIFICATION_END_TONE",
                label_key="freeecho2_cred_notification_end_tone",
                placeholder="true",
                # Ob Ansagen den Ende-Ton (Dong) anfordern; den Ton selbst legt der Puck fest.
                options=[("true", "On"), ("false", "Off")],
            ),
            CredentialField(
                env_key="FREEECHO2_INTERCOM_REPLY_MINUTES",
                label_key="freeecho2_cred_intercom_reply_minutes",
                placeholder="10",
                # Wie lange „Antwort“ nach einer Durchsage noch an deren Absender geht (Wake-Agent intercom).
                number=NumberRange(0),
            ),
            CredentialField(
                env_key="FREEECHO2_INTERCOM_PLAYBACK",
                label_key="freeecho2_cred_intercom_playback",
                placeholder="recording",
                # Durchsage im Zielraum: die Aufnahme des Sprechers oder der erkannte Text mit der Stimme „Ansagen“.
                # Die Optionen stehen sichtbar im Auswahlfeld (ein Tooltip wäre am Handy unsichtbar).
                options=[
                    ("recording", "freeecho2_intercom_playback_recording"),
                    ("voice", "freeecho2_intercom_playback_voice"),
                ],
            ),
            CredentialField(
                env_key="FREEECHO2_INTERCOM_ROOM_SIMILARITY",
                label_key="freeecho2_cred_intercom_room_similarity",
                placeholder="0.75",
                # Wie ähnlich ein gesprochener Raumname dem Raum mindestens klingen muss (0 bis 1).
                number=NumberRange(0, 1),
            ),
        ]

    @property
    def table_settings(self) -> list[TableSetting]:
        # Die Sprach-Weichen liegen in ihrer eigenen Datei (maschinenlokal), nicht in settings.json.
        return [
            TableSetting(
                key="voice_routes",
                label_key="freeecho2_voice_routes",
                columns=[
                    TableColumn("label", "freeecho2_voice_route_label", placeholder="Agent-Orc"),
                    TableColumn("name", "freeecho2_voice_route_name", placeholder="orc"),
                    TableColumn("url", "freeecho2_voice_route_url", placeholder="http://127.0.0.1:8770/api/voice"),
                    TableColumn("token_file", "freeecho2_voice_route_token_file", placeholder="~/.config/agent-orc/voice-token"),
                    TableColumn("timeout_seconds", "freeecho2_voice_route_timeout", is_number=True, placeholder="10"),
                ],
                load=voice_route_rows,
                save=save_voice_route_rows,
            ),
        ]

    @property
    def status_tables(self) -> list[StatusTable]:
        return [
            StatusTable(
                key="devices",
                label_key="freeecho2_devices",
                columns=[
                    StatusColumn("room", "freeecho2_device_room"),
                    StatusColumn("address", "freeecho2_device_address"),
                    StatusColumn("since", "freeecho2_device_since", is_time=True),
                    StatusColumn("busy", "freeecho2_device_busy"),
                    StatusColumn("firmware_version", "freeecho2_device_firmware_version"),
                    StatusColumn("firmware", "freeecho2_device_firmware"),
                    StatusColumn("firmware_date", "freeecho2_device_firmware_date", is_time=True),
                    StatusColumn("firmware_modified", "freeecho2_device_firmware_modified"),
                ],
                rows=connected_device_rows,
            ),
        ]

    def is_configured(self) -> bool:
        return True  # No credentials needed — local WebSocket server

    def apply_credentials(self, values: dict[str, str]) -> None:
        from ....lib.credential_broker import broker

        broker.set_runtime("freeecho2", "enabled", "true")
        port = values.get("FREEECHO2_PORT", str(_DEFAULT_PORT))
        broker.set_runtime("freeecho2", "port", port)

        # A6: shared secret checked against the register frame's "token"
        # field. Password semantics: empty = keep the stored token (the
        # .env writer skips empty password values too). Auth on/off is the
        # explicit FREEECHO2_AUTH_REQUIRED switch, not "empty token".
        token_val = values.get("FREEECHO2_AUTH_TOKEN", "")
        if token_val:
            broker.set_runtime("freeecho2", "auth_token", token_val)
        broker.set_runtime(
            "freeecho2", "auth_required",
            values.get("FREEECHO2_AUTH_REQUIRED", ""),
        )

        broker.set_runtime(
            "freeecho2", "language",
            values.get("FREEECHO2_LANGUAGE", "de") or "de",
        )
        for field_key, broker_key in (
            ("FREEECHO2_NOTIFICATION_START_TONE", "notification_start_tone"),
            ("FREEECHO2_NOTIFICATION_END_TONE", "notification_end_tone"),
            ("FREEECHO2_INTERCOM_REPLY_MINUTES", "intercom_reply_minutes"),
            ("FREEECHO2_INTERCOM_PLAYBACK", "intercom_playback"),
            ("FREEECHO2_INTERCOM_ROOM_SIMILARITY", "intercom_room_similarity"),
        ):
            broker.set_runtime("freeecho2", broker_key, values.get(field_key, ""))

    # ── Tools ─────────────────────────────────────────────────

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        """Stellt ``freeecho2_announce`` bereit: AIfred kann proaktiv eine
        gesprochene Ansage (Chime + TTS) auf einen oder alle verbundenen
        Pucks schicken. Läuft über denselben Queue-Pfad wie die Vision-
        Alerts (announce_to_channel → enqueue → Worker → _done)."""
        from ....lib.function_calling import Tool
        import json

        async def _execute_announce(
            message: str, target: str = "*", audio_type: str = "notification",
        ) -> str:
            from ....lib.message_processor import announce_into_rooms, resolve_announce_targets
            from ....lib.tts_voices import Sender

            if audio_type not in AUDIO_TYPES:
                # Geloggt statt still koerziert (Projekt-Regel) — tts_reply
                # prüft dieselbe Whitelist beim Abspielen erneut.
                self.channel_log(
                    f"FreeEcho.2 announce: unknown audio_type {audio_type!r} "
                    f"— using notification", "warning",
                )
                audio_type = "notification"
            rooms = resolve_announce_targets("freeecho2", target or "*")
            if not rooms:
                return json.dumps({
                    "success": False,
                    "error": "no FreeEcho.2 puck connected for target "
                             f"{target!r}",
                })
            meta = {"audio_type": audio_type, "proactive": True}
            # Like the announce API: a bubble in each room's session (the agent
            # as sender, speaking in its voice) with what the puck speaks kept on it.
            reached = await announce_into_rooms("freeecho2", rooms, message, Sender.of_agent(ctx.agent_id), meta)
            return json.dumps({
                "success": bool(reached),
                "audio_type": audio_type,
                "rooms": reached,
            })

        return [
            Tool(
                name="freeecho2_announce",
                tier=TIER_COMMUNICATE,
                outbound_channel="freeecho2",
                description=(
                    load_tool_description(__file__, "freeecho2_announce")
                ),
                parameters=load_tool_parameters(__file__, "freeecho2_announce", enums={"audio_type": list(AUDIO_TYPES)}),
                executor=_execute_announce,
            ),
        ]

    # ── Context ───────────────────────────────────────────────

    def build_context(self, message: InboundMessage) -> str:
        """Format message for LLM context (preamble + transcribed text).

        message.text MUST be part of the context: since M3 the llm_history
        entry is exactly this string — there is no separate raw copy of the
        question in the prompt anymore (the old missing-{text} version only
        worked because the pre-M3 duplication smuggled the question in via
        the raw history entry).
        """
        from ....lib.plugin_base import load_plugin_prompt
        from ._shared import channel_language
        return load_plugin_prompt(
            __file__, "context/inbound",
            lang=channel_language(),
            room=message.metadata.get("room", "unknown"),
            text=message.text,
        )


# Module-level singleton — auto-discovered by plugin registry
FreeEchoChannel_instance = FreeEchoChannel()
