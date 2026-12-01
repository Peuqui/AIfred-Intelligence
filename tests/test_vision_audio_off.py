"""Off means off for vision and the player (14.11.2026): their watchers, supervisor, cleanups and endpoints
belong to the plugin; the daily garbage collection of vision has a core part (pruning) that runs with the plugin off."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.lib import plugin_registry
from aifred.plugins.tools.vigilantia import vision_settings
from aifred.plugins.tools.vigilantia import vision_autostart
from aifred.plugins.tools.vigilantia import vision_cleanup
from aifred.plugins.tools.audio_player import sinks


@pytest.fixture
def plugin_on(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """Which tool plugins are on; everything else follows ``is_plugin_enabled``."""
    state = {"vigilantia": True, "audio_player": True}
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: state.get(name, True))
    return state


# ── Vision: watchers, supervisor ─────────────────────────────

class _Watcher:
    def __init__(self) -> None:
        self.started: list[str] = []

    async def start(self, source_id: str, config: Any) -> None:
        self.started.append(source_id)


def test_no_watcher_starts_while_vision_is_off_however_armed(plugin_on: dict[str, bool], monkeypatch: pytest.MonkeyPatch) -> None:
    watcher = _Watcher()

    class Store:
        def list_sources(self) -> list[dict[str, Any]]:
            return [{"source_id": "cam/rtsp", "kind": "rtsp", "auto_start": True, "settings": {}}]

    monkeypatch.setattr("aifred.plugins.tools.vigilantia.vision_store.VisionStore", Store)
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.vision_watcher.get_default_watcher", lambda: watcher)
    monkeypatch.setattr(vision_autostart, "load_vision_settings", lambda: {"vigilantia_armed": True})
    monkeypatch.setattr(vision_autostart, "_build_background_config", lambda record, plugin: None)

    plugin_on["vigilantia"] = False
    assert asyncio.run(vision_autostart.start_all_background_watchers()) == 0 and watcher.started == []
    plugin_on["vigilantia"] = True
    assert asyncio.run(vision_autostart.start_all_background_watchers()) == 1 and watcher.started == ["cam/rtsp"]


def test_the_supervisor_does_nothing_while_vision_is_off(plugin_on: dict[str, bool], monkeypatch: pytest.MonkeyPatch) -> None:
    rounds = {"n": 0}
    listed: list[str] = []

    async def one_round(_seconds: float) -> None:
        rounds["n"] += 1
        if rounds["n"] > 1:
            raise asyncio.CancelledError

    class Store:
        def list_sources(self) -> list[dict[str, Any]]:
            listed.append("listed")
            return []

    monkeypatch.setattr(vision_autostart.asyncio, "sleep", one_round)
    monkeypatch.setattr(vision_autostart, "load_vision_settings", lambda: {"vigilantia_armed": True})
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.vision_store.VisionStore", Store)
    plugin_on["vigilantia"] = False
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(vision_autostart.schedule_supervisor())
    assert listed == []


def test_vision_names_its_supervisor_and_disarms_when_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools.vigilantia import eye as vigilantia
    from aifred.plugins.tools.vigilantia import plugin

    parts = plugin.background_parts()
    assert list(parts) == ["vigilantia_supervisor", "vigilantia_gc"]
    assert parts["vigilantia_supervisor"].factory is vision_autostart.schedule_supervisor
    assert not parts["vigilantia_supervisor"].privacy
    ended: list[str] = []

    async def set_armed(armed: bool) -> int:
        ended.append(f"armed={armed}")
        return 0

    class Watcher:
        async def shutdown(self) -> None:
            ended.append("every watch")

    class Worker:
        def end(self, reason: str) -> str:
            ended.append(f"face worker: {reason}")
            return ""

    class Detector:
        worker = Worker()

    async def close_clients(source_id: str | None = None) -> None:
        ended.append("camera clients")

    from aifred.plugins.tools.vigilantia import casus, tools, vision_snap
    from aifred.plugins.tools.vigilantia.vision_filters import face_detect

    monkeypatch.setattr(vigilantia, "set_armed", set_armed)
    monkeypatch.setattr(tools, "get_default_watcher", lambda: Watcher())
    monkeypatch.setattr(casus, "cancel_describe_all", lambda: ended.append("describing every event"))
    monkeypatch.setattr(vision_snap, "close_clients", close_clients)
    monkeypatch.setattr(face_detect, "running_detector", lambda: Detector())
    asyncio.run(plugin.on_switched_off())
    # Off means off (Peuqui 01.12.2026): not only the eye; the face worker would keep its CUDA context on a card.
    assert ended == ["armed=False", "every watch", "describing every event", "camera clients",
                     "face worker: Vigilantia switched off"]


# ── Vision: the garbage collection (aufräumlauf) ────────────


def test_the_garbage_collection_is_a_privacy_part_of_vision() -> None:
    """Vision reports its daily garbage collection itself, marked as a privacy part: it runs with the plugin off too,
    and the core no longer starts it by name (until 5c-2b server_startup did)."""
    from aifred.plugins.tools.vigilantia import plugin

    part = plugin.background_parts()["vigilantia_gc"]
    assert part.factory is vision_cleanup.vision_gc_task and part.privacy and not part.in_hub

@pytest.fixture
def gc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plugin_on: dict[str, bool]) -> dict[str, Any]:
    settings_file = tmp_path / "vision_settings.json"
    settings_file.write_text(json.dumps({"face_recognition": {"retention_days": 7}}))
    monkeypatch.setattr(vision_settings, "VISION_SETTINGS_PATH", settings_file)
    calls: dict[str, Any] = {"describe": 0, "prune": 0, "file": settings_file}

    async def describe(**_kwargs: Any) -> Any:
        calls["describe"] += 1
        return type("Done", (), {"no_describer": "", "total_events": 0})()

    def prune(_base: Path, _cutoff: Any) -> int:
        calls["prune"] += 1
        return 0

    monkeypatch.setattr("aifred.plugins.tools.vigilantia.vision_bulk.run_bulk_describe", describe)
    monkeypatch.setattr(vision_cleanup, "_cleanup_dated_subdirs", prune)
    monkeypatch.setattr(vision_cleanup, "_cleanup_vision_db_events", lambda _cutoff: 0)
    return calls


def _switch(gc_state: dict[str, Any], **switches: bool) -> None:
    gc_state["file"].write_text(json.dumps({"face_recognition": {"retention_days": 7, **switches}}))


def test_the_nightly_describing_needs_the_plugin_and_its_switch(gc: dict[str, Any], plugin_on: dict[str, bool]) -> None:
    asyncio.run(vision_cleanup.run_vision_gc())
    assert gc["describe"] == 1                                  # both on: the default
    plugin_on["vigilantia"] = False
    asyncio.run(vision_cleanup.run_vision_gc())
    assert gc["describe"] == 1                                  # plugin off: no describing
    plugin_on["vigilantia"] = True
    _switch(gc, gc_describe=False)
    asyncio.run(vision_cleanup.run_vision_gc())
    assert gc["describe"] == 1                                  # switch off: none either


def test_pruning_past_the_retention_is_core_and_has_its_own_switch(gc: dict[str, Any], plugin_on: dict[str, bool]) -> None:
    plugin_on["vigilantia"] = False
    asyncio.run(vision_cleanup.run_vision_gc())
    assert gc["prune"] > 0                                      # the plugin is off, the pictures are still pruned
    pruned = gc["prune"]
    _switch(gc, gc_prune=False)
    asyncio.run(vision_cleanup.run_vision_gc())
    assert gc["prune"] == pruned                                # its own switch stops it


# ── Endpoints ────────────────────────────────────────────────

@pytest.fixture
def client() -> TestClient:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    test_client = TestClient(api_app)
    test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    return test_client


def test_the_endpoints_of_vision_refuse_while_it_is_off(client: TestClient, plugin_on: dict[str, bool]) -> None:
    plugin_on["vigilantia"] = False
    for method, path in (("get", "/vigilantia/live"), ("get", "/vigilantia/settings"), ("get", "/vigilantia/face/rematch"),
                         ("get", "/vigilantia/casus/runs"), ("get", "/vigilantia/casus/recent"), ("post", "/vigilantia/enroll"),
                         ("get", "/vigilantia/alert-rules"), ("get", "/vigilantia/snapshot/cam")):
        response = getattr(client, method)(path)
        assert response.status_code == 409, path
        assert "ausgeschaltet" in response.json()["detail"] or "switched off" in response.json()["detail"]


# What the user may always see and delete of what vision stored about people (data protection).
PRIVACY_ENDPOINTS = {
    ("GET", "/vigilantia/stored"), ("DELETE", "/vigilantia/face/{face_id}"), ("POST", "/vigilantia/face/delete"),
    ("DELETE", "/vigilantia/casus/events/{event_id}"), ("POST", "/vigilantia/casus/events/delete"),
    # added after the review of 5c-2b (Peuqui: data protection first, seeing stored data about people is part of it)
    ("GET", "/vigilantia/face/{face_id}/embeddings"), ("DELETE", "/vigilantia/face/embedding/{embedding_id}"),
    ("GET", "/vigilantia/casus/events"), ("GET", "/vigilantia/face/list"), ("GET", "/vigilantia/face/{face_id}/details"),
    ("GET", "/vigilantia/face/open"), ("GET", "/vigilantia/frame"), ("GET", "/vigilantia/casus/choices"),
    ("GET", "/vigilantia/casus/events/{event_id}/film"),
}


def test_vision_reports_exactly_its_privacy_endpoints() -> None:
    """Seeing and deleting the stored data are vision's privacy endpoints (the only ones open while it is off); none of
    them is still a route of the core's own."""
    from fastapi.routing import APIRoute

    from aifred.lib.api.app import api_app
    from aifred.plugins.tools.vigilantia import plugin

    privacy = plugin.api.privacy
    assert privacy is not None
    def endpoints(routes: list[Any]) -> set[tuple[str, str]]:
        return {(method, route.path) for route in routes if isinstance(route, APIRoute) for method in route.methods or ()}

    assert endpoints(privacy.routes) == PRIVACY_ENDPOINTS
    assert not endpoints(plugin.api.router.routes) & PRIVACY_ENDPOINTS
    assert not endpoints(api_app.routes) & PRIVACY_ENDPOINTS              # no longer the core's own routes
    paths = api_app.openapi()["paths"]
    assert all(method.lower() in paths[path] for method, path in PRIVACY_ENDPOINTS)     # served through the report


def test_the_privacy_endpoints_of_vision_answer_while_it_is_off(
    client: TestClient, plugin_on: dict[str, bool], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the plugin off the five answer (and still need the login cookie); every other vision endpoint is 409."""
    deleted: list[str] = []

    def delete_face(face_id: int) -> tuple[str, int]:
        deleted.append(f"face {face_id}")
        return "Rex", 2

    def delete_faces() -> int:
        deleted.append("faces")
        return 1

    def delete_events(_filter: Any) -> int:
        deleted.append("events")
        return 4

    monkeypatch.setattr("aifred.plugins.tools.vigilantia.vision_store.VisionStore.count_events", lambda _self: 3)
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.personarium.persons", lambda: [{"id": 7, "name": "Rex"}])
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.personarium.delete", delete_face)
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.personarium.delete_all", delete_faces)
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.casus.delete_event", lambda event_id: deleted.append(f"event {event_id}"))
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.casus.delete_matching", delete_events)
    plugin_on["vigilantia"] = False
    assert client.get("/vigilantia/stored").json() == {"events": 3, "persons": [{"id": "7", "label": "Rex"}]}
    assert client.delete("/vigilantia/face/7").status_code == 200
    assert client.post("/vigilantia/face/delete").json() == {"deleted": 1}
    assert client.delete("/vigilantia/casus/events/5").status_code == 204
    assert client.post("/vigilantia/casus/events/delete", json={}).json() == {"deleted": 4}
    assert deleted == ["face 7", "faces", "event 5", "events"]
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.personarium.embeddings", lambda face_id: [
        {"id": 3, "quality": 0.9, "created_at": "2026-12-01", "crop_url": "/_upload/face_crops/a.jpg"}])
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.personarium.delete_embedding", lambda embedding_id: deleted.append(f"embedding {embedding_id}"))
    monkeypatch.setattr("aifred.plugins.tools.vigilantia.casus.page", lambda *_args, **_kwargs: ([], 0))
    assert [row["id"] for row in client.get("/vigilantia/face/7/embeddings").json()] == [3]
    assert client.delete("/vigilantia/face/embedding/3").status_code == 200
    assert client.get("/vigilantia/casus/events").json()["total"] == 0
    assert deleted[-1] == "embedding 3"
    assert client.post("/vigilantia/face/7/rename", json={"name": "Max"}).status_code == 409   # changing stays the plugin's
    client.cookies.clear()
    assert client.get("/vigilantia/stored").status_code == 403                     # the login cookie still counts


def test_the_describer_list_is_not_visions(client: TestClient, plugin_on: dict[str, bool], monkeypatch: pytest.MonkeyPatch) -> None:
    """The image describer of the chat stands alone: its list answers with the Vigilantia plugin off."""
    plugin_on["vigilantia"] = False
    monkeypatch.setattr("aifred.lib.api.describers._describers", lambda: {"rows": [], "measuring": ""})
    assert client.get("/describers").status_code == 200


def test_the_endpoints_of_the_player_refuse_while_it_is_off(client: TestClient, plugin_on: dict[str, bool]) -> None:
    plugin_on["audio_player"] = False
    for method, path in (("get", "/audio/file?key=a.mp3"), ("post", "/audio/position"),
                         ("post", "/audio/sources"), ("delete", "/audio/sources/x"), ("put", "/audio/settings"),
                         ("post", "/sessions/x/media"), ("get", "/files/audio/info")):
        assert getattr(client, method)(path).status_code == 409, path


# ── The player ───────────────────────────────────────────────

class _Channel:
    def __init__(self, name: str, targets: list[str], failing: bool = False) -> None:
        self.name = name
        self.targets = targets
        self.failing = failing
        self.stopped: list[str] = []

    def running_targets(self) -> list[str]:
        return self.targets

    async def stop_player(self, target_id: str, ctx: Any = None) -> bool:
        if self.failing:
            raise RuntimeError("player gone")
        self.stopped.append(target_id)
        return True


def test_switching_the_player_off_stops_what_plays_everywhere(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools.audio_player import plugin

    broken, local, browser = _Channel("a", ["x"], failing=True), _Channel("local", ["local"]), _Channel("browser", ["browser:s1", "browser:s2"])
    monkeypatch.setattr(sinks, "_OWN", [broken, local, browser])
    monkeypatch.setattr(sinks, "channel_sinks", list)
    asyncio.run(plugin.on_switched_off())
    assert local.stopped == ["local"] and browser.stopped == ["browser:s1", "browser:s2"]   # one failure stops no other


def test_the_player_names_its_cleanups() -> None:
    from aifred.plugins.tools.audio_player.audio_index import sync_audio_index_task
    from aifred.plugins.tools.audio_player.audio_state import cleanup_audio_state_task
    from aifred.plugins.tools.audio_player import plugin

    parts = plugin.background_parts()
    assert {name: part.factory for name, part in parts.items()} == {
        "audio_state_cleanup": cleanup_audio_state_task, "audio_index_sync": sync_audio_index_task,
    }
    assert not any(part.in_hub for part in parts.values())
