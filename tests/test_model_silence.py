"""A request to a model server waits as long as the server works, and ends with an error once nothing happens any more
(``OpenAICompatibleBackend._unless_stalled``). Until 26.12.2026 the HTTP client's fixed read timeout of 900 s ended a
request that only waited in vLLM's queue behind other chats, or whose long prompt was still being read.

One local HTTP server plays llama-swap (``/running``), the model server (``/v1/chat/completions``) and its
``/metrics``; client, backend and event hub run for real, only the limits are shortened.
"""
import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from aifred.lib import debug_bus, session_events
from aifred.backends import base
from aifred.backends.base import BackendInferenceError, LLMMessage, LLMOptions
from aifred.backends.cloud_api import CloudAPIBackend
from aifred.backends.llamacpp import LlamaCppBackend
from aifred.backends.round_pieces import TextDelta
from aifred.backends.vllm import vLLMBackend
from aifred.lib.config import CLOUD_MODEL_SILENCE_TIMEOUT_S, LOCAL_MODEL_SILENCE_TIMEOUT_S

MODEL = "GLM"
SESSION = "e" * 32
LIMIT_S = 0.4
ANSWER_AFTER_S = 1.2   # three times the limit


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    metrics: Callable[[], dict[str, float]]
    answer_after_s = ANSWER_AFTER_S
    silent_after_first_piece = False


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send(self, body: str, kind: str = "application/json") -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:
        port = self.server.server_address[1]
        if self.path == "/running":
            # The embedding server stands first, as llama-swap may list it: its port must not be asked.
            self._send(json.dumps({"running": [
                {"model": "bge-m3-embed", "cmd": "llama-server --port 1", "state": "ready"},
                {"model": MODEL, "cmd": f"python -m vllm --port {port}", "state": "ready"},
            ]}))
        else:
            self._send("".join(f'{name}{{engine="0"}} {value}\n' for name, value in self.server.metrics().items()))

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        try:
            if request["stream"]:
                self._stream()
            else:
                time.sleep(self.server.answer_after_s)
                self._send(json.dumps({"id": "c", "object": "chat.completion", "created": 0, "model": MODEL, "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": "Antwort"}, "finish_reason": "stop"}]}))
        except (BrokenPipeError, ConnectionResetError):
            pass   # the client gave up: what the stalled cases check

    def _stream(self) -> None:
        # Like vLLM: the headers go out at once, the first piece when the request had its turn.
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.flush()
        if not self.server.silent_after_first_piece:
            time.sleep(self.server.answer_after_s)
        self._piece("Ant")
        if self.server.silent_after_first_piece:
            time.sleep(self.server.answer_after_s)
        self._piece("wort", "stop")
        self.wfile.write(b"data: [DONE]\n\n")

    def _piece(self, text: str, finish: str | None = None) -> None:
        chunk = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": MODEL,
                 "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": finish}]}
        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.flush()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Server]:
    monkeypatch.setattr(base, "SERVER_ACTIVITY_POLL_S", 0.05)

    async def not_held(self: Any, model: str) -> None:
        return None

    monkeypatch.setattr(base.OpenAICompatibleBackend, "_wait_while_held", not_held)
    fake = _Server(("127.0.0.1", 0), _Handler)
    fake.metrics = dict
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    session_events._channels.pop(SESSION, None)
    yield fake
    fake.shutdown()
    fake.server_close()
    session_events._channels.pop(SESSION, None)


def _backend(kind: type[vLLMBackend] | type[LlamaCppBackend], server: _Server, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(kind, "SILENCE_TIMEOUT_S", LIMIT_S)
    return kind(base_url=f"http://127.0.0.1:{server.server_address[1]}/v1")


def _streamed(backend: Any) -> tuple[str, list[str]]:
    """The text of one streamed request and the phases its session was told."""
    phases: list[str] = []
    publish = session_events.publish

    def record(session_id: str, kind: str, data: dict[str, Any], **more: Any) -> None:
        if kind == "turn_phase":
            phases.append(data["phase"])
        publish(session_id, kind, data, **more)

    async def run() -> str:
        text = ""
        async for piece in backend.stream_round(MODEL, [{"role": "user", "content": "Frage"}], LLMOptions(), None):
            if isinstance(piece, TextDelta):
                text += piece.text
        return text

    with pytest.MonkeyPatch.context() as patch, debug_bus.session_scope(SESSION):
        patch.setattr(session_events, "publish", record)
        return asyncio.run(run()), phases


def _others_generate() -> dict[str, float]:
    return {"vllm:num_requests_running": 3.0, "vllm:num_requests_waiting": 1.0,
            "vllm:generation_tokens_total": round(time.monotonic() * 1000)}


def _prompt_is_read() -> dict[str, float]:
    return {"vllm:num_requests_running": 1.0, "vllm:num_requests_waiting": 0.0,
            "vllm:kv_cache_usage_perc": time.monotonic() % 1000 / 1000}


def _nothing_moves() -> dict[str, float]:
    return {"vllm:num_requests_running": 3.0, "vllm:num_requests_waiting": 1.0, "vllm:generation_tokens_total": 500.0}


def test_a_request_in_the_queue_waits_as_long_as_the_others_get_answers(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    server.metrics = _others_generate
    text, phases = _streamed(_backend(vLLMBackend, server, monkeypatch))
    assert text == "Antwort"
    assert phases == ["model_queue", ""]   # shown once, and ended with the first piece


def test_a_long_prompt_is_read_without_a_queue_shown(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    server.metrics = _prompt_is_read
    assert _streamed(_backend(vLLMBackend, server, monkeypatch)) == ("Antwort", [])


def test_a_response_in_one_piece_waits_too(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    server.metrics = _others_generate
    backend = _backend(vLLMBackend, server, monkeypatch)
    response = asyncio.run(backend.chat(MODEL, [LLMMessage(role="user", content="Frage")]))
    assert response.text == "Antwort"


def test_a_server_that_does_nothing_any_more_ends_the_request(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    server.metrics = _nothing_moves
    began = time.monotonic()
    with pytest.raises(TimeoutError, match="no sign of work"):
        _streamed(_backend(vLLMBackend, server, monkeypatch))
    assert LIMIT_S <= time.monotonic() - began < ANSWER_AFTER_S


def test_a_stall_after_the_first_piece_ends_the_request(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    server.metrics = _nothing_moves
    server.silent_after_first_piece = True
    with pytest.raises(TimeoutError):
        _streamed(_backend(vLLMBackend, server, monkeypatch))


def test_a_server_without_metrics_has_only_its_answer(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TimeoutError):
        _streamed(_backend(LlamaCppBackend, server, monkeypatch))


def test_a_stall_is_an_error_of_the_model_and_not_asked_again(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    server.metrics = _nothing_moves
    backend = _backend(vLLMBackend, server, monkeypatch)

    async def run() -> None:
        async for _ in backend.chat_stream(MODEL, [LLMMessage(role="user", content="Frage")]):
            pass

    began = time.monotonic()
    with pytest.raises(BackendInferenceError, match="no sign of work"):
        asyncio.run(run())
    assert time.monotonic() - began < ANSWER_AFTER_S


def test_a_cancelled_wait_ends_at_once(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    server.metrics = _others_generate
    backend = _backend(vLLMBackend, server, monkeypatch)

    async def run() -> None:
        async with asyncio.timeout(0.2):
            async for _ in backend.stream_round(MODEL, [{"role": "user", "content": "Frage"}], LLMOptions(), None):
                pass

    began = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(run())
    assert time.monotonic() - began < ANSWER_AFTER_S


def test_the_tokens_of_a_request_are_not_those_of_the_others(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    """``generation_tokens_total`` counts every running request, the histogram only the finished ones."""
    server.metrics = lambda: {
        "vllm:generation_tokens_total": 9000.0, "vllm:request_generation_tokens_sum": 60.0,
        "vllm:request_prefill_kv_computed_tokens_sum": 700.0, "vllm:request_prefill_time_seconds_sum": 2.0,
        "vllm:request_prefill_time_seconds_count": 1.0, "vllm:request_decode_time_seconds_sum": 3.0,
    }
    backend = _backend(vLLMBackend, server, monkeypatch)
    assert backend._read_counters(MODEL) == (server.server_address[1], (700.0, 2.0, 1.0, 60.0, 3.0))
    assert backend._read_counters("not loaded") is None


def test_the_limits_come_from_the_configuration() -> None:
    assert vLLMBackend.SILENCE_TIMEOUT_S == LlamaCppBackend.SILENCE_TIMEOUT_S == LOCAL_MODEL_SILENCE_TIMEOUT_S
    assert CloudAPIBackend.SILENCE_TIMEOUT_S == CLOUD_MODEL_SILENCE_TIMEOUT_S
