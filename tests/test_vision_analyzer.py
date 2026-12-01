"""Tests für aifred.lib.vision_analyzer — VLM-Call via Ollama.

Ollama wird per Monkeypatch gemockt — keine echten LLM-Calls in der CI.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime
from unittest.mock import MagicMock

import pytest
from fake_vlm_stream import streaming_client

from aifred.lib import settings
from aifred.lib.config import VLM_NUM_CTX
from aifred.lib.frame import Frame
from aifred.lib.perf_metrics import InferenceWork
from aifred.lib.vision_analyzer import (
    VisionAnalysis,
    analyze_sequence,
)


TEST_MODEL = "test-vlm"  # any name: the routing picks the real describer, the analyzer only passes it on

def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _no_saved_settings(monkeypatch):
    """The describers read the vision row's thinking choice from settings.json
    and judge it by the model's template — never the real settings, model cache
    or llama-swap YAML of the machine the tests run on."""
    from aifred.lib import gguf_utils, settings
    monkeypatch.setattr(settings, "persisted_settings", lambda: {"backend_type": "ollama"})
    monkeypatch.setattr(gguf_utils, "resolve_reasoning_info", lambda model_id, force=False: None)


def _make_frame(idx: int = 0) -> Frame:
    return Frame(
        source_id="cam/test",
        timestamp=datetime.now(),
        image_bytes=f"FAKEJPEG-{idx}".encode(),
        format="jpeg",
        width=320,
        height=240,
    )



class TestAnalyzeFrame:
    def test_single_frame_call(self, monkeypatch):
        captured_kwargs: dict = {}

        async def fake_generate(self, **kwargs):
            captured_kwargs.update(kwargs)
            return {
                "response": "A cat sitting on a chair.",
                "eval_count": 12,
                "total_duration": 850_000_000,
            }

        # Patch the AsyncClient inside the ollama module
        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        result = run(analyze_sequence([_make_frame(0)], "What is in this image?", while_held="wait", model=TEST_MODEL))

        assert isinstance(result, VisionAnalysis)
        assert result.text == "A cat sitting on a chair."
        assert result.n_frames == 1
        assert result.model == TEST_MODEL
        assert result.prompt == "What is in this image?"
        assert result.duration_ms >= 0.0
        assert "eval_count" in result.metadata

        # Verify Ollama was called with correct shape
        assert captured_kwargs["model"] == TEST_MODEL
        assert captured_kwargs["prompt"] == "What is in this image?"
        assert captured_kwargs["stream"] is False
        assert captured_kwargs["keep_alive"] == "30m"
        assert captured_kwargs["options"]["num_ctx"] == VLM_NUM_CTX
        # Image is base64-encoded
        imgs = captured_kwargs["images"]
        assert len(imgs) == 1
        decoded = base64.b64decode(imgs[0])
        assert decoded == b"FAKEJPEG-0"

    def test_context_keep_alive_and_host_come_from_the_core_setting(self, monkeypatch):
        """5c-2b: the analysis reads the core setting image_model itself (every caller the same, also the event
        analysis and the sandbox, which used the defaults before); a context above VLM_NUM_CTX is clamped."""
        captured: dict = {}

        class Client:
            def __init__(self, *, host, timeout):
                captured["host"] = host

            async def generate(self, **kwargs):
                captured.update(kwargs)
                return {"response": "ok"}

        import ollama

        monkeypatch.setattr(ollama, "AsyncClient", Client)
        stored = {"backend_type": "ollama", "image_model": {"num_ctx": 2048, "keep_alive": "5m", "host": "http://vlm.test:1"}}
        monkeypatch.setattr(settings, "persisted_settings", lambda: stored)     # this file fakes it (dict) anyway
        run(analyze_sequence([_make_frame(0)], "Describe", while_held="wait", model="qwen2.5vl:7b"))
        assert captured["model"] == "qwen2.5vl:7b"
        assert (captured["keep_alive"], captured["options"], captured["host"]) == ("5m", {"num_ctx": 2048}, "http://vlm.test:1")
        stored["image_model"] = {"mode": "live", "num_ctx": VLM_NUM_CTX + 1}
        run(analyze_sequence([_make_frame(0)], "Describe", while_held="wait", model="qwen2.5vl:7b"))
        assert (captured["keep_alive"], captured["options"]["num_ctx"]) == (-1, VLM_NUM_CTX)


class TestAnalyzeSequence:
    def test_multi_frame_passes_all_images(self, monkeypatch):
        captured: dict = {}

        async def fake_generate(self, **kwargs):
            captured.update(kwargs)
            return {"response": "Person walking from left to right."}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        frames = [_make_frame(i) for i in range(3)]
        result = run(analyze_sequence(frames, "What is happening?", while_held="wait", model=TEST_MODEL))

        assert result.n_frames == 3
        imgs = captured["images"]
        assert len(imgs) == 3
        for i, img_b64 in enumerate(imgs):
            assert base64.b64decode(img_b64) == f"FAKEJPEG-{i}".encode()

    def test_empty_sequence_raises(self):
        with pytest.raises(ValueError):
            run(analyze_sequence([], "anything", while_held="wait", model=TEST_MODEL))


class TestErrorHandling:
    def test_ollama_failure_raises_runtime_error(self, monkeypatch):
        async def boom(self, **kwargs):
            raise ConnectionError("ollama unreachable")

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", boom)

        with pytest.raises(RuntimeError, match="VLM call failed"):
            run(analyze_sequence([_make_frame(0)], "hi", while_held="wait", model=TEST_MODEL))


class TestResponseParsing:
    def test_pydantic_style_response(self, monkeypatch):
        """Newer ollama clients return a Pydantic model with model_dump()."""
        mock_response = MagicMock()
        mock_response.model_dump.return_value = {
            "response": "ok",
            "eval_count": 5,
        }

        async def fake_generate(self, **kwargs):
            return mock_response

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        result = run(analyze_sequence([_make_frame(0)], "hi", while_held="wait", model=TEST_MODEL))
        assert result.text == "ok"
        assert result.metadata["eval_count"] == 5


class TestLlamacppDispatch:
    """Modelle mit nativem --mmproj (SSOT has_native_vision) laufen über
    llama-swap (OpenAI-API) statt Ollama — das Haupt-LLM beschreibt selbst."""

    def test_mmproj_model_routes_to_llamacpp(self, monkeypatch):
        import aifred.lib.vision_utils as vu
        monkeypatch.setattr(vu, "has_native_vision", lambda m: m == "main-llm")

        sent: list[dict] = []
        import httpx
        monkeypatch.setattr(httpx, "AsyncClient", streaming_client(sent, ["Beschreibung ", "vom Hauptmodell."], {
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            "timings": {
                "prompt_ms": 500.0, "predicted_ms": 800.0,
                "prompt_n": 100, "predicted_n": 20,
                "prompt_per_second": 200.0,
                "predicted_per_second": 25.0,
            },
        }))

        result = run(analyze_sequence(
            [_make_frame(0)], "Was ist zu sehen?", model="main-llm", while_held="wait"
        ))

        assert result.text == "Beschreibung vom Hauptmodell."
        captured = sent[0]
        # Regression: BACKEND_URLS["llamacpp"] enthält bereits /v1
        assert captured["url"].endswith("/v1/chat/completions")
        assert "/v1/v1/" not in captured["url"]
        parts = captured["payload"]["messages"][0]["content"]
        assert parts[0]["type"] == "image_url"
        assert parts[-1] == {"type": "text", "text": "Was ist zu sehen?"}
        stats = result.metadata["stats"]
        # One measurement for every model: tokens and rates from InferenceWork
        work = InferenceWork.from_dict(stats["work"])
        assert work.decode_tokens == 20 and work.decode_rate() == pytest.approx(25.0)
        assert work.prefill_rate() == pytest.approx(200.0)
        assert stats["backend"] == "llamacpp" and stats["ttft_s"] == pytest.approx(0.5)
        # The main model describing itself gets no cap: a model that thinks first would use it up.
        assert "max_tokens" not in captured["payload"] and "repeat_penalty" not in captured["payload"]

    def test_a_describer_profile_gets_the_repeat_penalty_and_no_cap(self, monkeypatch):
        import httpx

        import aifred.lib.vision_routing as vr
        import aifred.lib.vision_utils as vu
        monkeypatch.setattr(vu, "has_native_vision", lambda m: True)
        monkeypatch.setattr(vr, "release_side_channels_for_describer", lambda profile: None)
        sent: list[dict] = []
        monkeypatch.setattr(httpx, "AsyncClient", streaming_client(sent, ["Eine Person."]))
        run(analyze_sequence([_make_frame(0)], "Was ist zu sehen?", while_held="wait", model="Small-VL-4B-visiond"))
        # No length cap for any model (its limit is its context); the loop guard reads the stream.
        assert "max_tokens" not in sent[0]["payload"] and "repeat_penalty" in sent[0]["payload"]

    def test_the_vision_row_choice_for_the_describing_model_goes_on_the_wire(self, monkeypatch):
        # GLM as main model describes: the vision row's choice for GLM ("high")
        # rides in chat_template_kwargs like on the chat backends; the 4B of the
        # same row stays off.
        import httpx

        import aifred.lib.vision_routing as vr
        import aifred.lib.vision_utils as vu
        from aifred.lib import settings
        from aifred.lib.agent_settings import thinking_model_key
        monkeypatch.setattr(vu, "has_native_vision", lambda m: True)
        monkeypatch.setattr(vr, "release_side_channels_for_describer", lambda profile: None)
        choices = {thinking_model_key("GLM-X-vllm"): "high", thinking_model_key("Small-VL-4B"): "off"}
        monkeypatch.setattr(settings, "persisted_settings",
                            lambda: {"backend_type": "ollama", "agent_tuning": {"vision": {"thinking_by_model": choices}}})
        sent: list[dict] = []
        monkeypatch.setattr(httpx, "AsyncClient", streaming_client(sent, ["Ein Plan."]))
        run(analyze_sequence([_make_frame(0)], "Was steht da?", while_held="wait", model="GLM-X-vllm"))
        run(analyze_sequence([_make_frame(0)], "Was steht da?", while_held="wait", model="Small-VL-4B-visiond"))
        assert sent[0]["payload"]["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": "high"}
        assert sent[1]["payload"]["chat_template_kwargs"] == {"enable_thinking": False}

    def test_vision_off_on_a_model_that_always_thinks_sends_its_lowest_level(self, monkeypatch):
        # 20.11.2026: the vision row had no choice for GLM, its default is off; GLM cannot switch thinking off and
        # its template's default is "max". Off must reach the model as its lowest level, not as no field (= max).
        import httpx

        import aifred.lib.vision_routing as vr
        import aifred.lib.vision_utils as vu
        from aifred.lib import gguf_utils
        from aifred.lib.gguf_utils import ReasoningInfo
        monkeypatch.setattr(vu, "has_native_vision", lambda m: True)
        monkeypatch.setattr(vr, "release_side_channels_for_describer", lambda profile: None)
        glm = ReasoningInfo(["low", "high", "max"], "max", thinks=True, switchable=False)
        monkeypatch.setattr(gguf_utils, "resolve_reasoning_info", lambda model_id, force=False: glm)
        sent: list[dict] = []
        monkeypatch.setattr(httpx, "AsyncClient", streaming_client(sent, ["Eine Person."]))
        run(analyze_sequence([_make_frame(0)], "Was steht da?", while_held="wait", model="GLM-X-vllm"))
        assert sent[0]["payload"]["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": "low"}

    def test_a_sentence_loop_stops_the_stream_and_keeps_the_text_before_it(self, monkeypatch):
        import httpx

        import aifred.lib.vision_routing as vr
        import aifred.lib.vision_utils as vu
        monkeypatch.setattr(vu, "has_native_vision", lambda m: True)
        monkeypatch.setattr(vr, "release_side_channels_for_describer", lambda profile: None)
        loop = "Die Person steht vor der Haustür. "
        sent: list[dict] = []
        monkeypatch.setattr(httpx, "AsyncClient", streaming_client(
            sent, ["Ein Paketbote kommt den Weg herauf. ", loop, loop, loop, loop, "Nie erreicht."],
        ))
        result = run(analyze_sequence([_make_frame(0)], "Was ist zu sehen?", while_held="wait", model="Small-VL-4B-visiond"))
        assert result.text == "Ein Paketbote kommt den Weg herauf. Die Person steht vor der Haustür."

    def test_non_mmproj_model_stays_on_ollama(self, monkeypatch):
        import aifred.lib.vision_utils as vu
        monkeypatch.setattr(vu, "has_native_vision", lambda m: False)

        async def fake_generate(self, **kwargs):
            return {"response": "ollama-pfad", "eval_count": 3}

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        result = run(analyze_sequence([_make_frame(0)], "hi", while_held="wait", model="qwen3-vl:4b"))
        assert result.text == "ollama-pfad"


class TestEmptyResponseRetry:
    """An empty VLM response (0 tokens) is a transient glitch under VRAM
    contention, not a bad image — analyze_sequence retries once."""

    def test_empty_then_success_retries(self, monkeypatch):
        import aifred.lib.vision_utils as vu
        monkeypatch.setattr(vu, "has_native_vision", lambda m: False)

        calls = {"n": 0}

        async def fake_generate(self, **kwargs):
            calls["n"] += 1
            # First call: empty (the live glitch). Second: real text.
            if calls["n"] == 1:
                return {"response": "", "eval_count": 0}
            return {"response": "Ein Hauseingang mit Tür.", "eval_count": 7}

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        result = run(analyze_sequence([_make_frame(0)], "Was ist zu sehen?", while_held="wait", model=TEST_MODEL))
        assert calls["n"] == 2  # retried exactly once
        assert result.text == "Ein Hauseingang mit Tür."

    def test_success_first_try_no_retry(self, monkeypatch):
        import aifred.lib.vision_utils as vu
        monkeypatch.setattr(vu, "has_native_vision", lambda m: False)

        calls = {"n": 0}

        async def fake_generate(self, **kwargs):
            calls["n"] += 1
            return {"response": "Sofort gut.", "eval_count": 3}

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        result = run(analyze_sequence([_make_frame(0)], "hi", while_held="wait", model=TEST_MODEL))
        assert calls["n"] == 1  # no needless retry
        assert result.text == "Sofort gut."

    def test_empty_twice_gives_up(self, monkeypatch):
        import aifred.lib.vision_utils as vu
        monkeypatch.setattr(vu, "has_native_vision", lambda m: False)

        calls = {"n": 0}

        async def fake_generate(self, **kwargs):
            calls["n"] += 1
            return {"response": "", "eval_count": 0}

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        result = run(analyze_sequence([_make_frame(0)], "hi", while_held="wait", model=TEST_MODEL))
        assert calls["n"] == 2  # one retry, then give up
        assert result.text == ""
