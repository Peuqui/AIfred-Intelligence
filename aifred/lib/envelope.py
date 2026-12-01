"""Envelope types for the Message Hub.

Channel-agnostic message representations. Every inbound message from any
channel (email, Discord, Telegram, Signal) is normalised into an
InboundMessage before reaching the AIfred engine. Replies go out as
OutboundMessage — the channel plugin converts back to the native format.
"""

from dataclasses import dataclass, field
from datetime import datetime

# How urgent an announcement sounds (``OutboundMessage.metadata["audio_type"]``): the tone a channel that speaks in
# rooms plays before it. The core's words: the alerts map their severity onto them (alert_bus), a job keeps one
# (scheduler); every other channel ignores them.
AUDIO_TYPES = ("notification", "alarm")


@dataclass
class InboundMessage:
    """Normalised incoming message from any channel."""

    channel: str        # "email", "discord", "telegram", "signal"
    channel_id: str     # Thread-ID, Channel-ID, Conversation-ID
    sender: str         # E-Mail address, Discord user, Telegram user
    text: str           # Plain-text message content
    timestamp: datetime
    metadata: dict = field(default_factory=dict)   # Channel-specific extras
    target_agent: str = "aifred"                   # Which agent should respond?
    # AIfred wrote the text itself as a task (a scheduled job, an alert): no person's words, so nothing in
    # it addresses an agent or switches a mode (07.11.2026: a job's template read as "switch to standard").
    task: bool = False


@dataclass(frozen=True)
class ReplyPart:
    """One speaker's part of what goes out, for a channel that speaks: each part in its speaker's voice, what was
    spoken onto its bubble."""

    agent: str                 # whose voice
    text: str
    bubble: str | None = None  # timestamp of its bubble in the session; None = it has none: nothing is kept or marked


@dataclass(frozen=True)
class Attachment:
    """A file that goes with a message (a picture, a film, a document): its local path and the label a channel shows
    for it where it names the file (a film player's title, the caption of a film's part). Whoever attaches it chooses
    the label; a channel knows nothing of where the file came from."""

    path: str
    label: str


@dataclass
class OutboundMessage:
    """Normalised outgoing reply to any channel."""

    channel: str        # Same channel as inbound
    channel_id: str     # Same thread / conversation
    recipient: str      # Original sender
    text: str           # Reply text
    # Files to attach, in the order they are shown; a channel that carries only one takes the first.
    attachments: list[Attachment] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)   # Channel-specific extras
    parts: list[ReplyPart] = field(default_factory=list)   # who says what, in order (a speaking channel)
