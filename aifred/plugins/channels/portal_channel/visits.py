"""A visit at a door: the conversation the door starts when a message says who is there.

A message with people (``PEOPLE_METADATA_KEY``) is never spoken at the door — "a face was recognised: Peter" would
give a name away to whoever stands there. It starts a visit instead (``start``), or it is dropped there with its
reason: the conversation off, the message's source not the door's, one already running at the door, the door in its
pause after the last visit, or nobody addressed. A message without people stays an announcement.

The visit (``Visit.run``) greets the people it may address (``who_to_greet``) without a model, records the greeting
in a session of its own (``<door>#<token>``, titled after the door and the time), then listens and answers: every
sentence of the visitor is its own turn (``process_inbound`` with the form's agent), spoken by the channel's
``send_reply``, which takes the door from the message's metadata. At most the form's sentences and seconds; a
farewell when the visit ends by its limits, none when the visitor stays quiet. Every visit runs as its own task, one
at most per door (the channel's dict of tasks is that check), and the door's pause always begins when it is over.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ....lib import message_processor
from ....lib.envelope import (
    ADDRESS_BY_NAME,
    ADDRESS_NOT,
    PEOPLE_METADATA_KEY,
    SOURCE_METADATA_KEY,
    InboundMessage,
    OutboundMessage,
    PersonPresent,
    ReplyPart,
)
from ....lib.logging_utils import log_exception
from ....lib.plugin_base import plugin_i18n_text
from ....lib.session_storage import update_session_title
from ....lib.tts_voices import Sender
from . import config, doors, speech
from .config import PLUGIN_DIR

if TYPE_CHECKING:
    from . import PortalChannel

# The key of the door a visit happens at, in the metadata of the visit's messages: the turn's reply is spoken at it
# (``send_reply`` reads it) — the messages' own ``channel_id`` is the visit (``"<door>#<token>"``), not a room.
VISIT_DOOR_KEY = "visit_door"

# Where the greeted names go in the known greeting (the form's field; its hint documents the placeholder).
NAME_PLACEHOLDER = "{name}"


@dataclass(frozen=True)
class Greeting:
    """Who the door addresses and what it says to them: the text spoken, and the names it greeted — the sender of
    everything the visitor says (a stranger's is the visitor word of the portal's language)."""

    text: str
    names: str


@dataclass(frozen=True)
class VisitResult:
    """What a visit ended with: how many sentences the visitor said (a summary needs at least one), and where the
    visit's session is."""

    visit_id: str
    session_id: str
    sentences: int

    @property
    def said_anything(self) -> bool:
        """Whether the visitor said at least one sentence."""
        return self.sentences > 0


def joined_names(names: list[str]) -> str:
    """The names as one list ("Anna und Ben", "Anna, Ben und Carla"), the "and" in the portal's language."""
    if len(names) == 1:
        return names[0]
    and_word = plugin_i18n_text(PLUGIN_DIR, "portal_visit_and", config.language())
    return f"{', '.join(names[:-1])} {and_word} {names[-1]}"


def who_to_greet(people: list[PersonPresent], hour: int) -> Greeting | None:
    """Who the door addresses out of the people the message saw, and what it says to them. A person the producer
    says not to address is passed over; a known name is greeted at any time — its own greeting when it is the only
    one and has one, else the known greeting with the names together. A stranger (addressed like one, or nobody
    recognised) is greeted only within the hours of the form, and when known people are there the strangers beside
    them count no extra. ``None``: nobody is addressed — no visit starts."""
    greeted = [(person, person.name or "") for person in people if person.address == ADDRESS_BY_NAME and person.name]
    if greeted:
        if len(greeted) == 1 and greeted[0][0].greeting:
            return Greeting(greeted[0][0].greeting, greeted[0][1])
        names = joined_names([name for _person, name in greeted])
        return Greeting(config.greeting_known().replace(NAME_PLACEHOLDER, names), names)
    if any(person.address != ADDRESS_NOT for person in people) and config.in_hours(
        hour, config.setting(config.STRANGER_FROM_HOUR), config.setting(config.STRANGER_TO_HOUR),
    ):
        return Greeting(
            config.greeting_stranger(), plugin_i18n_text(PLUGIN_DIR, "portal_visit_visitor", config.language()),
        )
    return None


def start(channel: PortalChannel, outbound: OutboundMessage) -> None:
    """The visit a message with people starts at its door — or the reason it is dropped (logged; the message is
    never spoken). Returns at once: the visit runs as its own task, one at most per door (the channel's dict of
    tasks is that check), and after one the door rests for the pause of the form."""
    door = outbound.channel_id
    people = [PersonPresent(**person) for person in outbound.metadata[PEOPLE_METADATA_KEY]]
    if not config.visit_enabled():
        channel.channel_log(f"[Portal {door}] visit dropped: the conversation is switched off")
        return
    source = outbound.metadata.get(SOURCE_METADATA_KEY)
    taken = doors.door_source(door)
    if not taken or source != taken:
        channel.channel_log(
            f"[Portal {door}] visit dropped: the message's source {source!r} is not the door's source ({taken!r})",
        )
        return
    if door in channel._visits:
        channel.channel_log(f"[Portal {door}] visit dropped: a visit is already running at this door")
        return
    if time.monotonic() < channel._paused_until.get(door, 0.0):
        channel.channel_log(f"[Portal {door}] visit dropped: the door rests after its last visit")
        return
    greeting = who_to_greet(people, datetime.now().hour)
    if greeting is None:
        channel.channel_log(f"[Portal {door}] visit dropped: nobody may be addressed")
        return
    channel.channel_log(f"[Portal {door}] visit starts: {greeting.names} greeted")
    channel._visits[door] = asyncio.create_task(
        _run_visit(channel, Visit(channel, door, greeting)), name=f"portal-visit-{door}",
    )


async def _run_visit(channel: PortalChannel, visit: Visit) -> VisitResult | None:
    """The visit as its own task: an error of it ends the visit (logged with the traceback — the message's caller is
    long gone, nothing else may die with the visit), and the door's pause always begins when it is over."""
    result: VisitResult | None = None
    try:
        result = await visit.run()
    except Exception as e:  # noqa: BLE001 — the visit is a task of its own: its caller is long gone and nothing else may die with it; logged with the traceback
        log_exception(f"[Portal {visit.door}] the visit broke off", e)
    finally:
        channel._visits.pop(visit.door, None)
        channel._paused_until[visit.door] = time.monotonic() + config.setting_seconds(config.VISIT_PAUSE_S)
    if result is not None:
        channel.on_visit_ended(result)
    return result


async def one_piece(samples: list[int]) -> AsyncGenerator[list[int]]:
    """The samples as the one piece of a generator (a tone alone: no speech around it)."""
    yield samples


class Visit:
    """One visit at a door: the door greets without a model, listens and answers — every sentence of the visitor its
    own turn — and says goodbye when it ends by its sentences or its time, not when the visitor stays quiet. The
    microphone is open only for the visit."""

    def __init__(self, channel: PortalChannel, door: str, greeting: Greeting) -> None:
        self.channel = channel
        self.door = door
        self.greeting = greeting
        self.visit_id = ""       # made when the visit runs
        self.session_id = ""     # the session the visit's exchange lives in

    async def run(self) -> VisitResult:
        """The whole visit. Returns what it ended with; an error raises (the task around it catches it)."""
        agent = config.visit_agent()
        sender = Sender.of_agent(agent)
        self.visit_id = f"{self.door}#{secrets.token_hex(6)}"
        started = time.monotonic()
        bubble = await asyncio.to_thread(
            message_processor.record_autonomous_turn,
            self.channel.name, self.visit_id, sender.name, self.greeting.text, sender=sender,
        )
        self.session_id = bubble.session_id
        await asyncio.to_thread(update_session_title, self.session_id, self._title())
        await self._say(self.greeting.text, agent, bubble.timestamp)
        sentences = await self._listen(agent, started)
        return VisitResult(self.visit_id, self.session_id, sentences)

    def _title(self) -> str:
        """The session's title: the door and when the visit began, in the portal's language."""
        return plugin_i18n_text(PLUGIN_DIR, "portal_visit_title", config.language()).format(
            door=self.door, when=datetime.now().strftime("%d.%m.%Y %H:%M"),
        )

    async def _say(self, text: str, agent: str, bubble: str | None) -> None:
        """Say a text of the visit at the door, in the agent's voice; what is spoken is kept on the text's bubble in
        the visit's session."""
        label = f"Portal {self.door}"
        outbound = OutboundMessage(
            channel=self.channel.name, channel_id=self.visit_id, recipient="",
            text=text, parts=[ReplyPart(agent, text, bubble)], metadata={"session_id": self.session_id},
        )
        await self.channel._say_at_door(self.door, label, speech.spoken_samples(outbound, label))

    async def _listen(self, agent: str, started: float) -> int:
        """The conversation: every sentence of the visitor is answered — the pong first, when the form has one —
        until the form's sentences are said or its time is up. Returns how many sentences the visitor said; the
        farewell is spoken here when the visit ran into its limits, not when the visitor stayed quiet."""
        duration_s = config.setting_seconds(config.VISIT_MAX_DURATION_S)
        wait_s = config.setting_seconds(config.VISIT_ANSWER_WAIT_S)
        max_sentences = int(config.setting(config.VISIT_MAX_SENTENCES))
        deadline = started + duration_s
        sentences = 0
        ended_by_limit = False
        async with self.channel.listen(self.door) as listening:
            while True:
                if sentences >= max_sentences:
                    ended_by_limit = True      # the form's sentences are said: the visit ran into its limit
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    ended_by_limit = True
                    break
                heard = await listening.next_utterance(timeout_s=min(wait_s, remaining))
                if heard is None:
                    # The wait was cut by the visit's end: its time is up. The whole wait passed: the visitor stayed
                    # quiet, and a quiet visitor gets no farewell.
                    ended_by_limit = wait_s > remaining
                    break
                sentences += 1
                await self._pong()
                await message_processor.process_inbound(InboundMessage(
                    channel=self.channel.name, channel_id=self.visit_id, sender=self.greeting.names,
                    text=heard.text, timestamp=datetime.now(),
                    metadata={"wake_agent": agent, VISIT_DOOR_KEY: self.door},
                ))
            # The farewell is spoken before the microphone closes: the visit is still on, the door speaks its
            # goodbye (and its echo is discarded, half duplex) — then the listening ends.
            if ended_by_limit:
                await self._farewell(agent)
        return sentences

    async def _pong(self) -> None:
        """The tone that tells the visitor they were heard, before the answer; none when it is off in the form. A
        tone alone is no announcement (``with_tones`` refuses one), so the way to the speaker is taken without the
        tones around it — through the same lock of the door and the same stream."""
        samples = await asyncio.to_thread(speech.tone_samples, config.HEARD_TONE)
        if not samples:
            return
        await self.channel._say_at_door(self.door, f"Portal {self.door}", one_piece(samples), tones=False)

    async def _farewell(self, agent: str) -> None:
        """The goodbye of the form, spoken like the greeting: recorded in the visit's session first, then at the
        door."""
        sender = Sender.of_agent(agent)
        text = config.farewell()
        bubble = await asyncio.to_thread(
            message_processor.record_autonomous_turn,
            self.channel.name, self.visit_id, sender.name, text, sender=sender,
        )
        await self._say(text, agent, bubble.timestamp)
