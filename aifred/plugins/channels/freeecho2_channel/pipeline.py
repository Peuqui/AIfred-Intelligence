"""Reaktive Audio-Pipeline des FreeEcho.2-Channels (STT → LLM → TTS).

``_handle_audio`` nimmt das rohe PCM vom Puck entgegen, transkribiert es
(Whisper) und schickt die Frage durch ``process_inbound``. Der Heartbeat
läuft als Begleit-Task, damit der Puck während langer Inferenz nicht
aussteigt. Den TTS-Container hält der TTS-Dienst, solange er liest.
"""

from __future__ import annotations

import asyncio
import functools
import io
import json
import tempfile
import time
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ....lib.formatting import format_number
from ....lib.logging_utils import log_exception
from ....lib.plugin_base import load_plugin_i18n, plugin_text
from ._shared import (
    PLUGIN_DIR,
    _known_rooms,
    _pending_wake,
    channel_language,
    device_metadata,
    intercom_playback_mode,
    intercom_room_similarity,
    probe_room,
)
from .intercom import (
    INTERCOM_AGENT,
    INTERCOM_CHANNEL,
    INTERCOM_ROUTE_KEY,
    Address,
    Target,
    intercom_sender,
    keep_recording,
    open_intercom_session,
    other_rooms,
    parse_address,
    play_in_other_rooms,
    play_in_rooms,
    recipients_for,
    record_intercom_message,
    remember_callers,
    speak_in_rooms,
    trim_to_speech,
)
from .tts_reply import TtsReplyMixin
from .voice_routes import forward_voice, load_voice_routes, voice_route
from .ws_bridge import WsBridgeMixin

if TYPE_CHECKING:
    from aiohttp.web import WebSocketResponse

    from ....lib.audio_processing import Transcription
    from ....lib.routing_table import VoiceRoute


class AudioPipelineMixin(WsBridgeMixin, TtsReplyMixin):
    """Verarbeitung eingehender Audio-Frames (Binary) vom Puck."""

    async def _handle_audio(self, ws: WebSocketResponse, audio_data: bytes, room: str) -> None:
        """Handle binary audio from FreeEcho.2 device.

        Audio is raw PCM: 16kHz, mono, int16 (little-endian).
        """
        import time as _fe2_time

        from ....lib.envelope import InboundMessage
        from ....lib.message_processor import process_inbound
        _fe2_t0 = _fe2_time.monotonic()

        num_samples = len(audio_data) // 2
        duration = num_samples / 16000.0
        audio_kb = len(audio_data) / 1024
        self.channel_log(
            f"📨 [FreeEcho.2 {room}] audio received: "
            f"{format_number(duration, 1)} s, "
            f"{format_number(audio_kb, 0)} KB ({num_samples} samples)"
        )

        # Resolve wake-word hint from the preceding "wake" event. Command
        # tokens ("_"-prefix, e.g. "_stop") never reach this point — they are
        # fully handled (and popped) in commands._handle_command_token before
        # any audio frame arrives.
        pending_wake = _pending_wake.pop(room, None)
        wake_agent = pending_wake.agent if pending_wake else None
        wake_phrase = pending_wake.phrase if pending_wake else None

        # Convert raw PCM to WAV for STT
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(audio_data)
        wav_bytes = wav_buffer.getvalue()

        import secrets as _secrets

        from ....lib.debug_bus import debug, drop_pending, session_scope
        from ....lib.message_processor import (
            hub_notification_scope,
            open_routed_session,
        )
        from ....lib.routing_table import channel_route_key, routing_table

        # Heartbeat task — sends heartbeat every 5s while processing. The device
        # counts every silent ws_recv_timeout (200 ms) as a miss and gives up
        # after heartbeat_misses_max (75) * 200 ms = 15 s without ANY frame. STT
        # plus a cold model load can exceed that, so this lifeline must tick the
        # whole time. A send error is logged (not swallowed) so a broken socket
        # surfaces instead of the device silently timing out.
        heartbeat_running = True

        async def _heartbeat():
            while heartbeat_running:
                try:
                    await ws.send_str(json.dumps({"type": "heartbeat"}))
                except OSError as exc:  # the socket is gone: the heartbeat ends
                    self.channel_log(
                        f"[FreeEcho.2 {room}] heartbeat send failed: "
                        f"{type(exc).__name__}: {exc}", "warning",
                    )
                    break
                await asyncio.sleep(5)

        heartbeat_task: asyncio.Task | None = None
        wav_path: str | None = None

        try:
            # Write the temp WAV INSIDE the try so the finally always unlinks it.
            # (Resolving the session below can raise; creating the file earlier would
            # leak it on that path.)
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/tmp") as f:
                f.write(wav_bytes)
                wav_path = f.name
            self.channel_log(f"[FreeEcho.2 {room}] WAV prepared ({_fe2_time.monotonic()-_fe2_t0:.2f}s)")

            # Sprach-Weiche: dieses Wake-Wort gehört einem externen Dienst (z. B. Agent-Orc), nicht AIfreds
            # LLM-Pipeline. Die Aufnahme gehört dann in die Sitzung der Weiche in diesem Raum, nicht in die
            # des Raums: AIfreds eigenes Gespräch bleibt ohne den Dialog mit dem Dienst.
            voice_routes = load_voice_routes()
            route = voice_route(wake_agent, voice_routes) if wake_agent in voice_routes else None

            # The session id is fixed IMMEDIATELY so all debug messages (STT, TTS loading, model
            # switching) reach the browser UI via session_scope. The chat itself exists only when the
            # recording has text (see ``session_opened`` below): a recording without text must
            # not leave an empty chat behind.
            # Die Durchsagen aller Räume sind ein einziger Chat, nicht der des Raums.
            is_intercom = wake_agent == INTERCOM_AGENT
            existing = (
                routing_table.get_route(INTERCOM_CHANNEL, INTERCOM_ROUTE_KEY) if is_intercom
                else routing_table.get_route("freeecho2", channel_route_key(room, route))
            )
            session_id = existing.session_id if existing else _secrets.token_hex(16)
            session_opened = existing is not None

            # session_scope routes debug() messages to this session's UI.
            # hub_notification_scope owns the toast lifecycle: writes "received"
            # on entry, "error" on any exception leaving the block, "empty" when
            # STT recognized nothing and "done" on any other clean return — covers
            # the voice route and any failure in the TTS-setup phase. We hand off
            # to process_inbound's own scope via .delegate() before calling it
            # (otherwise we'd write a brief "done" between our scope ending and
            # process_inbound's scope opening).
            with session_scope(session_id), hub_notification_scope(
                session_id, f"FreeEcho.2 {room}", "FreeEcho.2", room,
            ) as hub:
                # Ends the scope without a chat (empty recording, error during the STT): the lines
                # collected so far must not be flushed at the scope's end, that write would create the
                # session (they are in the log anyway, ``debug`` writes it).
                try:
                    debug(f"📨 FreeEcho.2: Audio from {room} ({duration:.1f}s)")
                    debug("🎤 STT running...")

                    # Start the heartbeat BEFORE STT so the device's lifeline ticks
                    # from the moment we own the audio — covers a cold Whisper run
                    # AND the cold model load that follows. Send one "processing"
                    # frame first so the device immediately knows the server works.
                    await ws.send_str(json.dumps({"type": "processing"}))
                    heartbeat_task = asyncio.create_task(_heartbeat())

                    # Run STT
                    transcription = await self._run_stt(wav_path, speech_span=is_intercom)
                    text = transcription.text
                    if not text:
                        self.channel_log(f"[FreeEcho.2 {room}] STT returned empty text", "warning")
                        debug("❌ STT: no text recognized")
                        hub.empty()  # toast "arrived, nothing recognized" instead of "reply sent"
                        await self.send_done(room, reason="stt_empty")
                        return

                    self.channel_log(f"[FreeEcho.2 {room}] STT ({_fe2_time.monotonic()-_fe2_t0:.1f}s): {text}")

                    # Text recognized: now the recording belongs in a chat, be it AIfred's answer or the
                    # exchange a voice route documents (``record_routed_voice_turn`` finds this session by
                    # its route). Created and routed here, still inside the session_scope, so the scope's
                    # end flushes the STT lines into it.
                    if not session_opened:
                        if is_intercom:
                            open_intercom_session(session_id)
                        else:
                            open_routed_session("freeecho2", room, session_id, voice_route=route)
                        session_opened = True

                    if is_intercom:
                        await self._route_intercom(room, session_id, transcription, wav_path)
                        return

                    if route is not None:
                        await self._route_voice(
                            room, route, voice_routes[route.name], text, wav_path, wake_phrase,
                        )
                        return

                    hub.update("processing")

                    self.channel_log(f"[FreeEcho.2 {room}] → process_inbound ({_fe2_time.monotonic()-_fe2_t0:.1f}s)")
                    # Hand off the notification lifecycle to process_inbound's own
                    # hub_notification_scope — its received → processing → done is
                    # the user-visible progress now. Without delegate() our scope
                    # would briefly write "done" between leaving this block and
                    # process_inbound's scope opening, causing a toast flicker.
                    hub.delegate()
                finally:
                    if not session_opened:
                        drop_pending(session_id)

            # Create inbound message and process through AIfred engine
            # (process_inbound creates its own session_scope)
            # wake_agent was resolved at the top of this handler.
            inbound = InboundMessage(
                channel="freeecho2",
                channel_id=room,
                sender=room,
                text=text,
                timestamp=datetime.now(UTC),
                metadata={
                    "wav_path": wav_path,
                    "room": room,
                    "wake_agent": wake_agent,
                    **device_metadata(),
                },
            )

            # KEIN _devices[room] = ws hier: der Register-Frame ist die SSOT
            # für den Device-Slot (connection.py). Ein Re-Install mitten in
            # der Pipeline würde nach einem Room-Takeover den ALTEN Socket
            # re-installieren und der neue Verbindung den Slot klauen.

            # process_inbound calls send_reply automatically (via auto_reply); its turn saves the
            # question first thing, so the browser shows it before the model answers.
            # A refusal of the calibration gate arrives through send_reply as well (tts_reply: the local tone).
            await process_inbound(inbound)

            total_time = _fe2_time.monotonic() - _fe2_t0
            self.channel_log(f"[FreeEcho.2 {room}] ← Pipeline complete ({total_time:.1f}s)")

            # Signal client: all done, go back to IDLE
            await self.send_done(room)

        except Exception as e:  # noqa: BLE001 — boundary of one turn: the puck gets done(error) and goes idle
            log_exception(f"FreeEcho.2 {room}: pipeline error", e)
            self.channel_log(f"[FreeEcho.2 {room}] Pipeline error: {e}", "error")
            await self.send_done(room, reason="error")  # _send_frame reports its own failure
        finally:
            # Stop the heartbeat — single source of truth for ALL exit paths
            # (empty-STT early return, clean finish, exception). Setting the
            # flag stops the loop; cancel() ends the pending asyncio.sleep(5).
            heartbeat_running = False
            if heartbeat_task is not None and not heartbeat_task.done():
                heartbeat_task.cancel()
            if wav_path:
                Path(wav_path).unlink(missing_ok=True)

    async def _route_intercom(
        self, room: str, session_id: str, transcription: Transcription, wav_path: str,
    ) -> None:
        """Eine Durchsage: ihr Ziel steht am Anfang des erkannten Textes, die Aufnahme läuft dort als Ansage. Der
        Absender hört eine kurze Rückmeldung (auch wenn nichts gesendet wurde) und die Runde am Puck schließt mit
        ``done``; KEIN Sprachmodell, die Durchsage steht in keinem Modellverlauf. Ein Fehler (Umwandlung der
        Aufnahme) endet wie jeder andere der Pipeline: laut im Log, ``done`` mit ``error``. Gesendet wird die auf
        die Sprache zugeschnittene Aufnahme (ohne das „Ping“ des Pucks und die Stille an den Rändern), sie steht
        auch am Eintrag im Chat „Durchsagen“; im Modus ``voice`` liest die Stimme „Ansagen“ den Text, und der
        Eintrag trägt diese gesprochene Fassung."""
        text = transcription.text
        label = f"FreeEcho.2 {room}"
        language = channel_language()
        now = time.monotonic()
        other = other_rooms(_known_rooms)     # doors and the like: reached by their name, never by "alle"
        address = parse_address(
            text, [*sorted(_known_rooms - {room}), *other], language, intercom_room_similarity(),
        )
        candidates = recipients_for(address, room, now) if address.target is not None else []
        recipients = [
            candidate for candidate, reachable in zip(
                candidates,
                await asyncio.gather(*(self._reachable(candidate, other) for candidate in candidates)),
                strict=True,
            ) if reachable
        ]
        unreachable = [candidate for candidate in candidates if candidate not in recipients]
        if recipients:
            if transcription.speech is None:
                raise RuntimeError(f"[{label}] the service named no speech span for the recognized text {text!r}")
            trim_to_speech(wav_path, transcription.speech, label)
            target_label = (
                plugin_text(PLUGIN_DIR, "intercom_word_all", language) if address.target is Target.ALL else ", ".join(recipients)
            )
            if intercom_playback_mode() == "voice":
                # The entry first: what the target room speaks is kept on it when the reading is over (as with
                # announce_into_rooms; recorded after, a short text could be spoken before its entry existed). A room
                # the text does not reach is named in the feedback; reached by none, the entry keeps no audio.
                bubble = record_intercom_message(session_id, room, target_label, address.message, intercom_sender().voice)
                reached = await speak_in_rooms(recipients, room, address.message, language, bubble, other)
                if not reached:
                    self.channel_log(
                        f"[FreeEcho.2 {room}] intercom entry {bubble.timestamp} keeps no audio: no room was reached",
                        "warning",
                    )
            else:
                pucks = [candidate for candidate in recipients if candidate not in other]
                if pucks:
                    await play_in_rooms(pucks, wav_path, label)
                outside = await play_in_other_rooms(
                    [candidate for candidate in recipients if candidate in other], other, wav_path, label,
                    reply_to=(self.name, room),
                )
                reached = [candidate for candidate in recipients if candidate in pucks or candidate in outside]
                if reached:     # a recording that played nowhere is no message (mode voice needs its entry before the sending)
                    await keep_recording(
                        record_intercom_message(session_id, room, target_label, address.message, None), wav_path, label,
                    )
            # Sent counts only where it was delivered.
            unreachable += [candidate for candidate in recipients if candidate not in reached]
            recipients = reached
        if unreachable:
            self.channel_log(f"[FreeEcho.2 {room}] intercom: not reachable: {', '.join(unreachable)}", "warning")
        if not recipients:
            feedback_key, reason = self._intercom_refusal(address, unreachable)
            feedback = plugin_text(PLUGIN_DIR, feedback_key, language, heard=address.heard, rooms=", ".join(unreachable))
            self.channel_log(f"[FreeEcho.2 {room}] intercom not sent ({reason}): {text!r}", "warning")
        else:
            remember_callers(room, [candidate for candidate in recipients if candidate not in other], now)
            if address.target is not Target.ALL:
                feedback = plugin_text(PLUGIN_DIR, "intercom_sent_to", language, room=target_label)
            elif unreachable:
                feedback = plugin_text(PLUGIN_DIR, "intercom_sent_to_all_except", language, rooms=", ".join(unreachable))
            else:
                feedback = plugin_text(PLUGIN_DIR, "intercom_sent_to_all", language)
            reason = "intercom_sent"
            self.channel_log(f"[FreeEcho.2 {room}] intercom → {', '.join(recipients)}")
        from ....lib.message_processor import announce_to_channel

        if not await announce_to_channel("freeecho2", room, feedback, sender=intercom_sender(), session_id=None):
            self.channel_log(f"[FreeEcho.2 {room}] intercom feedback not spoken: {feedback!r}", "warning")
        await self.send_done(room, reason=reason)

    @staticmethod
    async def _reachable(candidate: str, other: dict[str, str]) -> bool:
        """Ob die Durchsage dort ankommen kann: der Puck antwortet auf die Probe; ein Raum eines anderen Kanals hat keinen
        Puck und keine Probe (``other_rooms``), ihn nennt der Kern nur, solange sein Kanal an ist und ihn hat."""
        return candidate in other or await probe_room(candidate)

    @staticmethod
    def _intercom_refusal(address: Address, unreachable: list[str]) -> tuple[str, str]:
        """Warum nichts gesendet wurde: der i18n-Schlüssel der gesprochenen Rückmeldung und der Grund für ``done``."""
        if unreachable:
            return "intercom_unreachable", "intercom_unreachable"
        if address.target is None or address.target is Target.ROOM:
            return "intercom_room_not_found", "intercom_room_not_found"
        if address.target is Target.REPLY:
            return "intercom_nothing_to_answer", "intercom_nothing_to_answer"
        return "intercom_no_other_room", "intercom_no_other_room"

    async def _route_voice(
        self, room: str, route: VoiceRoute, target: dict, text: str, wav_path: str, wake_phrase: str | None,
    ) -> None:
        """Die erkannte Äußerung samt Aufnahme an die Route schicken, den Austausch in die Session
        schreiben (Chat- UND LLM-History) und die Runde am Puck schließen. Bei Fehler laut
        loggen und mit ``route_failed`` schließen — KEIN Rückfall in die LLM-Pipeline (sie
        würde eine Frage beantworten, die für jemand anderen gedacht war). Auch ein Wake-Frame
        ohne Wake-Phrase ist so ein Fehler: das Ziel nennt die Phrase in seinen Ansagen und
        hat sonst keine Quelle dafür."""
        from ....lib.message_processor import record_routed_voice_turn

        try:
            if not wake_phrase:
                raise ValueError("the wake frame carried no phrase (puck firmware too old?)")
            outcome = await forward_voice(route.name, target, room, text, wav_path, wake_phrase)
        except Exception as exc:  # noqa: BLE001 — jeder Fehler endet im Log + route_failed
            self.channel_log(
                f"[FreeEcho.2 {room}] voice route '{route.name}' failed: {exc!r}", "error",
            )
            # Ein Fehler ohne Text (ReadTimeout) soll nicht als „Typ: “ enden.
            reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            failed = plugin_text(PLUGIN_DIR, "voice_route_outcome_failed", channel_language(), reason=reason)
            metadata = device_metadata()
            # The session file is read and written whole: in a thread, not on the event loop.
            await asyncio.to_thread(lambda: record_routed_voice_turn(
                "freeecho2", room, sender=room, text=text, route=route, outcome=failed, metadata=metadata,
            ))
            await self.send_done(room, reason="route_failed")
            return
        self.channel_log(f"[FreeEcho.2 {room}] voice routed to '{route.name}': {outcome}")
        routed, metadata = self._routed_outcome_text(room, outcome), device_metadata()
        await asyncio.to_thread(lambda: record_routed_voice_turn(
            "freeecho2", room, sender=room, text=text, route=route, outcome=routed, metadata=metadata,
        ))
        await self.send_done(room, reason=f"routed_to_{route.name}")

    def _routed_outcome_text(self, room: str, outcome: dict[str, Any]) -> str:
        """Die Antwort des Ziels (``action``, ``agent``) als Satz in der Sprache des Kanals. Eine Aktion
        ohne Text (das Ziel kennt eine neue) wird laut gemeldet und im Rohzustand gezeigt, damit die
        Dokumentation nichts verschluckt: kein stiller Standardtext, der das Ziel falsch wiedergäbe."""
        action = outcome.get("action")
        key = f"voice_route_outcome_{action}"
        if key in load_plugin_i18n(PLUGIN_DIR):
            return plugin_text(PLUGIN_DIR, key, channel_language(), agent=outcome.get("agent"))
        self.channel_log(
            f"[FreeEcho.2 {room}] voice route answered with an unknown action {action!r}: {outcome}", "warning",
        )
        return f"{action} ({outcome.get('agent')})"

    async def _run_stt(self, wav_path: str, speech_span: bool) -> Transcription:
        """Run Speech-to-Text via Whisper Docker service. ``speech_span``: also where the speech
        lies in the recording (``Transcription.speech``), needed to trim an intercom recording.

        Device routing (GPU-first, CPU fallback) is the shared SSOT in
        transcribe_audio_auto — wake-word clips are tiny, so the big-file
        re-raise cannot practically trigger here."""
        from ....lib.audio_processing import transcribe_audio_auto

        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, functools.partial(
            transcribe_audio_auto, wav_path, channel_language(), log_result=False, speech_span=speech_span,
        ))
