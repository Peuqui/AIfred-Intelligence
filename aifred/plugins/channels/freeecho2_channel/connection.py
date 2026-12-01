"""Verbindungs-/Registrierungs-Handling des FreeEcho.2-Channels.

WebSocket-Server (aiohttp) inkl. TLS-Setup, Register-Frame mit A6-Token-
Auth, Room-Slot-Takeover und dem kompletten per-Connection-Lifecycle
(Frame-Dispatch an Commands-/Pipeline-Mixin, Cleanup beim Disconnect).
"""

from __future__ import annotations

import asyncio
import hmac
import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import TYPE_CHECKING

from ....lib.logging_utils import log_exception
from . import alert_queue
from ._shared import (
    _DEFAULT_PATH,
    _DEFAULT_PORT,
    _REJECT_LOG_INTERVAL_SEC,
    DeviceConnection,
    _device_connections,
    _devices,
    _known_rooms,
    _pending_wake,
    _pipeline_tasks,
    _reject_log_last,
    _required_auth_token,
    firmware_of,
    signal_pong,
)
from .commands import CommandsMixin
from .config import FREEECHO2_QUIET_PING_S, FREEECHO2_SILENT_DISCONNECT_S
from .pipeline import AudioPipelineMixin

# WebSocket close codes of a refused register frame (application range 4000–4999, after the HTTP status they mirror).
_CLOSE_UNAUTHORIZED = 4401        # token missing or wrong
_CLOSE_FIRMWARE_TOO_OLD = 4426    # no firmware version: the puck needs an update (HTTP 426 Upgrade Required)

if TYPE_CHECKING:
    from aiohttp import WSMessage
    from aiohttp.web import Request, WebSocketResponse


async def _frames(ws: WebSocketResponse) -> AsyncIterator[WSMessage]:
    """The frames of one puck until it closes. After FREEECHO2_QUIET_PING_S without a frame the server pings it: the
    puck pings by itself only while idle, but answers a ping in every state at once (also while it waits for an
    answer that takes minutes). Nothing at all for FREEECHO2_SILENT_DISCONNECT_S: TimeoutError, the connection is
    dead (power gone, socket half open)."""
    from aiohttp import WSMsgType

    loop = asyncio.get_running_loop()
    last_frame = loop.time()
    while True:
        try:
            msg = await ws.receive(timeout=FREEECHO2_QUIET_PING_S)
        except TimeoutError:
            if loop.time() - last_frame >= FREEECHO2_SILENT_DISCONNECT_S:
                raise
            await ws.ping()
            continue
        last_frame = loop.time()
        if msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED):
            return
        yield msg


class ConnectionMixin(CommandsMixin, AudioPipelineMixin):
    """WebSocket-Server-Loop + per-Connection-Handling."""

    # ── Listener (WebSocket server) ───────────────────────────

    async def listener_loop(self) -> None:
        """Run WebSocket server for FreeEcho.2 devices."""
        import ssl

        from ....lib.credential_broker import broker

        port = int(broker.get("freeecho2", "port") or str(_DEFAULT_PORT))
        cert_file = broker.get("freeecho2", "ssl_cert") or ""
        key_file = broker.get("freeecho2", "ssl_key") or ""

        try:
            from aiohttp import web
        except ImportError:
            self.channel_log("aiohttp not installed, FreeEcho.2 disabled", "error")
            return

        app = web.Application()
        app.router.add_get(_DEFAULT_PATH, self._handle_ws)

        runner = web.AppRunner(app)
        await runner.setup()

        # TLS setup
        ssl_ctx = None
        if cert_file and key_file:
            ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ssl_ctx.load_cert_chain(cert_file, key_file)
            self.channel_log(f"TLS enabled (cert: {cert_file})")

        site = web.TCPSite(runner, "0.0.0.0", port, ssl_context=ssl_ctx)
        await site.start()
        # Diesen Loop für den proaktiven Alarm-Pfad festhalten: enqueue_alert
        # marshallt Queue/Worker/Pump hierher, damit ws.send_bytes immer aus
        # dem Loop läuft, dem der WebSocket gehört (kein Cross-Loop-Abbruch).
        alert_queue._ws_loop = asyncio.get_running_loop()
        proto = "wss" if ssl_ctx else "ws"
        self.channel_log(f"WebSocket server listening on {proto}://0.0.0.0:{port}{_DEFAULT_PATH}")
        if not _required_auth_token():
            # A6: without an enforced token every reachable host can register
            # as a device and drive the voice pipeline + COMMUNICATE tools.
            self.channel_log(
                "register auth is OFF (no token set, or auth_required=false) "
                "— accepting UNAUTHENTICATED registrations (A6). Set the auth "
                "token in the FreeEcho.2 channel settings and the Puck web UI.",
                "warning",
            )

        try:
            # Keep running until cancelled
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            self.channel_log("Shutting down WebSocket server")
            # Close every active client connection with a proper Close
            # frame.  Without this the FreeEcho.2 keeps the TCP socket half-
            # open (aiohttp's cleanup() does not notify websocket peers
            # by itself) and only notices the disconnect on its next
            # send attempt — which can be minutes later.
            for room, ws in list(_devices.items()):
                try:
                    await ws.close(code=1001, message=b"server shutting down")
                except TimeoutError as e:  # aiohttp's close swallows every other error itself
                    self.channel_log(
                        f"Error closing WebSocket for {room}: {e}", "warning",
                    )
            _devices.clear()
            _device_connections.clear()
            # Cancel all long-lived per-room alert workers so they don't
            # survive the server (each is a `while True` on queue.get()).
            for worker in alert_queue._alert_workers.values():
                if not worker.done():
                    worker.cancel()
            alert_queue._alert_workers.clear()
            alert_queue._alert_queues.clear()
            alert_queue._playback_done.clear()
            # Loop-Referenz zurücksetzen: Nach einem Worker-Respawn würde
            # run_on_ws_loop sonst run_coroutine_threadsafe auf den TOTEN
            # Loop schedulen (Coroutine hängt für immer). None → direktes
            # await beim Aufrufer, bis start() wieder läuft.
            alert_queue._ws_loop = None
        finally:
            await runner.cleanup()

    def _log_rejected_register(self, request: Request, reason: str) -> None:
        """Log a refused register frame, at most once per remote and ``_REJECT_LOG_INTERVAL_SEC``: a refused puck
        reconnects in a loop, and a log line per attempt would flood the debug log (itself a DoS vector)."""
        remote = str(request.remote)
        now = asyncio.get_running_loop().time()
        if now - _reject_log_last.get(remote, 0.0) < _REJECT_LOG_INTERVAL_SEC:
            return
        _reject_log_last[remote] = now
        # Unbegrenztes Wachstum verhindern (ein Eintrag pro Remote-IP, nie gepruned): bei >64 Einträgen die ältesten
        # kippen.
        if len(_reject_log_last) > 64:
            for stale in sorted(_reject_log_last, key=_reject_log_last.get)[:32]:  # type: ignore[arg-type]
                del _reject_log_last[stale]
        self.channel_log(
            f"FreeEcho.2 register from {remote} rejected: {reason} "
            f"(further rejects from this host suppressed for {int(_REJECT_LOG_INTERVAL_SEC)}s)",
            "warning",
        )

    async def _handle_ws(self, request: Request) -> WebSocketResponse:
        """Handle a single FreeEcho.2 WebSocket connection."""
        from aiohttp import WSMsgType, web

        # autoping=False: PING/PONG kommen im Lese-Loop an (PONG löst die Erreichbarkeitsprobe, ``probe_room``);
        # wann eine Verbindung tot ist, entscheidet _frames.
        ws = web.WebSocketResponse(autoping=False)
        await ws.prepare(request)

        # Kein Frame-Processing vor dem Register-Frame: Der Puck registriert
        # als Erstes nach dem Connect. Vorher liefen Text-/Audio-Frames unter
        # dem GETEILTEN Platzhalter room="unknown" — zwei unregistrierte
        # Verbindungen kollidierten auf demselben Pipeline-/Device-Slot
        # (Pipeline-Supersession, TTS-Fehlrouting). Jetzt: bis zum Register
        # werden Frames verworfen (geloggt).
        room: str | None = None
        # Letzte VON DIESER Verbindung gestartete Pipeline-Task — der finally
        # cancelt nur die eigene Task, nie den Dict-Eintrag: nach einem
        # Room-Takeover steht dort schon die Pipeline der NEUEN Verbindung.
        my_pipeline: asyncio.Task | None = None
        silent = False
        self.channel_log(f"FreeEcho.2 connection from {request.remote}")

        try:
            async for msg in _frames(ws):
                if msg.type == WSMsgType.TEXT:
                    # Register-Frame zuerst auswerten, damit room gesetzt ist.
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        data = None
                    if isinstance(data, dict) and data.get("type") == "register":
                        # A6: when an auth token is configured, the register
                        # frame must carry a matching "token" field — otherwise
                        # the connection is closed before it can claim a room
                        # slot or drive the STT→LLM→TTS pipeline. Constant-time
                        # compare; app close code 4401 (unauthorized).
                        expected_token = _required_auth_token()
                        if expected_token:
                            supplied = str(data.get("token") or "")
                            if not hmac.compare_digest(supplied, expected_token):
                                self._log_rejected_register(request, "invalid or missing auth token")
                                await ws.close(code=_CLOSE_UNAUTHORIZED, message=b"invalid token")
                                return ws
                        # The firmware version is required (Peuqui 01.12.2026, no legacy): a puck without it runs
                        # firmware from before the version stamp and has to be updated first.
                        try:
                            firmware = firmware_of(data)
                        except (ValueError, TypeError) as reason:
                            self._log_rejected_register(
                                request,
                                f"room {data.get('room')!r}: firmware too old, please update the puck ({reason})",
                            )
                            await ws.close(code=_CLOSE_FIRMWARE_TOO_OLD, message=b"firmware too old")
                            return ws
                        room = str(data.get("room") or "unknown")
                        existing = _devices.get(room)
                        if existing is not None and existing is not ws:
                            # Another connection already owns this room slot.
                            # Close the stale socket so it isn't silently
                            # starved of replies (TTS would otherwise route to
                            # the new socket). NOTE: without endpoint auth this
                            # cannot distinguish a reconnect from a hijack — see
                            # A6 in SECURITY_FINDINGS.md.
                            self.channel_log(
                                f"FreeEcho.2 room '{room}' slot taken over — closing previous socket",
                                "warning",
                            )
                            try:
                                await existing.close(code=1001, message=b"room slot taken over")
                            except TimeoutError:  # aiohttp's close swallows every other error itself
                                self.channel_log(
                                    f"FreeEcho.2 room '{room}': previous socket did not close in time",
                                    "warning",
                                )
                        _devices[room] = ws
                        _known_rooms.add(room)
                        _device_connections[room] = DeviceConnection(
                            str(request.remote), datetime.now().astimezone(), firmware,
                        )
                        self.channel_log(
                            f"FreeEcho.2 registered: room={room}, firmware {firmware.version} ({firmware.commit}, "
                            f"{firmware.date.isoformat()}){' modified' if firmware.modified else ''}"
                        )
                    if room is None:
                        self.channel_log(
                            f"FreeEcho.2 text frame before register from {request.remote} — dropped",
                            "warning",
                        )
                        continue
                    if isinstance(data, dict):
                        # Bereits geparster Frame — kein zweites json.loads
                        await self._handle_text(ws, data, room)

                elif msg.type == WSMsgType.BINARY:
                    if room is None:
                        self.channel_log(
                            f"FreeEcho.2 audio frame before register from {request.remote} — dropped",
                            "warning",
                        )
                        continue
                    bin_room: str = room
                    # Audio-Pipeline in eigene Task auslagern, sonst blockiert
                    # der lange STT/LLM/TTS-Lauf den async-for-Reader und
                    # ein nachfolgender "wake _stop"-Frame liegt im aiohttp-
                    # Queue bis die Pipeline schon durch ist (= Action-Button
                    # auf dem Puck wirkt nicht). Per-Room-Slot mit
                    # newest-wins-Supersession: falls noch eine alte Pipeline
                    # laeuft (sollte nicht, der Puck schickt sequenziell)
                    # wird die zuerst gecancelt.
                    previous = _pipeline_tasks.get(bin_room)
                    if previous is not None and not previous.done():
                        previous.cancel()
                    task = asyncio.create_task(
                        self._handle_audio(ws, msg.data, bin_room)
                    )
                    _pipeline_tasks[bin_room] = task
                    my_pipeline = task

                    def _cleanup_pipeline(t: asyncio.Task, r: str = bin_room) -> None:
                        if _pipeline_tasks.get(r) is t:
                            _pipeline_tasks.pop(r, None)

                    task.add_done_callback(_cleanup_pipeline)

                elif msg.type == WSMsgType.PING:
                    await ws.pong(msg.data)

                elif msg.type == WSMsgType.PONG:
                    if room is not None:
                        signal_pong(room)

                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break

        except TimeoutError:
            silent = True
            self.channel_log(
                f"FreeEcho.2 ({room}): no frame for {FREEECHO2_SILENT_DISCONNECT_S:.0f} s — connection dead", "warning",
            )
        except Exception as e:  # noqa: BLE001 — boundary of one device connection; the finally cleans up
            log_exception(f"FreeEcho.2 WebSocket error ({room})", e)
            self.channel_log(f"WebSocket error ({room}): {e}", "error")
        finally:
            if room is not None:
                # Laufende EIGENE Pipeline beim Disconnect canceln — sonst
                # spielt der Server noch TTS in einen toten Socket. Bewusst
                # my_pipeline statt _pipeline_tasks[room]: nach einem Takeover
                # gehört der Dict-Eintrag der neuen Verbindung, deren Query
                # ein alter Handler nicht killen darf.
                if my_pipeline is not None and not my_pipeline.done():
                    my_pipeline.cancel()
                # Only tear down this room's per-room state if THIS socket still
                # owns the slot (a takeover by a newer connection must not clobber it).
                if _devices.get(room) is ws:
                    del _devices[room]
                    _device_connections.pop(room, None)
                    # Cancel the long-lived alert worker (a `while True` blocked on
                    # queue.get() that is otherwise never stopped → one leaked task
                    # per room). It respawns on the next enqueue_alert if needed.
                    worker = alert_queue._alert_workers.pop(room, None)
                    if worker is not None and not worker.done():
                        worker.cancel()
                    alert_queue._alert_queues.pop(room, None)
                    alert_queue._playback_done.pop(room, None)
                    _pending_wake.pop(room, None)
            self.channel_log(
                f"FreeEcho.2 disconnected: room={room if room is not None else '(unregistered)'}"
            )
            if silent:
                # Erst nach dem Aufräumen: Das Close eines halb offenen Sockets wartet bis zu 10 s auf den Peer.
                try:
                    await ws.close()
                except TimeoutError:  # aiohttp's close swallows every other error itself
                    self.channel_log(f"FreeEcho.2 ({room}): dead socket did not close in time", "warning")

        return ws
