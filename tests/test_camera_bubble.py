"""The camera tools' parts of the bubble (pictures, films, the VLM's description with its footer, the descriptions of
queried events) are read by their plugin (``ToolPlugin.tool_bubble``, 5c-2a), no longer by the core's LLM pipeline.
The bubble must be the one it was: every scenario of ``camera_bubble_scenarios`` against the record made on the old
code (``camera_bubble_before_5c2a.json``)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from camera_bubble_scenarios import SCENARIOS, alias, bubble_of, without_the_time

from aifred.plugins.tools.vigilantia import camera_utils
from aifred.lib import plugin_registry
from aifred.lib.bubble import KIND_VISION_IMAGES, BubbleArtifact, ToolBubble
from aifred.lib.llm_pipeline import run_llm_stream

RECORD: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "camera_bubble_before_5c2a.json").read_text(encoding="utf-8"))


def test_the_record_holds_every_scenario() -> None:
    assert RECORD.keys() == SCENARIOS.keys()


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_the_bubble_is_the_one_before(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(camera_utils, "resolve_source_alias", alias)
    assert without_the_time(bubble_of(name)) == RECORD[name]


class _Reading:
    """A plugin that reads its own tool's result for the bubble."""

    name = "reader"

    def tool_bubble(self, tool_name: str, result: str) -> ToolBubble | None:
        if tool_name != "look":
            return None
        url = json.loads(result)["picture"]
        return ToolBubble([BubbleArtifact(KIND_VISION_IMAGES, {"urls": [url], "alt": "Blick"})],
                          {url: ("Blick", "Ein Baum.")}, ["👁️ gelesen"])


class _Turn:
    backend_type = "vllm"

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        for name in ("look", "other"):
            yield {"type": "tool_call", "name": name, "arguments": "{}"}
            yield {"type": "tool_result", "name": name, "result": json.dumps({"picture": f"/_upload/x/{name}.jpg"})}
        yield {"type": "content", "text": "![Blick](/_upload/x/look.jpg)"}
        yield {"type": "done", "metrics": {}}


def _run() -> tuple[Any, list[str]]:
    async def run() -> tuple[Any, list[str]]:
        debug: list[str] = []
        async for event in run_llm_stream(_Turn(), "m", [], SimpleNamespace(enable_thinking=False), "AIfred",  # type: ignore[arg-type]
                                          source="browser"):
            if event["type"] == "debug":
                debug.append(event["message"])
            if event["type"] == "pipeline_result":
                return event["result"], debug
        raise AssertionError("no pipeline result")

    return asyncio.run(run())


def test_a_plugin_reads_the_bubble_from_its_own_tools_result(monkeypatch: pytest.MonkeyPatch) -> None:
    """Until 5c-2a the core read the camera tools' keys itself; now any plugin that is on reports what its tool's
    result adds: artifacts where the tool ran, descriptions over the pictures shown, lines for the debug console."""
    monkeypatch.setattr(plugin_registry, "discover_tools", lambda: [_Reading()])
    result, debug = _run()
    assert [artifact.data["urls"] for artifact in result.artifacts] == [["/_upload/x/look.jpg"]]
    assert "Ein Baum." in result.text[: result.text.index("</image_descriptions>")]
    assert debug == ["👁️ gelesen"]


def test_a_plugin_that_is_off_adds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "discover_tools", list)      # every tool plugin off
    result, debug = _run()
    assert result.artifacts == [] and "<image_descriptions>" not in result.text and debug == []


class _ForeignTurn:
    """A tool that is not a camera tool returns the keys of one (``image_url`` and ``source_id``)."""

    backend_type = "vllm"

    def __init__(self, tool_name: str) -> None:
        self._tool_name = tool_name

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        result = json.dumps({"success": True, "source_id": "cam_door", "image_url": "/_upload/vigilantia/a.jpg"})
        yield {"type": "tool_call", "name": self._tool_name, "arguments": "{}"}
        yield {"type": "tool_result", "name": self._tool_name, "result": result}
        yield {"type": "content", "text": "Fertig."}
        yield {"type": "done", "metrics": {}}


def _artifacts_of(tool_name: str) -> list[BubbleArtifact]:
    async def run() -> list[BubbleArtifact]:
        async for event in run_llm_stream(_ForeignTurn(tool_name), "m", [], SimpleNamespace(enable_thinking=False),  # type: ignore[arg-type]
                                          "AIfred", source="browser"):
            if event["type"] == "pipeline_result":
                return list(event["result"].artifacts)
        raise AssertionError("no pipeline result")

    return asyncio.run(run())


def test_only_the_camera_tools_results_become_a_camera_gallery(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deliberate narrowing of 5c-2a: before, the core made a camera gallery of any tool's result with
    ``image_url`` and ``source_id``; now the Vigilantia plugin reads only its own tools' results (``tool_bubble``)."""
    from aifred.plugins.tools.vigilantia import tools as vision_plugin

    monkeypatch.setattr(camera_utils, "resolve_source_alias", alias)
    monkeypatch.setattr(plugin_registry, "discover_tools", lambda: [vision_plugin.plugin])
    assert _artifacts_of("some_other_tool") == []
    assert [artifact.data for artifact in _artifacts_of("vigilantia_capture")] == [
        {"urls": ["/_upload/vigilantia/a.jpg"], "alt": "Türkamera"}]
