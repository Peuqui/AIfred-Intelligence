"""Message Processor — bridge between the Message Hub and AIfred's turns.

Handles the complete flow for inbound messages (channels, scheduled jobs, alerts):
1. The sender's rights, identity and session (via routing table)
2. The turn (``turn_service.run_turn``, the same one the chat runs), with the message wrapped
   as an external one
3. The replies back to the channel (auto-reply)
"""

import asyncio
import contextvars
import functools
import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from .agent_config import BASE_AGENT
from .config import MESSAGE_HUB_OWNER
from .envelope import Attachment, InboundMessage, OutboundMessage, ReplyPart
from .formatting import build_channel_chat_entry, build_user_chat_entry
from .logging_utils import log_exception, log_message
from .plugin_base import BaseChannel, SideChannel
from .read_mark import BubbleRef
from .routing_table import VoiceRoute, channel_route_key, routing_table
from .session_storage import create_empty_session, update_chat_data
from .tts_voices import Sender
from .turn_service import TurnOrigin, TurnReply, TurnRequest, run_turn
from .user_error import Missing

# Global notification file for Message Hub events (read by UI timer)
# The phases of a message of a channel (or a job) the open pages show as a hint: what came in from whom, that it is
# being answered, that it is done or failed; and that the session list has a new or changed session.
HUB_NOTIFICATION_KIND = "hub_notification"


def push_hub_notification(
    session_id: str, session_title: str, channel: str, sender: str,
    status: str = "received",
) -> None:
    """Show every open page the phase of a channel's message
    (``received`` | ``processing`` | ``done`` | ``error`` | ``empty``).

    Goes to the stream of every session a page follows, the newest replacing the older ones (one hint, not a
    history); a later phase replaces the earlier one on the page too. Safe from the hub's thread (session_events
    hands a publish over to the server's loop).
    """
    from . import session_events

    notification = {
        "session_id": session_id,
        "session_title": session_title,
        "channel": channel,
        "sender": sender,
        "status": status,
    }
    for followed in session_events.sessions_with_subscribers():
        session_events.publish(followed, HUB_NOTIFICATION_KIND, notification, replaces=frozenset({HUB_NOTIFICATION_KIND}))


# ============================================================
# Hub Notification Scope — SSoT for received → done/error lifecycle
# ============================================================

# Inheritance flag for nested hub_notification_scope.
# Set by HubNotifier.delegate() and consumed by the next scope's __enter__
# in the same async task. Async-safe via contextvars (ContextVar copies on
# task spawn, so concurrent pipelines never see each other's state).
_pending_inherit: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "_hub_scope_pending_inherit", default=False,
)


class HubNotifier:
    """Mid-pipeline status updater + final-state override.

    Yielded by :func:`hub_notification_scope`. Use:

    * ``notifier.update("processing")`` — write any intermediate phase
      (overwrites the prior toast via shared id).
    * ``notifier.fail()`` — mark the final exit as ``error`` instead of
      ``done``, without raising. For non-exception failures (e.g. engine
      returned no response). If an exception bubbles out of the ``with``
      block, the scope writes ``error`` automatically — calling
      ``.fail()`` first is harmless but unnecessary.
    * ``notifier.empty()`` — mark the final exit as ``empty`` instead of
      ``done``: something arrived (a recording), but nothing in it became
      a question, so nobody gets an answer and there may be no session.
    * ``notifier.delegate()`` — hand off the closing notification to a
      nested pipeline (e.g. ``process_inbound`` is called immediately
      after this scope exits). The current scope writes no final toast,
      and the next scope in the same task inherits the lifecycle: it
      skips its own ``received`` write so the toast keeps the current
      ``processing`` state. The inner scope still writes the final
      ``done``/``error`` on its own exit.
    """

    def __init__(self, write_fn):
        self._write = write_fn
        self.final_status = "done"
        self.delegated = False

    def update(self, status: str) -> None:
        self._write(status)

    def fail(self) -> None:
        self.final_status = "error"

    def empty(self) -> None:
        self.final_status = "empty"

    def delegate(self) -> None:
        self.delegated = True
        # Tell the next scope in this task to inherit (skip its "received").
        _pending_inherit.set(True)


@contextmanager
def hub_notification_scope(
    session_id: str, session_title: str, channel: str, sender: str,
) -> Iterator[HubNotifier]:
    """Single source of truth for an inbound message's notification lifecycle.

    On entry, writes ``received`` (unless inheriting from a delegated
    parent scope — see ``HubNotifier.delegate``). On normal exit, writes
    ``done`` (``error`` if the caller invoked ``notifier.fail()``, ``empty`` if
    it invoked ``notifier.empty()``).
    On an exception, writes ``error`` and re-raises. If the caller
    invoked ``notifier.delegate()``, the scope writes nothing on exit —
    the next scope in the same task takes over.
    """
    def _write(status: str) -> None:
        push_hub_notification(session_id, session_title, channel, sender, status=status)

    inherited = _pending_inherit.get()
    if inherited:
        _pending_inherit.set(False)  # consume the inheritance flag
    else:
        _write("received")

    notifier = HubNotifier(_write)
    raised = False
    try:
        yield notifier
    except BaseException:
        # BaseException covers asyncio.CancelledError (pipeline cancellation
        # via _stop wake-word, browser stop button), KeyboardInterrupt and
        # the normal Exception tree. Without this catch the toast would stay
        # on "processing" forever after a cancelled run.
        raised = True
        if not notifier.delegated:
            _write("error")
        raise
    finally:
        if not raised and not notifier.delegated:
            _write(notifier.final_status)


def _mapped_user_name(channel: str, channel_id: str, sender: str) -> str | None:
    """AIfred user name for an external identity (user_mapping.json), None if unmapped.

    Checks if the channel_id (a user id, an address)
    is mapped to a known AIfred user.
    """
    import json

    from .config import DATA_DIR

    mapping_path = DATA_DIR / "user_mapping.json"
    if not mapping_path.exists():
        return None

    try:
        mappings = json.loads(mapping_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    for user_name, channels in mappings.items():
        ids = channels.get(channel, [])
        if channel_id in ids or sender in ids:
            return str(user_name)

    return None


def resolve_user_name(channel: str, channel_id: str, sender: str) -> str:
    """Mapped AIfred user name, or the original sender name if no mapping exists."""
    return _mapped_user_name(channel, channel_id, sender) or sender


def message_from_user(channel: str, channel_id: str, sender: str) -> bool:
    """SSOT: is this inbound message the user speaking (bubble on the right)?

    Yes for a mapped identity, and for channels whose speaker is always the user
    (BaseChannel.speaker_is_user). Everyone else — peers, jobs, alerts — is
    shown on the left under their own name.
    """
    from .plugin_registry import get_channel
    plugin = get_channel(channel)
    if plugin is not None and plugin.speaker_is_user:
        return True
    return _mapped_user_name(channel, channel_id, sender) is not None


async def dispatch_inbound(message: InboundMessage, channel_label: str) -> None:
    """Standard-Dispatch für Channel-Listener: ``process_inbound`` plus
    einheitliches Ergebnis-Log (SSOT — existierte vorher als Kopie in
    mehreren Kanal-Plugins, in einem verkürzt, das den Ausgang verschluckte).
    """
    outbound = await process_inbound(message)
    if outbound:
        log_message(
            f"{channel_label}: processed — reply "
            f"{'sent' if outbound.metadata.get('sent') else 'ready'} "
            f"for {outbound.recipient}"
        )


async def process_inbound(message: InboundMessage) -> OutboundMessage | None:
    """Process an inbound message as a turn of its channel's session; the reply goes back through
    the channel when it answers automatically. None when no agent answered.

    Uses the Debug Bus (session_scope) so all debug() calls from any
    depth (tools, plugins) automatically go to the session.
    """
    # Kalibrier-Gate: Während einer GPU-Kalibrierung gehört das VRAM
    # exklusiv der Messung — eine Inferenz würde llama-swap neu starten
    # und die Messwerte verderben. Die Hub-Kanäle laufen in eigenen Event-Loops,
    # deshalb das prozessweite Flag (calibration_gate) statt eines Session-Zustands.
    # Höfliche Text-Absage statt stillem Verschlucken (der Rückgabewert
    # wird von den Aufrufern nur geloggt — gesendet wird hier). Ein Kanal, der
    # die Antwort sprechen würde, erkennt die Absage an ``calibration_gate`` und
    # gibt sein eigenes Zeichen statt einer Sprachausgabe: die würde genau die
    # GPU-Kollision auslösen, die das Gate verhindert.
    from .calibration_gate import is_calibration_active
    from .debug_bus import debug, session_scope
    from .i18n import t
    from .plugin_registry import get_channel
    from .session_storage import get_session_title
    if is_calibration_active():
        log_message(
            f"🛑 Inbound via {message.channel} rejected: calibration in progress"
        )
        gate_reply = OutboundMessage(
            channel=message.channel,
            channel_id=message.channel_id,
            recipient=message.sender,
            # In the UI language, like the channel's name in its messages (channel_display_label).
            text=t("calibration_channel_refusal"),
            # Marker für Kanäle mit eigenem Absage-Signal (ein lokaler Ton statt des Textes, siehe oben).
            # No session: the gate answers before any session is resolved.
            metadata={"calibration_gate": True, "session_id": None},
        )
        gate_plugin = get_channel(message.channel)
        if gate_plugin is not None:
            gate_reply.metadata.update(gate_plugin.build_reply_metadata(message))
            try:
                await gate_plugin.send_reply(gate_reply, message)
                gate_reply.metadata["sent"] = True
            except Exception as e:  # noqa: BLE001 — channel plugins fail in their own ways; the gate holds anyway, logged
                log_exception(f"⚠️ Calibration-gate reply via {message.channel} failed", e)
        return gate_reply

    # 0. Determine security tier for this channel
    from .security import resolve_tier_for_sender
    max_tier = resolve_tier_for_sender(message.channel, message.sender, message.metadata)

    # 1. Sanitize inbound text (strip HTML, zero-width chars, normalize)
    from .security import sanitize_inbound
    message.text = sanitize_inbound(message.text)

    # 1b. Resolve external identity to AIfred user name
    original_sender = message.sender
    from_user = message_from_user(message.channel, message.channel_id, message.sender)
    resolved_name = resolve_user_name(message.channel, message.channel_id, message.sender)
    if resolved_name != message.sender:
        log_message(f"User mapping: {message.sender} -> {resolved_name}")
        message.sender = resolved_name

    # 2. Find or create the session via the routing table: the turn's debug lines go to it.
    # A reply to one specific bot message goes to that message's session (e.g.
    # the scheduler job that announced it); everything else to the chat's.
    from .routing_table import REPLY_TO_MESSAGE_KEY
    reply_key = message.metadata.get(REPLY_TO_MESSAGE_KEY)
    reply_route = routing_table.get_route(message.channel, reply_key) if reply_key else None
    route = reply_route or routing_table.get_route(message.channel, message.channel_id)
    subject = message.metadata.get("subject", "?")

    if route:
        session_id = route.session_id
        log_message(f"Message Processor: existing session {session_id[:8]}")
    else:
        session_id = secrets.token_hex(16)
        open_routed_session(message.channel, message.channel_id, session_id)
        log_message(f"Message Processor: new session {session_id[:8]} for {message.sender}")

    plugin = get_channel(message.channel)
    channel_label = channel_display_label(message.channel)
    notification_title = get_session_title(session_id) or subject

    # hub_notification_scope writes "received" on entry and guarantees a final done/error on exit —
    # every return path, exceptions and cancellation included.
    with session_scope(session_id), hub_notification_scope(
        session_id, notification_title, channel_label, message.sender,
    ) as hub:
        debug(f"📨 {channel_label}: message from {message.sender}")
        if subject and subject != "?":
            debug(f"📧 Subject: {subject}")
        hub.update("processing")
        # The turn registers itself as the session's pipeline: a stop (a speaking channel's stop word, the
        # browser's button) cancels this task.
        outcome = await run_turn(TurnRequest(
            session_id, message.text, source=message.channel,
            origin=_turn_origin(message, plugin, channel_label, original_sender, from_user, max_tier),
        ))
        if outcome.agent is not None:
            message.target_agent = outcome.agent   # a speaking channel speaks with its voice
        if outcome.status != "done" or not any(reply.text.strip() for reply in outcome.replies):
            log_message(f"{channel_label}: no reply (turn {outcome.status})", "warning")
            hub.fail()  # scope writes "error" on exit
            return None

        reply_metadata = plugin.build_reply_metadata(message) if plugin else {}
        # silent_reply: a tool's result says it answered by acting (e.g. music started) — the channel skips its spoken
        # confirmation so the music starts without the butler talking over it.
        if any(reply.silent for reply in outcome.replies):
            reply_metadata["silent_reply"] = True
        # The session this reply belongs to: internal triggers (scheduler,
        # webhook) hand it to their delivery layer, channels that thread replies
        # register it so the next answer returns to this session.
        reply_metadata["session_id"] = session_id
        outbound = OutboundMessage(
            channel=message.channel,
            channel_id=message.channel_id,
            recipient=message.sender,
            text=outbound_text(outcome.replies),
            metadata=reply_metadata,
            parts=outbound_parts(outcome.replies, message.target_agent),
        )
        if plugin and _is_auto_reply_enabled(message.channel):
            await plugin.send_reply(outbound, message)
        else:
            debug("💬 Response ready (auto-reply off)")
    return outbound


def _turn_origin(
    message: InboundMessage, plugin: BaseChannel | None, channel_label: str, original_sender: str, from_user: bool,
    max_tier: int,
) -> TurnOrigin:
    """The turn's view of an inbound message: its bubble, what the model reads (wrapped in the
    external-message fence, which stays in the history for every later turn) and the sender's rights."""
    from .agent_config import get_agent_config
    from .debug_bus import debug
    from .security import resolve_trust_label, wrap_external_message

    if plugin:
        llm_context = plugin.build_context(message)
    else:
        from .prompt_loader import load_prompt

        sender_info = message.sender
        if original_sender != message.sender:
            sender_info = load_prompt("shared/channel_sender_via", sender=message.sender, original_sender=original_sender).strip()
        header = load_prompt("shared/channel_header", channel_label=channel_label, sender_info=sender_info).strip()
        llm_context = f"{header}\n\n{message.text}"
    # Trust label from the authenticated owner verdict (N5) — the raw sender string is forgeable
    # (a mail's From), the mapped name is derived from it.
    trust = resolve_trust_label(message.channel, original_sender, message.metadata)
    # A wake word or a job names the agent; one not configured leaves the choice to the turn.
    wake_agent = message.metadata.get("wake_agent")
    pinned = wake_agent if wake_agent and get_agent_config(wake_agent) else None
    if wake_agent and pinned is None:
        debug(f"⚠️ Wake-Agent '{wake_agent}' not configured — the message decides")
    return TurnOrigin(
        chat_entry=build_inbound_chat_entry(message, from_user),
        llm_text=wrap_external_message(llm_context, message.sender, message.channel, trust),
        max_tier=max_tier,
        trust=trust,
        metadata=dict(message.metadata or {}),
        pinned_agent=pinned,
        task=message.task,
        reads_intent=plugin.reads_intent if plugin else True,
        language=plugin.turn_language() if plugin else None,
    )


def outbound_text(replies: Sequence[TurnReply]) -> str:
    """What goes back to the channel: every reply of the turn in order, cleaned for outside. A reply
    names its speaker when another agent than AIfred answered, or when several spoke (a debate)."""
    from .agent_config import agent_display_name
    from .security import sanitize_outbound

    named = len(replies) > 1 or replies[0].agent != BASE_AGENT
    parts = []
    for reply in replies:
        text = sanitize_outbound(reply.text)
        if named and reply.agent != "system":   # a mode switch's confirmation speaks for nobody
            text = f"— {agent_display_name(reply.agent)} —\n\n{text}"
        parts.append(text)
    return "\n\n".join(parts)


def outbound_parts(replies: Sequence[TurnReply], voice: str) -> list[ReplyPart]:
    """Who says what, for a channel that speaks: every reply with text in its speaker's voice and its bubble,
    cleaned for outside. A mode switch's confirmation speaks for nobody: ``voice`` reads it (the agent the
    message went to)."""
    from .security import sanitize_outbound

    return [
        ReplyPart(reply.agent if reply.agent != "system" else voice, sanitize_outbound(reply.text), reply.bubble)
        for reply in replies if reply.text.strip()
    ]


def _side_channel(channel: str) -> tuple[object, SideChannel] | None:
    """The plugin that keeps ``channel`` as one of its side channels, with it: a channel's ``side_channels``, or a tool
    plugin's (an optional attribute, e.g. the chat its alerts land in). On or off: the chat's sessions stay listed."""
    from .plugin_registry import all_channels, tool_plugins_on_or_off

    owners: list[object] = [*all_channels().values(), *tool_plugins_on_or_off()]
    for owner in owners:
        sides: list[SideChannel] = getattr(owner, "side_channels", [])
        for side in sides:
            if side.name == channel:
                return owner, side
    return None


def channel_display_label(channel: str) -> str:
    """User-facing channel name in the UI language — push title, LLM context
    and the persisted "[Channel] Sender" chat header all use this."""
    from .config import NON_PLUGIN_CHANNEL_EMOJIS
    from .i18n import t
    from .plugin_base import plugin_dir_of, plugin_display_name, plugin_i18n_text
    from .plugin_registry import get_channel as _get_ch
    from .prompt_loader import get_language
    lang = get_language()
    plugin = _get_ch(channel)
    if plugin is not None:
        return plugin_display_name(plugin, lang)
    side = _side_channel(channel)
    if side is not None:
        owner, side_channel = side
        return plugin_i18n_text(plugin_dir_of(owner), side_channel.label_key, lang)
    if channel in NON_PLUGIN_CHANNEL_EMOJIS:
        # A channel without a plugin has its name in the UI texts: the scheduler's is "Horarium" (until 25.11.2026 the
        # channel's code name showed, "Scheduler").
        return t(f"channel_label_{channel}", lang=lang)
    # A channel nobody names any more (its plugin is missing or does not import): its sessions stay, under its id.
    return channel


def channel_emoji(channel: str) -> str:
    """Bubble emoji of a channel: the plugin's own, a plugin's side channel's, else NON_PLUGIN_CHANNEL_EMOJIS; none
    for a channel nobody names any more (its plugin is missing or does not import: its sessions stay listed)."""
    from .config import NON_PLUGIN_CHANNEL_EMOJIS
    from .plugin_registry import get_channel as _get_ch
    plugin = _get_ch(channel)
    if plugin is not None:
        return plugin.emoji
    side = _side_channel(channel)
    if side is not None:
        return side[1].emoji
    return NON_PLUGIN_CHANNEL_EMOJIS.get(channel, "")


def build_user_chat_content(message: InboundMessage) -> str:
    """Build the chat_history content string for a user message.

    Single source of truth for the "[Channel] Sender → Agent" header format.
    Used by both the normal save path and a channel's early flush (before the turn). The arrow
    names the agent the channel addressed (wake word), if it is configured.
    """
    from .agent_config import get_agent_config, get_agent_label

    channel_label = channel_display_label(message.channel)
    subject = message.metadata.get("subject", "")
    header = f"[{channel_emoji(message.channel)} {channel_label}] {message.sender}"
    wake_agent = message.metadata.get("wake_agent")
    if wake_agent and get_agent_config(wake_agent):
        header += f" → {get_agent_label(wake_agent)}"
    if subject:
        header += f" — {subject}"
    return f"{header}\n\n{message.text}"


def build_inbound_chat_entry(message: InboundMessage, from_user: bool) -> dict:
    """chat_history entry of an inbound message, a request to the model (role "user", as in llm_history):
    the user's own words on the right ("[Channel] Sender" header), everyone else's on the left under
    their own name."""
    if from_user:
        # The same bubble as a message typed in the browser (timestamp, time, fields): a bubble without a timestamp
        # cannot be told apart in the chat and broke the read mark (21.11.2026, the spoken questions).
        return build_user_chat_entry(build_user_chat_content(message))
    subject = message.metadata.get("subject", "")
    # Shown as plain text, like every request: the subject as its own first line.
    content = f"{subject}\n\n{message.text}" if subject else message.text
    return build_channel_chat_entry(content, message.channel, message.sender, "user")


def save_inbound_to_session(session_id: str, message: InboundMessage, from_user: bool, *, voice: str | None) -> str:
    """Save an inbound message to the session's CHAT history only (UI): a spoken exchange AIfred
    only routed on (record_routed_voice_turn), which writes its llm_history entry itself, wrapped in
    the external-message fence, or a message between rooms that no model ever sees. A message an agent
    answers is saved by its turn (turn_service). Returns the timestamp of the bubble it made.

    ``voice``: the voice owner of the audio the bubble will carry when that is synthesized speech (a message
    between rooms read in the announcement voice, ``Sender.voice``); None for words in the speaker's own voice.
    """
    from .session_storage import load_session, session_rmw_lock

    # M4: load→append→save as ONE unit — the browser thread writes the
    # same file (see session_rmw_lock in session_storage).
    with session_rmw_lock:
        session = load_session(session_id)
        data = session.get("data", {}) if session else {}
        existing_chat = data.get("chat_history", [])

        entry = build_inbound_chat_entry(message, from_user)
        if voice is not None:
            entry["voice"] = voice
        existing_chat.append(entry)

        # Browser detects via session file mtime-watch (SSOT)
        update_chat_data(
            session_id=session_id,
            chat_history=existing_chat,
            debug_messages=data.get("debug_messages", []),
            owner=MESSAGE_HUB_OWNER,
        )
    _publish_outside_bubble(session_id, entry)
    return str(entry["timestamp"])


def _is_auto_reply_enabled(channel: str) -> bool:
    """Check if auto-reply is enabled for a given channel.

    If the channel plugin declares always_reply=True, auto-reply is
    always on regardless of the toggle setting.
    """
    from .plugin_registry import channel_switch, get_channel
    plugin = get_channel(channel)
    if plugin and plugin.always_reply:
        return True
    return channel_switch(channel, "auto_reply")


# ============================================================
# AUTONOMOUS DELIVERY (SSoT) — used by scheduler + alert pipeline
# ============================================================
# Sending something AIfred initiated (a scheduled result, a proactive alert)
# to a channel and/or surfacing it as a normal browser session. One way to do
# each, reused by every autonomous producer — no parallel send paths.

def _resolve_channel_recipient(channel: str, recipient: str) -> str:
    """Resolve a recipient for an autonomous channel send.

    A given name → the channel's address of that user in user_mapping.json; a raw ID passes
    through. Empty → the first user's address on this channel, then the channel's own fallback
    (owner = first entry of its list). The channel reads the mapping entry and names the fallback
    (``BaseChannel.recipient_from_mapping``, ``BaseChannel.fallback_recipient``). A channel that is not
    there has nobody to send to."""
    import json as _json

    from .config import DATA_DIR
    from .plugin_registry import get_channel

    plugin = get_channel(channel)
    if plugin is None:
        return ""

    mapping_path = DATA_DIR / "user_mapping.json"
    mappings: dict = {}
    if mapping_path.exists():
        try:
            mappings = _json.loads(mapping_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            mappings = {}

    if recipient:
        for user_name, entry in mappings.items():
            if user_name.lower() == recipient.lower():
                resolved = plugin.recipient_from_mapping(entry)
                if resolved:
                    return resolved
        return recipient

    # Auto: first user's address for this channel
    for entry in mappings.values():
        address = plugin.recipient_from_mapping(entry)
        if address:
            return address

    return plugin.fallback_recipient()


def announces_in_rooms(channel: str) -> bool:
    """Whether an announcement on a channel is spoken in rooms rather than sent to
    someone (``BaseChannel.speaks_in_rooms``): it then needs ``resolve_announce_targets`` and ``announce_into_rooms``."""
    from .plugin_registry import get_channel

    plugin = get_channel(channel)
    return plugin is not None and plugin.speaks_in_rooms


def resolve_announce_targets(channel: str, target: str) -> list[str]:
    """Expandiert ein Sink-Ziel in konkrete Empfänger.

    Ein Kanal, der in Räumen spricht, kennt seine Räume selbst (``BaseChannel.announce_rooms``: alle, Gruppen,
    nur gerade erreichbare). Andere Kanäle: immer genau ein aufgelöster Empfänger."""
    from .plugin_registry import get_channel

    plugin = get_channel(channel)
    if plugin is not None and plugin.speaks_in_rooms:
        return plugin.announce_rooms(target)
    single = _resolve_channel_recipient(channel, target)
    return [single] if single else []


def recording_rooms_of_other_channels(asking_channel: str) -> list[tuple[str, str]]:
    """The rooms of the other channels that are on and can play a finished recording (``BaseChannel.plays_recordings``)
    as (channel, room), sorted by channel. Whoever records something in a room of its own (an intercom message) offers it
    in these rooms too, and neither channel knows the other: the core is the only place that asks every channel.
    ``asking_channel`` is left out, its own rooms it knows itself."""
    from .plugin_registry import on_channels

    return [
        (name, room)
        for name, plugin in sorted(on_channels().items())
        if name != asking_channel and plugin.speaks_in_rooms and plugin.plays_recordings
        for room in plugin.announce_rooms("*")
    ]


async def play_recording_in_room(
    channel: str, room: str, wav_path: str, label: str, reply_to: tuple[str, str] | None = None,
) -> None:
    """Play a recording (WAV file) in a room of another channel (``BaseChannel.play_recording``). The channel must be on
    and name the room itself (``recording_rooms_of_other_channels``): a room that went away since the caller looked
    (a door removed from the table) is an error, not a silent success. Raises with the reason when the recording cannot
    be played; the caller counts the room as not reached. ``reply_to`` is the channel and the room the recording came
    from; a channel that listens after a recording can give its answer back to that room."""
    from .plugin_registry import get_channel, plugin_label, require_channel_on

    require_channel_on(channel)
    plugin = get_channel(channel)
    if plugin is None or not (plugin.speaks_in_rooms and plugin.plays_recordings) or room not in plugin.announce_rooms("*"):
        raise Missing("no_recording_room", channel=channel if plugin is None else plugin_label(plugin), room=room)
    await plugin.play_recording(room, wav_path, label, reply_to=reply_to)


async def announce_to_channel(
    channel: str, recipient: str, text: str, *,
    session_id: str | None,
    sender: Sender,
    bubble: str | None = None,
    attachments: list[Attachment] | None = None, metadata: dict | None = None,
) -> bool:
    """SSoT for sending an autonomous (non-reply) message to a channel.
    Resolves the recipient, builds an OutboundMessage (+ its attachments) and a minimal
    inbound, and calls the channel's ``send_reply`` (the one delivery path).

    ``session_id`` is the session the message belongs to (the scheduler job's
    or the alert's), carried in the outbound metadata exactly like a reply's:
    a channel that threads replies registers it, so an answer to the
    announcement lands in that same session instead of opening a new one.
    ``None`` when the message belongs to no session.

    ``bubble``: the timestamp of the announcement's bubble in that session (``record_autonomous_turn``
    or the turn's reply). A speaking channel keeps what it spoke on exactly that bubble and, when the
    listener heard it to the end, marks it read. ``None`` = no bubble known: nothing is kept or marked.

    ``sender``: who it comes from; the voice belongs to the sender (``Sender.voice``: the agent's, or the announcement
    voice for one from outside), a speaking channel reads it in that voice."""
    from datetime import datetime

    from .plugin_registry import get_channel, require_channel_on

    plugin = get_channel(channel)
    if not plugin:
        log_message(f"announce: channel '{channel}' not found", "error")
        return False
    require_channel_on(channel)     # a channel that is off sends nothing: Conflict, the caller says so
    target = _resolve_channel_recipient(channel, recipient)
    if not target:
        log_message(f"announce: no recipient/allowlist for '{channel}'", "warning")
        return False
    # The sender's voice speaks it; ``bubble`` is where what was spoken is kept.
    outbound = OutboundMessage(
        channel=channel, channel_id=target, recipient=target,
        text=text, attachments=list(attachments or []), metadata={**(metadata or {}), "session_id": session_id},
        parts=[ReplyPart(sender.voice, text, bubble)],
    )
    dummy = InboundMessage(
        channel=channel, channel_id=target, sender="system",
        text="", timestamp=datetime.now(),
    )
    try:
        await plugin.send_reply(outbound, dummy)
        return True
    except Exception as e:  # noqa: BLE001 — channel plugins fail in their own ways; the caller sees False, logged
        log_exception(f"announce: send via '{channel}' failed", e)
        return False


def open_routed_session(
    channel: str, channel_id: str, session_id: str, owner: str = MESSAGE_HUB_OWNER, voice_route: VoiceRoute | None = None,
) -> None:
    """SSoT that creates a channel conversation's session and routes it. ``voice_route``: the session of that voice
    route in the room ``channel_id`` (a wake word routed to an external service) instead of the room's own; it
    is titled after its origin (the route's ``label``, the readable name of its service), as it gets no LLM-generated
    title (no LLM turn happens in it); the title is written here once, a later change of the label does not touch it."""
    title = ""
    if voice_route is not None:
        title = f"{channel_display_label(channel)} {channel_id} · {voice_route.label}"
    # Tag with the origin channel so the session's provenance stays
    # visible. Same contract as process_inbound: the browser's auto-load
    # picks up a fresh alert when it is the most recent session — that is
    # wanted, the user restarts to see what came in.
    create_empty_session(session_id, owner=owner, channel=channel, title=title)
    routing_table.set_route(channel, channel_route_key(channel_id, voice_route), session_id)


def session_for_channel(
    channel: str, channel_id: str, owner: str = MESSAGE_HUB_OWNER, voice_route: VoiceRoute | None = None,
) -> str:
    """The session of a channel conversation: the routed one, or a fresh one that gets a
    route (``voice_route``: see ``open_routed_session``). SSoT for every autonomous or routed write
    into a channel's session."""
    route = routing_table.get_route(channel, channel_route_key(channel_id, voice_route))
    if route:
        return route.session_id
    session_id = secrets.token_hex(16)
    open_routed_session(channel, channel_id, session_id, owner, voice_route)
    return session_id


def record_routed_voice_turn(
    channel: str, channel_id: str, *, sender: str, text: str, route: VoiceRoute, outcome: str,
    metadata: dict[str, Any],
) -> str:
    """Documents a spoken exchange that AIfred only routed on (no LLM answer): the user's
    words and the outcome go into the route's session in that room (``route``, see ``open_routed_session``), not
    into the room's own: chat history AND llm_history, the
    same shapes as every other channel (user message wrapped in the external-message fence,
    the outcome as an autonomous event). ``metadata``: the channel's about the sender (e.g. a device's sign-in),
    for the trust of the fence. Returns the session_id.
    """
    from datetime import datetime

    from .message_builder import stamp_user_turn, user_turn_stamp
    from .prompt_loader import load_prompt
    from .security import resolve_trust_label, wrap_external_message
    from .session_storage import load_session, session_rmw_lock

    session_id = session_for_channel(channel, channel_id, voice_route=route)
    # Shown by the readable name of its service, not by the route's key (the wake word's agent name).
    label = route.label
    # "[channel] sender — → service": the subject carries where the words went
    message = InboundMessage(
        channel=channel, channel_id=channel_id, sender=sender, text=text,
        timestamp=datetime.now(), metadata={**metadata, "subject": f"→ {label}"},
    )
    save_inbound_to_session(
        session_id, message, message_from_user(channel, channel_id, sender), voice=None,
    )

    trust = resolve_trust_label(channel, sender, message.metadata)
    wrapped = wrap_external_message(
        load_prompt("shared/channel_header_routed", channel_label=channel_display_label(channel), sender=sender,
                    route_name=label).strip() + f"\n\n{text}",
        sender, channel, trust,
    )
    with session_rmw_lock:
        session = load_session(session_id)
        data = (session or {}).get("data", {})
        llm_history = [
            *data.get("llm_history", []),
            {"role": "user", "content": stamp_user_turn(wrapped, user_turn_stamp())},
        ]
        update_chat_data(
            session_id, list(data.get("chat_history", [])),
            llm_history=llm_history, owner=MESSAGE_HUB_OWNER,
        )
    # The outcome comes from no agent of AIfred's: read again, it speaks with the announcement voice.
    record_autonomous_turn(channel, channel_id, label, outcome, sender=Sender(label, None), voice_route=route)
    return session_id


def record_autonomous_turn(
    channel: str, channel_id: str, title: str, text: str, *,
    sender: Sender,
    media_gallery: list[str] | None = None,
    owner: str = MESSAGE_HUB_OWNER,
    speaker: str | None = None,
    voice_route: VoiceRoute | None = None,
) -> BubbleRef:
    """SSoT for surfacing an autonomous event as a normal browser session.
    Routes to a (stable) session, appends an assistant chat turn, and writes a
    hub notification — same primitives process_inbound persists with, just
    without the LLM. Returns the session and the timestamp of the bubble it appended.

    ``media_gallery``: die Bilder der Meldung als URLs (Weitwinkel, Zoom, Ausschnitte), als Markdown-Bilder in
    die Bubble eingebettet, damit die Browser-Sitzung zeigt, was ein Chat-Kanal bekam. Leer oder ``None``
    = reiner Text (Meldungen eines Bursts, Ansagen).

    ``speaker``: ein anderer Agent spricht (Name) — das Modell sieht dann eine
    „Nachricht von <speaker>“ statt einer automatischen Meldung. Die Bubble
    zeigt den Absender (``title``) in der Kopfzeile, der Text bleibt ohne Namen.

    ``sender``: wer die Meldung macht; die Stimme gehört ihm (``Sender.voice``), mit ihr liest der Browser die Bubble
    wieder vor. Der Name in der Kopfzeile bleibt ``title`` (ein Auftrag zeigt seinen Namen, spricht aber als sein Agent).

    ``voice_route``: die Bubble kommt in die Sitzung dieser Sprach-Weiche im Raum ``channel_id`` statt in die des Raums."""
    session_id = session_for_channel(channel, channel_id, owner, voice_route)

    content = text
    image_urls: list[str] = []
    if media_gallery:
        # All views already as URLs (wide + zoom + crops) — embed each so the
        # browser session shows the full picture, not just one frame. Frames
        # get one paragraph each (full width); the thumbnails (a folder a
        # plugin marks so, e.g. head shots) share ONE paragraph so they flow
        # side by side and wrap — a column of head shots pushed every
        # following message off the screen.
        from .upload_files import plugin_upload_folders

        thumbnail_urls = tuple(folder.path for folder in plugin_upload_folders() if folder.thumbnails)
        frames = [
            u for u in media_gallery
            if u and not u.startswith(thumbnail_urls)
        ]
        crops = [
            u for u in media_gallery
            if u and u.startswith(thumbnail_urls)
        ]
        parts = [f"\n\n![{title}]({u})" for u in frames]
        if crops:
            parts.append(
                "\n\n" + " ".join(f"![{title}]({u})" for u in crops)
            )
        content = text + "".join(parts)
        image_urls = frames + crops

    # The model sees llm_history, not the bubble: without this entry it knows
    # nothing of the event and denies that any image was ever shown.
    from .message_builder import build_autonomous_history_entry
    llm_entry = build_autonomous_history_entry(channel, text, image_urls, speaker)

    entry = _append_assistant_bubble(session_id, content, channel, title, llm_entry, owner, sender)
    push_hub_notification(session_id, title, channel, "system", status="done")
    return BubbleRef(session_id, str(entry["timestamp"]))


def _append_assistant_bubble(
    session_id: str, content: str, channel: str, title: str, llm_entry: dict[str, Any] | None, owner: str,
    sender: Sender,
) -> dict[str, Any]:
    """Append an assistant bubble to a session's chat history, and ``llm_entry`` to the model's history when given
    (``None``: the model does not see it). Load, append and save are ONE unit (M4, see session_rmw_lock).
    The bubble keeps whose voice reads it (``voice``: ``sender.voice``; its ``agent`` is the channel)."""
    from .session_storage import load_session, session_rmw_lock

    with session_rmw_lock:
        session = load_session(session_id)
        data = (session or {}).get("data", {})
        entry = {**build_channel_chat_entry(content, channel, title, "assistant"), "voice": sender.voice}
        chat_history = [*data.get("chat_history", []), entry]
        llm_history = list(data.get("llm_history", []))
        if llm_entry is not None:
            llm_history.append(llm_entry)
        update_chat_data(session_id, chat_history, llm_history=llm_history, owner=owner)
    _publish_outside_bubble(session_id, entry)
    return entry


def _publish_outside_bubble(session_id: str, entry: dict[str, Any]) -> None:
    """The open pages of the session get a bubble that is saved already at once, not only on a reload (24.11.2026:
    alerts and a job's parts showed only after one). ends_turn False: it is no answer of a running turn, whose stream
    goes on. A page that opened between saving and this event holds the bubble twice over: it skips one it has (chat.ts)."""
    from . import session_events
    session_events.publish(session_id, "message_added", {"entry": entry, "ends_turn": False})


def record_chat_only_bubble(
    session_id: str, channel: str, title: str, content: str, owner: str = MESSAGE_HUB_OWNER, *, sender: Sender,
) -> None:
    """A bubble in a session's chat history that the model never sees (``llm_history`` stays as it is): what a
    person may read, but must not fill the model's context, e.g. the transcripts of sub-agents. Open pages get it at
    once (_append_assistant_bubble): a job's parts show while they run. ``sender``: whose voice reads it again."""
    _append_assistant_bubble(session_id, content, channel, title, None, owner, sender)


async def announce_into_rooms(
    channel: str, rooms: list[str], text: str, sender: Sender, metadata: dict, voice_route: VoiceRoute | None = None,
) -> list[str]:
    """SSoT for an announcement someone makes out loud in rooms (an agent's announcement tool, a job, the
    channel's announce endpoint): per room the bubble first —
    ``record_autonomous_turn`` in the room's session (``voice_route``: in that voice route's session of the
    room), ``sender`` as sender —
    then the announcement into that session, so what the room's device speaks is kept
    on that bubble (speech_synthesis.keep_spoken_audio) and, once the device has played it to the end,
    marks it read (the channel's playback). Recorded after, a
    short announcement would be spoken before its bubble existed.

    Returns the rooms reached. A room not reached keeps its bubble unspoken;
    that is logged, not hidden. A channel that is switched off reaches nobody (Conflict, before any bubble is made).

    The voice belongs to the sender (see ``announce_to_channel``): an agent's own announcement and a job's speak
    in the voice of their agent, one from outside (the announce API) in the announcement voice."""
    from .plugin_registry import require_channel_on

    require_channel_on(channel)
    reached: list[str] = []
    for room in rooms:
        # The session file is read and written whole: in a thread, not on the event loop.
        bubble = await asyncio.to_thread(
            functools.partial(
                record_autonomous_turn,
                channel, room, sender.name, text, sender=sender, speaker=sender.name, voice_route=voice_route,
            ),
        )
        if await announce_to_channel(
            channel, room, text, sender=sender, session_id=bubble.session_id, bubble=bubble.timestamp, metadata=metadata,
        ):
            reached.append(room)
        else:
            log_message(f"Announcement by {sender.name}: {channel}:{room} not reached — its bubble was not spoken", "warning")
    return reached


async def deliver_text(
    channel: str, target: str, text: str, *,
    sender: Sender, session_id: str | None = None, bubble: str | None = None,
    metadata: dict | None = None,
) -> bool:
    """SSoT for delivering a finished text to a channel and target (a job's result, a visit's summary):
    in rooms like an agent's announcement — ``target`` empty, a room, ``@group`` or ``*``,
    ``resolve_announce_targets`` expands it and ``announce_into_rooms`` records each room's bubble —,
    to a recipient like an alert (``announce_to_channel``: recipient resolution and allowlist fallback).
    Returns whether it arrived.

    ``session_id``/``bubble``: the session the text belongs to and its bubble there, for a channel that does not
    speak in rooms (see ``announce_to_channel``); a room channel's bubbles are made per room in
    ``announce_into_rooms``. ``metadata``: what the caller adds of its own (its subject, its source); the caller
    marks its own metadata."""
    if not announces_in_rooms(channel):
        return await announce_to_channel(
            channel, target, text, sender=sender, session_id=session_id, bubble=bubble, metadata=metadata,
        )
    rooms = resolve_announce_targets(channel, target)
    return bool(await announce_into_rooms(channel, rooms, text, sender, metadata or {}))
