"""Regression tests for the describe/query path:

* ``VisionStore.get_event`` — direct primary-key lookup that must find ANY
  event, not just the most recent ones (the bug that left every event beyond
  the most-recent-1000 forever undescribed).
* ``query_events(limit=None)`` — no artificial cap.
* ``vigilantia_query_events`` dedup — one row per cluster (frames collapsed),
  with an image_url, plus per-happening solo events.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from aifred.plugins.tools.vigilantia.vision_store import VisionStore
from aifred.plugins.tools.vigilantia.camera_utils import VIGILANTIA_DIR
from camera_folders import serve_camera_folders_from

_BASE = datetime(2026, 6, 3, 9, 0, 0)


@pytest.fixture()
def store(tmp_path: Path) -> VisionStore:
    return VisionStore(tmp_path / "vigilantia.db")


def _add(store: VisionStore, seconds: int, *, frame: str = "", cls=None) -> int:
    """Add a motion event `seconds` after the base time, return its id."""
    return store.add_event(
        "cam/test",
        "motion",
        timestamp=_BASE + timedelta(seconds=seconds),
        frame_path=frame,
        classification=cls or {},
    )


class TestGetEvent:
    def test_finds_event_by_id(self, store: VisionStore):
        eid = _add(store, 0, cls={"description": "hallo"})
        ev = store.get_event(eid)
        assert ev is not None
        assert ev["id"] == eid
        assert ev["classification"] == {"description": "hallo"}

    def test_returns_none_for_missing(self, store: VisionStore):
        assert store.get_event(999999) is None

    def test_finds_old_event_beyond_recent_window(self, store: VisionStore):
        """The regression: an event that is NOT among the most recent ones
        must still be retrievable by id. The old code scanned only the
        most-recent-1000 via query_events and failed 'event not found' for
        everything older — leaving the whole backlog undescribable."""
        oldest = _add(store, 0)
        for i in range(1, 150):
            _add(store, i)
        # The capped recent query does NOT contain the oldest event …
        recent_ids = {e["id"] for e in store.query_events(limit=100)}
        assert oldest not in recent_ids
        # … but the direct lookup finds it regardless.
        assert store.get_event(oldest) is not None


class TestQueryEventsNoCap:
    def test_limit_none_returns_all(self, store: VisionStore):
        for i in range(150):
            _add(store, i)
        assert len(store.query_events(limit=None)) == 150
        assert len(store.query_events(limit=10)) == 10


class TestQueryEventsDedup:
    """The tool collapses cluster members into one happening per cluster."""

    def _run(self, store: VisionStore, monkeypatch) -> dict:
        from aifred.plugins.tools.vigilantia import vision_bulk
        from aifred.lib.plugin_base import PluginContext
        from aifred.plugins.tools.vigilantia import tools as vision_plugin

        monkeypatch.setattr(vision_plugin, "_store", lambda: store)

        # Der Tool-Pfad ruft immer run_bulk_describe (VLM) — hier stubben,
        # der Test prüft nur die Cluster-Dedup-Logik.
        async def _no_describe(**kwargs):
            return None

        monkeypatch.setattr(vision_bulk, "run_bulk_describe", _no_describe)
        ctx = PluginContext(agent_id="aifred", lang="de", session_id="t")
        tool = vision_plugin.plugin._tool_query_events(ctx)
        result: dict = json.loads(asyncio.run(tool.executor()))
        return result

    def test_cluster_collapses_to_one_row(self, store: VisionStore, monkeypatch):
        frame = str(VIGILANTIA_DIR / "motion" / "cam_test" / "2026-06-03" / "a.jpg")
        # Three near-identical frames of one happening …
        c_ids = [_add(store, i, frame=frame, cls={"description": "Garten"}) for i in range(3)]
        for eid in c_ids:
            store.set_event_cluster(eid, "cam_test-bucket-aaaa")
        # … plus a separate solo event.
        _add(store, 100, frame=frame, cls={"description": "Tür"})

        out = self._run(store, monkeypatch)
        assert out["success"] is True
        # 1 cluster + 1 solo = 2 happenings, not 4 raw frames.
        assert out["count"] == 2
        by_frames = sorted(e["frames_in_cluster"] for e in out["events"])
        assert by_frames == [1, 3]
        # Every returned happening carries a browser image_url.
        assert all(e["image_url"].startswith("/_upload/vigilantia/") for e in out["events"])

    def test_a_burst_happening_has_films_and_no_dead_picture_urls(
        self, store: VisionStore, monkeypatch, tmp_path: Path
    ):
        """After a burst the pictures are gone (frame_path empty, zoom_frame_path removed): the row names the films
        and gives no image_url that leads nowhere."""
        from aifred.plugins.tools.vigilantia import tools as vision_plugin
        from aifred.plugins.tools.vigilantia import camera_utils

        serve_camera_folders_from(monkeypatch, vision_plugin, tmp_path / "vigilantia")      # the path tables (its upload folders)
        monkeypatch.setattr(camera_utils, "FILMS_DIR", tmp_path / "vigilantia" / "films")
        day = tmp_path / "vigilantia" / "films" / "cam_test" / "2026-06-03"
        day.mkdir(parents=True)
        for lens in ("wide", "zoom"):
            (day / f"burst-1_090000_{lens}.mp4").write_bytes(b"mp4")
        ids = [_add(store, i, frame="", cls={"description": "Besuch"}) for i in range(2)]
        for eid in ids:
            store.set_event_cluster(eid, "burst-1")

        out = self._run(store, monkeypatch)
        (row,) = out["events"]
        assert row["image_url"] == "" and row["zoom_image_url"] == ""
        assert row["film_urls"] == {
            "wide": ["/_upload/vigilantia/films/cam_test/2026-06-03/burst-1_090000_wide.mp4"],
            "zoom": ["/_upload/vigilantia/films/cam_test/2026-06-03/burst-1_090000_zoom.mp4"],
        }
        assert "zoom_frame_path" not in row["classification"]

    def test_unclustered_events_stay_individual(self, store: VisionStore, monkeypatch):
        frame = str(VIGILANTIA_DIR / "motion" / "cam_test" / "2026-06-03" / "b.jpg")
        for i in range(3):
            _add(store, i, frame=frame)  # no cluster_id → solo
        out = self._run(store, monkeypatch)
        assert out["count"] == 3
        assert all(e["frames_in_cluster"] == 1 for e in out["events"])
