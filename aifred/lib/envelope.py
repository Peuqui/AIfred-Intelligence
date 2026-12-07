"""Envelope types for the Message Hub.

Channel-agnostic message representations. Every inbound message from any
channel is normalised into an
InboundMessage before reaching the AIfred engine. Replies go out as
OutboundMessage — the channel plugin converts back to the native format.
"""

from dataclasses import dataclass, field
from datetime import datetime

# How urgent an announcement sounds (``OutboundMessage.metadata["audio_type"]``): the tone a channel that speaks in
# rooms plays before it. The core's words: the alerts map their severity onto them (alert_bus), a job keeps one
# (scheduler); every other channel ignores them.
AUDIO_TYPES = ("notification", "alarm")

# How a channel that speaks to the people present at an alert addresses one of them (``PersonPresent.address``): by
# name, not at all, or like someone it does not know. The producer chooses per person; the channel only follows it.
ADDRESS_BY_NAME = "by_name"
ADDRESS_NOT = "not"
ADDRESS_AS_STRANGER = "as_stranger"
ADDRESS_MODES = (ADDRESS_BY_NAME, ADDRESS_NOT, ADDRESS_AS_STRANGER)

# The key of the people present in ``OutboundMessage.metadata`` of an alert: a list of ``dataclasses.asdict``
# dicts of :class:`PersonPresent`, plain data. Absent when the alert says nothing of who is there.
PEOPLE_METADATA_KEY = "people"

# The key of the alert's source in ``OutboundMessage.metadata`` of an alert: where it happened
# (``AlertEvent.source_id``, a device, a task id, …), plain data. Absent when the alert names no source.
SOURCE_METADATA_KEY = "source_id"


@dataclass(frozen=True)
class PersonPresent:
    """One person present at an alert, for a channel that speaks to them. The producer that knows who is there
    fills ``AlertEvent.people`` (the face recognition of a camera, a presence sensor, …); the alert bus hands the list
    to every channel in ``metadata[PEOPLE_METADATA_KEY]``; a channel that addresses people reads it, any other ignores
    it. The channel knows nothing of the producer."""

    name: str | None           # None = a person nobody recognised
    address: str               # one of ``ADDRESS_MODES``: how the channel addresses this person
    greeting: str = ""         # the person's own greeting; "" = the channel's general one

    def __post_init__(self) -> None:
        if self.address not in ADDRESS_MODES:
            raise ValueError(f"address must be one of {ADDRESS_MODES}, not {self.address!r}")


@dataclass
class InboundMessage:
    """Normalised incoming message from any channel."""

    channel: str        # the channel's name
    channel_id: str     # Thread-ID, Channel-ID, Conversation-ID
    sender: str         # the sender as the channel names it (an address, a user)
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
