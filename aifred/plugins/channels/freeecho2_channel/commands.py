"""Text-Frame- und Command-Token-Handling des FreeEcho.2-Channels.

Verarbeitet die Text-Frames vom Puck (register-Log, flow, wake) und die
Command-Wake-Words (``_stop``/``_pause``/``_resume``/…): Pipeline-Cancel,
Stream-Stop, Positions-Save (consumed_ms) und Smart-Resume.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from ....lib.formatting import format_clock, format_number
from ....lib.media_library import media_library
from ....lib.plugin_base import BaseChannel
from . import audio_channel
from ._shared import (
    TARGET_PREFIX,
    PendingWake,
    _pending_wake,
    _pipeline_tasks,
    signal_pause_ack,
)
from .alert_queue import signal_playback_done

# "Go on" at the puck starts a little before where the track stopped, less than a cold start would (the listener
# has just said the wake word and still knows the thread).
RESUME_PRE_ROLL_SEC = 3.0

if TYPE_CHECKING:
    from aiohttp.web import WebSocketResponse


class CommandsMixin(BaseChannel):
    """Wake-/Flow-/Command-Token-Verarbeitung (Text-Frames)."""

    async def _handle_text(self, ws: WebSocketResponse, msg: dict, room: str) -> None:
        """Handle a text frame from the FreeEcho.2 device.

        ``msg`` ist der bereits geparste Frame — connection._handle_ws parst
        ihn ohnehin für die Register-Auswertung, ein zweites json.loads
        wäre doppelte Arbeit.
        """
        msg_type = msg.get("type")

        if msg_type == "register":
            # Never log the auth token in plain text — mask it (A6).
            log_msg = dict(msg)
            if log_msg.get("token"):
                log_msg["token"] = "*" * 8
            self.channel_log(f"[FreeEcho.2 {room}] Register: {log_msg}")

        elif msg_type == "flow":
            # Backpressure-Frame vom FreeEcho.2. State = "pause" wenn der Ring-
            # Buffer voll war (write-blocked) bzw. "resume" wenn fill_pct
            # < 30 fällt. Wir leiten das an die FreeEcho2Channel-Stream-Map
            # weiter, dort wird der pump-Task pausiert/fortgesetzt.
            state = msg.get("state", "")
            self.channel_log(f"[FreeEcho.2 {room}] flow={state}")
            audio_channel.AUDIO_CHANNEL.notify_flow(room, state)

        elif msg_type == "wake":
            wake_agent = msg.get("agent")
            # consumed_ms: echte User-Hoehrposition vom Puck (=
            # consumed frames since stream-start, in ms). Bei großem
            # Puck-Ring ist mpv-time-pos die Decode-Position und liegt
            # vor der Höhrposition. consumed_ms ueberschreibt den
            # Position-Save damit Pre-Roll auf die echte User-Position
            # basiert. Pflichtfeld in Wake-Frames vom Puck.
            consumed_ms = msg.get("consumed_ms")

            # Wake-Pfad in einen session_scope einhuellen — channel_log
            # mirror-t dann live in die UI-Debug-Konsole. Session-ID
            # kommt aus der Routing-Tabelle (vom letzten Inbound dieses
            # Pucks angelegt). Kein Scope wenn keine Route existiert
            # (z.B. allererster Puck-Wake nach Server-Start) — Logs
            # landen dann nur im File, kein Drama.
            from ....lib.debug_bus import session_scope
            from ....lib.routing_table import routing_table
            route = routing_table.get_route("freeecho2", room)
            sid = route.session_id if route else None

            with session_scope(sid):
                # Stream-Start-Offset snapshotten BEVOR der Stream
                # gestoppt wird. Der Puck zaehlt consumed_ms seit dem
                # letzten audio_start (= seit current stream-start),
                # also: track_pos = offset + consumed_ms/1000. Ohne den
                # Snapshot waere der offset nach _handle_command_token
                # nicht mehr verfuegbar (Stream-Slot leer).
                stream_offset = audio_channel.AUDIO_CHANNEL.get_stream_start_offset(room)

                # Command tokens (leading underscore, e.g. "_stop") are
                # processed immediately on the WAKE event — no audio is
                # expected to follow. The FreeEcho.2 just sent us a
                # control signal, not the start of a query.
                if wake_agent and wake_agent.startswith("_"):
                    _pending_wake.pop(room, None)
                    self._log_command_wake(room, wake_agent, consumed_ms)
                    # 1. Stream stoppen (cleanup meldet mpv-time-pos der
                    #    Bibliothek als Backup-Position)
                    # 2. consumed_ms+offset ueberschreibt das mit der
                    #    echten Track-Position — Reihenfolge zaehlt
                    await self._handle_command_token(wake_agent, room)
                    self._override_position_with_consumed_ms(
                        room, consumed_ms, stream_offset_sec=stream_offset,
                    )
                    if wake_agent == "_pause":
                        # Bestätigung einer server-initiierten Pause (vor einer Ansage)
                        signal_pause_ack(room)
                    await ws.send_str(json.dumps({"type": "status", "message": "ready"}))
                    return

                # Normal wake (Audio-Query folgt): Music-Source wird vom Puck
                # vermutlich preempted. consumed_ms der Bibliothek melden,
                # damit User später nahtlos zurueckkommt.
                self._override_position_with_consumed_ms(
                    room, consumed_ms, stream_offset_sec=stream_offset,
                )

                pos_str = self._fmt_consumed(consumed_ms)
                if wake_agent:
                    wake_phrase = msg.get("phrase")
                    _pending_wake[room] = PendingWake(str(wake_agent), wake_phrase)
                    self.channel_log(
                        f"🎤 [FreeEcho.2 {room}] wake (agent={wake_agent}, phrase={wake_phrase!r}) "
                        f"@ {pos_str} — recording started"
                    )
                else:
                    _pending_wake.pop(room, None)
                    self.channel_log(
                        f"🎤 [FreeEcho.2 {room}] wake @ {pos_str} "
                        f"— recording started"
                    )
                # Pre-signal: could trigger model warmup here
                # For now just acknowledge
                await ws.send_str(json.dumps({"type": "status", "message": "ready"}))

    @staticmethod
    def _fmt_consumed(consumed_ms: Any) -> str:
        """Format consumed_ms as ``m:ss (XXX,X s)`` — locale-aware via format_number."""
        if consumed_ms is None:
            return "?"
        try:
            ms = int(consumed_ms)
        except (TypeError, ValueError):
            return "?"
        secs = ms / 1000.0
        ts = format_clock(int(secs), pad_hours=True)
        return f"{ts} ({format_number(secs, 1)} s)"

    def _log_command_wake(self, room: str, token: str, consumed_ms: Any) -> None:
        """Schoenes pre-action log fuer Command-Wake-Words."""
        emoji = {
            "_stop":     "⏹️",
            "_pause":    "⏸️",
            "_resume":   "▶️",
            "_standby":  "🌙",
            "_activate": "💡",
            "_done":     "✅",
        }.get(token, "🔘")
        pos_str = self._fmt_consumed(consumed_ms)
        self.channel_log(
            f"🎤 [FreeEcho.2 {room}] {emoji} command wake: "
            f"{token} @ {pos_str}"
        )

    async def _handle_command_token(self, token: str, room: str) -> None:
        """Verarbeite ein Command-Token (Wake-Word mit ``_``-Prefix) für diesen Raum.

        Per-Target — nur das Audio dieses FreeEcho.2 wird beeinflusst, andere
        Streams (anderer FreeEcho.2, Browser, lokal) laufen weiter.

        Server-Reaktion ist für ``_stop``, ``_pause``, ``_standby`` identisch:
        laufende Pipeline canceln + aktiven Stream stoppen. Der Unterschied
        liegt FreeEcho.2-lokal (Soft-Mute, LED, Quittungston). Position-Save
        passiert immer in ``_cleanup_unlocked`` vor dem mpv-Terminate, somit
        wirkt ``_pause`` automatisch via Smart-Resume.

        ``_resume`` cancelt zuerst eine eventuell hängende Pipeline (no-op
        wenn nichts läuft) bevor der neue Stream gestartet wird — sonst
        könnte eine alte LLM-Antwort den frisch gestarteten Resume-Stream
        überschreiben.

        Tokens:
        - ``_stop``     → Pipeline canceln + Stream stoppen
        - ``_pause``    → Pipeline canceln + Stream stoppen (Position wird gespeichert)
        - ``_standby``  → Pipeline canceln + Stream stoppen (FreeEcho.2-lokal Soft-Mute)
        - ``_resume``   → Pipeline canceln + Smart-Resume des letzten unfinished Items
        - ``_activate`` → no-op am Server (Soft-Mute aus, FreeEcho.2-lokal)
        - ``_done``     → Quittung des Pucks (proaktive Wiedergabe fertig) —
          weckt den Alert-Worker fürs nächste Queue-Item
        """
        if token == "_done":
            # Puck meldet: proaktive Wiedergabe (Chime + TTS) komplett durch.
            # Weckt den Alarm-Worker für das nächste Queue-Item. KEIN
            # Cancel/Stop — das war ein natürliches Ende, kein Abbruch.
            signal_playback_done(room)
            self.channel_log(f"✅ [FreeEcho.2 {room}] _done: playback complete")

        elif token in ("_stop", "_pause", "_standby"):
            await self._cancel_pipeline_and_stop_stream(token, room)

        elif token == "_resume":
            # Smart-Resume: finde letztes unfinished Item, lade es mit
            # Pre-Roll auf diesen FreeEcho.2. Funktioniert in zwei Szenarien:
            #   a) gerade per _pause gestoppt → letzter Stream lädt neu
            #   b) Hörbuch lief vor Stunden, Server-Restart, etc. →
            #      die Bibliothek kennt den letzten Key, alles wird neu gebaut
            cancelled = self._cancel_pipeline_for_room(room)
            cancel_info = "pipeline cancelled" if cancelled else "no pipeline running"
            self.channel_log(
                f"▶️ [FreeEcho.2 {room}] _resume: {cancel_info} — "
                f"loading last unfinished audio"
            )
            await self._smart_resume_on_freeecho2(room)

        elif token == "_activate":
            # No-op am Server — Soft-Mute aus ist FreeEcho.2-lokal. Kein Auto-
            # Resume; wenn der User wieder Audio will, sagt er es.
            self.channel_log(
                f"💡 [FreeEcho.2 {room}] _activate: ack "
                f"(freeecho2-local soft-mute off)"
            )

        else:
            self.channel_log(
                f"⚠️ [FreeEcho.2 {room}] unknown command token: {token}",
                "warning",
            )

    def _override_position_with_consumed_ms(
        self,
        room: str,
        consumed_ms: Any,
        stream_offset_sec: float | None = None,
    ) -> None:
        """Hoehrposition vom Puck der Medien-Bibliothek melden (``lib/media_library.py``; keine an: nirgends).

        Der Puck trackt ``consumed_frames_since_current_stream_start`` —
        nicht absolut. Bei einem Resume (Stream wurde mit start_pos>0
        gestartet) muss der Server-seitig bekannte Offset addiert werden:
        ``track_pos = stream_offset_sec + consumed_ms/1000``.

        ``stream_offset_sec`` kommt aus dem aktiven FreeEcho2Stream
        (Snapshot vor Stream-Stop). None bei Wake nach Standby/idle —
        dann fallback auf reines consumed_ms (was bei nicht-laufenden
        Streams typisch 0 ist und keine sinnvolle Update-Quelle).

        Trifft den jüngsten unfertigen Eintrag der Bibliothek — das ist der
        zuletzt aktive Stream.
        """
        if consumed_ms is None:
            self.channel_log(
                f"💤 [FreeEcho.2 {room}] wake without consumed_ms "
                f"(no active stream — likely from standby), "
                f"position not updated",
            )
            return
        try:
            ms = int(consumed_ms)
        except (TypeError, ValueError):
            self.channel_log(
                f"⚠️ [FreeEcho.2 {room}] consumed_ms invalid: {consumed_ms!r}",
                "warning",
            )
            return
        if ms < 0:
            return

        # Ohne aktiven Stream beim Snapshot ist consumed_ms (= seit
        # letztem audio_start) NICHT in eine absolute Track-Position
        # konvertierbar. Beispiel: Wake-Resume nach Pause — Puck schickt
        # noch den letzten consumed_ms vom alten Stream mit, aber wir
        # haben keinen Offset mehr. Die gespeicherte Position der Bibliothek
        # ist in diesem Fall authoritative — nicht ueberschreiben.
        if stream_offset_sec is None:
            self.channel_log(
                f"💤 [FreeEcho.2 {room}] consumed_ms={ms} ignored "
                f"(no active stream — saved position remains authoritative)"
            )
            return

        library = media_library()
        if library is None:
            return  # keine Bibliothek an — niemand hebt die Position auf
        offset = float(stream_offset_sec)
        pos_sec = offset + ms / 1000.0
        key = library.set_last_position(pos_sec)
        if key is None:
            return  # nichts zu überschreiben — kein unfinished item
        offset_info = (
            f" (offset {format_number(offset, 1)} s + "
            f"consumed {format_number(ms / 1000.0, 1)} s)"
            if offset > 0 else ""
        )
        self.channel_log(
            f"💾 [FreeEcho.2 {room}] saved position "
            f"{self._fmt_consumed(int(pos_sec * 1000))}{offset_info} "
            f"→ {key}"
        )

    def _cancel_pipeline_for_room(self, room: str) -> bool:
        """SSOT: cancele eine laufende LLM/TTS-Pipeline für die Session
        dieses FreeEcho.2. Idempotent — gibt False zurück wenn keine Route
        registriert ist oder keine Pipeline läuft.
        """
        from ....lib.pipeline_registry import cancel_pipeline
        from ....lib.routing_table import routing_table

        route = routing_table.get_route("freeecho2", room)
        if route is None:
            return False
        return bool(cancel_pipeline(route.session_id))

    async def _cancel_pipeline_and_stop_stream(self, token: str, room: str) -> None:
        """SSOT für ``_stop`` / ``_pause`` / ``_standby``: laufende Pipeline
        canceln (LLM-Stream, Tool-Calls, TTS-Generation, Chunk-Loop) und
        aktiven mpv-Stream auf diesem FreeEcho.2 stoppen.

        ``token`` dient nur dem Logging — die Reaktion ist identisch.
        """
        # Erst direkt die _handle_audio-Task canceln. Das deckt die Phase
        # vor process_inbound ab (STT, TTS-Engine-Setup), in der
        # cancel_pipeline_for_room nichts findet, weil noch keine Pipeline
        # registriert ist (register_pipeline). CancelledError propagiert durch alle await's
        # bis ins finally-Cleanup von _handle_audio.
        task = _pipeline_tasks.get(room)
        task_cancelled = False
        if task is not None and not task.done():
            task.cancel()
            task_cancelled = True
        cancelled = self._cancel_pipeline_for_room(room) or task_cancelled

        stopped = await audio_channel.AUDIO_CHANNEL.stop(f"{TARGET_PREFIX}{room}")

        # Aufbereitete Status-Zusammenfassung — was wurde tatsaechlich
        # ausgeloest. Beide false = nothing was running (idempotent stop).
        parts = []
        if cancelled:
            parts.append("pipeline cancelled")
        if stopped:
            parts.append("stream stopped")
        status = ", ".join(parts) if parts else "nothing to do (idle)"
        self.channel_log(
            f"✓ [FreeEcho.2 {room}] {token} done: {status}"
        )

    async def _smart_resume_on_freeecho2(self, room: str) -> None:
        """_resume-Handler: das letzte unfertige Audio auf diesem FreeEcho.2 fortsetzen.

        Über die Medien-Bibliothek, die der Kern anbietet (``lib/media_library.py``): Ist keine an (der Player
        abgeschaltet oder nicht da), passiert nichts — aus heißt aus. Kein-State (Server-Restart) freundlich: die
        Bibliothek hält die Positionen in ihrer Datei, nicht im Live-Zustand der Senke. Ist nichts unfertig, wird
        das nur geloggt — der User hört nichts, aber das ist erwartet.
        """
        library = media_library()
        if library is None:
            self.channel_log(f"💤 [FreeEcho.2 {room}] _resume: no media library switched on — nothing to resume")
            return

        # Synthetischer PluginContext für die Senke — kein State,
        # weil das nicht aus einem Browser-Tab kommt.
        from ....lib.plugin_base import PluginContext
        from ._shared import channel_language
        ctx = PluginContext(
            agent_id="aifred", lang=channel_language(),
            session_id="", source="freeecho2",
            metadata={"room": room},
        )
        result = await library.resume_last(f"{TARGET_PREFIX}{room}", ctx, RESUME_PRE_ROLL_SEC)
        if result.success:
            self.channel_log(
                f"▶️ [FreeEcho.2 {room}] _resume: started {result.state_key} "
                f"@ {format_number(result.started_pos_sec, 1)} s "
                f"(pre-roll {format_number(result.pre_roll_applied_sec, 1)} s)"
            )
        elif result.nothing_unfinished:
            self.channel_log(f"💤 [FreeEcho.2 {room}] _resume: no unfinished audio in state")
        else:
            self.channel_log(
                f"⚠️ [FreeEcho.2 {room}] _resume failed: {result.error}",
                "warning",
            )
