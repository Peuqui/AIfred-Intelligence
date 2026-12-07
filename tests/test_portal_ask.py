"""The question the user's agent asks at a door (the tool ``portal_ask_at_door``, ``visits.ask_at_door``): the
question is spoken at the door in the calling agent's voice, the door listens for one answer within the form's
answer wait, and the answer goes back as the tool's result — the exchange stands in a session of its own, the
door is occupied while the question runs (no visit starts beside it) and free again after it, without a pause.
Everything at the door runs through the stand-ins of ``test_portal_channel.py`` and ``test_portal_visits.py``
(no camera, no TTS service, no microphone, no speech recognition); the tool is run through its executor, as the
toolkit calls it."""

import asyncio
import json
import re
import time
from typing import Any

import pytest
from fake_portal_microphone import (
    FakeMicrophone,
    install_microphone,
    install_recognition,
    short_end_silence,
    stream,
    use_setting,
)

from aifred.lib import calibration_gate
from aifred.lib.function_calling import Tool
from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_COMMUNICATE
from aifred.lib.session_storage import get_session_title, load_session
from aifred.lib.user_error import Conflict, Missing
from aifred.plugins.channels.portal_channel import PortalChannel, config
from test_portal_channel import until
from test_portal_visits import (
    agents,
    alert,
    door,
    held_visits,
    logged,
    mic_with_one_sentence,
    run,
    system_turn,
    known,
)

QUESTION = "Was kann ich für Sie tun?"
ANSWER = "Ich suche Herrn Peuqui."

# The fixtures of the visits, used by the tests below. pytest resolves an imported fixture's own arguments in
# the module of the test that uses it — hence ``agents`` (``door``'s argument) is imported here as well.
_VISIT_FIXTURES = (agents, door, held_visits, logged)


def ask_context() -> PluginContext:
    """The tool context of the user's session: their agent calls the tool from the browser."""
    return PluginContext(agent_id="aifred", lang="de", session_id="browser-session")


def ask_tool(channel: PortalChannel) -> Tool:
    """The ``portal_ask_at_door`` tool as the tests run it: the one the channel offers in that context."""
    (tool,) = [tool for tool in channel.get_tools(ask_context()) if tool.name == "portal_ask_at_door"]
    return tool


def quiet_microphone(monkeypatch, wait_s: float) -> None:
    """The door's microphone as a script that hears nobody: background only, the ask waits ``wait_s`` for nothing."""
    short_end_silence(monkeypatch)
    use_setting(monkeypatch, config.VISIT_ANSWER_WAIT_S, wait_s)
    install_microphone(monkeypatch, stream([(-50.0, 30.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch)


def ask(channel: PortalChannel, door_name: str = "Portal", question: str = QUESTION) -> dict[str, Any]:
    """The tool's result as the model reads it: the JSON of one call."""
    result: dict[str, Any] = json.loads(run(ask_tool(channel).executor(door=door_name, question=question)))
    return result


# ---- the question is spoken, the answer comes back ------------------------------------------------------------------


def test_the_question_is_spoken_and_the_answer_comes_back_in_a_new_visit_session(door, monkeypatch):
    mic_with_one_sentence(monkeypatch)       # background, one sentence of the visitor, background again
    channel = PortalChannel()
    result = ask(channel)
    assert result["door"] == "Portal" and result["question"] == QUESTION
    assert result["heard"] is True and result["answer"] == ANSWER
    assert result["session_id"]
    # The door spoke only the question — the answer is the tool's result, nothing of it is said at the door.
    assert [speak["text"] for speak in door.tts.speaks] == [QUESTION]
    # The exchange stands in its own new session, titled after the door and the time.
    title = get_session_title(result["session_id"])
    assert title is not None and re.fullmatch(r"An der Tür gefragt: Portal, \d{2}\.\d{2}\.\d{4} \d{2}:\d{2}", title)
    session = load_session(result["session_id"])
    assert session is not None
    entries = session["data"]["chat_history"]
    assert len(entries) == 2
    assert entries[0]["content"] == QUESTION and entries[0]["voice"] == "aifred"
    assert entries[-1]["content"] == ANSWER and entries[-1]["agent_display_name"] == "Portal · Besucher"
    assert all(microphone.closed for microphone in FakeMicrophone.opened)      # the microphone is closed again


def test_no_answer_within_the_wait_is_said_in_the_result_not_an_error(door, monkeypatch):
    quiet_microphone(monkeypatch, wait_s=2)
    channel = PortalChannel()
    result = ask(channel, question="Ist da jemand?")
    assert result["heard"] is False and result["answer"] == ""
    assert [speak["text"] for speak in door.tts.speaks] == ["Ist da jemand?"]
    session = load_session(result["session_id"])
    assert session is not None and len(session["data"]["chat_history"]) == 1    # the question, and no visitor's entry
    assert all(microphone.closed for microphone in FakeMicrophone.opened)


# ---- refusals -------------------------------------------------------------------------------------------------------


def test_an_ask_is_refused_while_a_visit_runs_and_nothing_is_spoken(door, held_visits):
    async def scenario() -> None:
        channel = PortalChannel()
        await channel.send_reply(alert(known("Anna")), system_turn())
        await asyncio.sleep(0)       # a tick for the visit's task
        visit = channel._visits["Portal"]
        with pytest.raises(Conflict, match="already running"):
            await ask_tool(channel).executor(door="Portal", question=QUESTION)
        assert door.tts.speaks == [] and door.said == []       # nothing was said at the door
        assert channel._visits["Portal"] is visit              # the visit still holds the door
        held_visits[0].set()
        await visit

    run(scenario())


def test_an_ask_is_refused_while_a_calibration_runs(door, monkeypatch):
    """The GPUs belong to the calibration: the question is speech, it would take exactly the card the measurement
    holds."""
    monkeypatch.setattr(calibration_gate, "is_calibration_active", lambda: True)
    channel = PortalChannel()
    with pytest.raises(Conflict, match="calibration"):
        ask(channel)
    assert door.tts.speaks == [] and door.said == []


def test_an_ask_at_an_unknown_door_is_refused(door):
    channel = PortalChannel()
    with pytest.raises(Missing, match="Keller"):
        ask(channel, door_name="Keller")
    assert door.tts.speaks == [] and door.said == []


# ---- the door while and after the question --------------------------------------------------------------------------


def test_while_the_question_runs_no_visit_starts_at_the_door(door, monkeypatch, logged):
    quiet_microphone(monkeypatch, wait_s=2)

    async def scenario() -> dict[str, Any]:
        channel = PortalChannel()
        asking = asyncio.create_task(ask_tool(channel).executor(door="Portal", question=QUESTION))
        await until(lambda: FakeMicrophone.opened)       # the question is spoken, the door listens: the ask holds it
        assert "Portal" in channel._visits
        await channel.send_reply(alert(known("Anna")), system_turn())
        assert "already running" in logged[-1]           # the visit is dropped: the question keeps the door
        assert "Portal" in channel._visits
        result: dict[str, Any] = json.loads(await asking)
        return result

    result = run(asyncio.wait_for(scenario(), 20))
    assert result["heard"] is False


def test_after_the_question_the_door_is_free_again_and_rests_not(door, monkeypatch, held_visits):
    quiet_microphone(monkeypatch, wait_s=2)
    channel = PortalChannel()
    result = ask(channel, question="Ist da jemand?")
    assert result["heard"] is False
    assert "Portal" not in channel._visits and "Portal" not in channel._paused_until     # no pause after a question

    async def scenario() -> None:
        await channel.send_reply(alert(known("Anna")), system_turn())
        await asyncio.sleep(0)       # a tick for the visit's task
        task = channel._visits["Portal"]
        held_visits[0].set()
        await task

    run(scenario())                  # a visit starts again at once


def test_the_microphone_closes_also_when_the_ask_breaks_off(door, monkeypatch):
    short_end_silence(monkeypatch)                   # the utterance ends within the script's trailing background
    use_setting(monkeypatch, config.VISIT_ANSWER_WAIT_S, 5)
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch)                 # no answers: the recognition fails when the utterance is there
    channel = PortalChannel()
    with pytest.raises(IndexError):
        ask(channel)
    assert all(microphone.closed for microphone in FakeMicrophone.opened)
    assert "Portal" not in channel._visits           # the door is free again, also after a break-off


# ---- the tool -------------------------------------------------------------------------------------------------------


def test_the_tool_is_offered_with_the_communicate_tier():
    (tool,) = [tool for tool in PortalChannel().get_tools(ask_context()) if tool.name == "portal_ask_at_door"]
    assert tool.tier == TIER_COMMUNICATE and tool.outbound_channel == "portal"
    assert set(tool.parameters["properties"]) == {"door", "question"}
    assert tool.parameters["required"] == ["door", "question"]
