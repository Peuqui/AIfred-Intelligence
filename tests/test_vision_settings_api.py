"""The Vigilantia page's settings (plugins/tools/vigilantia/api/vigilantia.py, PATCH /vigilantia/cameras): the eye armed and disarmed with every
background watcher, arming refused without the plugin, the model shown (the Vision-LLM of the main settings; its mode is the core's setting image_model, not set here), the general settings checked; a camera's alerts, quiet hours, window and event
interval checked and kept, its background switch and window applied at once; the alert rules, the RTSP cameras and
the describer list with its burn-in. Cameras, vigilantia.db, the plugin's settings.json, the watcher, the model backend
and the other machine are stand-ins."""

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.plugins.tools.vigilantia import frame_sources, ptz_control, vision_settings, vision_store
from aifred.plugins.tools.vigilantia.frame_sources.base import SourceInfo


class _Camera:
    display_name = "Reolink"
    kind = "rtsp"

    def __init__(self, source_id: str) -> None:
        self.source_id = source_id

    def info(self) -> SourceInfo:
        return SourceInfo(source_id=self.source_id, display_name=self.display_name, kind=self.kind, width=0, height=0,
                          fps=None, available=True)


class _Watcher:
    def __init__(self) -> None:
        self.running: set[str] = set()

    def is_running(self, source_id: str) -> bool:
        return source_id in self.running

    async def stop(self, source_id: str) -> None:
        self.running.discard(source_id)

    def reload_zone_mask(self, source_id: str) -> None:
        return None


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, dict[str, Any], Path]]:
    from aifred.lib import plugin_registry, vision_prewarm, vision_routing
    from aifred.plugins.tools.vigilantia import vision_autostart, vision_watcher
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import sign_username
    from aifred.lib.auth import USERNAME_COOKIE_NAME

    settings_file = tmp_path / "vision_settings.json"
    settings_file.write_text(json.dumps({"vigilantia_armed": False,
                                         "face_recognition": {"enabled": True, "retention_days": 7}}))
    monkeypatch.setattr(vision_settings, "VISION_SETTINGS_PATH", settings_file)
    monkeypatch.setattr(vision_store, "DEFAULT_DB_PATH", tmp_path / "vigilantia.db")
    camera = _Camera("cam/rtsp_reolink")
    monkeypatch.setattr(frame_sources, "list_all", lambda: [camera])
    monkeypatch.setattr(frame_sources, "get", lambda source_id: camera if source_id == camera.source_id else None)
    monkeypatch.setattr(ptz_control, "get_controller", lambda _source_id: None)
    world: dict[str, Any] = {"plugin": True, "calls": [], "watcher": _Watcher(), "vision_llm": "Qwen3VL-4B-Instruct-Q8_0"}
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: world["plugin"] if name == "vigilantia" else True)
    monkeypatch.setattr(vision_watcher, "get_default_watcher", lambda: world["watcher"])

    async def start_one(source_id: str) -> bool:
        world["watcher"].running.add(source_id)
        return True

    async def start_all() -> int:
        world["calls"].append("start_all")
        return 1

    async def stop_all() -> int:
        world["calls"].append("stop_all")
        return 1

    async def prewarm(**_kwargs: Any) -> bool:
        world["calls"].append("prewarm")
        return True

    async def unload(model: str, host: str | None = None) -> bool:
        world["calls"].append(f"unload {model}")
        return True

    monkeypatch.setattr(vision_autostart, "start_background_watcher", start_one)
    monkeypatch.setattr(vision_autostart, "start_all_background_watchers", start_all)
    monkeypatch.setattr(vision_autostart, "stop_all_background_watchers", stop_all)
    monkeypatch.setattr(vision_prewarm, "prewarm_vlm", prewarm)
    monkeypatch.setattr(vision_prewarm, "unload_vlm_model", unload)
    # The one image model of this machine: the Vision-LLM of the main settings.
    monkeypatch.setattr(vision_routing, "settings_model", lambda role: world["vision_llm"] if role == "vision" else "")
    with TestClient(api_app) as test_client:
        test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        yield test_client, world, settings_file


def test_the_eye_arms_and_disarms_every_background_watcher_and_needs_the_plugin(world: tuple[TestClient, dict[str, Any], Path]) -> None:
    client, state, settings_file = world
    assert client.put("/vigilantia/armed", json={"armed": True}).json()["armed"] is True
    assert client.put("/vigilantia/armed", json={"armed": False}).json()["armed"] is False
    assert state["calls"] == ["start_all", "stop_all"]
    state["plugin"] = False
    assert client.put("/vigilantia/armed", json={"armed": True}).status_code == 409
    assert json.loads(settings_file.read_text())["vigilantia_armed"] is False


def test_the_settings_show_the_vision_llm_and_change_with_their_consequences(world: tuple[TestClient, dict[str, Any], Path]) -> None:
    client, state, settings_file = world
    shown = client.get("/vigilantia/settings").json()
    assert shown["model"] == "Qwen3VL-4B-Instruct-Q8_0"          # the Vision-LLM of the main settings
    assert "models" not in shown
    assert [kind["id"] for kind in shown["alert_types"]] == ["person", "vehicle", "animal", "face"]
    assert "mode" not in shown and "modes" not in shown              # the image model's mode is the core's (image_model)
    client.patch("/vigilantia/settings", json={"face_continuous": True})
    assert state["calls"] == []
    stored = json.loads(settings_file.read_text())
    assert "vision_mode" not in stored and "vlm" not in stored
    assert stored["face_recognition"] == {"enabled": True, "retention_days": 7, "continuous": True}   # the rest stays
    assert client.patch("/vigilantia/settings", json={"mode": "live"}).status_code == 422
    assert client.patch("/vigilantia/settings", json={"model": "qwen3-vl:8b"}).status_code == 422   # chosen in the main settings only
    assert "vlm" not in json.loads(settings_file.read_text())
    for gone in ({"retention_days": 30}, {"gc_prune": False}, {"gc_describe": False}):    # only the plugin's form changes these
        assert client.patch("/vigilantia/settings", json=gone).status_code == 422
    assert not {"retention_days", "gc_prune", "gc_describe"} & set(shown)


def test_a_cameras_alert_settings_are_checked_and_kept(world: tuple[TestClient, dict[str, Any], Path]) -> None:
    client, _state, _file = world
    changed = client.patch("/vigilantia/cameras/cam/rtsp_reolink", json={
        "alerts_enabled": False, "alert_types": ["face", "person"], "quiet_enabled": True, "quiet_start": "23:30", "quiet_end": "05:15",
        "min_event_interval_sec": 3,
    }).json()
    assert (changed["alerts_enabled"], changed["alert_types"], changed["quiet_start"], changed["quiet_end"]) == (False, ["person", "face"], "23:30", "05:15")
    assert changed["min_event_interval_sec"] == 3.0
    for wrong in ({"alert_types": ["ufo"]}, {"quiet_start": 22}, {"quiet_start": "22"}, {"quiet_start": "24:00"}, {"schedule_start": "25:00"}, {"min_event_interval_sec": 0},
                  {"sensitivity": 1}):
        assert client.patch("/vigilantia/cameras/cam/rtsp_reolink", json=wrong).status_code == 422, wrong


def test_the_background_switch_and_the_window_take_effect_at_once(world: tuple[TestClient, dict[str, Any], Path]) -> None:
    client, state, _file = world
    client.patch("/vigilantia/cameras/cam/rtsp_reolink", json={"auto_start": True})
    assert state["watcher"].running == set()                      # the eye is not armed: nothing starts
    client.put("/vigilantia/armed", json={"armed": True})
    client.patch("/vigilantia/cameras/cam/rtsp_reolink", json={"auto_start": True})
    assert state["watcher"].running == {"cam/rtsp_reolink"}
    # a window that does not hold this minute stops it
    from datetime import datetime, timedelta

    now = datetime.now()
    later = (now + timedelta(hours=2)).strftime("%H:%M"), (now + timedelta(hours=3)).strftime("%H:%M")
    client.patch("/vigilantia/cameras/cam/rtsp_reolink", json={"schedule_enabled": True, "schedule_start": later[0], "schedule_end": later[1]})
    assert state["watcher"].running == set()
    client.patch("/vigilantia/cameras/cam/rtsp_reolink", json={"schedule_enabled": False})
    assert state["watcher"].running == {"cam/rtsp_reolink"}


def test_the_schedule_supervisor_decides_through_the_same_place(world: tuple[TestClient, dict[str, Any], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools.vigilantia import vision_autostart

    decided: list[str] = []

    async def apply(source_id: str) -> None:
        decided.append(source_id)
        raise asyncio.CancelledError   # one round is enough

    async def no_wait(_seconds: float) -> None:
        return None

    client, _state, _file = world
    client.patch("/vigilantia/cameras/cam/rtsp_reolink", json={"auto_start": True, "schedule_enabled": True})
    client.put("/vigilantia/armed", json={"armed": True})
    monkeypatch.setattr(vision_autostart, "apply_background_watch", apply)
    monkeypatch.setattr(vision_autostart.asyncio, "sleep", no_wait)

    async def plugged(_records: list[dict[str, Any]]) -> None:
        return None

    monkeypatch.setattr(vision_autostart, "_start_newly_plugged_cameras", plugged)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(vision_autostart.schedule_supervisor())
    assert decided == ["cam/rtsp_reolink"]


def test_an_alert_rule_switches_a_channel_and_the_description_and_the_dispatcher_reads_it_at_once(
    world: tuple[TestClient, dict[str, Any], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aifred.lib import alert_bus, plugin_base, plugin_registry

    client, _state, _file = world
    rules_file = tmp_path / "alert_rules.json"
    rules_file.write_text(json.dumps([{"rule_id": "other", "producer": "calendar", "sinks": ["email"]}]))
    monkeypatch.setattr(alert_bus, "_rules_path", lambda: rules_file)
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: {"telegram": object(), "freeecho2": object()})
    monkeypatch.setattr(plugin_base, "plugin_display_name", lambda plugin, lang: "Kanal")
    reloads: list[int] = []

    def reload_rules() -> int:
        reloads.append(1)
        return 0

    monkeypatch.setattr(alert_bus, "reload_rules", reload_rules)

    shown = client.get("/vigilantia/alert-rules").json()
    assert [rule["category"] for rule in shown["rules"]] == ["person", "vehicle", "animal", "face_known", "face_unsure", "face_unknown"]
    assert shown["rules"][0] == {"category": "person", "label": "Person", "sinks": [], "vlm": False}
    after = client.patch("/vigilantia/alert-rules/person", json={"sink": "telegram", "sink_on": True, "vlm": True}).json()
    assert after["rules"][0]["sinks"] == ["telegram"] and after["rules"][0]["vlm"] is True and reloads == [1]
    client.patch("/vigilantia/alert-rules/person", json={"sink": "telegram", "sink_on": False})
    stored = json.loads(rules_file.read_text())
    assert stored[0] == {"rule_id": "other", "producer": "calendar", "sinks": ["email"]}        # another producer's rule stays
    assert stored[1] == {"rule_id": "vigilantia-person", "producer": "vigilantia", "category": "person", "source_id": None, "sinks": [], "compose": "vlm"}
    assert client.patch("/vigilantia/alert-rules/ufo", json={"vlm": True}).status_code == 422
    assert client.patch("/vigilantia/alert-rules/person", json={"sink": "fax", "sink_on": True}).status_code == 422
    assert client.patch("/vigilantia/alert-rules/person", json={"sink": "telegram"}).status_code == 422


@pytest.fixture
def rtsp(world: tuple[TestClient, dict[str, Any], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path, Path]:
    """The Vigilantia settings with the PTZ camera as it stands in the production (fields the old form did not know),
    a .env of the test, the environment restored after it."""
    from aifred.lib import config

    client, _state, settings_file = world
    settings = json.loads(settings_file.read_text())
    settings["rtsp_cameras"] = [{"name": "Reolink", "host": "192.0.2.10", "port": 554, "path": "h264Preview_01_main", "cred": "reolink",
                                 "profile": "ai_camera", "api_port": 443, "onvif_port": 8000, "face_channel": 1, "snap_channel": 1, "ptz": True}]
    settings_file.write_text(json.dumps(settings))
    env_file = tmp_path / ".env"
    env_file.write_text("RTSP_REOLINK_USER=admin\nRTSP_REOLINK_PASSWORD=geheim\n")
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(frame_sources, "rescan", lambda: None)
    for key in ("RTSP_REOLINK_USER", "RTSP_REOLINK_PASSWORD", "RTSP_GARTEN_USER", "RTSP_GARTEN_PASSWORD"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("RTSP_REOLINK_USER", "admin")
    monkeypatch.setenv("RTSP_REOLINK_PASSWORD", "geheim")
    return client, settings_file, env_file


def test_rtsp_cameras_are_listed_without_their_secrets(rtsp: tuple[TestClient, Path, Path]) -> None:
    client, _settings, _env = rtsp
    listed = client.get("/vigilantia/rtsp-cameras")
    camera = listed.json()["cameras"][0]
    assert (camera["source_id"], camera["ptz"], camera["user_set"], camera["password_set"]) == ("cam/rtsp_reolink", True, True, True)
    assert "geheim" not in listed.text and "admin" not in listed.text


def test_changing_the_connection_keeps_what_the_form_does_not_know(rtsp: tuple[TestClient, Path, Path]) -> None:
    # 07.11.2026: the old form rebuilt the entry and lost ptz, onvif_port and snap_channel of the real camera.
    client, settings_file, env_file = rtsp
    assert client.put("/vigilantia/rtsp-cameras/Reolink", json={"host": "192.0.2.11", "path": ""}).status_code == 200
    entry = json.loads(settings_file.read_text())["rtsp_cameras"][0]
    assert entry["host"] == "192.0.2.11" and "path" not in entry
    assert (entry["ptz"], entry["onvif_port"], entry["snap_channel"], entry["face_channel"]) == (True, 8000, 1, 1)
    assert "RTSP_REOLINK_PASSWORD=geheim" in env_file.read_text().replace("'", "")       # an empty field leaves the secret
    assert client.put("/vigilantia/rtsp-cameras/Keine", json={"host": "x"}).status_code == 404
    for wrong in ({"port": 70000}, {"cred": "Böse-Name"}, {"profile": "ufo"}, {"host": ""}, {"zoom": 2}):
        assert client.put("/vigilantia/rtsp-cameras/Reolink", json=wrong).status_code == 422, wrong


def test_a_new_camera_needs_a_new_name_and_its_secrets_go_to_the_env(rtsp: tuple[TestClient, Path, Path]) -> None:
    import os

    client, settings_file, env_file = rtsp
    added = client.post("/vigilantia/rtsp-cameras", json={"name": "Garten", "host": "192.0.2.20", "cred": "garten", "user": "gast", "password": "pw"})
    assert added.status_code == 201
    assert [camera["name"] for camera in added.json()["cameras"]] == ["Reolink", "Garten"]
    assert "RTSP_GARTEN_PASSWORD" in env_file.read_text() and os.environ["RTSP_GARTEN_PASSWORD"] == "pw"
    assert json.loads(settings_file.read_text())["rtsp_cameras"][1] == {"name": "Garten", "host": "192.0.2.20", "cred": "garten",
                                                                         "profile": "webcam", "port": 554}
    taken = client.post("/vigilantia/rtsp-cameras", json={"name": "Garten", "host": "192.0.2.21"})
    assert taken.status_code == 409 and taken.json()["detail"].startswith("Eine Kamera „Garten“ gibt es schon")
    assert json.loads(settings_file.read_text())["rtsp_cameras"][1]["host"] == "192.0.2.20"      # the old one untouched


def test_taking_a_camera_out_forgets_secrets_no_other_camera_uses(rtsp: tuple[TestClient, Path, Path]) -> None:
    import os

    client, _settings, env_file = rtsp
    client.post("/vigilantia/rtsp-cameras", json={"name": "Zoom", "host": "192.0.2.10", "cred": "reolink"})   # shares the secrets
    client.delete("/vigilantia/rtsp-cameras/Reolink")
    assert "RTSP_REOLINK_PASSWORD" in env_file.read_text()             # Zoom still uses them
    assert [camera["name"] for camera in client.delete("/vigilantia/rtsp-cameras/Zoom").json()["cameras"]] == []
    assert "RTSP_REOLINK" not in env_file.read_text() and "RTSP_REOLINK_PASSWORD" not in os.environ
    assert client.delete("/vigilantia/rtsp-cameras/Zoom").status_code == 404


BOX = {"name": "Box", "llamaswap_url": "http://box.test:11435", "gpu_orc_url": "http://box.test:5070",
       "gpu_orc_token_file": "/nonexistent/token"}
BIG = "Big-VL-30B-visiond"


@pytest.fixture
def describers(world: tuple[TestClient, dict[str, Any], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    """The describer list in the test's settings.json, one other machine that answers with one model that sees (never
    measured), no burn-in before."""
    from aifred.lib import describer_list, machine, remote_describers, settings, vlm_vram_cache
    from aifred.lib.remote_describers import RemoteHost, RemoteModel

    client, _state, _vision_settings_file = world
    monkeypatch.setattr(describer_list, "_failed", {})
    monkeypatch.setattr(machine, "machine_name", lambda: "Mini")
    monkeypatch.setattr(remote_describers, "VISION_REMOTE_HOSTS", json.dumps([BOX]))
    monkeypatch.setattr(remote_describers, "reachable", lambda host: True)

    def seeing(host: RemoteHost) -> list[RemoteModel]:
        return [RemoteModel(host, BIG, 24576, False)]

    monkeypatch.setattr(remote_describers, "seeing_models", seeing)
    monkeypatch.setattr(vlm_vram_cache, "_store", vlm_vram_cache.JsonPeakCache(tmp_path / "vlm.json", "test"))
    return client, settings.SETTINGS_FILE


def test_the_local_describer_is_labelled_with_the_name_of_the_machine(describers: tuple[TestClient, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    # Old label: "<model> · dieser Rechner", whatever the machine was called.
    from aifred.lib import machine

    monkeypatch.setattr(machine, "machine_name", lambda: "Narnia-Tower")
    client, _settings_file = describers
    assert client.get("/describers").json()["rows"][0]["label"] == "Qwen3VL-4B-Instruct-Q8_0 · Narnia-Tower"


def test_the_describer_list_is_shown_moved_and_switched_and_kept_in_the_settings(describers: tuple[TestClient, Path]) -> None:
    client, settings_file = describers
    shown = client.get("/describers").json()
    assert shown["measuring"] == ""
    assert [(row["source"], row["enabled"], row["remote"]) for row in shown["rows"]] == [
        ("local", True, False), ("main", True, False), (f"Box/{BIG}", False, True)]
    assert shown["rows"][0]["label"] == "Qwen3VL-4B-Instruct-Q8_0 · Mini"     # the Vision-LLM of the main settings
    assert shown["rows"][2]["warn"] is True and "24.576" in shown["rows"][2]["note"]      # not measured at its context

    moved = client.post("/describers/move", json={"index": 2, "delta": -1}).json()
    assert [row["source"] for row in moved["rows"]] == ["local", f"Box/{BIG}", "main"]
    client.post("/describers/switch", json={"index": 1, "enabled": True})
    assert json.loads(settings_file.read_text())["describers"] == [
        {"source": "local", "enabled": True}, {"source": f"Box/{BIG}", "enabled": True}, {"source": "main", "enabled": True}]
    assert client.post("/describers/move", json={"index": 7, "delta": 1}).status_code == 422
    assert client.post("/describers/switch", json={"index": 7, "enabled": True}).status_code == 422


def test_a_burn_in_runs_one_at_a_time_and_its_failure_shows_in_the_row(describers: tuple[TestClient, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    from aifred.lib import vlm_stress_prewarm
    from aifred.lib.remote_describers import RemoteHostError, RemoteModel

    client, _settings_file = describers
    release = threading.Event()
    burnt: list[str] = []

    async def stress(model: RemoteModel, *, timeout_s: float = 600.0) -> int:
        burnt.append(model.qualified)
        await asyncio.to_thread(release.wait, 5)
        raise RemoteHostError("Box: the cards are held (a test)")

    monkeypatch.setattr(vlm_stress_prewarm, "stress_prewarm_remote", stress)
    started = client.post("/describers/burn-in", json={"source": f"Box/{BIG}"})
    assert started.status_code == 202 and started.json()["measuring"] == f"Box/{BIG}"
    assert client.post("/describers/burn-in", json={"source": f"Box/{BIG}"}).status_code == 409   # one at a time
    release.set()
    deadline = time.monotonic() + 5
    while client.get("/describers").json()["measuring"] and time.monotonic() < deadline:
        time.sleep(0.02)
    row = client.get("/describers").json()["rows"][2]
    assert burnt == [f"Box/{BIG}"]
    assert row["warn"] is True and "the cards are held" in row["note"]
    assert client.post("/describers/burn-in", json={"source": "local"}).status_code == 422


def test_a_zone_mask_changes_only_its_own_camera_and_leaves_the_other_settings(world: tuple[TestClient, dict[str, Any], Path]) -> None:
    client, _state, settings_file = world
    mask = {"cols": 2, "rows": 1, "cells": "01", "enabled": True}
    assert client.post("/vigilantia/zone-mask", json={"source_id": "cam/a", **mask}).status_code == 200
    client.put("/vigilantia/armed", json={"armed": True})             # another setting lands in between
    assert client.post("/vigilantia/zone-mask", json={"source_id": "cam/b", **mask}).status_code == 200
    assert client.post("/vigilantia/zone-mask", json={"source_id": "cam/a", "cols": 2, "rows": 1, "cells": "00"}).status_code == 200
    stored = json.loads(settings_file.read_text())
    assert stored["zone_masks"] == {"cam/b": mask}
    assert stored["vigilantia_armed"] is True and "vlm" not in stored
    assert client.post("/vigilantia/zone-mask", json={"source_id": "cam/b", "cols": 2, "rows": 1, "cells": "09"}).status_code == 400
