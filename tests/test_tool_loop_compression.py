"""Compression inside a turn: the tool loop summarizes when its messages reach HISTORY_COMPRESSION_TRIGGER and goes
on with its tools; only what stays over the trigger ends the tool phase (no tools, the context_guard note).

The summary itself is one function for both places (context_manager.summarize_messages). The model calls are
stand-ins: a summarizing client, and an OpenAI client that plays the server's stream round by round.
"""
import asyncio
import copy
import json
import re
from collections.abc import AsyncGenerator, AsyncIterator, Coroutine
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from aifred.backends.base import LLMMessage, LLMOptions, MessageContent
from aifred.backends.cloud_api import CloudAPIBackend
from aifred.lib.config import (
    HISTORY_COMPRESSION_TARGET,
    HISTORY_COMPRESSION_TRIGGER,
    TOOL_LOOP_KEPT_ROUNDS,
)
from aifred.lib.context_manager import (
    LoopCompression,
    compress_tool_loop,
    estimate_tokens,
    summarize_messages,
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


def _compression(client: SummaryClient) -> LoopCompression:
    return LoopCompression(client, "summary-model", "de")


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


# ── The summary of a list of messages ────────────────────────────────────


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


# ── What the loop compresses ─────────────────────────────────────────────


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


def test_system_question_and_the_last_rounds_stay_older_ones_become_one_summary() -> None:
    system = {"role": "system", "content": "Du bist AIfred."}
    earlier = [{"role": "user", "content": "[USER]: Wetter gestern?"}, {"role": "assistant", "content": "Sonnig."}]
    question = {"role": "user", "content": "[USER]: Und morgen in Bonn?"}
    # Results of a realistic size: a summary is worth it only when it replaces more than it adds.
    rounds = [_round(number, f"Ergebnis {number}: " + "Regen, Wind aus West, zwölf Grad. " * 20) for number in range(1, 5)]
    messages = [system, *earlier, question, *[message for round_messages in rounds for message in round_messages]]
    original = copy.deepcopy(messages)
    client = SummaryClient()

    # Far over the target: everything but the kept rounds has to go.
    events = _run(_collect(compress_tool_loop(messages, 1 + len(earlier) + 1, NUM_CTX, NUM_CTX, _compression(client), {})))

    compressed = events[-1]
    assert compressed["type"] == "loop_compressed"
    assert compressed["rounds_start"] == 3      # system, summary, question: the kept rounds follow
    kept = [message for round_messages in rounds[-TOOL_LOOP_KEPT_ROUNDS:] for message in round_messages]
    summary = compressed["messages"][1]
    assert compressed["messages"] == [system, summary, question, *kept]
    assert summary == {"role": "user", "content": f"[BISHERIGES GESPRÄCH, ZUSAMMENGEFASST]:\n[Summary]\n{SUMMARY}"}
    assert _pairs_intact(compressed["messages"])
    assert compressed["used_tokens"] < NUM_CTX
    # The summary saw the earlier conversation and the older rounds, calls and results, not the kept ones.
    (prompt,) = client.prompts
    assert "Sonnig." in prompt and "Ergebnis 1" in prompt and "Ergebnis 2" in prompt and "lookup(" in prompt
    assert "Ergebnis 3" not in prompt and "Ergebnis 4" not in prompt
    assert {"type": "progress", "phase": "compress"} in events and {"type": "progress", "phase": ""} in events
    assert messages == original     # the loop gets new messages; the list it handed in stays


def test_rounds_are_compressed_only_when_the_earlier_conversation_is_not_enough() -> None:
    earlier = [{"role": "user", "content": "[USER]: " + "Wortfüllung " * 400}]
    messages = [{"role": "system", "content": "System"}, *earlier, {"role": "user", "content": "Frage"},
                *_round(1), *_round(2), *_round(3)]
    target = int(NUM_CTX * HISTORY_COMPRESSION_TARGET)
    used = target + estimate_tokens(earlier)   # the earlier conversation alone reaches the target
    client = SummaryClient()
    events = _run(_collect(compress_tool_loop(messages, 3, used, NUM_CTX, _compression(client), {})))
    assert events[-1]["messages"][2:] == messages[2:]     # question and all three rounds as they were
    assert "Ergebnis 1" not in client.prompts[0]


def test_a_native_round_of_an_earlier_turn_is_earlier_conversation_not_the_start_of_the_rounds() -> None:
    # The history now holds the rounds of earlier turns (history_entries): the first message with tool_calls
    # is no longer this turn's first round, the question stays the question.
    earlier = [{"role": "user", "content": "[USER]: Wetter gestern?"}, *_round(7, "Gestern: " + "Sonne. " * 100),
               {"role": "assistant", "content": "Sonnig."}]
    question = {"role": "user", "content": "[USER]: Und morgen?"}
    rounds = [_round(number, f"Ergebnis {number}: " + "Regen, Wind. " * 40) for number in range(1, 5)]
    messages = [{"role": "system", "content": "S"}, *earlier, question, *[m for r in rounds for m in r]]
    client = SummaryClient()
    events = _run(_collect(compress_tool_loop(messages, 1 + len(earlier) + 1, NUM_CTX, NUM_CTX, _compression(client), {})))
    compressed = events[-1]
    assert compressed["messages"][2] == question
    assert compressed["messages"][3:] == [m for r in rounds[-TOOL_LOOP_KEPT_ROUNDS:] for m in r]
    assert "Gestern:" in client.prompts[0] and "lookup(" in client.prompts[0]


def test_a_second_compression_in_the_same_turn_uses_the_new_start() -> None:
    earlier = [{"role": "user", "content": "[USER]: " + "Wortfüllung " * 100}]
    question = {"role": "user", "content": "Frage"}
    rounds = [_round(number, f"Ergebnis {number}: " + "Regen, Wind. " * 60) for number in range(1, 8)]
    messages = [{"role": "system", "content": "S"}, *earlier, question, *[m for r in rounds[:4] for m in r]]
    client = SummaryClient()
    first = _run(_collect(compress_tool_loop(messages, 3, NUM_CTX, NUM_CTX, _compression(client), {})))[-1]
    grown = [*first["messages"], *[m for r in rounds[4:] for m in r]]
    second = _run(_collect(compress_tool_loop(grown, first["rounds_start"], NUM_CTX, NUM_CTX, _compression(client), {})))[-1]
    assert second["messages"][2] == question
    assert second["messages"][3:] == [m for r in rounds[-TOOL_LOOP_KEPT_ROUNDS:] for m in r]
    assert second["rounds_start"] == 3


def test_nothing_to_compress_gives_no_new_messages() -> None:
    messages = [{"role": "system", "content": "System"}, {"role": "user", "content": "Frage"}, *_round(1), *_round(2)]
    client = SummaryClient()
    events = _run(_collect(compress_tool_loop(messages, 2, NUM_CTX, NUM_CTX, _compression(client), {})))
    assert all(event["type"] != "loop_compressed" for event in events)
    assert client.prompts == []


def test_a_failed_summary_gives_no_new_messages() -> None:
    messages = [{"role": "system", "content": "System"}, {"role": "user", "content": "alt"},
                {"role": "user", "content": "Frage"}, *_round(1)]
    events = _run(_collect(compress_tool_loop(messages, 3, NUM_CTX, NUM_CTX, _compression(SummaryClient("")), {})))
    assert all(event["type"] != "loop_compressed" for event in events)


# ── Stage 1: clearing old results, no model ──────────────────────────────

KEPT = "Ausgeführt. Das vollständige Ergebnis stand nur im damaligen Zug zur Verfügung."


def _big_rounds(count: int) -> list[list[dict[str, Any]]]:
    return [_round(number, f"Ergebnis {number}: " + "Regen, Wind aus West, zwölf Grad. " * 80) for number in range(1, count + 1)]


def test_old_results_are_cleared_without_a_model_when_that_reaches_the_target() -> None:
    rounds = _big_rounds(5)
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "Frage"}, *[m for r in rounds for m in r]]
    kept_results = {f"call_{number}": KEPT for number in range(1, 6)}
    client = SummaryClient()
    events = _run(_collect(compress_tool_loop(messages, 2, estimate_tokens(messages), NUM_CTX, _compression(client), kept_results)))
    compressed = events[-1]
    assert client.prompts == []     # no model call
    assert compressed["type"] == "loop_compressed" and compressed["rounds_start"] == 2
    assert compressed["used_tokens"] <= int(NUM_CTX * HISTORY_COMPRESSION_TARGET)
    new = compressed["messages"]
    assert len(new) == len(messages) and _pairs_intact(new)
    older, newest = new[2:2 + 2 * (5 - TOOL_LOOP_KEPT_ROUNDS)], new[2 + 2 * (5 - TOOL_LOOP_KEPT_ROUNDS):]
    assert [m["content"] for m in older if m["role"] == "tool"] == [KEPT] * (5 - TOOL_LOOP_KEPT_ROUNDS)
    assert [m for m in older if m["role"] == "assistant"] == [m for r in rounds[:3] for m in r if m["role"] == "assistant"]   # calls stay
    assert newest == [m for r in rounds[-TOOL_LOOP_KEPT_ROUNDS:] for m in r]
    assert any("only old tool results cleared" in event.get("message", "") for event in events)
    assert messages[3]["content"].startswith("Ergebnis 1:")     # the list handed in stays


def test_a_kept_text_that_is_not_shorter_is_not_used() -> None:
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "Frage"}, *_round(1, "kurz"), *_round(2), *_round(3)]
    events = _run(_collect(compress_tool_loop(messages, 2, 0, NUM_CTX, _compression(SummaryClient()),
                                              {"call_1": "ein viel längerer Text als das Ergebnis"})))
    assert all(event["type"] != "loop_compressed" for event in events)


def test_when_clearing_is_not_enough_the_summary_covers_the_already_cleared_rounds() -> None:
    earlier = [{"role": "user", "content": "[USER]: " + "Wortfüllung " * 300}]
    rounds = _big_rounds(5)
    messages = [{"role": "system", "content": "S"}, *earlier, {"role": "user", "content": "Frage"}, *[m for r in rounds for m in r]]
    kept_results = {f"call_{number}": KEPT for number in range(1, 6)}
    client = SummaryClient()
    # Clearing saves far less than what has to go: the earlier conversation is summarized as well.
    events = _run(_collect(compress_tool_loop(messages, 3, NUM_CTX, NUM_CTX, _compression(client), kept_results)))
    compressed = events[-1]
    (prompt,) = client.prompts
    assert "Wortfüllung" in prompt and f"Tool: {KEPT}" in prompt and "Regen, Wind aus West" not in prompt
    assert compressed["messages"][1]["content"].endswith(SUMMARY)
    assert compressed["messages"][3:] == [m for r in rounds[-TOOL_LOOP_KEPT_ROUNDS:] for m in r]


def test_a_failed_summary_keeps_what_clearing_won() -> None:
    earlier = [{"role": "user", "content": "[USER]: " + "Wortfüllung " * 300}]
    rounds = _big_rounds(4)
    messages = [{"role": "system", "content": "S"}, *earlier, {"role": "user", "content": "Frage"}, *[m for r in rounds for m in r]]
    kept_results = {f"call_{number}": KEPT for number in range(1, 5)}
    events = _run(_collect(compress_tool_loop(messages, 3, NUM_CTX, NUM_CTX, _compression(SummaryClient("")), kept_results)))
    compressed = events[-1]
    assert compressed["type"] == "loop_compressed" and compressed["rounds_start"] == 3
    assert [m["content"] for m in compressed["messages"] if m["role"] == "tool"][:2] == [KEPT, KEPT]


def test_the_loop_hands_its_kept_results_to_the_compression(monkeypatch: pytest.MonkeyPatch) -> None:
    rounds = [*[_tool_call_round(number, 1000) for number in range(1, 6)], _tool_call_round(6, _over_trigger()), _answer_round()]
    server = FakeServer(rounds)
    client = SummaryClient()
    _loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")], client,
          padding=": " + "Regen, Wind aus West. " * 300)
    last = server.requests[-1]
    tool_texts = [m["content"] for m in last["messages"] if m["role"] == "tool"]
    assert client.prompts == []                         # clearing was enough: no summary
    assert tool_texts[:4] == [KEPT] * 4 and [text[:10] for text in tool_texts[4:]] == ["Ergebnis 5", "Ergebnis 6"]
    assert last["tools"] is not None


# ── Summary size, streaming, prompt ──────────────────────────────────────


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


def test_the_prompt_has_the_same_placeholders_in_both_languages() -> None:
    placeholders = {
        lang: set(re.findall(r"\{(\w+)\}", (PROMPTS_DIR / lang / "utility" / "history_summarization.txt").read_text()))
        for lang in ("de", "en")
    }
    assert placeholders["de"] == placeholders["en"] == {"conversation", "max_tokens", "max_words"}


def test_the_loop_logs_the_servers_count_next_to_its_own_estimate(monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[str] = []
    monkeypatch.setattr("aifred.backends.tool_loop._log", logged.append)
    server = FakeServer([_tool_call_round(1, 1234), _answer_round()])
    _loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")], SummaryClient())
    lines = [line for line in logged if "Round 1:" in line]
    assert len(lines) == 1 and "server prompt=1234" in lines[0] and "tool definitions=" in lines[0] and "gap=" in lines[0]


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


class FakeServer:
    """The OpenAI client of the backend: plays one scripted stream per request, keeps what each request sent."""

    def __init__(self, rounds: list[list[SimpleNamespace]]) -> None:
        self.rounds = rounds
        self.requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs: Any) -> AsyncIterator[SimpleNamespace]:
        self.requests.append({"messages": copy.deepcopy(kwargs["messages"]), "tools": kwargs.get("tools")})
        chunks = self.rounds[len(self.requests) - 1]

        async def stream() -> AsyncIterator[SimpleNamespace]:
            for chunk in chunks:
                yield chunk
        return stream()


def _loop(monkeypatch: pytest.MonkeyPatch, server: FakeServer, messages: list[LLMMessage],
          client: SummaryClient, padding: str = "") -> list[dict[str, Any]]:
    backend = CloudAPIBackend(base_url="http://127.0.0.1:9/v1", api_key="x")
    monkeypatch.setattr(backend, "client", server)

    async def run() -> list[dict[str, Any]]:
        return [event async for event in backend.chat_stream(
            "agent-model", messages, LLMOptions(num_ctx=NUM_CTX), toolkit=FakeToolkit(padding),
            compression=_compression(client),
        )]
    return _run(run())


def _over_trigger() -> int:
    return int(NUM_CTX * HISTORY_COMPRESSION_TRIGGER) + 100


def test_below_the_trigger_nothing_happens(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, 1000), _answer_round()])
    client = SummaryClient()
    messages = [LLMMessage("system", "System"), LLMMessage("user", "alt"), LLMMessage("user", "Frage")]
    _loop(monkeypatch, server, messages, client)
    first, second = server.requests
    assert second["tools"] is not None
    assert second["messages"][:3] == first["messages"]
    assert [message["role"] for message in second["messages"][3:]] == ["assistant", "tool"]
    assert client.prompts == []


def test_over_the_trigger_the_loop_compresses_and_keeps_its_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    earlier = "[USER]: " + "Wortfüllung " * 1500
    server = FakeServer([_tool_call_round(1, _over_trigger()), _answer_round()])
    client = SummaryClient()
    messages = [LLMMessage("system", "System"), LLMMessage("user", earlier), LLMMessage("user", "Frage")]
    events = _loop(monkeypatch, server, messages, client)
    second = server.requests[1]
    assert second["tools"] is not None
    assert [message["content"] for message in second["messages"][:3]] == [
        "System", f"[BISHERIGES GESPRÄCH, ZUSAMMENGEFASST]:\n[Summary]\n{SUMMARY}", "Frage",
    ]
    assert [message["role"] for message in second["messages"][3:]] == ["assistant", "tool"]
    assert len(client.prompts) == 1
    assert {"type": "progress", "phase": "compress"} in events
    assert not any("Context guard" in event.get("message", "") for event in events)
    assert messages[1].content == earlier     # the caller's messages (and the session) stay as they were


def test_with_nothing_left_to_compress_the_tool_phase_ends_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, _over_trigger()), _answer_round()])
    client = SummaryClient()
    events = _loop(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")], client)
    second = server.requests[1]
    assert second["tools"] is None
    assert second["messages"][-1] == {"role": "user", "content": load_prompt("utility/context_guard")}
    assert client.prompts == []
    assert any("Context guard" in event.get("message", "") for event in events)


def test_still_over_the_trigger_after_compressing_the_tool_phase_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer([_tool_call_round(1, NUM_CTX), _answer_round()])
    client = SummaryClient()
    messages = [LLMMessage("system", "System"), LLMMessage("user", "kurz"), LLMMessage("user", "Frage")]
    _loop(monkeypatch, server, messages, client)
    second = server.requests[1]
    assert len(client.prompts) == 1
    assert second["tools"] is None
    assert second["messages"][1]["content"].startswith("[BISHERIGES GESPRÄCH, ZUSAMMENGEFASST]:\n[Summary]")
    assert second["messages"][-1]["content"] == load_prompt("utility/context_guard")


# ── Messages the user sent meanwhile (interjections) ─────────────────────


class Messages:
    """The messages the user sent meanwhile, as the tool loop asks for them (``base.Interjections``)."""

    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.asked = 0

    def waiting(self) -> bool:
        return bool(self.texts)

    async def take(self) -> list[MessageContent]:
        self.asked += 1
        return list(self.texts)


class NeverAsked(Messages):
    def waiting(self) -> bool:
        raise AssertionError("asked although the tool phase ended")


def _loop_with_interjections(monkeypatch: pytest.MonkeyPatch, server: FakeServer, messages: list[LLMMessage],
                             interjections: Messages | None) -> list[dict[str, Any]]:
    backend = CloudAPIBackend(base_url="http://127.0.0.1:9/v1", api_key="x")
    monkeypatch.setattr(backend, "client", server)

    async def run() -> list[dict[str, Any]]:
        return [event async for event in backend.chat_stream(
            "agent-model", messages, LLMOptions(num_ctx=NUM_CTX), toolkit=FakeToolkit(),
            compression=_compression(SummaryClient()), interjections=interjections,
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
    server = FakeServer([_tool_call_round(1, _over_trigger()), _answer_round()])
    _loop_with_interjections(monkeypatch, server, [LLMMessage("system", "System"), LLMMessage("user", "Frage")],
                             NeverAsked())
    second = server.requests[1]
    assert second["tools"] is None
    assert [message["content"] for message in second["messages"] if message["role"] == "user"] == [
        "Frage", load_prompt("utility/context_guard"),
    ]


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
