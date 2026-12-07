"""A visit at a door: the conversation the door starts when a message says who is there.

A message with people (``PEOPLE_METADATA_KEY``) is never spoken at the door — "a face was recognised: Peter" would
give a name away to whoever stands there. It starts a visit instead (``start``), or it is dropped there with its
reason: a calibration is running (the greeting would need the speech output), the conversation off, the message's
source not the door's, one already running at the door, the door in its pause after the last visit, the door's agent
not fit for the door, or nobody addressed. A message without people stays an announcement.

The visit (``Visit.run``) greets the people it may address (``who_to_greet``) without a model, records the greeting
in a session of its own (``<door>#<token>``, titled after the door and the time), then listens and answers: every
sentence of the visitor is its own turn (``process_inbound`` with the form's agent), spoken by the channel's
``send_reply``, which takes the door from the message's metadata. At most the form's sentences and seconds; a
farewell when the visit ends by its limits, none when the visitor stays quiet. Every visit runs as its own task, one
at most per door (the channel's dict of tasks is that check), and the door's pause always begins when it is over.

When a visit is over and the visitor said something, its after-work (``summarize_and_deliver``) makes the summary
for the residents: one task turn in the visit's own session, never spoken at the door, then — within the form's
inward hours — handed to every row of the form's "message inward" table. What is kept is deleted once it is past
the form's days (``retention.py``, the daily privacy part).

The tool ``portal_ask_at_door`` sends the user's agent to a door on their word (``ask_at_door``): it speaks the
user's question there in the agent's own voice, hears one answer within the form's answer wait and returns it as
the tool's result — the caller's turn stays in its own session, the exchange stands in a session of its own
(titled after the door and the time, kept like a visit's). While the question runs the door counts as occupied
(an entry in the channel's dict of visits — no visit starts beside it, and the tool is refused while one runs),
and no pause begins after it: the pause is a visit's.

A recording that came from another channel (an intercom message of the pucks, ``PortalChannel.play_recording`` with
its ``reply_to``) makes the door listen once too (``listen_for_reply``): within the form's answer wait, as its own
task under the door's entry — and what a visitor says goes back to that channel and room as a recording, their
voice, not the recognised text. The conditions are the form's switch, no calibration and a free door; no pause
begins after it.
"""

from __future__ import annotations

import asyncio
import secrets
import tempfile
import time
import wave
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ....lib import agent_config, calibration_gate, message_processor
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
from ....lib.logging_utils import log_exception, log_message
from ....lib.plugin_base import load_plugin_prompt, plugin_i18n_text, plugin_text
from ....lib.session_storage import update_session_title
from ....lib.tts_voices import Sender
from ....lib.user_error import Conflict
from . import config, doors, inward, speech
from .config import PLUGIN_DIR

if TYPE_CHECKING:
    from . import PortalChannel

# The key of the door a visit happens at, in the metadata of the visit's messages: the turn's reply is spoken at it
# (``send_reply`` reads it) — the messages' own ``channel_id`` is the visit (``"<door>#<token>"``), not a room.
VISIT_DOOR_KEY = "visit_door"

# The key in the metadata of the summary turn (``summarize_and_deliver``): ``send_reply`` reads it in the original's
# metadata and keeps the summary's text out of the door — it is written for the residents, not for who stands there.
VISIT_SUMMARY_KEY = "visit_summary"

# What separates the door from the token in a visit's channel_id ("<door>#<token>"): the one mark by which a route
# of the channel is a visit's (``retention.visit_routes``), not a door's announcement session.
VISIT_ID_SEPARATOR = "#"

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
    """What a visit ended with: the door it happened at, its id, its session, the agent it spoke with, and how
    many sentences the visitor said (a summary needs at least one)."""

    door: str
    visit_id: str
    session_id: str
    agent: str
    sentences: int

    @property
    def said_anything(self) -> bool:
        """Whether the visitor said at least one sentence."""
        return self.sentences > 0


@dataclass(frozen=True)
class AskResult:
    """What asking at a door ended with: the door, the question as it was spoken, the answer the door heard
    (empty when nobody answered within the wait), whether there was one, and the session the exchange lives in."""

    door: str
    question: str
    answer: str
    heard: bool
    session_id: str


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


def _fit_agent(channel: PortalChannel, door: str, agent_id: str) -> bool:
    """Whether the agent the form names for the door may speak at it: it exists, it is on, and it has no tools.
    Only what is in its ``tools`` list counts — a visitor reaching the portal's tier could make even the lowest
    tool tier read a calendar, so the door speaks with an agent that has none (the form offers only those; one
    granted tools after the visit agent was saved is caught here)."""
    chosen = agent_config.get_agent_config(agent_id)
    if chosen is None:
        channel.channel_log(f"[Portal {door}] visit dropped: the agent at the door {agent_id!r} does not exist")
        return False
    if not chosen.enabled:
        channel.channel_log(f"[Portal {door}] visit dropped: the agent at the door {agent_id!r} is switched off")
        return False
    if chosen.tools:
        channel.channel_log(f"[Portal {door}] visit dropped: the agent at the door {agent_id!r} has tools")
        return False
    return True


def start(channel: PortalChannel, outbound: OutboundMessage) -> None:
    """The visit a message with people starts at its door — or the reason it is dropped (logged; the message is
    never spoken). Returns at once: the visit runs as its own task, one at most per door (the channel's dict of
    tasks is that check), and after one the door rests for the pause of the form."""
    door = outbound.channel_id
    people = [PersonPresent(**person) for person in outbound.metadata[PEOPLE_METADATA_KEY]]
    # The GPUs belong to the calibration (calibration_gate): the greeting is speech and would take exactly the card
    # the measurement holds, so no visit starts while it runs.
    if calibration_gate.is_calibration_active():
        channel.channel_log(f"[Portal {door}] visit dropped: a calibration is running, the greeting would need the speech output")
        return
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
    if not _fit_agent(channel, door, config.visit_agent()):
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
        await channel.on_visit_ended(result)
    return result


def now_hour() -> int:
    """The hour of the day the visit's after-work runs in (the check of the inward hours)."""
    return datetime.now().hour


async def summarize_and_deliver(channel: PortalChannel, result: VisitResult) -> None:
    """The after-work of a visit that heard the visitor (``PortalChannel.on_visit_ended``): its summary made in
    the visit's session (``_summarize``), then handed inward within the form's hours (``_deliver_inward``). The
    boundary of its own: the visit's task is gone when this runs, nothing else may die with the after-work."""
    try:
        summary = await _summarize(channel, result)
        if summary is not None:
            await _deliver_inward(channel, result, summary)
    except Exception as e:  # noqa: BLE001 — the visit's task is gone; nothing else may die with the after-work; logged with the traceback
        log_exception(f"[Portal {result.visit_id}] the visit's summary broke off", e)


async def _summarize(channel: PortalChannel, result: VisitResult) -> str | None:
    """The summary of the visit, written by the agent the visit spoke with, in the visit's session: one task turn
    (the prompt of the plugin, the language of the turn) that carries ``VISIT_SUMMARY_KEY``, so the channel keeps
    its text out of the door. Returns what it answered, ``None`` when no answer came (logged)."""
    prompt = load_plugin_prompt(__file__, "visit_summary", door=result.door)
    outbound = await message_processor.process_inbound(InboundMessage(
        channel=channel.name, channel_id=result.visit_id,
        sender=plugin_text(PLUGIN_DIR, "portal_visit_summary_sender"), text=prompt, timestamp=datetime.now(),
        metadata={"wake_agent": result.agent, VISIT_DOOR_KEY: result.door, VISIT_SUMMARY_KEY: True}, task=True,
    ))
    if outbound is not None and outbound.metadata.get("calibration_gate"):
        # A calibration that started while the visit ran: the turn's answer is the gate's refusal, no summary of the
        # visit — nothing of it is handed inward.
        log_message(f"[Portal {result.visit_id}] the visit's summary is not made: a calibration is running", "info")
        return None
    if outbound is None or not outbound.text.strip():
        log_message(f"[Portal {result.visit_id}] the visit's summary has no answer from {result.agent}", "warning")
        return None
    return outbound.text


async def _deliver_inward(channel: PortalChannel, result: VisitResult, summary: str) -> None:
    """The summary to every row of the form's "message inward" table, within the form's hours (outside them it
    stays in the visit's session, logged). One row failing is a boundary of its own: it is logged with the
    traceback and the other rows still get theirs; a row the channel does not reach is logged as one."""
    hour = now_hour()
    from_hour, to_hour = config.setting(config.INWARD_FROM_HOUR), config.setting(config.INWARD_TO_HOUR)
    if not config.in_hours(hour, from_hour, to_hour):
        channel.channel_log(
            f"[Portal {result.visit_id}] the summary stays in the visit's session: {hour:02d}:00 is outside "
            f"the inward hours ({from_hour:g} to {to_hour:g})",
        )
        return
    for row in inward.inward_rows():
        try:
            delivered = await message_processor.deliver_text(
                str(row["channel"]), str(row["target"]), summary, sender=Sender.of_agent(result.agent),
                session_id=result.session_id,
                metadata={
                    "subject": plugin_text(PLUGIN_DIR, "portal_visit_subject", door=result.door),
                    "source": "portal",
                },
            )
        except Exception as e:  # noqa: BLE001 — one row's failure must not keep the other rows; logged
            log_exception(f"[Portal {result.visit_id}] the summary was not delivered to {row['channel']}", e)
            continue
        if not delivered:
            log_message(f"[Portal {result.visit_id}] the summary did not reach {row['channel']}", "warning")


async def say_at_the_door(
    channel: PortalChannel, door: str, visit_id: str, session_id: str, text: str, agent: str, bubble: str | None,
) -> None:
    """Say a text of an exchange at the door (a visit's sentence, or the question the tool asked), in the agent's
    voice; what is spoken is kept on the text's bubble in the exchange's session. The one way of the visits to the
    speaker: ``channel._say_at_door`` with the speech of the text."""
    label = f"Portal {door}"
    outbound = OutboundMessage(
        channel=channel.name, channel_id=visit_id, recipient="",
        text=text, parts=[ReplyPart(agent, text, bubble)], metadata={"session_id": session_id},
    )
    await channel._say_at_door(door, label, speech.spoken_samples(outbound, label))


def _session_title(key: str, door: str) -> str:
    """A session's title of an exchange at a door, in the portal's language: the text of ``key`` with the door and
    when the exchange began (the time's format with it — a date a resident reads, not one the code knows)."""
    when_format = plugin_i18n_text(PLUGIN_DIR, "portal_visit_time_format", config.language())
    when = datetime.now().strftime(when_format)
    return plugin_i18n_text(PLUGIN_DIR, key, config.language()).format(door=door, when=when)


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
        self.visit_id = f"{self.door}{VISIT_ID_SEPARATOR}{secrets.token_hex(6)}"
        started = time.monotonic()
        bubble = await asyncio.to_thread(
            message_processor.record_autonomous_turn,
            self.channel.name, self.visit_id, sender.name, self.greeting.text, sender=sender,
        )
        self.session_id = bubble.session_id
        await asyncio.to_thread(update_session_title, self.session_id, self._title())
        await self._say(self.greeting.text, agent, bubble.timestamp)
        sentences = await self._listen(agent, started)
        return VisitResult(self.door, self.visit_id, self.session_id, agent, sentences)

    def _title(self) -> str:
        """The session's title: the door and when the visit began, in the portal's language (``_session_title``)."""
        return _session_title("portal_visit_title", self.door)

    async def _say(self, text: str, agent: str, bubble: str | None) -> None:
        """Say a text of the visit at the door, in the agent's voice; what is spoken is kept on the text's bubble in
        the visit's session (``say_at_the_door``, the one way of the visits to the speaker)."""
        await say_at_the_door(self.channel, self.door, self.visit_id, self.session_id, text, agent, bubble)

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


# ── The question the tool asks at a door ────────────────────────────────────────────────────────────────────────────


async def ask_at_door(channel: PortalChannel, door: str, question: str, agent: str) -> AskResult:
    """The user's agent asks at the door ``door``: the question is spoken there in the agent's voice, the door
    listens for one answer within the form's answer wait, and the answer is the result — the caller's turn keeps
    running in its own session, nothing else of it is said at the door. Refused (``Conflict``) while a calibration
    runs (the speech would take exactly the GPU the measurement holds) or while something else runs at the door (a
    visit, or another question); an unknown door is the ``Missing`` of ``doors.door``. The ask runs as its own task
    under the door's entry in ``channel._visits``: no visit starts beside it, and the channel switched off ends it
    (the microphone closes with its listening). No pause begins after it — the pause is a visit's."""
    doors.door(door)     # the ask speaks and listens at this door: unknown is ``Missing``, no password ``Invalid``
    if door in channel._visits:
        raise Conflict("door_busy", catalog=PLUGIN_DIR, door=door)
    if calibration_gate.is_calibration_active():
        raise Conflict("door_calibrating", catalog=PLUGIN_DIR, door=door)
    channel.channel_log(f"[Portal {door}] the door is asked: {agent} speaks a question")
    ask_task = asyncio.create_task(_run_ask(channel, door, question, agent), name=f"portal-ask-{door}")
    channel._visits[door] = ask_task
    try:
        return await ask_task
    except asyncio.CancelledError:
        if ask_task.cancelled():
            # The ask was cancelled at the door itself (the channel went off, ``on_switched_off``): this caller is
            # not the one cancelled — the tool answers that the question broke off.
            raise Conflict("ask_switched_off", catalog=PLUGIN_DIR, door=door) from None
        # This ask's caller is gone (the turn was stopped): the question ends at the door too — the microphone
        # closes with its listening.
        ask_task.cancel()
        await asyncio.wait({ask_task})
        raise


async def _run_ask(channel: PortalChannel, door: str, question: str, agent: str) -> AskResult:
    """The question at the door as its own task: the session of the exchange (``record_autonomous_turn``, titled
    after the door and the time), the question spoken in the agent's voice, then the door listens for ONE answer
    within the form's answer wait — it goes into the session as the visitor's entry (``save_inbound_to_session``)
    and back to the caller as the result. The entry at the door is always removed here, also when the question
    breaks off; no pause begins."""
    ask_id = f"{door}{VISIT_ID_SEPARATOR}{secrets.token_hex(6)}"   # the visits' id shape: the retention keeps it with them
    sender = Sender.of_agent(agent)
    try:
        bubble = await asyncio.to_thread(
            message_processor.record_autonomous_turn,
            channel.name, ask_id, sender.name, question, sender=sender,
        )
        session_id = bubble.session_id
        await asyncio.to_thread(update_session_title, session_id, _session_title("portal_ask_title", door))
        await say_at_the_door(channel, door, ask_id, session_id, question, agent, bubble.timestamp)
        wait_s = config.setting_seconds(config.VISIT_ANSWER_WAIT_S)
        async with channel.listen(door) as listening:
            heard = await listening.next_utterance(timeout_s=wait_s)
        if heard is None:
            channel.channel_log(f"[Portal {door}] no answer within {wait_s:g} s")
            return AskResult(door, question, "", False, session_id)
        visitor = plugin_i18n_text(PLUGIN_DIR, "portal_visit_visitor", config.language())
        await asyncio.to_thread(
            message_processor.save_inbound_to_session,
            session_id,
            InboundMessage(channel=channel.name, channel_id=ask_id, sender=visitor, text=heard.text, timestamp=datetime.now()),
            message_processor.message_from_user(channel.name, ask_id, visitor),
            voice=None,
        )
        channel.channel_log(f"[Portal {door}] the question at the door was answered")
        return AskResult(door, question, heard.text, True, session_id)
    finally:
        channel._visits.pop(door, None)


# ── The answer after a recording from another channel ───────────────────────────────────────────────────────────────


def listen_for_reply(channel: PortalChannel, door: str, reply_to: tuple[str, str]) -> None:
    """The listening for ONE answer after a recording that came from another channel (``PortalChannel.play_recording``
    played it at the door, ``reply_to`` names the channel and the room it came from) — or the reason it does not
    start, logged: the form's switch off (an empty field is on), a calibration running (the answer's recognition would
    take exactly the GPU the measurement holds), or something else running at the door. It runs as its own task under
    the door's entry in ``channel._visits`` — one at most per door, ended when the channel is switched off
    (``on_switched_off``); no pause begins after it (the pause is a visit's)."""
    if not config.reply_listen_enabled():
        channel.channel_log(f"[Portal {door}] no listening after the recording: the switch for the answer is off")
        return
    if calibration_gate.is_calibration_active():
        channel.channel_log(f"[Portal {door}] no listening after the recording: a calibration is running")
        return
    if door in channel._visits:
        channel.channel_log(f"[Portal {door}] no listening after the recording: something runs at the door")
        return
    channel.channel_log(f"[Portal {door}] the door listens once for an answer to the recording")
    channel._visits[door] = asyncio.create_task(
        _run_reply_listen(channel, door, reply_to), name=f"portal-reply-{door}",
    )


async def _run_reply_listen(channel: PortalChannel, door: str, reply_to: tuple[str, str]) -> None:
    """The answer at the door as its own task: the door listens within the form's answer wait; what a visitor says
    goes back to ``reply_to`` (channel and room) as a recording (``_play_answer``). Nothing is answered at the door
    and nothing is recognised further: the answer is the visitor's voice. The entry at the door is always removed
    here, also when the listening breaks off."""
    reply_channel, reply_room = reply_to
    wait_s = config.setting_seconds(config.VISIT_ANSWER_WAIT_S)
    try:
        async with channel.listen(door) as listening:
            heard = await listening.next_utterance(timeout_s=wait_s)
        if heard is None:
            channel.channel_log(f"[Portal {door}] no answer within {wait_s:g} s")
            return
        await _play_answer(channel, door, reply_channel, reply_room, heard.utterance.pcm)
    except Exception as e:  # noqa: BLE001 — the task is a boundary of its own: nobody awaits it and nothing else may die with it; logged with the traceback
        log_exception(f"[Portal {door}] listening for the answer broke off", e)
    finally:
        channel._visits.pop(door, None)


async def _play_answer(channel: PortalChannel, door: str, reply_channel: str, reply_room: str, pcm: bytes) -> None:
    """The visitor's answer back to the room it came from: the samples as a WAV file (the microphone's format, 16 kHz
    mono 16 bit), played there by its channel (``play_recording_in_room``; ``reply_to`` names this door, so a channel
    that remembers its callers knows who answered). The label is the door's name. The file is gone afterwards, also
    when the playing fails — that is a boundary of its own: the announcement itself succeeded, the failure is logged
    with the traceback and nothing else dies with it."""
    label = door
    with tempfile.NamedTemporaryFile(suffix=".wav") as file:
        with wave.open(file.name, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(config.MIC_RATE)
            out.writeframes(pcm)
        try:
            await message_processor.play_recording_in_room(
                reply_channel, reply_room, file.name, label, reply_to=(channel.name, door),
            )
            channel.channel_log(f"[{label}] the answer was played back to {reply_channel} room {reply_room}")
        except Exception as e:  # noqa: BLE001 — boundary: the announcement itself succeeded; the answer's way back is its own; logged with the traceback
            log_exception(f"[{label}] the answer was not played back to {reply_channel} room {reply_room}", e)
