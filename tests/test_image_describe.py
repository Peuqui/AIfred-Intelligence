"""``describe_image`` (5c-2c, Peuqui 01.12.2026): the pictures of a conversation (uploads, what read_file prepared,
sandbox screenshots) are described by a tool of the core, there with every plugin off, by the Regel A of
``vision_routing``. It reaches only the core's folders of its own session, never a plugin's folder. The camera
plugin's ``vision_analyze`` takes camera pictures only (its own folders) and describes them by Regel B."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from camera_bubble_scenarios import SCENARIOS, UPLOAD, _analysis, bubble_of, without_the_time

from aifred.lib import agent_config, image_describe, plugin_registry, vision_analyzer, vision_routing, vision_utils
from aifred.lib.agent_config import AgentConfig
from aifred.lib.perf_metrics import InferenceWork
from aifred.lib.plugin_base import PluginContext
from aifred.lib.upload_files import UploadFolder
from aifred.lib.vision_analyzer import VisionAnalysis, vlm_stats
from aifred.lib.vision_routing import Describer

SESSION = "a" * 32
OTHER = "b" * 32
CTX = PluginContext(agent_id="aifred", lang="de", session_id=SESSION, source="browser")
RECORD: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "camera_bubble_before_5c2a.json").read_text(encoding="utf-8"))


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """The core's upload folder of the conversation and a plugin's camera folder, both in tmp."""
    uploads, camera = tmp_path / "upload" / "images", tmp_path / "vigilantia"
    monkeypatch.setattr(vision_utils, "UPLOAD_IMAGES_DIR", uploads)
    monkeypatch.setattr(vision_utils, "plugin_upload_folders",
                        lambda: [UploadFolder("/_upload/vigilantia", camera, "vigilantia_images", True)])
    for folder in (uploads / SESSION, uploads / OTHER, camera / "toolcall" / SESSION):
        folder.mkdir(parents=True)
    return {"uploads": uploads, "camera": camera}


@pytest.fixture
def describer(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The describers' choice and the image model, faked: which rule chose, and what was described."""
    seen: list[str] = []
    monkeypatch.setattr("aifred.lib.config.get_effective_model_from_settings", lambda agent_id: "main-model")

    def rule_a(main_model: str) -> Describer:
        seen.append(f"A:{main_model}")
        return Describer("describer-a", evicts_chat_model=False)

    def rule_b(vlm_model: str, *, explicit: bool) -> Describer:
        seen.append(f"B:explicit={explicit}")
        return Describer("describer-b", evicts_chat_model=False)

    async def analyze(frames: list[Any], prompt: str, *, while_held: str, model: str, max_pixels: int) -> VisionAnalysis:
        seen.append(f"{model}:{len(frames)}:{while_held}:{max_pixels}")
        stats = vlm_stats(InferenceWork(prefill_tokens=10, prefill_s=0.1, decode_tokens=5, decode_s=0.1),
                          backend="llamacpp", wall_clock_s=0.2, ttft_s=0.1, load_s=0.0)
        return VisionAnalysis(text="Ein Hund im Gras.", model=model, prompt=prompt, n_frames=len(frames),
                              duration_ms=200.0, metadata={"stats": stats})

    monkeypatch.setattr(vision_routing, "image_describer", rule_a)
    monkeypatch.setattr(vision_routing, "camera_describer", rule_b)
    monkeypatch.setattr(vision_analyzer, "analyze_sequence", analyze)
    return seen


def _describe(**arguments: Any) -> dict[str, Any]:
    (tool,) = image_describe.describe_image_tools(CTX)
    result: dict[str, Any] = json.loads(asyncio.run(tool.executor(**arguments)))
    return result


def _picture(folder: Path, name: str = "foto.jpg") -> Path:
    path = folder / name
    path.write_bytes(b"\xff\xd8\xff\xd9")
    return path


# ── The core's tool ──────────────────────────────────────────────────────────────────────────────────────────────


def test_an_upload_is_described_by_rule_a_at_full_resolution(folders: dict[str, Path], describer: list[str]) -> None:
    _picture(folders["uploads"] / SESSION)
    result = _describe(image_urls=f"_upload/images/{SESSION}/foto.jpg", prompt="Was siehst du?")
    assert result["success"] is True and result["description"] == "Ein Hund im Gras."
    assert describer == ["A:main-model", "describer-a:1:wait:0"]
    # the URL of the resolved file, with its leading slash, whatever the model wrote
    assert result["image_url"] == f"/_upload/images/{SESSION}/foto.jpg"


def test_a_camera_picture_is_not_a_picture_of_the_conversation(folders: dict[str, Path], describer: list[str]) -> None:
    """A plugin's folder resolves for every session (url_to_file_path), but it is no part of a conversation: the core's
    tool never reads it."""
    _picture(folders["camera"] / "toolcall" / SESSION, "tuer.jpg")
    url = f"/_upload/vigilantia/toolcall/{SESSION}/tuer.jpg"
    assert vision_utils.url_to_file_path(url, SESSION) is not None
    result = _describe(image_urls=[url])
    assert result["success"] is False and "not found in this conversation" in result["error"]
    assert describer == []


def test_another_sessions_upload_is_refused(folders: dict[str, Path], describer: list[str]) -> None:
    _picture(folders["uploads"] / OTHER)
    result = _describe(image_urls=[f"/_upload/images/{OTHER}/foto.jpg"])
    assert result["success"] is False and describer == []


def test_a_film_is_refused(folders: dict[str, Path], describer: list[str]) -> None:
    _picture(folders["uploads"] / SESSION, "clip.mp4")
    result = _describe(image_urls=[f"/_upload/images/{SESSION}/clip.mp4"])
    assert result["success"] is False and "film" in result["error"] and describer == []


def test_it_is_offered_where_every_sender_is_verified_as_before() -> None:
    """As vision_analyze was before the split (security.senders_verified): the browser yes, e-mail no."""
    assert [tool.name for tool in image_describe.describe_image_tools(CTX)] == ["describe_image"]
    mail = PluginContext(agent_id="aifred", lang="de", session_id=SESSION, source="email")
    assert image_describe.describe_image_tools(mail) == []


def test_it_is_in_the_toolkit_with_every_plugin_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib.agent_memory import prepare_agent_toolkit

    monkeypatch.setattr(plugin_registry, "collect_plugin_tools", lambda ctx: [])
    monkeypatch.setattr(plugin_registry, "discover_tools", list)
    granted = AgentConfig(display_name="AIfred", emoji="", description="", role="agent", color="#000000",
                          tools=["describe_image"])
    monkeypatch.setattr(agent_config, "get_agent_config", lambda agent_id: granted)
    _, toolkit = asyncio.run(prepare_agent_toolkit("aifred", "Was ist auf dem Bild?", memory_enabled=False,
                                                   session_id=SESSION))
    assert toolkit is not None and [tool.name for tool in toolkit.tools] == ["describe_image"]


def test_its_status_line_comes_from_the_core(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib.i18n import t
    from aifred.lib.turn_service import _tool_call_status

    monkeypatch.setattr(plugin_registry, "discover_tools", list)
    assert _tool_call_status("describe_image", {}, "de") == t("tool_describe_image", lang="de") != ""


def test_its_bubble_is_the_one_of_an_analysed_upload_with_every_plugin_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bubble the camera plugin made of an analysed upload before (the record of 5c-2a), now read by the core
    itself; only the picture's label is its file name instead of the camera's fallback "Snapshot"."""
    monkeypatch.setattr(plugin_registry, "discover_tools", list)
    monkeypatch.setitem(SCENARIOS, "describe upload", (
        [("describe_image", _analysis(vlm_raw="Ein Hund im Gras.", image_url=UPLOAD))], "Ein Hund."))
    label = Path(UPLOAD).name
    before = json.loads(json.dumps(RECORD["analyze upload"]).replace("Snapshot", label))
    for artifact in before["artifacts"]:   # the picture's reference at the text's start is longer by the label's length
        artifact["offset"] += len(label) - len("Snapshot")
    assert without_the_time(bubble_of("describe upload")) == before


# ── The camera plugin's tool ─────────────────────────────────────────────────────────────────────────────────────


def _analyze(**arguments: Any) -> dict[str, Any]:
    from aifred.plugins.tools import vision

    tools = {tool.name: tool for tool in vision.plugin.get_tools(CTX)}
    result: dict[str, Any] = json.loads(asyncio.run(tools["vision_analyze"].executor(**arguments)))
    return result


def _camera_plugin_in(folders: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools import vision

    monkeypatch.setattr(vision, "VIGILANTIA_DIR", folders["camera"])
    monkeypatch.setattr(vision, "analyze_sequence", vision_analyzer.analyze_sequence)   # the fake of ``describer``
    monkeypatch.setattr(vision, "_store", lambda: _NoStore())
    monkeypatch.setattr("aifred.lib.vision_prewarm.get_active_vlm_model", lambda: "vlm")


class _NoStore:
    def add_event(self, **event: Any) -> None:
        return None


def test_the_camera_tool_refuses_a_picture_of_the_conversation(folders: dict[str, Path], describer: list[str],
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    _camera_plugin_in(folders, monkeypatch)
    _picture(folders["uploads"] / SESSION)
    result = _analyze(image_urls=[f"/_upload/images/{SESSION}/foto.jpg"])
    assert result["success"] is False and "describe_image" in result["error"]
    assert describer == []


def test_the_camera_tool_describes_by_rule_b_even_without_a_source(folders: dict[str, Path], describer: list[str],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """A camera picture is the camera's: Regel B (before 5c-2c a camera picture without source_id went by Regel A)."""
    _camera_plugin_in(folders, monkeypatch)
    _picture(folders["camera"] / "toolcall" / SESSION, "tuer.jpg")
    result = _analyze(image_urls=[f"/_upload/vigilantia/toolcall/{SESSION}/tuer.jpg"])
    assert result["success"] is True
    assert describer == ["B:explicit=True", "describer-b:1:wait:0"]
