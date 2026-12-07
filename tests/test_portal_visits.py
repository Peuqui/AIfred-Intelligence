"""The visit at a door: a message with people (an alert that says who is there) is never spoken — it starts a visit
or it is dropped with its reason (the conversation off, the message's source not the door's, one already running at
the door, the pause after the last one, nobody addressed). The visit greets without a model, listens and answers (the
pong before every answer), ends by the form's sentences or its time with a farewell, by silence without one, and the
door's pause always begins when it is over. Everything at the door runs through the stand-ins of
``test_portal_channel.py`` (no camera, no TTS service, no microphone, no speech recognition); the turn behind the
answer is a stand-in too, which speaks its reply the way ``process_inbound`` does — through the channel's
``send_reply``, from the session the visit's messages route to."""

import asyncio
import re
import time
from collections.abc import Coroutine
from dataclasses import asdict
from datetime import datetime
from typing import Any

import pytest
from fake_portal_microphone import install_microphone, install_recognition, short_end_silence, stream, use_setting
from fake_tts_service import FakeTTSService, audio_frame, catalog_row, install_fake_service, summary_frame

from aifred.lib import message_processor as mp
from aifred.lib import speech_synthesis
from aifred.lib.credential_broker import broker
from aifred.lib.envelope import (
    ADDRESS_AS_STRANGER,
    ADDRESS_BY_NAME,
    ADDRESS_NOT,
    PEOPLE_METADATA_KEY,
    SOURCE_METADATA_KEY,
    InboundMessage,
    OutboundMessage,
    PersonPresent,
    ReplyPart,
)
from aifred.lib.routing_table import routing_table
from aifred.lib.session_storage import get_session_title, load_session
from aifred.plugins.channels import portal_channel
from aifred.plugins.channels.portal_channel import PortalChannel, backchannel, config, speech, visits
from aifred.plugins.channels.portal_channel.visits import VISIT_DOOR_KEY
from test_portal_channel import FRONT_DOOR, ONE_SECOND_OF_SPEECH, Door, fake_convert, save_doors

DOOR_SOURCE = "cam/rtsp_reolink"
ALERT_TEXT = "Gesicht erkannt"


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def known(name: str, greeting: str = "") -> PersonPresent:
    """A person the door greets by their name."""
    return PersonPresent(name, ADDRESS_BY_NAME, greeting)


def stranger() -> PersonPresent:
    """A person addressed like someone the door does not know."""
    return PersonPresent(None, ADDRESS_AS_STRANGER)


def alert(*people: PersonPresent, source: str | None = DOOR_SOURCE, room: str = "Portal") -> OutboundMessage:
    """What the alert bus hands the channel: a message with the people at the door and the source of the event."""
    metadata: dict = {PEOPLE_METADATA_KEY: [asdict(person) for person in people]}
    if source is not None:
        metadata[SOURCE_METADATA_KEY] = source
    return OutboundMessage(
        channel="portal", channel_id=room, recipient=room, text=ALERT_TEXT, metadata=metadata,
        parts=[ReplyPart("aifred", ALERT_TEXT)],
    )


def system_turn() -> InboundMessage:
    return InboundMessage(channel="portal", channel_id="Portal", sender="system", text="", timestamp=datetime.now())


def announcement(text: str = "Es hat geklingelt.") -> tuple[OutboundMessage, InboundMessage]:
    """A message without people, as the announce paths build it for the channel: a plain announcement."""
    return (
        OutboundMessage(channel="portal", channel_id="Portal", recipient="Portal", text=text, parts=[ReplyPart("aifred", text)]),
        InboundMessage(channel="portal", channel_id="Portal", sender="system", text="", timestamp=datetime.now()),
    )


def save_doors_with_source(source: str) -> None:
    save_doors({**FRONT_DOOR, "source": source})


def portal_env(key: str) -> str:
    """The environment variable of one of the plugin's form fields that is no ``config.SETTINGS`` key."""
    return broker.get_env_key(config.SERVICE, key)


class Clock:
    """The visit's clock as the test turns it (``visits.time``): ``monotonic`` reads ``now``."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


class Answering:
    """The turn behind ``process_inbound`` as a stand-in: it records what the visit handed it and speaks its answer
    the way the real one does — through the channel's ``send_reply``, from the session the visit's messages route
    to (the route of their ``channel_id``). ``clock``: the visit's clock, advanced once per answer, so a turn takes
    its time of the visit."""

    def __init__(self, channel: PortalChannel, clock: Clock | None = None, text: str = "Ich richte es aus.") -> None:
        self.channel = channel
        self.clock = clock
        self.text = text
        self.asked: list[InboundMessage] = []
        self.sessions: list[str] = []

    async def __call__(self, message: InboundMessage) -> OutboundMessage | None:
        self.asked.append(message)
        if self.clock is not None:
            self.clock.now += 9.0
        route = routing_table.get_route(message.channel, message.channel_id)
        session = route.session_id if route else ""
        self.sessions.append(session)
        outbound = OutboundMessage(
            channel=message.channel, channel_id=message.channel_id, recipient=message.sender,
            text=self.text, parts=[ReplyPart(message.metadata.get("wake_agent") or "aifred", self.text)],
            metadata={"session_id": session},
        )
        await self.channel.send_reply(outbound, message)
        return outbound


@pytest.fixture
def door(monkeypatch, tmp_path, portal_doors):
    """The door named Portal set up with its source of alerts, the fake TTS service behind the channel, the camera's
    speaker as ``Door``, every tone off, and the visit on with the agent AIfred (the voice the fake service has)."""
    save_doors_with_source(DOOR_SOURCE)
    monkeypatch.delenv("PORTAL_LANGUAGE", raising=False)
    use_setting(monkeypatch, config.LEAD_SILENCE_MS, 500)
    use_setting(monkeypatch, config.TAIL_SILENCE_MS, 500)
    use_setting(monkeypatch, config.ECHO_TAIL_MS, 800)
    for tone in config.TONES:          # the speech alone; the tests of the tones switch them on
        monkeypatch.setenv(tone.env_key, config.TONE_OFF)
    monkeypatch.setenv(portal_env(config.VISIT_ENABLED), config.VISIT_ON)
    monkeypatch.setenv(portal_env(config.VISIT_AGENT), "aifred")
    fake = FakeTTSService([catalog_row("xtts")])
    install_fake_service(monkeypatch, tmp_path, fake)
    monkeypatch.setattr(speech_synthesis, "convert_to_pcm", fake_convert)
    fake.script = [audio_frame(ONE_SECOND_OF_SPEECH) + summary_frame()]
    recorder = Door(fake)
    monkeypatch.setattr(portal_channel, "speak", recorder.speak)
    return recorder


@pytest.fixture
def logged(monkeypatch) -> list[str]:
    """The channel's log lines, as the test reads them (the reasons a message with people was dropped)."""
    lines: list[str] = []

    def channel_log(self: PortalChannel, message: str, level: str = "info") -> None:
        lines.append(message)

    monkeypatch.setattr(PortalChannel, "channel_log", channel_log)
    return lines


@pytest.fixture
def held_visits(monkeypatch) -> list[asyncio.Event]:
    """``Visit.run`` as a stub that holds every visit until its event is set: the tests of the trigger see a visit
    as running, without any of its parts (no speech, no microphone)."""
    held: list[asyncio.Event] = []

    async def hold(self: visits.Visit) -> visits.VisitResult:
        event = asyncio.Event()
        held.append(event)
        await event.wait()
        return visits.VisitResult(f"{self.door}#stub", "stub-session", 0)

    monkeypatch.setattr(visits.Visit, "run", hold)
    return held


def start_and_await(channel: PortalChannel, *people: PersonPresent) -> visits.VisitResult | None:
    """Start the visit an alert with these people begins and await its task."""

    async def scenario() -> visits.VisitResult | None:
        await channel.send_reply(alert(*people), system_turn())
        await asyncio.sleep(0)       # a tick for the visit's task: it runs until its first wait
        task = channel._visits["Portal"]
        return await task

    return run(scenario())


def mic_with_one_sentence(monkeypatch) -> None:
    """The microphone of the door as a script: background, one sentence of the visitor, background again."""
    short_end_silence(monkeypatch)
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch, "Ich suche Herrn Peuqui.")


# ---- a message with people is never spoken: it starts a visit ------------------------------------------------------


def test_a_message_with_people_starts_a_visit_and_is_never_spoken(door, monkeypatch):
    use_setting(monkeypatch, config.VISIT_MAX_SENTENCES, 1)
    mic_with_one_sentence(monkeypatch)
    channel = PortalChannel()
    monkeypatch.setattr(mp, "process_inbound", Answering(channel))
    result = start_and_await(channel, known("Anna"))
    assert result is not None and result.sentences == 1 and result.said_anything
    # The door speaks the greeting, the answer and the farewell — never what the alert said.
    assert [speak["text"] for speak in door.tts.speaks] == [
        config.greeting_known().replace("{name}", "Anna"), "Ich richte es aus.", config.farewell(),
    ]
    assert all(ALERT_TEXT not in speak["text"] for speak in door.tts.speaks)
    assert len(door.said) == 3


def test_a_message_with_people_is_not_spoken_when_the_conversation_is_off(door, monkeypatch, logged, held_visits):
    monkeypatch.delenv(portal_env(config.VISIT_ENABLED), raising=False)          # an empty field is off
    channel = PortalChannel()
    run(channel.send_reply(alert(known("Anna")), system_turn()))
    assert door.said == [] and door.tts.speaks == [] and "Portal" not in channel._visits
    assert logged and "switched off" in logged[0]


def test_a_message_of_another_source_starts_no_visit(door, monkeypatch, logged, held_visits):
    channel = PortalChannel()
    run(channel.send_reply(alert(known("Anna"), source="cam/other"), system_turn()))
    assert door.said == [] and door.tts.speaks == [] and "Portal" not in channel._visits
    assert "not the door's source" in logged[0]


def test_a_door_without_a_source_takes_no_message_as_a_visit(door, monkeypatch, logged, held_visits):
    save_doors_with_source("")                        # an empty column: the door is only announced to
    channel = PortalChannel()
    run(channel.send_reply(alert(known("Anna")), system_turn()))
    assert door.said == [] and "not the door's source" in logged[0]
    run(channel.send_reply(alert(known("Anna"), source=None), system_turn()))    # no source at all: neither
    assert door.said == [] and len(logged) == 2 and "Portal" not in channel._visits


def test_a_second_message_while_a_visit_runs_starts_no_second_visit(door, monkeypatch, logged, held_visits):
    async def scenario() -> None:
        channel = PortalChannel()
        await channel.send_reply(alert(known("Anna")), system_turn())
        await asyncio.sleep(0)       # a tick for the visit's task
        first = channel._visits["Portal"]
        await channel.send_reply(alert(known("Ben")), system_turn())
        assert channel._visits["Portal"] is first and len(logged) == 2 and "already running" in logged[1]
        held_visits[0].set()
        await first

    run(scenario())


def test_a_door_in_its_pause_takes_no_visit_and_takes_one_again_after_it(door, monkeypatch, logged, held_visits):
    async def scenario() -> None:
        channel = PortalChannel()
        await channel.send_reply(alert(known("Anna")), system_turn())
        await asyncio.sleep(0)       # a tick for the visit's task
        first = channel._visits["Portal"]
        held_visits[0].set()
        await first                                  # the visit is over: the pause of the form begins
        await channel.send_reply(alert(known("Ben")), system_turn())
        assert "Portal" not in channel._visits and "rests after its last visit" in logged[-1]
        channel._paused_until["Portal"] = time.monotonic() - 1
        await channel.send_reply(alert(known("Ben")), system_turn())
        await asyncio.sleep(0)       # a tick for the visit's task
        second = channel._visits["Portal"]
        held_visits[1].set()
        await second

    run(scenario())


# ---- who the door addresses ----------------------------------------------------------------------------------------


def test_a_person_not_to_address_is_passed_over():
    greeting = visits.who_to_greet([known("Anna"), PersonPresent("Bernd", ADDRESS_NOT)], 12)
    assert greeting is not None and greeting.names == "Anna"
    assert greeting.text == config.greeting_known().replace("{name}", "Anna")


def test_the_only_known_person_with_an_own_greeting_gets_it():
    greeting = visits.who_to_greet([known("Anna", "Hallo Anna, schön dich zu sehen!")], 12)
    assert greeting is not None and greeting.text == "Hallo Anna, schön dich zu sehen!" and greeting.names == "Anna"


@pytest.mark.parametrize("names, expected", [
    (["Anna", "Ben"], "Anna und Ben"),
    (["Anna", "Ben", "Carla"], "Anna, Ben und Carla"),
])
def test_known_people_are_greeted_together_in_the_language_of_the_door(names, expected):
    greeting = visits.who_to_greet([known(name) for name in names], 12)
    assert greeting is not None and greeting.names == expected
    assert greeting.text == config.greeting_known().replace("{name}", expected)


def test_known_people_are_greeted_together_with_the_and_of_their_language(monkeypatch):
    monkeypatch.setenv("PORTAL_LANGUAGE", "en")
    greeting = visits.who_to_greet([known("Anna"), known("Ben")], 12)
    assert greeting is not None and greeting.names == "Anna and Ben"
    assert greeting.text == config.greeting_known().replace("{name}", "Anna and Ben")


def test_a_stranger_is_greeted_only_within_the_hours():
    for hour, greeted in ((12, True), (7, True), (21, True), (6, False), (22, False), (23, False)):
        greeting = visits.who_to_greet([stranger()], hour)
        if greeted:
            assert greeting is not None and greeting.text == config.greeting_stranger()
            assert greeting.names == "Besucher"           # the visitor word of the portal's language
        else:
            assert greeting is None


def test_a_person_addressed_as_a_stranger_gets_the_stranger_greeting():
    greeting = visits.who_to_greet([PersonPresent("Anna", ADDRESS_AS_STRANGER)], 12)
    assert greeting is not None and greeting.text == config.greeting_stranger() and greeting.names == "Besucher"


def test_the_stranger_window_runs_over_midnight(monkeypatch):
    use_setting(monkeypatch, config.STRANGER_FROM_HOUR, 22)
    use_setting(monkeypatch, config.STRANGER_TO_HOUR, 6)
    assert visits.who_to_greet([stranger()], 23) is not None
    assert visits.who_to_greet([stranger()], 3) is not None
    assert visits.who_to_greet([stranger()], 12) is None
    assert visits.who_to_greet([stranger()], 6) is None


def test_from_equal_to_means_all_day(monkeypatch):
    use_setting(monkeypatch, config.STRANGER_FROM_HOUR, 7)
    use_setting(monkeypatch, config.STRANGER_TO_HOUR, 7)
    assert visits.who_to_greet([stranger()], 3) is not None
    assert visits.who_to_greet([stranger()], 23) is not None


def test_known_people_count_and_the_strangers_beside_them_no_extra():
    greeting = visits.who_to_greet([known("Anna"), stranger()], 23)      # outside the hours for strangers
    assert greeting is not None and greeting.names == "Anna"
    assert greeting.text == config.greeting_known().replace("{name}", "Anna")


def test_nobody_addressable_starts_no_visit():
    assert visits.who_to_greet([PersonPresent("Anna", ADDRESS_NOT), PersonPresent(None, ADDRESS_NOT)], 12) is None
    assert visits.who_to_greet([], 12) is None


@pytest.mark.parametrize("from_hour,to_hour,hour,inside", [
    (7, 22, 7, True), (7, 22, 21, True), (7, 22, 22, False), (7, 22, 6, False),
    (22, 6, 23, True), (22, 6, 3, True), (22, 6, 6, False), (22, 6, 21, False),
    (7, 7, 0, True), (7, 7, 23, True),
])
def test_the_hour_window_of_the_form_from_to_over_midnight_and_all_day(from_hour, to_hour, hour, inside):
    assert config.in_hours(hour, from_hour, to_hour) is inside


# ---- the flow of a visit -------------------------------------------------------------------------------------------


def test_the_door_greets_then_plays_the_pong_then_answers(door, monkeypatch):
    monkeypatch.delenv(config.HEARD_TONE.env_key, raising=False)                 # the pong on: the default
    use_setting(monkeypatch, config.VISIT_MAX_SENTENCES, 1)
    mic_with_one_sentence(monkeypatch)
    channel = PortalChannel()
    monkeypatch.setattr(mp, "process_inbound", Answering(channel))
    result = start_and_await(channel, known("Anna"))
    assert result is not None
    # The order at the door: the greeting, the pong (the tone of the form, whole), the answer, the farewell.
    assert len(door.said) == 4
    pong = speech.tone_samples(config.HEARD_TONE)
    lead = int(0.5 * backchannel.SEND_RATE)
    assert door.said[1][1][lead:lead + len(pong)] == pong
    assert max(door.said[2][1]) > 6000                   # the answer is speech, at the door of the visit
    assert door.said[2][0].host == "camera.test"
    assert [speak["text"] for speak in door.tts.speaks] == [
        config.greeting_known().replace("{name}", "Anna"), "Ich richte es aus.", config.farewell(),
    ]


def test_the_pong_off_makes_no_tone(door, monkeypatch):
    use_setting(monkeypatch, config.VISIT_MAX_SENTENCES, 1)
    mic_with_one_sentence(monkeypatch)
    channel = PortalChannel()
    monkeypatch.setattr(mp, "process_inbound", Answering(channel))
    start_and_await(channel, known("Anna"))
    assert len(door.said) == 3                           # the greeting, the answer, the farewell — no tone between
    assert max(door.said[1][1]) > 6000                   # the answer follows the greeting directly


def test_the_answer_is_a_turn_of_the_agent_at_the_door(door, monkeypatch):
    use_setting(monkeypatch, config.VISIT_MAX_SENTENCES, 1)
    mic_with_one_sentence(monkeypatch)
    channel = PortalChannel()
    answering = Answering(channel)
    monkeypatch.setattr(mp, "process_inbound", answering)
    result = start_and_await(channel, known("Anna"))
    assert result is not None
    (message,) = answering.asked
    assert message.channel == "portal" and message.channel_id == result.visit_id
    assert message.channel_id.startswith("Portal#")
    assert message.sender == "Anna" and message.text == "Ich suche Herrn Peuqui."
    assert message.metadata["wake_agent"] == "aifred" and message.metadata[VISIT_DOOR_KEY] == "Portal"


def test_the_answer_lands_in_the_same_session_as_the_greeting(door, monkeypatch):
    use_setting(monkeypatch, config.VISIT_MAX_SENTENCES, 1)
    mic_with_one_sentence(monkeypatch)
    channel = PortalChannel()
    answering = Answering(channel)
    monkeypatch.setattr(mp, "process_inbound", answering)
    result = start_and_await(channel, known("Anna"))
    assert result is not None
    route = routing_table.get_route("portal", result.visit_id)
    assert route is not None and route.session_id == result.session_id == answering.sessions[0]


def test_the_visit_session_is_titled_after_the_door_and_holds_the_greeting(door, monkeypatch):
    use_setting(monkeypatch, config.VISIT_MAX_SENTENCES, 1)
    mic_with_one_sentence(monkeypatch)
    channel = PortalChannel()
    monkeypatch.setattr(mp, "process_inbound", Answering(channel))
    result = start_and_await(channel, known("Anna"))
    assert result is not None
    title = get_session_title(result.session_id)
    assert title is not None and re.fullmatch(r"Besuch an Portal, \d{2}\.\d{2}\.\d{4} \d{2}:\d{2}", title)
    session = load_session(result.session_id)
    assert session is not None
    entries = session["data"]["chat_history"]
    assert entries[0]["content"] == config.greeting_known().replace("{name}", "Anna") and entries[0]["voice"] == "aifred"
    assert entries[-1]["content"] == config.farewell()      # the farewell is recorded in the session too


def test_silence_ends_the_visit_without_a_farewell(door, monkeypatch):
    short_end_silence(monkeypatch)
    use_setting(monkeypatch, config.VISIT_ANSWER_WAIT_S, 2)
    install_microphone(monkeypatch, stream([(-50.0, 3.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch)
    channel = PortalChannel()
    monkeypatch.setattr(mp, "process_inbound", Answering(channel))
    result = start_and_await(channel, known("Anna"))
    assert result is not None and result.sentences == 0 and not result.said_anything
    assert [speak["text"] for speak in door.tts.speaks] == [config.greeting_known().replace("{name}", "Anna")]
    assert len(door.said) == 1                           # the greeting, and nothing after it


def test_the_visit_ends_when_its_time_is_up_with_a_farewell(door, monkeypatch):
    use_setting(monkeypatch, config.VISIT_MAX_DURATION_S, 10)
    use_setting(monkeypatch, config.VISIT_ANSWER_WAIT_S, 2)
    mic_with_one_sentence(monkeypatch)
    clock = Clock()
    monkeypatch.setattr(visits, "time", clock)
    channel = PortalChannel()
    monkeypatch.setattr(mp, "process_inbound", Answering(channel, clock=clock))     # the turn takes 9 s of the visit
    result = start_and_await(channel, known("Anna"))
    assert result is not None and result.sentences == 1
    assert door.tts.speaks[-1]["text"] == config.farewell()                         # the visit ran into its time: farewell
    assert len(door.said) == 3                           # the greeting, the answer, the farewell (the pong is off)


def test_an_error_in_the_visit_is_logged_and_the_pause_starts_anyway(door, monkeypatch, logged):
    mic_with_one_sentence(monkeypatch)
    errors: list[tuple[str, Exception]] = []
    monkeypatch.setattr(visits, "log_exception", lambda message, error: errors.append((message, error)))

    async def failing(message: InboundMessage) -> None:
        raise RuntimeError("the turn broke off")

    monkeypatch.setattr(mp, "process_inbound", failing)
    channel = PortalChannel()
    result = start_and_await(channel, known("Anna"))
    assert result is None
    (message, error) = errors[0]
    assert "Portal" in message and isinstance(error, RuntimeError)
    assert "Portal" not in channel._visits
    assert time.monotonic() < channel._paused_until["Portal"]                # the pause of the form began
    run(channel.send_reply(alert(known("Ben")), system_turn()))
    assert "Portal" not in channel._visits and "rests after its last visit" in logged[-1]


# ---- the reply of a visit, and the messages without people ----------------------------------------------------------


def test_the_reply_of_a_visit_is_spoken_at_the_door_the_messages_name(door):
    outbound = OutboundMessage(
        channel="portal", channel_id="Portal#abc123", recipient="Anna",
        text="Er ist nicht zu Hause.", parts=[ReplyPart("aifred", "Er ist nicht zu Hause.")],
    )
    original = InboundMessage(
        channel="portal", channel_id="Portal#abc123", sender="Anna", text="Ist er da?",
        timestamp=datetime.now(), metadata={VISIT_DOOR_KEY: "Portal"},
    )
    run(PortalChannel().send_reply(outbound, original))
    assert door.said[0][0].host == "camera.test"


def test_a_message_without_people_is_spoken_as_before(door):
    outbound, original = announcement()
    run(PortalChannel().send_reply(outbound, original))
    assert door.tts.speaks[0]["text"] == "Es hat geklingelt." and len(door.said) == 1
