"""Compression inside a turn: when the tool loop reaches HISTORY_COMPRESSION_TRIGGER it first clears old tool
results without a model (stage 1), then the model itself writes its handover in the same request (stage 2: the
messages as they are plus one instruction, the tools sent along but not callable) and the loop goes on from the
handover; only what stays over the trigger ends the tool phase (no tools, the context_guard note).

The summary before a message is a request of its own (context_manager.summarize_messages), without a length.
The model calls are stand-ins: a summarizing client, and an OpenAI client that plays the server's stream
request by request.
"""
import asyncio
import copy
import json
import re
from collections.abc import AsyncGenerator, AsyncIterator, Coroutine, Sequence
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from aifred.backends.base import LLMMessage, LLMOptions, MessageContent
from aifred.backends.cloud_api import CloudAPIBackend
from aifred.lib.config import (
    HISTORY_COMPRESSION_TRIGGER,
    TOOL_LOOP_KEPT_ROUNDS,
)
from aifred.lib.context_manager import (
    LoopCompression,
    clear_old_tool_results,
    estimate_tokens,
    handover_request,
    messages_after_handover,
    summarize_messages,
    summary_parts,
)
from aifred.lib.perf_metrics import InferenceWork
from aifred.lib.prompt_loader import PROMPTS_DIR, load_prompt

if TYPE_CHECKING:
    from aifred.lib.function_calling import ToolKit
    _ToolKitBase = ToolKit
else:
    _ToolKitBase = object

NUM_CTX = 10_000
SUMMARY = "Früher ging es um das Wetter in Bonn; die Suche fand Regen für Montag."
HANDOVER = "Übergabe: Auftrag Wetter Bonn; Suche lieferte Regen für Montag; nächster Schritt: Antwort schreiben."


class SummaryClient:
    """Answers every summary request with ``text`` and keeps the prompts it got."""

    def __init__(self, text: str = SUMMARY) -> None:
        self.text = text
        self.prompts: list[str] = []
        self.options: list[LLMOptions] = []

    async def chat_stream(self, model: str, messages: list[LLMMessage], options: LLMOptions) -> AsyncIterator[dict[str, Any]]:
        content = messages[0].content
        assert isinstance(content, str)
        self.prompts.append(content)
        self.options.append(options)
        half = len(self.text) // 2
        for piece in (self.text[:half], self.text[half:]):
            yield {"type": "content", "text": piece}
        yield {"type": "done", "metrics": {"work": InferenceWork(decode_tokens=20, decode_s=2.0).to_dict()}}


def _round(number: int, result: str = "") -> list[dict[str, Any]]:
    call_id = f"call_{number}"
    return [
        {
            "role": "assistant", "content": None,
            "tool_calls": [{"id": call_id, "type": "function",
                            "function": {"name": "lookup", "arguments": json.dumps({"q": f"Frage {number}"})}}],
        },
        {"role": "tool", "tool_call_id": call_id, "content": result or f"Ergebnis {number}"},
    ]


def _run[T](work: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(work)


async def _collect(events: AsyncIterator[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event async for event in events]


# ── The summary of a list of messages (before a message) ─────────────────


def test_the_summary_is_the_text_of_the_client_without_its_thinking() -> None:
    client = SummaryClient(f"<think>Erst lesen.</think>{SUMMARY}")
    messages = [{"role": "user", "content": "Wie wird das Wetter?"}, {"role": "assistant", "content": "Regen."}]
    events = _run(_collect(summarize_messages(messages, client, "summary-model", NUM_CTX, "de")))
    assert events[-1] == {"type": "summary", "text": SUMMARY, "thinking": "Erst lesen."}
    assert all(event["type"] == "debug" for event in events[:-1])
    (prompt,) = client.prompts
    assert "User: Wie wird das Wetter?" in prompt and "Assistant: Regen." in prompt


def test_a_summary_too_short_counts_as_failed() -> None:
    events = _run(_collect(summarize_messages([{"role": "user", "content": "Hallo"}], SummaryClient("ok"), "m", NUM_CTX, "de")))
    assert events[-1]["text"] == ""


def test_a_long_summary_is_not_cut_and_the_prompt_gives_no_length() -> None:
    # The old ratio (25 %, at most +50 %) cut a summary of a short conversation at ~750 tokens.
    long_summary = "Abschnitt mit viel Inhalt, nichts davon darf fehlen. " * 400
    client = SummaryClient(long_summary)
    events = _run(_collect(summarize_messages([{"role": "user", "content": "Kurz"}], client, "m", NUM_CTX, "de")))
    assert events[-1]["text"] == long_summary.strip()
    (prompt,) = client.prompts
    assert not re.search(r"\d+ Tokens|Maximal|max_tokens", prompt)
    assert "so ausführlich wie nötig" in prompt


# ── Stage 1: clearing old results, no model ─────────────────────────────


def _pairs_intact(messages: list[dict[str, Any]]) -> bool:
    """Every tool result answers a call of the assistant message right before its run of results."""
    open_calls: set[str] = set()
    for message in messages:
        if message["role"] == "assistant" and message.get("tool_calls"):
            open_calls = {call["id"] for call in message["tool_calls"]}
        elif message["role"] == "tool":
            if message["tool_call_id"] not in open_calls:
                return False
        else:
            open_calls = set()
    return True


KEPT = "Ausgeführt. Das vollständige Ergebnis stand nur im damaligen Zug zur Verfügung."


def _big_rounds(count: int) -> list[list[dict[str, Any]]]:
    return [_round(number, f"Ergebnis {number}: " + "Regen, Wind aus West, zwölf Grad. " * 80) for number in range(1, count + 1)]


def test_old_results_are_cleared_all_but_the_kept_rounds() -> None:
    rounds = _big_rounds(5)
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "Frage"}, *[m for r in rounds for m in r]]
    original = copy.deepcopy(messages)
    kept_results = {f"call_{number}": KEPT for number in range(1, 6)}
    new, saved = clear_old_tool_results(messages, 2, kept_results)
    assert saved > 0 and estimate_tokens(new) <= estimate_tokens(messages) - saved + 1
    assert len(new) == len(messages) and _pairs_intact(new)
    old_count = 5 - TOOL_LOOP_KEPT_ROUNDS
    older, newest = new[2:2 + 2 * old_count], new[2 + 2 * old_count:]
    assert [m["content"] for m in older if m["role"] == "tool"] == [KEPT] * old_count
    assert [m for m in older if m["role"] == "assistant"] == [m for r in rounds[:old_count] for m in r if m["role"] == "assistant"]   # calls stay
    assert newest == [m for r in rounds[-TOOL_LOOP_KEPT_ROUNDS:] for m in r]
    assert messages == original     # the list handed in stays


def test_a_kept_text_that_is_not_shorter_is_not_used() -> None:
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "Frage"}, *_round(1, "kurz"), *_round(2), *_round(3)]
    new, saved = clear_old_tool_results(messages, 2, {"call_1": "ein viel längerer Text als das Ergebnis"})
    assert saved == 0 and new == messages


def test_a_native_round_of_an_earlier_turn_is_earlier_conversation_not_the_start_of_the_rounds() -> None:
    # The history holds the rounds of earlier turns (history_entries): the first message with tool_calls
    # is no longer this turn's first round, the question stays the question.
    earlier = [{"role": "user", "content": "[USER]: Wetter gestern?"}, *_round(7, "Gestern: " + "Sonne. " * 100),
               {"role": "assistant", "content": "Sonnig."}]
    question = {"role": "user", "content": "[USER]: Und morgen?"}
    rounds = _big_rounds(4)
    messages = [{"role": "system", "content": "S"}, *earlier, question, *[m for r in rounds for m in r]]
    new, _saved = clear_old_tool_results(messages, 1 + len(earlier) + 1, {f"call_{n}": KEPT for n in range(1, 5)})
    assert new[:1 + len(earlier) + 1] == messages[:1 + len(earlier) + 1]     # the earlier turn's round is not touched
    assert [m["content"] for m in new if m["role"] == "tool"][1:3] == [KEPT, KEPT]


# ── Stage 2: the handover request and the messages after it ──────────────


def test_the_handover_request_is_the_messages_plus_one_instruction() -> None:
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "Frage"}, *_round(1), *_round(2)]
    original = copy.deepcopy(messages)
    request = handover_request(messages, "de")
    assert request[:-1] == original and len(request) == len(original) + 1
    assert request[-1] == {"role": "user", "content": load_prompt("utility/handover", lang="de", **summary_parts("de")).strip()}
    assert messages == original


def test_after_the_handover_the_messages_are_system_handover_question() -> None:
    system = {"role": "system", "content": "Du bist AIfred."}
    earlier = [{"role": "user", "content": "[USER]: Wetter gestern?"}, *_round(7), {"role": "assistant", "content": "Sonnig."}]
    question = {"role": "user", "content": "[USER]: Und morgen in Bonn?"}
    messages = [system, *earlier, question, *_round(1), *_round(2), *_round(3)]
    new, rounds_start = messages_after_handover(messages, 1 + len(earlier) + 1, HANDOVER, "de")
    assert new == [system, {"role": "user", "content": f"[BISHERIGES GESPRÄCH, ZUSAMMENGEFASST]:\n[Summary]\n{HANDOVER}"}, question]
    assert rounds_start == 3     # the loop's next round follows the question


# ── The loop of the backend ──────────────────────────────────────────────


class FakeToolkit(_ToolKitBase):
    """One tool, ``lookup``; each call answers with its number."""

    def __init__(self, padding: str = "") -> None:
        self.calls = 0
        self.padding = padding
        # Read by the search for tool calls written as text (function_calling.extract_text_tool_calls).
        self._by_name = {}

    @property
    def definitions(self) -> list[dict[str, Any]]:
        return [{"type": "function", "function": {"name": "lookup", "description": "Sucht.", "parameters": {}}}]

    @property
    def session_id(self) -> str:
        return ""

    async def execute_streaming(
        self, name: str, arguments: str | dict[str, Any],
    ) -> AsyncGenerator[dict[str, Any], None]:
        self.calls += 1
        yield {"type": "tool_result", "result": f"Ergebnis {self.calls}{self.padding}"}


def _chunk(delta: Any = None, finish: str | None = None, usage: tuple[int, int] | None = None) -> SimpleNamespace:
    choices = [SimpleNamespace(delta=delta, finish_reason=finish)] if delta is not None else []
    counted = SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1]) if usage else None
    return SimpleNamespace(choices=choices, usage=counted)


def _tool_call_round(number: int, prompt_tokens: int) -> list[SimpleNamespace]:
    call = SimpleNamespace(index=0, id=f"call_{number}",
                           function=SimpleNamespace(name="lookup", arguments=json.dumps({"q": number})))
    return [_chunk(SimpleNamespace(content=None, tool_calls=[call]), "tool_calls"), _chunk(usage=(prompt_tokens, 10))]


def _answer_round() -> list[SimpleNamespace]:
    return [_chunk(SimpleNamespace(content="Antwort.", tool_calls=None), "stop"), _chunk(usage=(100, 2))]


def _handover_round(text: str = HANDOVER, finish: str = "stop") -> list[SimpleNamespace]:
    return [_chunk(SimpleNamespace(content=text, tool_calls=None), finish), _chunk(usage=(5000, 300))]


class FakeServer:
    """The OpenAI client of the backend: plays one scripted stream per request (an exception: the request
    fails), keeps what each request sent."""

    def __init__(self, rounds: Sequence[list[SimpleNamespace] | Exception]) -> None:
        self.rounds = rounds
        self.requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs: Any) -> AsyncIterator[SimpleNamespace]:
        self.requests.append({
            "messages": copy.deepcopy(kwargs["messages"]), "tools": kwargs.get("tools"),
            "tool_choice": kwargs.get("tool_choice"),
        })
        chunks = self.rounds[len(self.requests) - 1]
        if isinstance(chunks, Exception):
            raise chunks

        async def stream() -> AsyncIterator[SimpleNamespace]:
            for chunk in chunks:
                yield chunk
        return stream()


class Loop:
    """One run of the backend's tool loop against a FakeServer; keeps what the loop asked of the backend."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, server: FakeServer, messages: list[LLMMessage], padding: str = "") -> None:
        self.backend = CloudAPIBackend(base_url="http://127.0.0.1:9/v1", api_key="x")
        monkeypatch.setattr(self.backend, "client", server)
        self.server = server
        self.toolkit = FakeToolkit(padding)
        self.options_seen: list[LLMOptions] = []
        stream_round = self.backend.stream_round

        def recording(*args: Any, **kwargs: Any) -> Any:
            self.options_seen.append(args[2])
            return stream_round(*args, **kwargs)
        monkeypatch.setattr(self.backend, "stream_round", recording)
        self.messages = messages

    def run(self) -> list[dict[str, Any]]:
        async def go() -> list[dict[str, Any]]:
            return [event async for event in self.backend.chat_stream(
                "agent-model", self.messages, LLMOptions(num_ctx=NUM_CTX), toolkit=self.toolkit,
                compression=LoopCompression("de"),
            )]
        return _run(go())


def _over_trigger() -> int:
    return int(NUM_CTX * HISTORY_COMPRESSION_TRIGGER) + 100


def _handover_instruction() -> str:
    return load_prompt("utility/handover", lang="de", **summary_parts("de")).strip()


def test_the_handover_is_asked_in_the_same_request_prefix_and_the_loop_goes_on_from_it(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, _over_trigger()), _handover_round(), _answer_round()])
    earlier = "[USER]: " + "Wortfüllung " * 1500
    loop = Loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", earlier), LLMMessage("user", "Frage")])
    events = loop.run()
    first, handover, third = server.requests
    # The handover request: everything the round before had, its round, and ONE instruction at the end.
    assert handover["messages"][:len(first["messages"])] == first["messages"]
    assert [m["role"] for m in handover["messages"][len(first["messages"]):]] == ["assistant", "tool", "user"]
    assert handover["messages"][-1] == {"role": "user", "content": _handover_instruction()}
    # Same tools (their place in the prompt is the prefix), but no call allowed; thinking off.
    assert handover["tools"] == first["tools"] and handover["tools"] is not None
    assert handover["tool_choice"] == "none" and first["tool_choice"] is None and third["tool_choice"] is None
    assert [(o.forbid_tool_calls, o.enable_thinking) for o in loop.options_seen] == [(False, None), (True, False), (False, None)]
    # The loop goes on from the handover: system, handover, question; no rounds, no earlier conversation; tools back.
    assert [m["content"] for m in third["messages"]] == ["System", f"[BISHERIGES GESPRÄCH, ZUSAMMENGEFASST]:\n[Summary]\n{HANDOVER}", "Frage"]
    assert third["tools"] is not None
    # The handover is no round of the turn and not in the bubble.
    assert not any(HANDOVER in event.get("text", "") for event in events if event["type"] == "content")
    assert [event["name"] for event in events if event["type"] == "tool_call_start"] == ["lookup"]
    assert {"type": "progress", "phase": "compress"} in events and {"type": "progress", "phase": ""} in events
    assert not any("Context guard" in event.get("message", "") for event in events)
    assert loop.messages[1].content == earlier     # the caller's messages (and the session) stay as they were


def test_clearing_old_results_is_enough_no_handover_request(monkeypatch: pytest.MonkeyPatch) -> None:
    rounds = [*[_tool_call_round(number, 1000) for number in range(1, 6)], _tool_call_round(6, _over_trigger()), _answer_round()]
    server = FakeServer(rounds)
    loop = Loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")],
                padding=": " + "Regen, Wind aus West. " * 300)
    events = loop.run()
    last = server.requests[-1]
    assert len(server.requests) == len(rounds)                  # no extra (handover) request
    assert all(request["tool_choice"] is None for request in server.requests)
    tool_texts = [m["content"] for m in last["messages"] if m["role"] == "tool"]
    assert tool_texts[:4] == [KEPT] * 4 and [text[:10] for text in tool_texts[4:]] == ["Ergebnis 5", "Ergebnis 6"]
    assert last["tools"] is not None
    assert any("no handover needed" in event.get("message", "") for event in events)


def test_below_the_trigger_nothing_happens(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, 1000), _answer_round()])
    messages = [LLMMessage("system", "System"), LLMMessage("user", "alt"), LLMMessage("user", "Frage")]
    Loop(monkeypatch, server, messages).run()
    first, second = server.requests
    assert second["tools"] is not None
    assert second["messages"][:3] == first["messages"]
    assert [message["role"] for message in second["messages"][3:]] == ["assistant", "tool"]


def _guarded_answer_after(loop: Loop, handover_request_messages: list[dict[str, Any]]) -> None:
    """The handover failed: the loop is still over the trigger, so it ends the tool phase with the messages
    stage 1 left (here: all of them) and the context guard's note."""
    final = loop.server.requests[2]
    assert final["messages"][:-1] == handover_request_messages
    assert final["messages"][-1] == {"role": "user", "content": load_prompt("utility/context_guard")}
    assert final["tools"] is None


@pytest.mark.parametrize("failing_round", [
    _handover_round(""),                                 # empty
    _handover_round("kurz"),                             # too short to be one
    _handover_round(HANDOVER, finish="length"),          # cut off: incomplete, not used
    RuntimeError("Verbindung weg"),                      # the request fails
])
def test_an_empty_or_failed_handover_keeps_the_messages_as_they_are(
    monkeypatch: pytest.MonkeyPatch, failing_round: list[SimpleNamespace] | Exception,
) -> None:
    server = FakeServer([_tool_call_round(1, _over_trigger()), failing_round, _answer_round()])
    loop = Loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")])
    events = loop.run()
    handover = server.requests[1]
    _guarded_answer_after(loop, handover["messages"][:-1])
    assert any("handover failed" in event.get("message", "") for event in events)


def test_a_tool_call_in_the_handover_round_is_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    call = SimpleNamespace(index=0, id="call_x", function=SimpleNamespace(name="lookup", arguments="{}"))
    handover_with_call = [
        _chunk(SimpleNamespace(content=HANDOVER, tool_calls=None)),
        _chunk(SimpleNamespace(content=None, tool_calls=[call]), "tool_calls"),
        _chunk(usage=(5000, 300)),
    ]
    server = FakeServer([_tool_call_round(1, _over_trigger()), handover_with_call, _answer_round()])
    loop = Loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")])
    events = loop.run()
    assert loop.toolkit.calls == 1                   # round 1's call only
    assert [event["name"] for event in events if event["type"] == "tool_call_start"] == ["lookup"]
    assert server.requests[2]["messages"][1]["content"].endswith(HANDOVER)     # the text of that round is the handover


def test_tool_choice_none_only_when_forbidden_and_tools_are_sent() -> None:
    backend = CloudAPIBackend(base_url="http://127.0.0.1:9/v1", api_key="x")
    tools = FakeToolkit().definitions
    messages = [{"role": "user", "content": "x"}]
    assert "tool_choice" not in backend._chat_stream_kwargs("m", messages, LLMOptions(), tools)
    assert backend._chat_stream_kwargs("m", messages, LLMOptions(forbid_tool_calls=True), tools)["tool_choice"] == "none"
    # Without tools there is nothing to forbid (and the API refuses tool_choice without tools).
    assert "tool_choice" not in backend._chat_stream_kwargs("m", messages, LLMOptions(forbid_tool_calls=True), None)


def test_a_handover_that_leaves_the_context_over_the_trigger_ends_the_tool_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    # The model's handover is as long as everything: the context stays over the trigger, the tool phase ends.
    server = FakeServer([_tool_call_round(1, NUM_CTX), _handover_round(), _answer_round()])
    loop = Loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "kurz"), LLMMessage("user", "Frage")])
    events = loop.run()
    third = server.requests[2]
    assert third["tools"] is None
    assert third["messages"][1]["content"].startswith("[BISHERIGES GESPRÄCH, ZUSAMMENGEFASST]:\n[Summary]")
    assert third["messages"][-1]["content"] == load_prompt("utility/context_guard")
    assert any("Context guard" in event.get("message", "") for event in events)


# ── Streaming, prompts ───────────────────────────────────────────────────


def test_the_summary_is_streamed_not_requested_in_one_piece() -> None:
    class StreamOnly(SummaryClient):
        async def chat(self, *args: Any, **kwargs: Any) -> None:
            raise AssertionError("the summary must use the streaming path")

    client = StreamOnly()
    events = _run(_collect(summarize_messages([{"role": "user", "content": "Wie wird das Wetter?"}], client, "m", NUM_CTX, "de")))
    assert events[-1]["text"] == SUMMARY and len(client.prompts) == 1
    assert client.options[0].enable_thinking is False


def test_the_client_makes_no_silent_retries() -> None:
    backend = CloudAPIBackend(base_url="http://127.0.0.1:9/v1", api_key="x")
    assert backend.client.max_retries == 0


def _placeholders(lang: str, name: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", (PROMPTS_DIR / lang / "utility" / f"{name}.txt").read_text()))


def test_the_prompts_have_the_same_placeholders_in_both_languages_and_no_length() -> None:
    for name, expected in (
        ("history_summarization", {"conversation", "sections", "rules"}),
        ("handover", {"sections", "rules"}),
        ("summary_sections", set()),
        ("summary_rules", set()),
    ):
        assert _placeholders("de", name) == _placeholders("en", name) == expected, name


def _headings(text: str) -> list[str]:
    """The section headings: lines that end with a colon and follow a blank line (or start the text)."""
    lines = text.splitlines()
    return [line for index, line in enumerate(lines) if line.endswith(":") and (index == 0 or not lines[index - 1].strip())]


def test_summary_and_handover_share_one_list_of_sections() -> None:
    for lang in ("de", "en"):
        parts = summary_parts(lang)
        summary = load_prompt("utility/history_summarization", lang=lang, conversation="x", **parts)
        handover = load_prompt("utility/handover", lang=lang, **parts)
        assert parts["sections"] in summary and parts["sections"] in handover
        assert parts["rules"] in summary and parts["rules"] in handover
    # Both languages carry the same sections: the same number, in the same order of content.
    assert len(_headings(summary_parts("de")["sections"])) == len(_headings(summary_parts("en")["sections"])) == 10


def test_the_loop_logs_the_servers_count_next_to_its_own_estimate(monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[str] = []
    monkeypatch.setattr("aifred.backends.tool_loop._log", logged.append)
    server = FakeServer([_tool_call_round(1, 1234), _answer_round()])
    Loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")]).run()
    lines = [line for line in logged if "Round 1:" in line]
    assert len(lines) == 1 and "server prompt=1234" in lines[0] and "tool definitions=" in lines[0] and "gap=" in lines[0]


# ── Messages the user sent meanwhile (interjections) ─────────────────────


class Messages:
    """The messages the user sent meanwhile, as the tool loop asks for them (``base.Interjections``)."""

    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.asked = 0

    async def waiting(self) -> bool:
        return bool(self.texts)

    async def take(self) -> list[MessageContent]:
        self.asked += 1
        return list(self.texts)


class NeverAsked(Messages):
    async def waiting(self) -> bool:
        raise AssertionError("asked although the tool phase ended")


def _loop_with_interjections(monkeypatch: pytest.MonkeyPatch, server: FakeServer, messages: list[LLMMessage],
                             interjections: Messages | None) -> list[dict[str, Any]]:
    backend = CloudAPIBackend(base_url="http://127.0.0.1:9/v1", api_key="x")
    monkeypatch.setattr(backend, "client", server)

    async def run() -> list[dict[str, Any]]:
        return [event async for event in backend.chat_stream(
            "agent-model", messages, LLMOptions(num_ctx=NUM_CTX), toolkit=FakeToolkit(),
            compression=LoopCompression("de"), interjections=interjections,
        )]
    return _run(run())


def test_an_interjection_joins_the_next_request_after_the_tool_results(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, 1000), _answer_round()])
    interjections = Messages("Auch Bonn.", "Und Köln.")
    events = _loop_with_interjections(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")],
                                      interjections)
    first, second = server.requests
    assert [message["role"] for message in second["messages"][len(first["messages"]):]] == ["assistant", "tool", "user", "user"]
    assert [message["content"] for message in second["messages"][-2:]] == ["Auch Bonn.", "Und Köln."]
    assert second["tools"] is not None
    assert interjections.asked == 1     # asked after the tool round, not after the final answer
    assert any("taken in between" in event.get("message", "") for event in events)


def test_with_the_context_guard_tripped_nothing_is_asked_or_appended(monkeypatch: pytest.MonkeyPatch) -> None:
    # The handover leaves the loop over the trigger: the tool phase ends.
    server = FakeServer([_tool_call_round(1, NUM_CTX), _handover_round(), _answer_round()])
    _loop_with_interjections(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")],
                             NeverAsked())
    last = server.requests[2]
    assert last["tools"] is None
    assert [message["content"] for message in last["messages"] if message["role"] == "user"][-1] == load_prompt("utility/context_guard")


def test_without_a_source_the_loop_is_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, 1000), _answer_round()])
    _loop_with_interjections(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")], None)
    assert [message["role"] for message in server.requests[1]["messages"]] == ["system", "user", "assistant", "tool"]


def test_a_source_without_messages_adds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, 1000), _answer_round()])
    interjections = Messages()
    events = _loop_with_interjections(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")],
                                      interjections)
    assert [message["role"] for message in server.requests[1]["messages"]] == ["system", "user", "assistant", "tool"]
    assert not any("taken in between" in event.get("message", "") for event in events)
    assert interjections.asked == 0 and not any(event["type"] == "interjection_split" for event in events)
