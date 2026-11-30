"""Geteilter Modul-State + kleine Utilities des FreeEcho.2-Plugins.

Alle per-room-Registries (verbundene Geräte, Wake-Hints, Pipeline-Tasks)
leben hier als EINE Wahrheit — Connection-Handling, Audio-Pipeline und
Reply-Pfad greifen auf dieselben Dict-Objekte zu.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ....lib.formatting import format_number
from ....lib.plugin_base import StatusRow

if TYPE_CHECKING:
    from aiohttp.web import WebSocketResponse


def _fmt_mib(num_bytes: int) -> str:
    """Bytes als MiB mit 1 Nachkomma (locale-aware Tausender/Dezimal)."""
    return f"{format_number(num_bytes / (1024 * 1024), 1)} MiB"


# Connected FreeEcho.2 devices: room_name → WebSocketResponse
_devices: dict[str, WebSocketResponse] = {}


@dataclass(frozen=True)
class DeviceConnection:
    """What the register frame's connection says about a puck, for the overview in the settings form."""

    remote: str             # the peer address of its WebSocket
    connected_at: datetime  # with the local time zone


# Jeder Raum, der sich seit dem Start von AIfred registriert hat. Wird beim Trennen und beim Herunterfahren des
# Servers NICHT geleert (er beschreibt den Prozess): Eine Durchsage an einen Raum, dessen Puck aus ist, soll
# „nicht erreichbar“ melden statt „nicht gefunden“.
_known_rooms: set[str] = set()

# Offene Erreichbarkeitsproben: Raum → Event, das das PONG des Pucks setzt (``probe_room``).
_probe_pongs: dict[str, asyncio.Event] = {}


def signal_pong(room: str) -> None:
    """Der Puck des Raums hat ein PONG geschickt: eine wartende Erreichbarkeitsprobe ist beantwortet."""
    event = _probe_pongs.get(room)
    if event is not None:
        event.set()


async def probe_room(room: str) -> bool:
    """Ob der Puck des Raums gerade antwortet: ein PING und das PONG abwarten, höchstens
    ``FREEECHO2_PROBE_TIMEOUT_S``. Ein Raum ohne Verbindung ist nicht erreichbar. Gleichzeitige Proben desselben
    Raums warten auf dasselbe Event. Die Probe trennt nie selbst: Tote Verbindungen räumt der Lese-Loop ab."""
    from ....lib.config import FREEECHO2_PROBE_TIMEOUT_S
    from ....lib.logging_utils import log_message

    ws = _devices.get(room)
    if ws is None:
        return False
    pong = _probe_pongs.setdefault(room, asyncio.Event())
    try:
        await ws.ping()
        await asyncio.wait_for(pong.wait(), FREEECHO2_PROBE_TIMEOUT_S)
    except OSError as error:  # ConnectionResetError of a socket that is gone
        log_message(f"[FreeEcho.2 {room}] probe: ping failed ({error})", "warning")
        return False
    except TimeoutError:
        log_message(f"[FreeEcho.2 {room}] probe: no pong within {FREEECHO2_PROBE_TIMEOUT_S}s", "warning")
        return False
    finally:
        # Nur den eigenen Eintrag abräumen; eine andere Probe hält das Event selbst weiter.
        if _probe_pongs.get(room) is pong:
            del _probe_pongs[room]
    return True


# Set with ``_devices[room]`` at register, removed with it (connection.py); the same rooms as ``_devices``.
_device_connections: dict[str, DeviceConnection] = {}
# A6 reject-log rate limit: remote-IP → monotonic timestamp of the last
# logged rejection. A puck with a wrong/missing token reconnects in a loop
# (old firmware retried instantly); without this cap every attempt writes a
# log line — flooding the debug log is itself a DoS vector.
_reject_log_last: dict[str, float] = {}
_REJECT_LOG_INTERVAL_SEC = 60.0


def connected_device_rows() -> list[StatusRow]:
    """The pucks connected now for the settings form (``StatusTable``): room, address, since when (ISO time stamp),
    and whether a round of the room is running (the pipeline task of the room is not done)."""
    rows: list[StatusRow] = []
    for room, connection in _device_connections.items():
        task = _pipeline_tasks.get(room)
        rows.append({
            "room": room, "address": connection.remote, "since": connection.connected_at.isoformat(),
            "busy": task is not None and not task.done(),
        })
    return rows


def channel_language() -> str:
    """SSOT for the household language of the FreeEcho.2 channel: STT
    language prior, prompt language and i18n of tool messages. Configured
    via the channel settings in the AIfred WebUI (FREEECHO2_LANGUAGE)."""
    from ....lib.credential_broker import broker

    return (broker.get("freeecho2", "language") or "").strip() or "de"


def _required_auth_token() -> str:
    """SSOT for the A6 auth decision: the expected register token, or ""
    when authentication is off.

    Auth is active when a token is configured AND the explicit switch
    FREEECHO2_AUTH_REQUIRED is not the literal "false" (fail-safe towards
    ON: unset/any other value keeps the check active)."""
    from ....lib.credential_broker import broker

    if (broker.get("freeecho2", "auth_required") or "").strip().lower() == "false":
        return ""
    return broker.get("freeecho2", "auth_token") or ""


def device_metadata() -> dict[str, bool]:
    """What a puck's message says about its device: signed in with the token (security._is_owner reads it).
    With authentication on, only a device with the token is connected at all (connection.py)."""
    from ....lib.security import AUTHENTICATED_DEVICE_KEY

    return {AUTHENTICATED_DEVICE_KEY: bool(_required_auth_token())}


@dataclass(frozen=True)
class PendingWake:
    """What a wake frame says about the utterance that follows: the agent and the phrase the user spoke.
    The phrase is None when the frame carried none; a voice route needs it (the target names it in its
    spoken lines), so the pipeline treats a routed wake without it as an error."""

    agent: str
    phrase: str | None


# Wake word → hint for the utterance: room_name → PendingWake
# Populated by wake events, consumed by the next audio event from the same room.
# A stale entry (wake without audio) is harmless: the FreeEcho.2 only sends audio
# directly after wake detection, and a new wake overwrites or clears this.
_pending_wake: dict[str, PendingWake] = {}

# Durchsagen: Zielraum → (Raum, der ihm zuletzt eine Durchsage geschickt hat, Zeitpunkt auf der monotonen Uhr).
# „Antwort“ geht an diesen Raum, solange die Durchsage nicht länger her ist als das Antwortfenster.
_last_intercom_caller: dict[str, tuple[str, float]] = {}

# Offene server-initiierte Pausen pro Room: der Puck bestätigt ein {"wake","_pause"} mit
# demselben Frame; commands.py löst das Future auf, sobald die Pause serverseitig
# verarbeitet ist (Stream gestoppt, Position gespeichert).
_pause_acks: dict[str, asyncio.Future[None]] = {}


def signal_pause_ack(room: str) -> None:
    """Die Bestätigung einer server-initiierten Pause ist verarbeitet."""
    future = _pause_acks.get(room)
    if future is not None and not future.done():
        future.set_result(None)

# Aktive Audio-Pipeline-Task pro Room. Der WebSocket-Reader startet
# _handle_audio() als Background-Task und legt die Referenz hier ab, sodass
# der Reader weiterhin Text-Frames (insbesondere "wake _stop") empfangen kann
# waehrend STT/LLM/TTS laeuft. _handle_command_token cancelt dieses Task
# direkt — fuer die Phase BEVOR process_inbound() sich im pipeline_registry
# registriert (STT, TTS-Engine-Setup) gibt es sonst keinen Cancel-Hook.
_pipeline_tasks: dict[str, asyncio.Task] = {}

# WebSocket server port
_DEFAULT_PORT = 9777
_DEFAULT_PATH = "/ws/freeecho2"


def notification_tone_enabled(which: str) -> bool:
    """Ob Ansagen den Beginn- (``"start"``) bzw. Ende-Ton (``"end"``) am Puck anfordern
    (Plugin-Einstellung FREEECHO2_NOTIFICATION_START_TONE / _END_TONE). Welcher Ton das ist, legt
    der Puck fest (notification_wav / notification_end_wav). Nur das Literal "false" schaltet ab."""
    from ....lib.credential_broker import broker
    return broker.get("freeecho2", f"notification_{which}_tone") != "false"


def intercom_reply_window_seconds() -> float:
    """Wie lange nach einer Durchsage „Antwort“ noch an den Absender geht (Plugin-Einstellung
    FREEECHO2_INTERCOM_REPLY_MINUTES, leer = Standard aus der Konfiguration)."""
    from ....lib.config import FREEECHO2_INTERCOM_REPLY_MINUTES
    from ....lib.credential_broker import broker

    minutes = broker.get("freeecho2", "intercom_reply_minutes")
    return (float(minutes) if minutes else FREEECHO2_INTERCOM_REPLY_MINUTES) * 60


def intercom_playback_mode() -> str:
    """Wie eine Durchsage im Zielraum läuft (Plugin-Einstellung FREEECHO2_INTERCOM_PLAYBACK, leer = Standard aus
    der Konfiguration): ``"recording"`` die Aufnahme des Sprechers, ``"voice"`` der Text mit der Stimme „Ansagen“.

    Raises:
        ValueError: der gespeicherte Wert ist keine der beiden Arten.
    """
    from ....lib.config import (
        FREEECHO2_INTERCOM_PLAYBACK_DEFAULT,
        FREEECHO2_INTERCOM_PLAYBACK_MODES,
    )
    from ....lib.credential_broker import broker

    mode = broker.get("freeecho2", "intercom_playback") or FREEECHO2_INTERCOM_PLAYBACK_DEFAULT
    if mode not in FREEECHO2_INTERCOM_PLAYBACK_MODES:
        raise ValueError(
            f"FREEECHO2_INTERCOM_PLAYBACK is {mode!r}, expected one of {', '.join(FREEECHO2_INTERCOM_PLAYBACK_MODES)}"
        )
    return mode


def intercom_room_similarity() -> float:
    """Wie ähnlich ein gesprochener Raumname dem Raum mindestens klingen muss (Plugin-Einstellung
    FREEECHO2_INTERCOM_ROOM_SIMILARITY, leer = Standard aus der Konfiguration)."""
    from ....lib.config import FREEECHO2_INTERCOM_ROOM_SIMILARITY
    from ....lib.credential_broker import broker

    similarity = broker.get("freeecho2", "intercom_room_similarity")
    return float(similarity) if similarity else FREEECHO2_INTERCOM_ROOM_SIMILARITY
