"""``describe_image`` (5c-2c, Peuqui 01.12.2026): the pictures of a conversation (uploads, what read_file prepared,
screenshots in a chat's output) are described by a tool of the core, there with every plugin off, by the Regel A of
``vision_routing``. It reaches only the core's folders of its own session, never a plugin's folder. The camera
plugin's ``vigilantia_analyze`` takes camera pictures only (its own folders) and describes them by Regel B."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from camera_bubble_scenarios import SCENARIOS, UPLOAD, _analysis, bubble_of, without_the_time
from camera_folders import serve_camera_folders_from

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
    """The core's folders of a conversation (uploads, chat output), a plugin's camera folder and a folder outside
    every one, all in tmp."""
    from aifred.lib import config

    uploads, output, camera = tmp_path / "upload" / "images", tmp_path / "chat_output", tmp_path / "vigilantia"
    outside = tmp_path / "secret"
    monkeypatch.setattr(vision_utils, "UPLOAD_IMAGES_DIR", uploads)
    monkeypatch.setattr(config, "CHAT_OUTPUT_DIR", output)
    monkeypatch.setattr(vision_utils, "plugin_upload_folders",
                        lambda: [UploadFolder("/_upload/vigilantia/toolcall", camera / "toolcall", "vigilantia_toolcall", True)])
    for folder in (uploads / SESSION, uploads / OTHER, output / SESSION, camera / "toolcall" / SESSION, outside):
        folder.mkdir(parents=True)
    return {"uploads": uploads, "output": output, "camera": camera, "outside": outside}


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
    monkeypatch.setattr(vision_routing, "plugin_image_describer", rule_b)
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


@pytest.mark.parametrize("name", ["clip.mp4", "bericht.pdf", "notiz.txt"])
def test_anything_but_a_picture_is_refused(folders: dict[str, Path], describer: list[str], name: str) -> None:
    """Only pictures go to the image model (``vision_utils.is_image_file``); before, a document went to it as if it
    were one."""
    _picture(folders["output"] / SESSION, name)
    result = _describe(image_urls=[f"/_upload/chat_output/{SESSION}/{name}"])
    assert result["success"] is False and "no picture" in result["error"] and describer == []


def test_a_screenshot_in_the_output_keeps_its_own_url(folders: dict[str, Path], describer: list[str]) -> None:
    """The URL of the described picture is built from the same folders as the way back: a screenshot in the output keeps its
    /_upload/chat_output/ URL (before: "/_upload/images/<name>", a broken picture in the bubble and a URL in the
    history that a later call refused)."""
    _picture(folders["output"] / SESSION, "shot.png")
    url = f"/_upload/chat_output/{SESSION}/shot.png"
    result = _describe(image_urls=[url])
    assert result["success"] is True and result["image_url"] == url
    assert vision_utils.conversation_file_path(result["image_url"], SESSION) == folders["output"] / SESSION / "shot.png"


def test_a_file_outside_every_served_folder_has_no_url(folders: dict[str, Path]) -> None:
    """No URL guessed from a bare file name: it would name another file."""
    with pytest.raises(ValueError, match="no folder served"):
        vision_utils.get_image_url(_picture(folders["outside"], "s.jpg"))


def test_without_a_session_no_sessions_folder_is_reached(folders: dict[str, Path]) -> None:
    """An empty session id matched the empty first segment of "images//<other>/…" and reached another session."""
    _picture(folders["uploads"] / OTHER, "other.jpg")
    assert vision_utils.conversation_file_path(f"/_upload/images//{OTHER}/other.jpg", "") is None
    assert vision_utils.url_to_file_path(f"/_upload/images//{OTHER}/other.jpg", "") is None


@pytest.mark.parametrize("path", [f"{SESSION}/../{OTHER}/other.jpg", f"{SESSION}/../../../secret/s.jpg",
                                  f"{SESSION}/link.jpg", f"{SESSION}/dirlink/other.jpg"])
def test_no_way_out_of_the_own_folder(folders: dict[str, Path], describer: list[str], path: str) -> None:
    """``../`` and a symlink pointing out of the session's folder (to another session, outside) reach nothing."""
    _picture(folders["uploads"] / OTHER, "other.jpg")
    (folders["uploads"] / SESSION / "link.jpg").symlink_to(_picture(folders["outside"], "s.jpg"))
    (folders["uploads"] / SESSION / "dirlink").symlink_to(folders["uploads"] / OTHER)
    result = _describe(image_urls=[f"/_upload/images/{path}"])
    assert result["success"] is False and describer == []


@pytest.mark.parametrize("source", ["browser", "email", "scheduler", "webhook"])
def test_it_is_offered_in_every_source(source: str) -> None:
    """It reaches only the session's own pictures, so an unverified sender (a mail) gets it too (Peuqui 01.12.2026)."""
    context = PluginContext(agent_id="aifred", lang="de", session_id=SESSION, source=source)
    assert [tool.name for tool in image_describe.describe_image_tools(context)] == ["describe_image"]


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
    from aifred.plugins.tools.vigilantia import tools as vigilantia

    tools = {tool.name: tool for tool in vigilantia.plugin.get_tools(CTX)}
    result: dict[str, Any] = json.loads(asyncio.run(tools["vigilantia_analyze"].executor(**arguments)))
    return result


def _camera_plugin_in(folders: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools.vigilantia import tools as vigilantia

    serve_camera_folders_from(monkeypatch, vigilantia, folders["camera"])
    monkeypatch.setattr(vigilantia, "_store", lambda: _NoStore())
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


def test_the_camera_tool_describes_through_the_cores_describing(folders: dict[str, Path], describer: list[str],
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """One describing for both tools (image_describe.describe_pictures): the camera tool adds only its own."""
    _camera_plugin_in(folders, monkeypatch)
    _picture(folders["camera"] / "toolcall" / SESSION, "tuer.jpg")
    used: list[str] = []

    async def describe_pictures(frames: list[Any], prompt: str, pick: Any, *, what: str, tool: str) -> dict[str, Any]:
        used.append(f"{tool}:{len(frames)}")
        return {"n_frames": 1, "model": "m", "prompt": prompt, "duration_ms": 1.0, "description": "Eine Tür.",
                "vlm_raw": "Eine Tür.", "vlm_stats": {}}

    monkeypatch.setattr(image_describe, "describe_pictures", describe_pictures)
    result = _analyze(image_urls=[f"/_upload/vigilantia/toolcall/{SESSION}/tuer.jpg"])
    assert result["success"] is True and result["description"] == "Eine Tür." and used == ["vigilantia_analyze:1"]
    assert result["image_url"] == f"/_upload/vigilantia/toolcall/{SESSION}/tuer.jpg"


def test_the_camera_tool_describes_by_rule_b_even_without_a_source(folders: dict[str, Path], describer: list[str],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """A camera picture is the camera's: Regel B (before 5c-2c a camera picture without source_id went by Regel A)."""
    _camera_plugin_in(folders, monkeypatch)
    _picture(folders["camera"] / "toolcall" / SESSION, "tuer.jpg")
    result = _analyze(image_urls=[f"/_upload/vigilantia/toolcall/{SESSION}/tuer.jpg"])
    assert result["success"] is True
    assert describer == ["B:explicit=True", "describer-b:1:wait:0"]
