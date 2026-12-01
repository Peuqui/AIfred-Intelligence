"""Tests für aifred.plugins.tools.vigilantia — VisionPlugin tools.

Tests umgehen die echte ``data/vigilantia/vigilantia.db`` indem sie die Modul-
Hilfsfunktionen ``_store`` / ``_watcher`` per monkeypatch auf eine tmp-DB
umlenken. ``ollama`` wird gemockt — keine echten VLM-Calls.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest
from fake_gpu_orc import FakeGpuOrc, install_fake_gpu_orc
from fake_tts_service import FakeTTSService, catalog_row, install_fake_service

from aifred.plugins.tools.vigilantia import tools as vp
from aifred.lib.frame import Frame
from aifred.plugins.tools.vigilantia.frame_sources import (
    SourceInfo,
    register,
    unregister_kind,
)
from aifred.lib.image_model import ImageModel, parse
from aifred.lib.plugin_base import PluginContext
from aifred.plugins.tools.vigilantia.vision_filters.face_detect import FaceDetection
from aifred.plugins.tools.vigilantia.vision_store import VisionStore
from aifred.plugins.tools.vigilantia.vision_watcher import VisionWatcher
from camera_folders import serve_camera_folders_from


def run(coro):
    return asyncio.run(coro)


# ── Fake source ─────────────────────────────────────────────────────


def _encode_jpeg(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    assert ok
    return bytes(buf)


def _blank() -> bytes:
    return _encode_jpeg(np.zeros((240, 320, 3), dtype=np.uint8))


def _gray(path: Path) -> np.ndarray:
    picture = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    assert picture is not None
    return picture


def _rect() -> bytes:
    img = np.zeros((240, 320, 3), dtype=np.uint8)
    cv2.rectangle(img, (40, 40), (260, 200), (255, 255, 255), thickness=-1)
    return _encode_jpeg(img)


class FakeSource:
    kind: str = "test-cam"

    def __init__(self, source_id: str, frames: list[bytes] | None = None):
        self.source_id = source_id
        self.display_name = f"Fake {source_id}"
        self._frames = frames or [_blank()]
        self._idx = 0

    def is_available(self) -> bool:
        return True

    async def snapshot(self, *, width: int = 0, height: int = 0) -> Frame:
        b = self._frames[self._idx % len(self._frames)]
        self._idx += 1
        return Frame(
            source_id=self.source_id,
            timestamp=datetime.now(),
            image_bytes=b,
            format="jpeg",
            width=320,
            height=240,
        )

    async def stream(
        self, fps: float = 1.0, *, width: int = 0, height: int = 0
    ) -> AsyncIterator[Frame]:
        for _ in range(len(self._frames)):
            yield await self.snapshot()
            await asyncio.sleep(0.01)

    def info(self) -> SourceInfo:
        return SourceInfo(
            source_id=self.source_id,
            display_name=self.display_name,
            kind=self.kind,
            width=320,
            height=240,
            fps=1.0,
            available=True,
        )


class FakeUnavailableSource(FakeSource):
    def is_available(self) -> bool:
        return False


# ── Fixtures ───────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _tts_catalog(monkeypatch, tmp_path: Path):
    """The describer routing asks the TTS catalog which engines hold GPU memory; without a service
    answering, it only worked when an earlier test had left the catalog in the 2 s cache."""
    install_fake_service(monkeypatch, tmp_path, FakeTTSService([catalog_row("xtts", status="stopped")]))


@pytest.fixture(autouse=True)
def _isolate_registry():
    unregister_kind("test-cam")
    yield
    unregister_kind("test-cam")


@pytest.fixture()
def store(tmp_path: Path) -> VisionStore:
    return VisionStore(tmp_path / "plugin_vigilantia.db")


@pytest.fixture()
def patched_plugin(monkeypatch, store: VisionStore, tmp_path: Path):
    """Redirect _store/_watcher to a tmp DB and frames_dir for the test.

    ``has_native_vision`` wird auf False gepinnt: das Routing liest sonst
    die ECHTE llama-swap-Config des Hosts — auf einer Maschine mit
    mmproj-Hauptmodell nähmen die analyze-Tests den llamacpp-Pfad statt
    des gemockten Ollama-Pfads (Test-Isolation).
    """
    install_fake_gpu_orc(monkeypatch, FakeGpuOrc())
    # Ohne das hinge das Routing am echten freien Speicher der Karten dieses Rechners.
    monkeypatch.setattr("aifred.lib.vision_routing.fitting_visiond", lambda name: (None, None))
    # The image model is the Vision-LLM of the main settings (not the real settings.json of this machine).
    monkeypatch.setattr("aifred.lib.vision_routing.settings_model", lambda role: "qwen3-vl:4b-instruct-q8_0" if role == "vision" else "")
    watcher = VisionWatcher(store, frames_dir=tmp_path / "frames")
    monkeypatch.setattr(vp, "_store", lambda: store)
    monkeypatch.setattr(vp, "_watcher", lambda store=None: watcher)
    import aifred.lib.vision_utils as _vu
    monkeypatch.setattr(_vu, "has_native_vision", lambda m: False)
    yield vp
    run(watcher.shutdown())


@pytest.fixture()
def ctx(tmp_path: Path) -> PluginContext:
    # session_id MUST be 32 hex chars to pass vision_utils path-safety check
    return PluginContext(
        agent_id="test-agent",
        lang="de",
        session_id="a" * 32,
        source="browser",
    )


def _exec_tool(tool, **kwargs) -> dict:
    """Run tool executor and parse JSON response."""
    raw = run(tool.executor(**kwargs))
    result: dict = json.loads(raw)
    return result


# ── list_sources / rescan ──────────────────────────────────────────


def _filter_test_sources(result: dict) -> list[dict]:
    """Real V4L2 hardware may be present on the host — keep only test-cam."""
    return [s for s in result["sources"] if s["kind"] == "test-cam"]


class TestListSources:
    def test_no_test_sources_when_none_registered(self, patched_plugin, ctx):
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_list_sources"])
        assert result["success"] is True
        test_sources = _filter_test_sources(result)
        assert test_sources == []

    def test_with_one_source(self, patched_plugin, ctx):
        register(FakeSource("cam/test-list"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_list_sources"])
        test_sources = _filter_test_sources(result)
        assert len(test_sources) == 1
        assert test_sources[0]["source_id"] == "cam/test-list"
        assert test_sources[0]["available"] is True
        assert test_sources[0]["width"] == 320

    def test_rescan_does_not_crash(self, patched_plugin, ctx):
        # V4L2 rescan finds whatever hardware is on the host (or nothing) —
        # must not crash and return a structured response.
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_rescan_sources"])
        assert result["success"] is True
        assert isinstance(result["ids"], list)


# ── capture ────────────────────────────────────────────────────────


class TestCapture:
    def test_unknown_source(self, patched_plugin, ctx):
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_capture"], source_id="cam/no")
        assert result["success"] is False
        assert "unknown source" in result["error"]

    def test_unavailable_source(self, patched_plugin, ctx):
        register(FakeUnavailableSource("cam/test-down"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-down")
        assert result["success"] is False
        assert "not available" in result["error"]

    def test_photo_is_saved_and_returns_url(self, patched_plugin, ctx, monkeypatch, tmp_path: Path):
        # Redirect the vigilantia tree to a tmp path so the save doesn't
        # pollute data/: the plugin's folder (its upload_folders feed
        # get_image_url's path→URL mapping) and its save target.
        vig = tmp_path / "vigilantia"
        serve_camera_folders_from(monkeypatch, vp, vig)

        register(FakeSource("cam/test-snap"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-snap")
        assert result["success"] is True
        assert result["source_id"] == "cam/test-snap"
        assert "image_url" in result
        assert result["image_url"].startswith("/_upload/vigilantia/")
        # No markdown echo anymore — the pipeline pins exactly one image.
        assert "markdown" not in result
        # File should actually exist under the patched base dir
        rel = result["image_url"].removeprefix("/_upload/vigilantia/")
        assert (vig / rel).exists()

    def test_the_zone_blackout_reaches_the_photo(self, patched_plugin, ctx, monkeypatch, tmp_path: Path):
        """A photo an agent asks for goes through the output chain: a blacked-out zone is black in it (DSGVO)."""
        import aifred.plugins.tools.vigilantia.vision_capture as vc
        from aifred.plugins.tools.vigilantia.vision_filters.zone_mask import ZoneMask

        vig = tmp_path / "vigilantia"
        serve_camera_folders_from(monkeypatch, vp, vig)
        everything_black = ZoneMask("cam/test-mask", 2, 2, np.full((2, 2), 2, dtype=np.uint8))   # 2 = blackout
        monkeypatch.setattr(vc, "load_zone_mask", lambda source_id: everything_black)
        register(FakeSource("cam/test-mask", frames=[_rect()]))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-mask")
        assert result["success"] is True
        stored = vig / result["image_url"].removeprefix("/_upload/vigilantia/")
        picture = _gray(stored)
        # The white rectangle of the stub picture is gone (the overlay's text sits below it, at the lower left).
        assert picture[50:190, 50:250].max() < 40, "the zone is not blacked out"
        # ... and without the mask it is there: the same photo of another camera
        monkeypatch.setattr(vc, "load_zone_mask", lambda source_id: None)
        register(FakeSource("cam/test-unmasked", frames=[_rect()]))
        unmasked = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-unmasked")
        picture = _gray(vig / unmasked["image_url"].removeprefix("/_upload/vigilantia/"))
        assert picture[50:190, 50:250].min() > 200


# ── analyze ────────────────────────────────────────────────────────


class TestAnalyze:
    def _patch_dirs(self, monkeypatch, tmp_path):
        # Redirect the vigilantia tree to tmp so snapshot saves there and
        # analyze can resolve the image_url back to a real file.
        vig = tmp_path / "vigilantia"
        serve_camera_folders_from(monkeypatch, vp, vig)

    def test_analyze_calls_ollama_and_logs_event(
        self, patched_plugin, ctx, store, monkeypatch, tmp_path: Path
    ):
        self._patch_dirs(monkeypatch, tmp_path)

        async def fake_generate(self, **kwargs):
            return {"response": "Eine Person steht vor der Tür."}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        register(FakeSource("cam/test-analyze"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        # New flow: snapshot captures, analyze runs the VLM on its image_url.
        snap = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-analyze")
        assert snap["success"] is True
        result = _exec_tool(
            tools["vigilantia_analyze"],
            image_urls=[snap["image_url"]],
            source_id="cam/test-analyze",
            prompt="Was siehst du?",
        )
        assert result["success"] is True
        assert result["description"] == "Eine Person steht vor der Tür."
        assert result["n_frames"] == 1
        # Event in DB
        events = store.query_events(source_id="cam/test-analyze")
        assert len(events) == 1
        assert events[0]["event_type"] == "vlm_analysis"

    def test_record_a_film_then_analyze_it(
        self, patched_plugin, ctx, store, monkeypatch, tmp_path: Path
    ):
        """vigilantia_capture with duration_s → film in the vigilantia tree → vigilantia_analyze on its film_url: the model gets pictures out of it."""
        import aifred.plugins.tools.vigilantia.vision_recording as vr
        from aifred.lib.config import VISION_DESCRIBE_MAX_FRAMES

        self._patch_dirs(monkeypatch, tmp_path)
        monkeypatch.setattr(vr, "RECORDINGS_DIR", tmp_path / "vigilantia" / "recordings")
        seen: dict = {}

        async def fake_generate(self, **kwargs):
            seen["images"] = len(kwargs["images"])
            return {"response": "Eine Person geht durchs Bild."}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
        register(FakeSource("cam/test-record"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        recorded = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-record", duration_s=1.5, interval_s=0.2)
        assert recorded["success"] is True and recorded["film_url"].endswith(".mp4")
        assert recorded["film_url"].startswith("/_upload/vigilantia/recordings/")
        assert recorded["n_frames"] >= 7
        result = _exec_tool(tools["vigilantia_analyze"], image_urls=[recorded["film_url"]], source_id="cam/test-record")
        assert result["success"] is True and result["description"] == "Eine Person geht durchs Bild."
        assert result["film_url"] == recorded["film_url"] and result["image_url"] == ""
        assert 1 < seen["images"] <= VISION_DESCRIBE_MAX_FRAMES
        # a film goes in alone
        mixed = _exec_tool(tools["vigilantia_analyze"], image_urls=[recorded["film_url"], recorded["film_url"]])
        assert mixed["success"] is False
        # limits of config.py are answered with the limit
        too_long = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-record", duration_s=100000)
        assert too_long["success"] is False and "at most" in too_long["error"]

    def test_analyze_empty_vlm_response_returns_error(
        self, patched_plugin, ctx, monkeypatch, tmp_path: Path
    ):
        # VLM keeps returning empty (even after analyze_sequence's retry) →
        # the tool must NOT hand the LLM a silent empty description, but an
        # honest error with a retry hint.
        self._patch_dirs(monkeypatch, tmp_path)

        async def empty_generate(self, **kwargs):
            return {"response": "", "eval_count": 0}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", empty_generate)

        register(FakeSource("cam/test-empty"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        snap = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-empty")
        result = _exec_tool(
            tools["vigilantia_analyze"],
            image_urls=[snap["image_url"]],
            source_id="cam/test-empty",
        )
        assert result["success"] is False
        assert "no description" in result["error"].lower()

    def test_analyze_rejects_missing_image_urls(self, patched_plugin, ctx):
        # analyze no longer captures — without image_urls it must error,
        # not silently grab a frame.
        register(FakeSource("cam/test-noimg"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_analyze"], image_urls=[])
        assert result["success"] is False
        assert "image_urls required" in result["error"]

    def test_analyze_multi_frame(self, patched_plugin, ctx, monkeypatch, tmp_path: Path):
        self._patch_dirs(monkeypatch, tmp_path)
        captured = {}

        async def fake_generate(self, **kwargs):
            captured.update(kwargs)
            return {"response": "ok"}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)

        register(FakeSource("cam/test-multi", frames=[_blank(), _rect(), _blank()]))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        # Three captures → analyze them as one sequence.
        urls = [_exec_tool(tools["vigilantia_capture"], source_id="cam/test-multi")["image_url"] for _ in range(3)]
        assert len(set(urls)) == 3
        result = _exec_tool(
            tools["vigilantia_analyze"],
            image_urls=urls,
            source_id="cam/test-multi",
        )
        assert result["success"] is True
        assert result["n_frames"] == 3
        assert len(captured["images"]) == 3

    def test_analyze_without_prompt_asks_the_shared_default_question(self, patched_plugin, ctx, monkeypatch, tmp_path: Path):
        """No prompt from the caller and none in the settings: the question comes from the one prompt file
        (vision/default_question), not from a literal in the plugin."""
        from aifred.lib.prompt_loader import load_prompt

        self._patch_dirs(monkeypatch, tmp_path)
        captured = {}

        async def fake_generate(self, **kwargs):
            captured.update(kwargs)
            return {"response": "ok"}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
        register(FakeSource("cam/test-default", frames=[_blank()]))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        url = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-default")["image_url"]
        result = _exec_tool(tools["vigilantia_analyze"], image_urls=[url], source_id="cam/test-default")
        assert result["success"] is True
        assert load_prompt("vision/default_question") in captured["prompt"]
        assert "Beschreibe knapp" not in captured["prompt"]


# ── enroll_face ────────────────────────────────────────────────────


class TestEnrollFace:
    def test_no_face_in_frame(self, patched_plugin, ctx, monkeypatch):
        # Patch the module-level detector to return [] (no face)
        class NoFaceDet:
            def detect(self, frame):
                return []

        monkeypatch.setattr(vp, "get_default_detector", lambda: NoFaceDet())

        register(FakeSource("cam/test-enroll"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(
            tools["vigilantia_enroll_face"], name="Bob", source_id="cam/test-enroll"
        )
        assert result["success"] is False
        assert "no face" in result["error"]

    def test_enroll_creates_face_and_embedding(
        self, patched_plugin, ctx, store, monkeypatch
    ):
        emb = np.random.default_rng(1).standard_normal(512).astype(np.float32)
        emb /= np.linalg.norm(emb)

        class OneFaceDet:
            def detect(self, frame):
                return [
                    FaceDetection(
                        bbox=(10, 10, 50, 50),
                        embedding=emb,
                        detection_score=0.91,
                        keypoints=None,
                    )
                ]

        monkeypatch.setattr(vp, "get_default_detector", lambda: OneFaceDet())

        register(FakeSource("cam/test-enroll-ok"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(
            tools["vigilantia_enroll_face"],
            name="Alice",
            source_id="cam/test-enroll-ok",
            notes="from test",
        )
        assert result["success"] is True
        assert result["name"] == "Alice"
        # Face exists in store
        face = store.get_face_by_name("Alice")
        assert face is not None
        # Embedding exists
        embeddings = store.list_embeddings(int(face["id"]))
        assert len(embeddings) == 1

    def test_enroll_existing_name_appends_embedding(
        self, patched_plugin, ctx, store, monkeypatch
    ):
        emb1 = np.random.default_rng(1).standard_normal(512).astype(np.float32)
        emb1 /= np.linalg.norm(emb1)
        emb2 = np.random.default_rng(2).standard_normal(512).astype(np.float32)
        emb2 /= np.linalg.norm(emb2)

        # First detection returns emb1, second returns emb2
        calls = [emb1, emb2]

        class SeqDet:
            def detect(self, frame):
                return [
                    FaceDetection(
                        bbox=(0, 0, 10, 10),
                        embedding=calls.pop(0),
                        detection_score=0.9,
                        keypoints=None,
                    )
                ]

        monkeypatch.setattr(vp, "get_default_detector", lambda: SeqDet())

        register(FakeSource("cam/test-enroll-twice"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        r1 = _exec_tool(
            tools["vigilantia_enroll_face"],
            name="Charlie",
            source_id="cam/test-enroll-twice",
        )
        r2 = _exec_tool(
            tools["vigilantia_enroll_face"],
            name="Charlie",
            source_id="cam/test-enroll-twice",
        )
        assert r1["success"] is True
        assert r2["success"] is True
        assert r1["face_id"] == r2["face_id"]
        face = store.get_face_by_name("Charlie")
        assert face is not None
        embeddings = store.list_embeddings(int(face["id"]))
        assert len(embeddings) == 2

    def test_empty_name_rejected(self, patched_plugin, ctx):
        register(FakeSource("cam/test-emptyname"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(
            tools["vigilantia_enroll_face"], name="  ", source_id="cam/test-emptyname"
        )
        assert result["success"] is False


# ── watch / stop / list ─────────────────────────────────────────────


class TestWatchTools:
    def test_start_then_stop(self, patched_plugin, ctx):
        # All three tool calls must run inside the SAME asyncio.run because
        # vigilantia_start_watch creates a background task on the current loop;
        # a fresh loop in the next call would not see it.
        register(FakeSource("cam/test-watch", frames=[_blank()] * 50))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}

        async def go():
            start_raw = await tools["vigilantia_start_watch"].executor(
                source_id="cam/test-watch", fps=10.0, run_face_detect=False
            )
            start = json.loads(start_raw)
            assert start["success"] is True
            assert start["running"] is True

            # Tiny breather so the task has scheduled itself
            await asyncio.sleep(0.02)
            active_raw = await tools["vigilantia_list_active_watches"].executor()
            active = json.loads(active_raw)
            assert active["count"] >= 1
            assert any(w["source_id"] == "cam/test-watch" for w in active["watches"])

            stop_raw = await tools["vigilantia_stop_watch"].executor(
                source_id="cam/test-watch"
            )
            return json.loads(stop_raw)

        stop = run(go())
        assert stop["success"] is True

    def test_start_unknown_source(self, patched_plugin, ctx):
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_start_watch"], source_id="cam/nada")
        assert result["success"] is False


# ── query_events ───────────────────────────────────────────────────


class TestQueryEvents:
    def test_query_empty(self, patched_plugin, ctx):
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_query_events"])
        assert result["success"] is True
        assert result["count"] == 0

    def test_query_with_filter(self, patched_plugin, ctx, store):
        store.add_event("cam/x", "motion", confidence=0.5)
        store.add_event("cam/x", "face_known", face_id=None)
        store.add_event("cam/y", "motion")
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        result = _exec_tool(tools["vigilantia_query_events"], source_id="cam/x")
        assert result["count"] == 2
        result2 = _exec_tool(
            tools["vigilantia_query_events"], source_id="cam/x", event_type="motion"
        )
        assert result2["count"] == 1
        assert result2["events"][0]["event_type"] == "motion"


# ── Plugin self-checks ────────────────────────────────────────────


class TestPluginMeta:
    def test_plugin_satisfies_protocol(self, patched_plugin):
        from aifred.lib.plugin_base import ToolPlugin

        assert isinstance(vp.plugin, ToolPlugin)

    def test_is_available_with_settings_present(self, patched_plugin, monkeypatch, tmp_path):
        # Not the real settings file of this machine: it is local (gitignored) and missing elsewhere.
        settings = tmp_path / "settings.json"
        settings.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(vp, "VISION_SETTINGS_PATH", settings)
        assert vp.plugin.is_available() is True

    def test_is_not_available_without_settings(self, patched_plugin, monkeypatch, tmp_path):
        monkeypatch.setattr(vp, "VISION_SETTINGS_PATH", tmp_path / "missing.json")
        assert vp.plugin.is_available() is False

    def test_prompt_instructions_both_languages(self, patched_plugin, ctx):
        every_tool = {t.name for t in vp.plugin.get_tools(ctx)}
        de = vp.plugin.get_prompt_instructions("de", every_tool)
        en = vp.plugin.get_prompt_instructions("en", every_tool)
        assert "Webcam" in de
        assert "webcam" in en.lower()
        assert de != en

    def test_get_tools_returns_expected_set(self, patched_plugin, ctx):
        names = {t.name for t in vp.plugin.get_tools(ctx)}
        assert names == {
            "vigilantia_list_sources",
            "vigilantia_rescan_sources",
            "vigilantia_capture",
            "vigilantia_analyze",
            "vigilantia_enroll_face",
            "vigilantia_start_watch",
            "vigilantia_stop_watch",
            "vigilantia_list_active_watches",
            "vigilantia_query_events",
        }


class TestStartup:
    def test_the_start_starts_the_background_watchers(self, monkeypatch):
        """The server's start (``on_startup``, until 5c-2a called by name from server_startup)."""
        from aifred.plugins.tools.vigilantia import vision_autostart

        calls: list[str] = []

        async def start_all() -> int:
            calls.append("watchers")
            return 0

        monkeypatch.setattr(vision_autostart, "start_all_background_watchers", start_all)
        run(vp.plugin.on_startup())
        assert calls == ["watchers"]


class TestShutdown:
    def test_every_watch_ends_then_the_cameras_log_out_even_when_the_watcher_fails(self, monkeypatch):
        """The server's end (``on_shutdown``, until 5c-2a called by name from server_startup): the camera logout runs
        even when ending the watches fails."""
        from aifred.plugins.tools.vigilantia import vision_snap

        calls: list[str] = []

        class _Watcher:
            async def shutdown(self) -> None:
                calls.append("watches")
                raise RuntimeError("a camera hangs")

        async def close_clients() -> None:
            calls.append("logout")

        monkeypatch.setattr(vp, "get_default_watcher", lambda: _Watcher())
        monkeypatch.setattr(vision_snap, "close_clients", close_clients)
        run(vp.plugin.on_shutdown())
        assert calls == ["watches", "logout"]


class TestCaptureSources:
    """Who gets the camera tools: the user's own channels (the web page, the puck, Telegram and Discord with their
    sender allowlist), not e-mail (its allowlist knows "*" and domains, the sender is forgeable: a mail's text must not
    give an injected prompt an eye on the cameras)."""

    CAMERA_TOOLS = {"vigilantia_capture", "vigilantia_analyze", "vigilantia_query_events"}

    @pytest.mark.parametrize("source", ["browser", "freeecho2", "telegram", "discord"])
    def test_own_channels_get_the_camera_tools(self, patched_plugin, source):
        context = PluginContext(agent_id="test-agent", lang="de", session_id="a" * 32, source=source)
        assert self.CAMERA_TOOLS <= {t.name for t in vp.plugin.get_tools(context)}

    @pytest.mark.parametrize("source", ["email"])
    def test_open_channels_get_none(self, patched_plugin, source):
        context = PluginContext(agent_id="test-agent", lang="de", session_id="a" * 32, source=source)
        assert not self.CAMERA_TOOLS & {t.name for t in vp.plugin.get_tools(context)}

    # The gate before 5c-2a, when the plugin named the channels itself.
    BEFORE = ("browser", "freeecho2", "telegram", "discord")

    @pytest.mark.parametrize("source", ["browser", "scheduler", "webhook", "email", "telegram", "discord", "freeecho2",
                                        "ai_connect", "durchsagen", "", "ein_neuer_kanal"])
    def test_every_source_is_decided_as_before(self, patched_plugin, source):
        """The channels now say it of themselves (``BaseChannel.verified_senders``), the core for the browser
        (``security.senders_verified``): the same decision for every core source and every channel there is."""
        from aifred.lib.plugin_registry import all_channels

        assert {"email", "telegram", "discord", "freeecho2", "ai_connect"} <= set(all_channels())
        context = PluginContext(agent_id="test-agent", lang="de", session_id="a" * 32, source=source)
        offered = self.CAMERA_TOOLS <= {t.name for t in vp.plugin.get_tools(context)}
        assert offered == (source in self.BEFORE)

    def test_every_channel_there_is_is_decided_as_before(self, patched_plugin):
        from aifred.lib.plugin_registry import all_channels
        from aifred.lib.security import senders_verified

        assert {name: senders_verified(name) for name in all_channels()} == {
            name: name in self.BEFORE for name in all_channels()}


def _image_model(mode: str) -> ImageModel:
    """The core's setting image_model with ``mode`` and the defaults (this file's fixtures fake persisted_settings)."""
    return replace(parse({}), mode=mode)


class TestVisionMode:
    def test_mode_on_demand_returns_all_tools(self, patched_plugin, ctx, monkeypatch):
        monkeypatch.setattr("aifred.lib.image_model.image_model", lambda: _image_model("on-demand"))
        names = {t.name for t in vp.plugin.get_tools(ctx)}
        assert "vigilantia_capture" in names
        assert len(names) == 9

    def test_mode_live_returns_all_tools(self, patched_plugin, ctx, monkeypatch):
        monkeypatch.setattr("aifred.lib.image_model.image_model", lambda: _image_model("live"))
        names = {t.name for t in vp.plugin.get_tools(ctx)}
        assert len(names) == 9

    @staticmethod
    def _patch_dirs(monkeypatch, tmp_path):
        vig = tmp_path / "vigilantia"
        serve_camera_folders_from(monkeypatch, vp, vig)

    def test_mode_live_overrides_keep_alive_to_minus_one(
        self, patched_plugin, ctx, monkeypatch, tmp_path: Path
    ):
        self._patch_dirs(monkeypatch, tmp_path)
        captured: dict = {}

        async def fake_generate(self, **kwargs):
            captured.update(kwargs)
            return {"response": "ok"}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
        monkeypatch.setattr("aifred.lib.image_model.image_model", lambda: _image_model("live"))

        register(FakeSource("cam/test-live"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        snap = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-live")
        _exec_tool(
            tools["vigilantia_analyze"],
            image_urls=[snap["image_url"]], source_id="cam/test-live",
        )
        # live mode → int -1 (Ollama parses strings as duration; "-1"
        # would fail, so the keep-alive override must be a real int)
        assert captured["keep_alive"] == -1

    def test_mode_on_demand_uses_settings_keep_alive(
        self, patched_plugin, ctx, monkeypatch, tmp_path: Path
    ):
        self._patch_dirs(monkeypatch, tmp_path)
        captured: dict = {}

        async def fake_generate(self, **kwargs):
            captured.update(kwargs)
            return {"response": "ok"}

        import ollama

        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
        monkeypatch.setattr("aifred.lib.image_model.image_model", lambda: _image_model("on-demand"))

        register(FakeSource("cam/test-od"))
        tools = {t.name: t for t in vp.plugin.get_tools(ctx)}
        snap = _exec_tool(tools["vigilantia_capture"], source_id="cam/test-od")
        _exec_tool(
            tools["vigilantia_analyze"],
            image_urls=[snap["image_url"]], source_id="cam/test-od",
        )
        # settings.json hat "30m" als keep_alive — soll durchgereicht werden
        assert captured["keep_alive"] == "30m"
