"""The server turn (lib/turn_service.py) without a model: the LLM calls are stand-ins, the session
file, event hub, routing, bubble building, cancellation and title run for real."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from fake_lineups import choose_mode
from fake_tuning import default_agents_tuning

from fake_reading import FakeReading
from test_tool_loop import FakeBackend, end

from agent_fixtures import raw_test_agents
from aifred.lib import (
    audio_processing,
    reply_speech,
    session_events,
    session_storage,
    turn_images,
    turn_service,
    vision_routing,
    vision_utils,
)
from aifred.lib.llm_pipeline import PipelineResult, run_llm_stream
from aifred.backends.base import LLMMessage
from aifred.backends.round_pieces import TextDelta, ToolCall
from aifred.lib.function_calling import Tool, ToolKit
from aifred.lib.model_gate import model_gate
from aifred.lib.plugin_base import BaseChannel
from aifred.lib.runtime_settings import RuntimeSettings

SESSION = "d" * 32


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """A session on disk and every model call replaced; ``world["chunks"]`` is what the model streams."""
    from aifred.lib import (
        agent_memory,
        calibration_gate,
        llm_client,
        session_title,
        llm_pipeline,
        runtime_settings,
    )
    from aifred.lib import context_window

    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path)
    session_storage._session_meta_cache.clear()
    session_storage.save_session(SESSION, {"data": {"chat_history": [], "llm_history": []}}, owner="ki")
    session_events._channels.pop(SESSION, None)

    view = RuntimeSettings(
        backend_type="ollama", backend_url="http://x", ui_language="de",
        enable_tts=False, automatik_model_id="", agent_tuning=default_agents_tuning(),
        tts_autoplay=False, tts_agents={}, max_debate_rounds=3, consensus_type="majority",
    )
    view.agent_tuning["aifred"].model_id = "qwen3:8b"
    world: dict[str, Any] = {"chunks": [{"type": "content", "text": "Hallo "}, {"type": "content", "text": "Peuqui."}],
                             "titles": [], "block": None, "view": view, "requests": [], "options": [], "title_calls": [],
                             "memory": [], "order": [], "stream_kwargs": [], "monkeypatch": monkeypatch}

    async def intent(_session_id: str, _view: Any, _client: Any, _text: str) -> turn_service._Intent:
        return world.get("intent") or turn_service._Intent(None, "de", {}, False, 0.0)

    async def no_compression(*_args: Any) -> None:
        return None

    async def toolkit(*_args: Any, **kwargs: Any) -> tuple[str, Any]:
        """As prepare_agent_toolkit: the memory tools only when the session keeps memory."""
        from aifred.lib.function_calling import Tool, ToolKit

        world["memory"].append(kwargs["memory_enabled"])
        if not kwargs["memory_enabled"]:
            return "", None
        return "", ToolKit(tools=[Tool(name="store_memory", description="x", parameters={}, executor=lambda **_: "ok")])

    async def stream(*args: Any, **_kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        world["requests"].append(args[2])     # the messages of the call
        world["options"].append(args[3])
        world["stream_kwargs"].append(_kwargs)
        text = ""
        for chunk in world["chunks"]:
            text += chunk["text"]
            yield chunk
            if world["block"] is not None:
                world["streamed"].set()
                await world["block"].wait()
        yield {"type": "pipeline_result", "result": PipelineResult(text=text, answer_text=text, text_clean=text)}

    async def title(user_text: str, reply: str, *_args: Any, **kwargs: Any) -> str:
        world["titles"].append((user_text, reply))
        world["order"].append("title")
        world["title_calls"].append((kwargs["model_override"], kwargs["num_ctx_override"]))
        return "Begrüßung"

    class _Client:
        def __init__(self, **_kwargs: Any) -> None: ...
        async def close(self) -> None: ...

    monkeypatch.setattr(runtime_settings, "load_runtime_settings", lambda: view)
    monkeypatch.setattr(calibration_gate, "is_calibration_active", lambda: world.get("calibrating", False))
    monkeypatch.setattr(turn_service, "_detect_intent", intent)
    monkeypatch.setattr(turn_service, "_compress", no_compression)
    monkeypatch.setattr(agent_memory, "prepare_agent_toolkit", toolkit)
    monkeypatch.setattr(llm_pipeline, "run_llm_stream", stream)
    monkeypatch.setattr(llm_client, "LLMClient", _Client)
    monkeypatch.setattr(session_title, "generate_session_title", title)
    monkeypatch.setattr(context_window, "get_agent_num_ctx", lambda *_args: (32768, "test"))
    yield world
    session_storage._session_meta_cache.clear()
    session_events._channels.pop(SESSION, None)
    reply_speech._readings.pop(SESSION, None)


def _kinds() -> list[str]:
    return [event.kind for event in session_events.replay_after(SESSION, 0) if event.kind != "debug"]


def _data() -> dict[str, Any]:
    session = session_storage.load_session(SESSION)
    assert session is not None
    data: dict[str, Any] = session["data"]
    return data


async def _turn(text: str) -> None:
    await turn_service.run_turn(turn_service.TurnRequest(SESSION, text))


def test_a_turn_saves_both_entries_and_tells_the_clients(world: dict[str, Any]) -> None:
    asyncio.run(_turn("Hallo AIfred"))
    data = _data()
    assert [entry["role"] for entry in data["chat_history"]] == ["user", "assistant"]
    assert data["chat_history"][0]["content"] == "Hallo AIfred"
    assert "Hallo Peuqui." in data["chat_history"][1]["content"]
    assert data["llm_history"][0]["content"].endswith("Hallo AIfred")       # stamped user turn
    assert data["llm_history"][1]["content"] == "[AIFRED]: Hallo Peuqui."
    kinds = _kinds()
    assert "token" in kinds
    assert [kind for kind in kinds if kind not in ("token", "session_title")] == [
        "turn_started", "agent_started", "message_added", "turn_finished",
    ]
    finished = [e for e in session_events.replay_after(SESSION, 0) if e.kind == "turn_finished"]
    assert finished[0].data["status"] == "done"


def test_the_first_exchange_gets_a_title(world: dict[str, Any]) -> None:
    asyncio.run(_turn("Hallo AIfred"))
    assert world["titles"] == [(_data()["llm_history"][0]["content"], "Hallo Peuqui.")]
    assert "session_title" in _kinds()


def test_the_title_is_made_before_a_waiting_turn_with_other_models_gets_its_place(world: dict[str, Any]) -> None:
    """A title that queued up again behind another session's turn made the backend swap the models twice
    (16.11.2026: 8:54 min lost): the turn keeps its place until its title is made."""
    async def other_session() -> None:
        async with model_gate().hold(frozenset({"fremdes-modell"}), label="other"):
            world["order"].append("other turn")

    async def scenario() -> None:
        world["block"] = asyncio.Event()
        world["streamed"] = asyncio.Event()
        task = turn_service.start_turn(turn_service.TurnRequest(SESSION, "Hallo AIfred"))
        await world["streamed"].wait()
        waiting = asyncio.create_task(other_session())   # arrives while the turn answers, waits at the gate
        await asyncio.sleep(0)
        world["block"].set()
        await task
        await waiting

    asyncio.run(scenario())
    assert world["order"] == ["title", "other turn"]
    assert not model_gate()._running


def test_the_title_comes_from_the_model_that_just_answered(world: dict[str, Any]) -> None:
    world["view"].agent_tuning["sokrates"].model_id = "qwen3:4b"
    world["intent"] = turn_service._Intent("sokrates", "de", {}, False, 0.0)
    asyncio.run(_turn("Sokrates, hallo"))
    assert world["title_calls"] == [("qwen3:4b", 32768)]        # loaded already, nothing reloads


def test_each_agent_thinks_as_its_own_row_says(world: dict[str, Any]) -> None:
    # Peuqui 07.11.2026: AIfred's thinking choice does not apply to the other agents.
    world["view"].agent_tuning["aifred"].thinking_by_model = {"qwen3:8b": "on"}
    world["view"].agent_tuning["sokrates"].thinking_by_model = {"qwen3:8b": "off"}
    world["intent"] = turn_service._Intent("sokrates", "de", {}, False, 0.0)
    asyncio.run(_turn("Sokrates, was meinst du?"))
    world["intent"] = turn_service._Intent("aifred", "de", {}, False, 0.0)
    asyncio.run(_turn("AIfred, und du?"))
    assert [options.enable_thinking for options in world["options"]] == [False, True]


def test_an_incognito_session_answers_without_the_agents_memory(world: dict[str, Any]) -> None:
    asyncio.run(_turn("Hallo"))
    session_storage.update_session_config(SESSION, incognito=True)
    asyncio.run(_turn("Und jetzt?"))
    assert world["memory"] == [True, False]
    system_prompts = [request[0]["content"] for request in world["requests"]]
    assert len(system_prompts[1]) < len(system_prompts[0])        # no memory layer in the prompt
    assert any("Incognito" in line for line in _data()["debug_messages"])


def test_the_tools_get_the_conversation_of_the_session(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    # The web search ranks its hits against it; until 08.11.2026 a server turn gave the tools none.
    from aifred.lib import agent_memory

    histories: list[list[dict[str, Any]]] = []

    async def toolkit(*_args: Any, **kwargs: Any) -> tuple[str, None]:
        histories.append(kwargs["llm_history"])
        return "", None

    monkeypatch.setattr(agent_memory, "prepare_agent_toolkit", toolkit)
    asyncio.run(_turn("Wer war Kant?"))
    asyncio.run(_turn("Und sein Hauptwerk?"))
    assert [entry["role"] for entry in histories[1][:2]] == ["user", "assistant"]
    assert "Kant" in histories[1][0]["content"]


def test_a_turn_during_calibration_is_rejected_and_saves_nothing(world: dict[str, Any]) -> None:
    world["calibrating"] = True
    asyncio.run(_turn("Hallo"))
    assert _data()["chat_history"] == []
    assert _kinds() == ["turn_rejected", "turn_finished"]


def test_a_mode_the_server_does_not_offer_is_refused(world: dict[str, Any]) -> None:
    # devils_advocate is no longer offered (config.MULTI_AGENT_MODES); an old session may still hold it.
    session_storage.update_session_config(SESSION, multi_agent_mode="devils_advocate")
    asyncio.run(_turn("Hallo"))
    rejected = [e for e in session_events.replay_after(SESSION, 0) if e.kind == "turn_rejected"]
    assert rejected[0].data["reason"] == "mode"
    assert [entry["role"] for entry in _data()["chat_history"]] == ["user"]


def test_an_address_sticks_to_the_session(world: dict[str, Any]) -> None:
    world["intent"] = turn_service._Intent("sokrates", "de", {}, False, 0.0)
    asyncio.run(_turn("Sokrates, was meinst du?"))
    assert session_storage.get_session_config(SESSION)["active_agent"] == "sokrates"
    assert _data()["llm_history"][1]["content"].startswith("[SOKRATES]: ")
    assert "session_config" in _kinds()


def test_a_pure_mode_switch_is_confirmed_without_an_answer(world: dict[str, Any]) -> None:
    world["intent"] = turn_service._Intent(None, "de", {"active_agent": "salomo"}, True, 0.0)
    asyncio.run(_turn("Wechsle zu Salomo"))
    entry = _data()["chat_history"][-1]
    assert (entry["agent"], entry["mode"]) == ("system", "mode_switch")
    assert "agent_started" not in _kinds()


def test_a_cancelled_turn_keeps_the_streamed_text(world: dict[str, Any]) -> None:
    async def scenario() -> None:
        world["block"] = asyncio.Event()
        world["streamed"] = asyncio.Event()
        task = turn_service.start_turn(turn_service.TurnRequest(SESSION, "Erzähl"))
        await world["streamed"].wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    reply = _data()["chat_history"][-1]
    assert reply["role"] == "assistant" and reply["content"].startswith("Hallo ")
    finished = [e for e in session_events.replay_after(SESSION, 0) if e.kind == "turn_finished"]
    assert finished[0].data["status"] == "cancelled"


def test_a_message_waits_behind_a_running_turn_and_starts_after_it(world: dict[str, Any]) -> None:
    seen: list[str] = []

    async def scenario() -> None:
        world["block"] = asyncio.Event()
        world["streamed"] = asyncio.Event()
        async with session_events.subscribe(SESSION) as (_, queue):   # a client that stays connected
            assert turn_service.submit_turn(turn_service.TurnRequest(SESSION, "Erste Frage")) is False
            await world["streamed"].wait()
            assert turn_service.submit_turn(turn_service.TurnRequest(SESSION, "Zweite Frage")) is True
            world["block"].set()
            world["block"] = None
            while len([kind for kind in seen if kind == "turn_finished"]) < 2:
                seen.append((await asyncio.wait_for(queue.get(), timeout=5)).kind)

    asyncio.run(scenario())
    assert [e["content"] for e in _data()["chat_history"] if e["role"] == "user"] == ["Erste Frage", "Zweite Frage"]
    assert [e["role"] for e in _data()["chat_history"]] == ["user", "assistant", "user", "assistant"]
    assert seen.index("message_queued") < seen.index("turn_finished")   # queued while the first one ran


@pytest.fixture
def speaking(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Replies are read aloud; the reading is a stand-in that is over when the text is."""
    world["view"].enable_tts = True
    world["view"].tts_autoplay = True
    FakeReading.made.clear()
    monkeypatch.setattr(FakeReading, "ends_on_finish", True)
    monkeypatch.setattr(reply_speech, "BrowserReading", FakeReading)
    monkeypatch.setattr(audio_processing, "save_audio_to_session", lambda urls, sid: f"/_upload/audio/{sid}/reply.wav")
    return world


def test_a_reply_read_aloud_gets_its_audio_when_the_reading_is_over(speaking: dict[str, Any]) -> None:
    async def scenario() -> None:
        await _turn("Hallo AIfred")
        await reply_speech._readings[SESSION].settled()

    asyncio.run(scenario())
    assert FakeReading.made[0].fed == ["Hallo ", "Peuqui."]
    reply = _data()["chat_history"][-1]
    assert reply["has_audio"] and reply["metadata"]["audio_urls"] == [f"/_upload/audio/{SESSION}/reply.wav"]
    updated = [e for e in session_events.replay_after(SESSION, 0) if e.kind == "message_updated"]
    assert updated[0].data["entry"]["timestamp"] == reply["timestamp"]


def test_a_cancelled_reply_is_not_read_to_its_end(speaking: dict[str, Any]) -> None:
    async def scenario() -> None:
        speaking["block"] = asyncio.Event()
        speaking["streamed"] = asyncio.Event()
        task = turn_service.start_turn(turn_service.TurnRequest(SESSION, "Erzähl"))
        await speaking["streamed"].wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    reading = FakeReading.made[0]
    assert reading.aborted and not reading.finished
    assert not _data()["chat_history"][-1]["has_audio"]          # the interrupted bubble keeps no audio


# ── Images ───────────────────────────────────────────────────────────────


@pytest.fixture
def picture(world: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """An image uploaded for the next message; the description is a stand-in."""
    directory = tmp_path / "upload" / "images"
    monkeypatch.setattr(vision_utils, "UPLOAD_IMAGES_DIR", directory)
    (directory / SESSION).mkdir(parents=True)
    (directory / SESSION / "hund.jpg").write_bytes(b"\xff\xd8bild")
    world["described"] = []

    async def describe(images: Any, question: str, lang: str, model: str, _settings: Any) -> str:
        world["described"].append((model, question))
        return "Ein brauner Hund auf einer Wiese."

    monkeypatch.setattr(turn_images, "describe_images", describe)
    return f"/_upload/images/{SESSION}/hund.jpg"


def _seeing(monkeypatch: pytest.MonkeyPatch, model: str | None) -> None:
    """``model`` describes the images; None: the model that answers sees them itself."""
    monkeypatch.setattr(vision_routing, "sees_images_itself", lambda _main: model is None)
    monkeypatch.setattr(
        vision_routing, "image_describer", lambda main: vision_routing.Describer(model or main, evicts_chat_model=False),
    )


def _image_turn(text: str, url: str) -> None:
    async def scenario() -> None:
        await turn_service.run_turn(turn_service.TurnRequest(SESSION, text, images=(url,)))
        await asyncio.sleep(0)

    asyncio.run(scenario())


def test_an_agent_that_sees_gets_the_image_in_its_request_and_the_history_only_its_url(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeing(monkeypatch, None)
    _image_turn("Was ist das?", picture)
    question = world["requests"][0][-1]["content"]
    assert [part["type"] for part in question] == ["image_url", "text"]
    assert "Was ist das?" in question[1]["text"] and picture in question[1]["text"]
    assert world["described"] == []
    user, reply = _data()["llm_history"]
    assert picture in user["content"] and "base64" not in user["content"]
    assert reply["content"] == "[AIFRED]: Hallo Peuqui."
    assert _data()["chat_history"][0]["content"] == "Was ist das?"       # the text as typed, no markup of the image
    assert _data()["chat_history"][0]["metadata"]["images"] == [{"name": "hund.jpg", "url": picture}]


def test_an_agent_that_sees_alone_gets_no_describer_chosen(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeing(monkeypatch, None)

    def never(_main: str) -> vision_routing.Describer:
        raise AssertionError("the agent sees the image itself, nobody is asked to describe it")

    monkeypatch.setattr(vision_routing, "image_describer", never)
    _image_turn("Was ist das?", picture)
    assert world["described"] == []


def test_a_debate_hands_the_description_to_the_describer_list_even_when_the_main_model_sees(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In a debate no agent gets the image, the describer is only a describer: the list goes before the main model."""
    _seeing(monkeypatch, None)
    monkeypatch.setattr(vision_routing, "image_describer", lambda _main: vision_routing.Describer("Box/Big-VL", False))
    choose_mode(SESSION, "critical_review")
    _image_turn("Was ist das?", picture)
    assert [model for model, _question in world["described"]] == ["Box/Big-VL"]


def test_a_model_that_cannot_see_answers_from_a_description_in_the_user_turn(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeing(monkeypatch, "qwen3-vl:8b")
    _image_turn("Was ist das?", picture)
    assert world["described"] == [("qwen3-vl:8b", "Was ist das?")]
    question = world["requests"][0][-1]["content"]
    assert isinstance(question, str) and "Ein brauner Hund auf einer Wiese." in question
    assert "Ein brauner Hund auf einer Wiese." in _data()["llm_history"][0]["content"]   # later turns know it too


def test_the_description_of_the_images_is_a_phase_the_pages_see_until_it_is_done(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeing(monkeypatch, "qwen3-vl:8b")
    seen: list[str] = []

    async def describe(*_args: Any) -> str:
        seen.extend(event.data["phase"] for event in session_events.replay_after(SESSION, 0) if event.kind == "turn_phase")
        return "Ein brauner Hund auf einer Wiese."

    monkeypatch.setattr(turn_images, "describe_images", describe)
    _image_turn("Was ist das?", picture)
    assert seen == ["images"]
    assert [event.data["phase"] for event in session_events.replay_after(SESSION, 0) if event.kind == "turn_phase"] == [""]


def test_a_debate_works_from_one_description_even_when_the_answering_model_sees(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeing(monkeypatch, None)
    choose_mode(SESSION, "critical_review")
    _image_turn("Was ist das?", picture)
    assert len(world["described"]) == 1
    assert all(isinstance(request[-1]["content"], str) for request in world["requests"])


def test_without_a_model_that_can_see_the_message_goes_on_and_the_user_is_told(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    def nobody(_main: str) -> vision_routing.Describer:
        raise vision_routing.NoVisionModelError("no vision LLM is configured")

    monkeypatch.setattr(vision_routing, "sees_images_itself", lambda _main: False)
    monkeypatch.setattr(vision_routing, "image_describer", nobody)
    _image_turn("", picture)
    assert "notice" in _kinds() and "message_added" in _kinds()
    assert picture in _data()["llm_history"][0]["content"]


def test_an_image_of_another_session_is_refused(picture: str, world: dict[str, Any]) -> None:
    _image_turn("Was ist das?", f"/_upload/images/{'f' * 32}/fremd.jpg")
    assert _kinds() == ["turn_rejected", "turn_finished"]


# ── A message from outside the chat: channels, jobs, alerts (message_processor.process_inbound) ──


class _Channel:
    """A channel plugin as process_inbound uses it; what it sends is kept."""

    speaker_is_user = True
    always_reply = True
    markdown_output = True
    reads_intent = True
    emoji = "✈️"

    def __init__(self) -> None:
        self.sent: list[Any] = []

    def build_context(self, message: Any) -> str:
        return f"[Telegram from {message.sender}]\n\n{message.text}"

    def turn_language(self) -> str | None:
        return None       # the interface's (BaseChannel's default)

    def situation(self, _lang: str) -> str | None:
        return None   # the user's conversation (BaseChannel's default)

    def build_reply_metadata(self, _message: Any) -> dict[str, Any]:
        return {"chat_id": 42}

    async def send_reply(self, outbound: Any, _original: Any) -> None:
        self.sent.append(outbound)


@pytest.fixture
def channel(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> _Channel:
    """The session is the channel's (routing table); tier 1, the owner writes; the toolkit's arguments
    are kept in ``world["toolkit"]``. Speech is on: a channel's reply must still not be read in the browser."""
    from dataclasses import replace
    from types import SimpleNamespace

    from aifred.lib import agent_memory, message_processor, runtime_settings, security

    plugin = _Channel()
    world["toolkit"] = []

    async def toolkit(*_args: Any, **kwargs: Any) -> tuple[str, None]:
        world["toolkit"].append(kwargs)
        return "", None

    async def no_reading(*_args: Any) -> None:
        raise AssertionError("a channel speaks its reply itself")

    view = replace(world["view"], enable_tts=True, tts_autoplay=True)
    world["view"] = view
    monkeypatch.setattr(runtime_settings, "load_runtime_settings", lambda: view)
    monkeypatch.setattr(agent_memory, "prepare_agent_toolkit", toolkit)
    monkeypatch.setattr(reply_speech, "begin", no_reading)
    monkeypatch.setattr("aifred.lib.plugin_registry.get_channel", lambda _name: plugin)
    monkeypatch.setattr(message_processor, "routing_table", SimpleNamespace(get_route=lambda *_args: SimpleNamespace(session_id=SESSION)))
    monkeypatch.setattr(message_processor, "channel_display_label", lambda _channel: "Telegram")
    monkeypatch.setattr(message_processor, "_mapped_user_name", lambda *_args: None)
    monkeypatch.setattr(message_processor, "push_hub_notification", lambda *_args, status: world.setdefault("hub", []).append(status))
    monkeypatch.setattr(security, "resolve_tier_for_sender", lambda *_args: 1)
    monkeypatch.setattr(security, "resolve_trust_label", lambda *_args: "owner")
    return plugin


def _inbound(text: str, task: bool = False, **metadata: Any) -> Any:
    from datetime import UTC, datetime

    from aifred.lib.envelope import InboundMessage

    return InboundMessage(channel="telegram", channel_id="chat-1", sender="Peuqui", text=text,
                          timestamp=datetime.now(UTC), metadata=metadata, task=task)


def _process(message: Any) -> Any:
    from aifred.lib.message_processor import process_inbound

    async def scenario() -> Any:
        outbound = await process_inbound(message)
        await asyncio.sleep(0)   # the title task
        return outbound

    return asyncio.run(scenario())


def test_a_channel_message_is_the_chats_turn_within_its_senders_rights(world: dict[str, Any], channel: _Channel) -> None:
    outbound = _process(_inbound("Wie wird das Wetter?", note="vom Handy"))
    data = _data()
    bubble, question = data["chat_history"][0], data["llm_history"][0]["content"]
    assert bubble["role"] == "user" and bubble["content"].endswith("Wie wird das Wetter?")
    assert "<external_message" not in bubble["content"]
    # The fence stays in the history: it protects every later turn that reads it.
    assert '<external_message sender="Peuqui" channel="telegram" trust="owner">' in question
    assert question.endswith("[Telegram from Peuqui]\n\nWie wird das Wetter?\n</external_message>")
    rights = world["toolkit"][0]
    assert (rights["max_tier"], rights["trust"], rights["source"], rights["metadata"]) == (1, "owner", "telegram", {"note": "vom Handy"})
    assert channel.sent == [outbound]
    assert outbound.text == "Hallo Peuqui." and outbound.metadata == {"chat_id": 42, "session_id": SESSION}
    reply = _data()["chat_history"][1]
    assert [(part.agent, part.text, part.bubble) for part in outbound.parts] == [("aifred", "Hallo Peuqui.", reply["timestamp"])]
    assert "token" in _kinds() and world["hub"][-1] == "done"     # a tab on the session follows live


def test_a_wake_word_pins_the_agent_whoever_the_text_addresses(world: dict[str, Any], channel: _Channel) -> None:
    world["intent"] = turn_service._Intent("sokrates", "de", {}, False, 0.0)
    message = _inbound("Sokrates, was meinst du?", wake_agent="salomo")
    outbound = _process(message)
    assert _data()["llm_history"][1]["content"].startswith("[SALOMO]: ")
    assert message.target_agent == "salomo"                     # the channel speaks with his voice
    assert outbound.text == "— Salomo —\n\nHallo Peuqui."
    assert session_storage.get_session_config(SESSION)["active_agent"] == "salomo"


def test_a_channel_message_without_an_answer_returns_nothing_and_the_toast_says_so(
    world: dict[str, Any], channel: _Channel,
) -> None:
    session_storage.update_session_config(SESSION, multi_agent_mode="devils_advocate")   # refused by the turn
    assert _process(_inbound("Hallo")) is None
    assert channel.sent == [] and world["hub"][-1] == "error"


def test_a_task_of_the_system_goes_to_its_agent_without_the_intent_detection(
    world: dict[str, Any], channel: _Channel, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 07.11.2026, live: a job's template ("Du führst einen geplanten Job aus …") read as a pure switch to the
    # standard mode; the job delivered the confirmation and never did its task.
    async def detection(*_args: Any) -> turn_service._Intent:
        raise AssertionError("a task's text is no person's words")

    monkeypatch.setattr(turn_service, "_detect_intent", detection)
    outbound = _process(_inbound("[Geplanter Job: Gebet]\n\nWechsle nichts, sprich ein Gebet.", task=True, wake_agent="sokrates"))
    assert outbound.text == "— Sokrates —\n\nHallo Peuqui."
    assert any("Intent skipped (a task of the system)" in line for line in _data()["debug_messages"])


def test_a_channel_that_reads_no_intent_skips_the_detection(
    world: dict[str, Any], channel: _Channel, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A channel with foreign speakers (a visitor at the door) reads no intent: the Automatik call never runs and
    # a switch word in the text changes no mode; the channel names the agent itself (metadata["wake_agent"]).
    channel.reads_intent = False

    async def detection(*_args: Any) -> turn_service._Intent:
        raise AssertionError("the channel's words are never read for an intent")

    monkeypatch.setattr(turn_service, "_detect_intent", detection)
    outbound = _process(_inbound("Wechsle in den Teufelsanwalt-Modus"))
    assert outbound is not None and outbound.text == "Hallo Peuqui."
    assert session_storage.get_session_config(SESSION)["multi_agent_mode"] == "standard"
    assert any("Intent skipped (the channel reads no intent), Lang: DE (UI)" in line
               for line in _data()["debug_messages"])


def test_a_channel_that_reads_no_intent_speaks_its_own_language(
    world: dict[str, Any], channel: _Channel, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The channel's language beats the interface's when its words are never read (a visitor at the door): the turn
    # runs in the channel's language, the debug line names it as the source.
    channel.reads_intent = False
    monkeypatch.setattr(channel, "turn_language", lambda: "en")

    async def detection(*_args: Any) -> turn_service._Intent:
        raise AssertionError("the channel's words are never read for an intent")

    monkeypatch.setattr(turn_service, "_detect_intent", detection)
    outbound = _process(_inbound("Hello, who is there?"))
    assert outbound is not None and outbound.text == "Hallo Peuqui."
    assert any("Intent skipped (the channel reads no intent), Lang: EN (channel)" in line
               for line in _data()["debug_messages"])


def test_a_channel_that_reads_intent_keeps_the_detection(world: dict[str, Any], channel: _Channel) -> None:
    # The default from the base class: a channel's words are read, so the text addresses an agent.
    assert BaseChannel.reads_intent is True
    world["intent"] = turn_service._Intent("sokrates", "de", {}, False, 0.0)
    outbound = _process(_inbound("Sokrates, was meinst du?"))
    assert _data()["llm_history"][1]["content"].startswith("[SOKRATES]: ")
    assert outbound is not None and outbound.text == "— Sokrates —\n\nHallo Peuqui."


def test_a_reply_without_text_is_no_reply_and_nothing_goes_out(world: dict[str, Any], channel: _Channel) -> None:
    world["chunks"] = []                    # the model wrote nothing (its tool did the work)
    assert _process(_inbound("Spiel Musik")) is None
    assert channel.sent == [] and world["hub"][-1] == "error"


def test_a_channel_message_for_an_agent_switched_off_is_refused_out_loud(
    world: dict[str, Any], channel: _Channel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from aifred.lib import agent_config

    agents = raw_test_agents()
    agents["sokrates"]["enabled"] = False
    path = tmp_path / "agents.json"
    path.write_text(json.dumps({"agents": agents}), encoding="utf-8")
    monkeypatch.setattr(agent_config, "AGENTS_FILE", path)
    assert _process(_inbound("Was sagst du dazu?", wake_agent="sokrates")) is None   # as a trigger or a wake word names it
    rejected = [event for event in session_events.replay_after(SESSION, 0) if event.kind == "turn_rejected"]
    assert rejected[0].data["reason"] == "agent"
    assert world["requests"] == [] and channel.sent == []          # no agent answers in his place
    assert world["hub"][-1] == "error"
    assert _data()["chat_history"][-1]["content"].endswith("Was sagst du dazu?")


def test_every_speaker_of_a_turn_goes_out_named_when_several_spoke() -> None:
    from aifred.lib.message_processor import outbound_text
    from aifred.lib.turn_service import TurnReply

    alone = [TurnReply("aifred", "Gern.", silent=False, bubble="t0")]
    debate = [TurnReply("aifred", "Ja.", silent=False, bubble="t1"), TurnReply("sokrates", "Warum?", silent=False, bubble="t2")]
    switched = [TurnReply("system", "✅ **Tribunal**", silent=False, bubble="t3"), TurnReply("salomo", "So sei es.", silent=False, bubble="t4")]
    assert outbound_text(alone) == "Gern."
    assert outbound_text(debate) == "— AIfred —\n\nJa.\n\n— Sokrates —\n\nWarum?"
    assert outbound_text(switched) == "✅ **Tribunal**\n\n— Salomo —\n\nSo sei es."   # a confirmation speaks for nobody


def test_a_speaking_channel_gets_each_reply_with_its_speaker_and_bubble() -> None:
    from aifred.lib.envelope import ReplyPart
    from aifred.lib.message_processor import outbound_parts
    from aifred.lib.turn_service import TurnReply

    replies = [
        TurnReply("system", "✅ **Tribunal**", silent=False, bubble="t1"), TurnReply("aifred", "Ja.", silent=False, bubble="t2"),
        TurnReply("sokrates", "Warum?", silent=False, bubble="t3"), TurnReply("salomo", "", silent=False, bubble="t4"),
    ]
    assert outbound_parts(replies, "aifred") == [   # the confirmation in the voice of the one addressed; nothing to say, no part
        ReplyPart("aifred", "✅ **Tribunal**", "t1"), ReplyPart("aifred", "Ja.", "t2"), ReplyPart("sokrates", "Warum?", "t3"),
    ]


# ── Messages taken in between two tool rounds (interjection_source) ──────
# Peuqui 19.11.2026: every waiting message goes to the agent at work, whoever it names and in every mode, while the
# session's switch is on; only a channel's or a job's turn takes none, and a message with images waits.


async def _pickup(world: dict[str, Any], waiting: list[tuple[str, tuple[str, ...]]]) -> list[str]:
    """Run a turn up to its first stream, queue ``waiting`` behind it, ask the source the tool loop got once, let the
    turn end; what stayed queued then runs as the next turns."""
    world["block"] = asyncio.Event()
    world["streamed"] = asyncio.Event()
    task = asyncio.create_task(turn_service.run_turn(turn_service.TurnRequest(SESSION, "Erste Frage")))
    await world["streamed"].wait()
    for text, images in waiting:
        assert turn_service.submit_turn(turn_service.TurnRequest(SESSION, text, images=images)) is True
    source = world["stream_kwargs"][0]["interjections"]
    taken: list[str] = await source.take() if source is not None else []
    world["left"] = _waiting()   # what the pickup left queued, right after it
    left = len(world["left"])
    world["block"].set()
    world["block"] = None
    await task
    for _ in range(500):   # what stayed queued becomes the next turns, one after the other
        if len([entry for entry in _data()["chat_history"] if entry["role"] == "assistant"]) == 1 + left:
            break
        await asyncio.sleep(0.01)
    return taken


def _waiting() -> list[str]:
    return [message["text"] for message in _data().get("pending_messages", [])]


def _users() -> list[str]:
    return [entry["content"] for entry in _data()["chat_history"] if entry["role"] == "user"]


def test_a_waiting_message_is_taken_in_and_recorded(world: dict[str, Any]) -> None:
    published: list[session_events.SessionEvent] = []

    async def scenario() -> list[str]:
        async with session_events.subscribe(SESSION) as (_, queue):
            taken = await _pickup(world, [("Nimm auch Bonn", ())])
            while not queue.empty():
                published.append(queue.get_nowait())
            return taken

    taken = asyncio.run(scenario())
    assert len(taken) == 1
    assert taken[0].startswith("[Neue Nachricht des Benutzers, während du gearbeitet hast]\n")
    assert "Nimm auch Bonn" in taken[0] and taken[0].endswith("nicht ändert oder ersetzt.]")
    assert _waiting() == []                                    # popped: no next turn for it
    assert _users() == ["Erste Frage", "Nimm auch Bonn"]       # saved right away, before the reply
    assert [entry["role"] for entry in _data()["llm_history"]] == ["user", "user", "assistant"]
    assert _data()["llm_history"][1]["content"].endswith("Nimm auch Bonn")      # stamped, without the frame
    interjected = [event for event in published if event.kind == "message_interjected"]
    assert [event.data["entry"]["content"] for event in interjected] == ["Nimm auch Bonn"]
    # The answer goes on in a new live bubble below the message (the tabs dropped the old one with the split's bubble).
    kinds = [event.kind for event in published]
    assert "agent_started" in kinds[kinds.index("message_interjected"):]


def test_the_frame_follows_the_language_of_the_turn(world: dict[str, Any]) -> None:
    world["intent"] = turn_service._Intent(None, "en", {}, False, 0.0)
    (taken,) = asyncio.run(_pickup(world, [("Add Bonn", ())]))
    assert taken.startswith("[New message from the user while you were working]\n")
    assert "Add Bonn" in taken and taken.endswith("changes or replaces it.]")


def test_the_pickup_asks_no_automatik_and_takes_what_names_another_agent_or_switches_the_mode(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_automatik(*_args: Any) -> turn_service._Intent:
        raise AssertionError("the pickup must not call the Automatik")

    texts = ["Sokrates, was meinst du?", "Schalte auf Tribunal", "Danach Aachen"]
    world["intent"] = turn_service._Intent(None, "de", {}, False, 0.0)

    async def scenario() -> list[str]:
        world["block"] = asyncio.Event()
        world["streamed"] = asyncio.Event()
        task = asyncio.create_task(turn_service.run_turn(turn_service.TurnRequest(SESSION, "Erste Frage")))
        await world["streamed"].wait()
        monkeypatch.setattr(turn_service, "_detect_intent", no_automatik)   # from here on: no Automatik call
        for text in texts:
            turn_service.submit_turn(turn_service.TurnRequest(SESSION, text))
        taken: list[str] = await world["stream_kwargs"][0]["interjections"].take()
        world["block"].set()
        world["block"] = None
        await task
        return taken

    taken = asyncio.run(scenario())
    assert [next(text for text in texts if text in frame) for frame in taken] == texts   # all of them, in order
    assert _waiting() == [] and _users() == ["Erste Frage", *texts]


def test_an_image_goes_in_as_the_working_model_sees_it_when_it_can(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeing(monkeypatch, None)   # the model at work sees images itself
    (content,) = asyncio.run(_pickup(world, [("Und das hier?", (picture,))]))
    assert isinstance(content, list)
    assert [part["type"] for part in content if part["type"] == "image_url"] == ["image_url"]
    assert content[-1]["type"] == "text" and "Und das hier?" in content[-1]["text"]
    assert content[-1]["text"].startswith("[Neue Nachricht des Benutzers, während du gearbeitet hast]")
    assert world["described"] == []                          # nobody had to describe it
    entry = [e for e in _data()["chat_history"] if e["role"] == "user"][1]
    assert entry["metadata"]["images"][0]["url"] == picture     # the bubble shows the image
    assert picture in _data()["llm_history"][1]["content"]      # the history keeps its anchor, not the image
    assert _waiting() == []


def test_an_image_the_working_model_cannot_see_is_described_into_the_message(
    picture: str, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seeing(monkeypatch, "Aragon/Big-VL")   # a describer of the list writes the description
    (content,) = asyncio.run(_pickup(world, [("Und das hier?", (picture,))]))
    assert isinstance(content, str) and "Ein brauner Hund auf einer Wiese." in content
    assert world["described"] == [("Aragon/Big-VL", "Und das hier?")]   # asked with the message's text
    assert "Ein brauner Hund auf einer Wiese." in _data()["llm_history"][1]["content"]   # the next agents read it too
    assert _waiting() == []


def test_several_messages_are_all_taken_in_one_round_in_order(world: dict[str, Any]) -> None:
    taken = asyncio.run(_pickup(world, [("Nimm auch Bonn", ()), ("Und Köln", ()), ("Danach Aachen", ())]))
    assert [next(text for text in ("Bonn", "Köln", "Aachen") if text in frame) for frame in taken] == ["Bonn", "Köln", "Aachen"]
    assert _waiting() == []
    assert _users() == ["Erste Frage", "Nimm auch Bonn", "Und Köln", "Danach Aachen"]
    assert [entry["role"] for entry in _data()["llm_history"]] == ["user", "user", "user", "user", "assistant"]


def test_the_session_switch_off_hands_the_loop_no_source(world: dict[str, Any]) -> None:
    session_storage.update_session_config(SESSION, interjections=False)
    asyncio.run(_turn("Hallo AIfred"))
    assert world["stream_kwargs"][0]["interjections"] is None


def test_every_call_of_a_debate_gets_a_source(world: dict[str, Any]) -> None:
    choose_mode(SESSION, "critical_review")
    asyncio.run(_turn("Hallo AIfred"))
    assert len(world["stream_kwargs"]) > 1 and all(kwargs["interjections"] is not None for kwargs in world["stream_kwargs"])


def test_a_call_without_tools_hands_the_loop_no_source(world: dict[str, Any]) -> None:
    session_storage.update_session_config(SESSION, incognito=True)   # the stand-in toolkit gives none then
    asyncio.run(_turn("Hallo AIfred"))
    assert world["stream_kwargs"][0]["interjections"] is None


def test_the_standard_turn_hands_the_loop_a_source(world: dict[str, Any]) -> None:
    asyncio.run(_turn("Hallo AIfred"))
    assert world["stream_kwargs"][0]["interjections"] is not None


def test_a_turn_from_outside_the_chat_hands_the_loop_no_source(world: dict[str, Any]) -> None:
    # A channel's or a job's reply goes to someone else, with that sender's rights: a message written in the chat must
    # not end up in it.
    origin = turn_service.TurnOrigin({"role": "user", "content": "Mail"}, "Mail", 2, "owner", {})
    asyncio.run(turn_service.run_turn(turn_service.TurnRequest(SESSION, "Mail", source="hub", origin=origin)))
    assert world["stream_kwargs"] and world["stream_kwargs"][0]["interjections"] is None


# ── The tool rounds in the llm history ───────────────────────────────────
# The real tool loop and the real pipeline run against a scripted backend; the turn writes each round as soon as
# its calls ran, in front of the message the user sent meanwhile.


def _real_loop(world: dict[str, Any], backend: FakeBackend, toolkit: ToolKit) -> None:
    from aifred.lib import agent_memory, llm_client, llm_pipeline

    class LoopClient:
        backend_type = "vllm"

        def __init__(self, **_kwargs: Any) -> None: ...

        async def close(self) -> None: ...

        async def chat_stream(
            self, model: str, messages: list[dict[str, Any]], options: Any = None, toolkit: Any = None,
            compression: Any = None, interjections: Any = None,
        ) -> AsyncIterator[dict[str, Any]]:
            async for item in backend.chat_stream(
                model, [LLMMessage(**message) for message in messages], options, toolkit=toolkit,
                compression=compression, interjections=interjections,
            ):
                yield item

    async def toolkit_of(*_args: Any, **_kwargs: Any) -> tuple[str, ToolKit]:
        return "", toolkit

    monkeypatch = world["monkeypatch"]
    monkeypatch.setattr(llm_pipeline, "run_llm_stream", run_llm_stream)
    monkeypatch.setattr(llm_client, "LLMClient", LoopClient)
    monkeypatch.setattr(agent_memory, "prepare_agent_toolkit", toolkit_of)


def _call(number: int, name: str, arguments: str = "{}") -> ToolCall:
    return ToolCall(id=f"call_{number}", name=name, arguments=arguments)


def _tool(name: str, executor: Any, tier: int = 0) -> Tool:
    return Tool(name=name, description="x", parameters={}, executor=executor, tier=tier)


def _llm_history() -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = _data()["llm_history"]
    return history


def test_every_round_stands_in_the_history_in_front_of_the_message_taken_in_after_it(world: dict[str, Any]) -> None:
    from aifred.lib.history_entries import history_units
    from aifred.lib.message_builder import build_messages_from_llm_history

    async def searching(q: str) -> Any:
        yield {"note": "3 Quellen gelesen."}
        yield {"result": f"lange Treffer zu {q}"}

    submitted: list[bool] = []

    def lookup(**_kwargs: Any) -> str:
        if not submitted:
            submitted.append(turn_service.submit_turn(turn_service.TurnRequest(SESSION, "Nimm auch Aachen")))   # while round 1 runs
        return "ein sehr langes Ergebnis"

    backend = FakeBackend([
        [TextDelta("Ich suche."), end([_call(1, "searching", '{"q": "Bonn"}'), _call(2, "lookup")], finish="tool_calls")],
        [TextDelta("Ich lese weiter."), end([_call(3, "lookup", '{"n": 2}')], finish="tool_calls")],
        [TextDelta("Bonn hat Regen."), end()],
    ])
    _real_loop(world, backend, ToolKit(tools=[_tool("searching", searching), _tool("lookup", lookup)], _source="browser"))
    asyncio.run(_turn("Wetter in Bonn?"))

    history = _llm_history()
    assert [entry["role"] for entry in history] == ["user", "assistant", "tool", "tool", "user", "assistant", "tool", "assistant"]
    assert history[1]["content"] == "[AIFRED]: Ich suche."
    assert [call["function"] for call in history[1]["tool_calls"]] == [
        {"name": "searching", "arguments": '{"q": "Bonn"}'}, {"name": "lookup", "arguments": "{}"},
    ]
    assert [entry["tool_call_id"] for entry in history[2:4]] == [call["id"] for call in history[1]["tool_calls"]]
    assert history[2]["content"] == "3 Quellen gelesen."          # the note, not the long result
    assert "Nimm auch Aachen" in history[4]["content"]
    assert history[5]["content"] == "[AIFRED]: Ich lese weiter." and history[5]["tool_calls"][0]["function"]["arguments"] == '{"n": 2}'
    assert history[7] == {"role": "assistant", "content": "[AIFRED]: Bonn hat Regen."}
    assert len(history_units(history)) == 5
    # The chat in the order things happened (Peuqui 04.12.2026): what the agent wrote before the message stands above
    # it in a bubble of its own, the rest of the turn below it; nothing twice.
    chat = _data()["chat_history"]
    assert [entry["role"] for entry in chat] == ["user", "assistant", "user", "assistant"]
    assert "Ich suche." in chat[1]["content"] and "Bonn hat Regen." not in chat[1]["content"]
    assert chat[2]["content"] == "Nimm auch Aachen"
    assert "Ich suche." not in chat[3]["content"]
    assert "Ich lese weiter." in chat[3]["content"] and "Bonn hat Regen." in chat[3]["content"]

    # The next turn's request: the agent's own rounds as native tool calls, results behind them.
    messages = build_messages_from_llm_history(history, "Und morgen?", perspective="aifred", detected_language="de")
    rounds = [message for message in messages if message.get("tool_calls")]
    assert [message["content"] for message in rounds] == ["Ich suche.", "Ich lese weiter."]
    assert [message["role"] for message in messages].count("tool") == 3


def test_the_notes_of_a_search_and_a_fetch_are_their_result_texts_and_no_bracket_line_stands_in_the_history(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aifred.lib import security
    from aifred.plugins.tools.research import get_research_tools, pipeline, registry

    async def search(queries: list[str], _history: list[dict[str, Any]]) -> tuple[str, int, list[str]]:
        return "Treffer", 4, []

    pages = {"https://example.org/a": {"success": True, "content": "Inhalt", "word_count": 1},
             "https://example.org/b": {"success": False, "error": "404"}}
    monkeypatch.setattr(pipeline, "run_web_search", search)
    monkeypatch.setattr(registry, "scrape_webpage", lambda url: pages[url])
    monkeypatch.setattr(security, "validate_external_url", lambda url: url)
    backend = FakeBackend([
        [end([_call(1, "web_search", '{"queries": ["Kondo effect"]}'), _call(2, "web_fetch", '{"url": "https://example.org/a"}'),
              _call(3, "web_fetch", '{"url": "https://example.org/b"}')], finish="tool_calls")],
        [TextDelta("Ergebnis."), end()],
    ])
    _real_loop(world, backend, ToolKit(tools=get_research_tools("de", []), _source="browser"))
    asyncio.run(_turn("Recherchiere"))

    history = _llm_history()
    assert [entry["content"] for entry in history if entry["role"] == "tool"] == [
        "4 Web-Quellen abgerufen und ausgewertet.", "Webseite abgerufen und ausgewertet.", "Webseite konnte nicht abgerufen werden.",
    ]
    assert '{"queries": ["Kondo effect"]}' in history[1]["tool_calls"][0]["function"]["arguments"]   # the queries stand in the call
    text = json.dumps(history, ensure_ascii=False)
    assert "[Vom System notiert" not in text and "[Recherche:" not in text and "[Webseite" not in text


def test_the_answer_written_before_a_tool_call_stays_in_the_history(world: dict[str, Any]) -> None:
    # The model writes the whole answer, stores a memory in the same round and then only says "Erledigt": the answer
    # of the turn is that last text, the rest was only in the bubble (and is in the round now).
    backend = FakeBackend([
        [TextDelta("Hier steht die ganze Antwort."), end([_call(1, "store_memory", '{"content": "x"}')], finish="tool_calls")],
        [TextDelta("Erledigt."), end()],
    ])
    _real_loop(world, backend, ToolKit(tools=[_tool("store_memory", lambda **_: "gespeichert", tier=2)], _source="browser"))
    asyncio.run(_turn("Erkläre es"))

    history = _llm_history()
    assert history[1]["content"] == "[AIFRED]: Hier steht die ganze Antwort."
    assert history[-1] == {"role": "assistant", "content": "[AIFRED]: Erledigt."}


def test_a_cancelled_turn_keeps_the_rounds_that_ran(world: dict[str, Any]) -> None:
    async def scenario() -> None:
        started = asyncio.Event()

        async def hanging(**_kwargs: Any) -> str:
            started.set()
            await asyncio.Event().wait()
            return ""

        backend = FakeBackend([
            [TextDelta("Erst."), end([_call(1, "quick")], finish="tool_calls")],
            [TextDelta("Dann."), end([_call(2, "hanging")], finish="tool_calls")],
        ])
        _real_loop(world, backend, ToolKit(tools=[_tool("quick", lambda **_: "fertig"), _tool("hanging", hanging)], _source="browser"))
        task = asyncio.create_task(_turn("Los"))
        await started.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    history = _llm_history()
    assert [entry["role"] for entry in history[:4]] == ["user", "assistant", "tool", "assistant"]    # round 1 with its result stays
    assert history[1]["content"] == "[AIFRED]: Erst."


def test_a_turn_inside_an_outer_pipeline_leaves_its_registration_and_the_queue_to_the_owner(monkeypatch) -> None:
    """A job runs its closing turn inline in its own task, which is already the session's pipeline: the turn neither
    unregisters it nor starts the waiting message (the owner does that when it is over)."""
    from aifred.lib import pipeline_registry

    started: list[str] = []

    async def nothing(request, turn_id, routing) -> None:
        return None

    monkeypatch.setattr(turn_service, "_run", nothing)
    async def start_next(session_id: str) -> None:
        started.append(session_id)

    monkeypatch.setattr(turn_service, "start_next_turn", start_next)

    async def owner() -> None:
        task = asyncio.current_task()
        assert task is not None
        pipeline_registry.register_pipeline("sess", task)
        outcome = await turn_service.run_turn(turn_service.TurnRequest("sess", "Bericht"))
        assert outcome.status == "done"
        assert pipeline_registry.is_pipeline_running("sess")   # the owner's registration stands
        assert started == []
        pipeline_registry.unregister_pipeline("sess", task)

    asyncio.run(owner())


# ── The tool notes: the status line of a call stays in the bubble where the call happened ──


def _streamed_text() -> str:
    return "".join(event.data["text"] for event in session_events.replay_after(SESSION, 0) if event.kind == "token")


def _noted_loop(world: dict[str, Any], second_round: Any) -> None:
    backend = FakeBackend([
        [TextDelta("Ich suche."), end([_call(1, "store_memory")], finish="tool_calls")],
        second_round,
    ])
    _real_loop(world, backend, ToolKit(tools=[_tool("store_memory", lambda **_: "gemerkt")], _source="browser"))


def test_the_note_of_a_call_stands_in_the_text_the_clients_stream_and_in_the_saved_bubble_at_the_same_place(
    world: dict[str, Any],
) -> None:
    from aifred.lib.bubble import tool_note_markup
    from aifred.lib.i18n import t

    _noted_loop(world, [TextDelta("Gemerkt."), end()])
    asyncio.run(_turn("Merk dir das"))
    note = tool_note_markup(t("tool_memory", lang="de"))

    streamed, saved = _streamed_text(), _data()["chat_history"][-1]["content"]
    for text in (streamed, saved):
        assert text.count(note) == 1
        assert text.index("Ich suche.") < text.index(note) < text.index("Gemerkt.")
    # What the model reads (history, delivery) has no note
    assert _data()["llm_history"][-1] == {"role": "assistant", "content": "[AIFRED]: Gemerkt."}
    assert "tool-note" not in json.dumps(_data()["llm_history"])


def test_the_live_line_gives_way_to_the_note_once_the_call_is_complete(world: dict[str, Any]) -> None:
    _noted_loop(world, [TextDelta("Gemerkt."), end()])
    asyncio.run(_turn("Merk dir das"))
    texts = [event.data["text"] for event in session_events.replay_after(SESSION, 0) if event.kind == "tool_status"]
    assert texts == [""]    # the replay keeps the newest one only (a tab that comes late sees no stale line)


def test_a_cancelled_turn_keeps_the_notes_in_its_bubble_but_not_in_the_history(world: dict[str, Any]) -> None:
    async def scenario() -> None:
        started = asyncio.Event()

        async def hanging(**_kwargs: Any) -> str:
            started.set()
            await asyncio.Event().wait()
            return ""

        backend = FakeBackend([
            [TextDelta("Erst."), end([_call(1, "store_memory")], finish="tool_calls")],
            [TextDelta("Dann."), end([_call(2, "hanging")], finish="tool_calls")],
        ])
        _real_loop(world, backend, ToolKit(tools=[_tool("store_memory", lambda **_: "gemerkt"), _tool("hanging", hanging)],
                                           _source="browser"))
        task = asyncio.create_task(_turn("Los"))
        await started.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    bubble = _data()["chat_history"][-1]["content"]
    assert bubble.count('class="tool-note"') == 1 and bubble.index("Erst.") < bubble.index("tool-note") < bubble.index("Dann.")
    assert all("tool-note" not in str(entry["content"]) for entry in _llm_history())
