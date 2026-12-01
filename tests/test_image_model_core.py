"""The image model as a setting of the core (lib/image_model.py, 5c-2b): its mode and reserve in settings.json, the space
held by the reserve or by a plugin that is on and needs it (``needs_image_model``), its endpoints on the core's API
(they answer with every plugin off)."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.lib import image_model, plugin_registry, settings, vision_prewarm, vision_routing


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, dict[str, Any]]:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    state: dict[str, Any] = {"on": [], "prewarms": 0, "unloads": []}

    async def prewarm(**_kwargs: Any) -> bool:
        state["prewarms"] += 1
        return True

    async def unload(model: str, host: str | None = None) -> bool:
        state["unloads"].append(model)
        return True

    monkeypatch.setattr(plugin_registry, "discover_tools", lambda: list(state["on"]))
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda _name: False)       # every plugin off
    monkeypatch.setattr(vision_prewarm, "prewarm_vlm", prewarm)
    monkeypatch.setattr(vision_prewarm, "unload_vlm_model", unload)
    monkeypatch.setattr(vision_routing, "settings_model", lambda role: "Vision-LLM-27B" if role == "vision" else "")
    client = TestClient(api_app)
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    return client, state


def test_the_setting_answers_with_every_plugin_off(world: tuple[TestClient, dict[str, Any]]) -> None:
    client, _state = world
    shown = client.get("/image-model").json()
    assert (shown["model"], shown["mode"], shown["reserve"], shown["held"], shown["needed_by"]) == (
        "Vision-LLM-27B", "on-demand", False, False, [])
    assert [mode["id"] for mode in shown["modes"]] == list(image_model.MODES)


def test_the_reserve_holds_the_space_and_live_then_loads_at_once(world: tuple[TestClient, dict[str, Any]]) -> None:
    client, state = world
    assert client.patch("/image-model", json={"mode": "live"}).json()["held"] is False
    assert state["prewarms"] == 0                                   # live without held space: nothing loads
    assert client.patch("/image-model", json={"reserve": True}).json()["held"] is True
    assert state["prewarms"] == 1                                   # held now, in live mode: it loads
    assert client.patch("/image-model", json={"reserve": True}).status_code == 200
    assert state["prewarms"] == 1                                   # nothing new took effect
    stored = json.loads(settings.SETTINGS_FILE.read_text())
    assert stored["image_model"] == {"mode": "live", "reserve": True}


def test_a_plugin_that_is_on_and_needs_it_holds_the_space_and_is_named(world: tuple[TestClient, dict[str, Any]]) -> None:
    from aifred.plugins.tools.vigilantia import plugin as vision

    client, state = world
    state["on"] = [vision]
    shown = client.get("/image-model").json()
    assert shown["held"] is True and shown["reserve"] is False and shown["needed_by"] == ["Vigilantia"]
    assert image_model.space_held() is True
    state["on"] = []
    assert image_model.space_held() is False


def test_the_image_model_unloads_when_live_goes_out_of_effect(world: tuple[TestClient, dict[str, Any]]) -> None:
    """Both directions at one place (image_model.follow_live): the reserve taken back, or live set back to on demand,
    unloads the model, so the calibration that then plans without the -vlm- reserve does not plan beside it."""
    client, state = world
    client.patch("/image-model", json={"mode": "live", "reserve": True})
    assert (state["prewarms"], state["unloads"]) == (1, [])
    client.patch("/image-model", json={"reserve": False})
    assert state["unloads"] == ["Vision-LLM-27B"]
    client.patch("/image-model", json={"reserve": True})
    assert state["prewarms"] == 2
    client.patch("/image-model", json={"mode": "on-demand"})
    assert state["unloads"] == ["Vision-LLM-27B", "Vision-LLM-27B"]
    client.patch("/image-model", json={"reserve": False})
    assert (state["prewarms"], len(state["unloads"])) == (2, 2)          # on demand: nothing was in effect


def test_switching_the_last_plugin_that_needs_it_follows_the_image_model(
    world: tuple[TestClient, dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A plugin switch moves the held space; plugin_admin lets the image model follow generically (no plugin name)."""
    from aifred.lib import browser_push, plugin_admin, plugin_background

    _client, state = world

    class _Eye:
        name = "eye"
        needs_image_model = True

    eye = _Eye()
    switched = {"eye": True}
    state["on"] = [eye]

    async def nothing() -> None:
        return None

    def switch(on: bool) -> bool:
        switched["eye"] = on
        state["on"] = [eye] if on else []
        return True

    monkeypatch.setattr(plugin_registry, "list_all_plugins", lambda: [{"name": "eye", "type": "tool"}])
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: switched.get(name, False))
    monkeypatch.setattr(plugin_registry, "get_tool_plugin", lambda name: eye if switched["eye"] else None)
    monkeypatch.setattr(plugin_registry, "disable_plugin", lambda name: switch(False))
    monkeypatch.setattr(plugin_registry, "enable_plugin", lambda name: switch(True))
    monkeypatch.setattr(plugin_background, "sync_background_parts", nothing)
    monkeypatch.setattr(browser_push, "notify_changed", lambda _what: None)
    settings.update_settings({"image_model": {"mode": "live"}})
    asyncio.run(plugin_admin.set_tool("eye", False))
    assert (state["prewarms"], state["unloads"]) == (0, ["Vision-LLM-27B"])
    asyncio.run(plugin_admin.set_tool("eye", True))
    assert (state["prewarms"], state["unloads"]) == (1, ["Vision-LLM-27B"])


def test_a_change_reads_and_writes_off_the_event_loop(
    world: tuple[TestClient, dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The setting's file and the plugin registry (asked for the need) block: change() runs them in a thread."""
    seen: list[int] = []
    real_live, real_store = image_model.live_in_effect, image_model._store

    def live() -> bool:
        seen.append(threading.get_ident())
        return real_live()

    def store(mode: str | None, reserve: bool | None) -> None:
        seen.append(threading.get_ident())
        real_store(mode, reserve)

    monkeypatch.setattr(image_model, "live_in_effect", live)
    monkeypatch.setattr(image_model, "_store", store)

    async def scenario() -> int:
        await image_model.change(reserve=True)
        return threading.get_ident()

    loop_thread = asyncio.run(scenario())
    assert len(seen) == 3 and loop_thread not in seen


def test_every_mode_has_its_label_in_both_languages() -> None:
    """The label's key comes from the mode (api/image_model.py): each mode needs it, else the page shows the bare key."""
    for language in ("de", "en"):
        texts = json.loads((Path(__file__).resolve().parent.parent / "aifred" / "lib" / "i18n" / f"{language}.json")
                           .read_text(encoding="utf-8"))
        assert all(f"image_model_mode_{mode.replace('-', '_')}" in texts for mode in image_model.MODES), language


@pytest.mark.parametrize(("field", "value"), [
    ("num_ctx", None), ("num_ctx", "8192"), ("num_ctx", True), ("num_ctx", 0), ("reserve", "yes"),
    ("host", 5), ("keep_alive", 30), ("mode", ["live"]),
])
def test_a_value_of_the_wrong_type_is_a_value_error_without_the_value(field: str, value: Any) -> None:
    with pytest.raises(ValueError, match=f"image_model.{field} must be") as refused:
        image_model.parse({field: value})
    assert str(refused.value).endswith(f", is a {type(value).__name__}")       # the type, never the value


def test_a_space_held_by_the_reserve_alone_picks_the_vlm_variant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no plugin at all, the reserve makes the calibration's choice (resolve_effective_suffix) take the -vlm-
    variant and resolve_vlm_reserve reserve the model's measured need."""
    from aifred.lib import vlm_stress_prewarm, vlm_vram_cache
    from aifred.lib.calibration.llamaswap_io import resolve_effective_suffix
    from aifred.lib.config import VLM_HEADROOM_MIB

    config = tmp_path / "config.yaml"
    config.write_text("models:\n  Base: {}\n  Base-vlm-smallvl: {}\n")
    monkeypatch.setattr(plugin_registry, "discover_tools", list)                     # no plugin needs it
    monkeypatch.setattr(vision_prewarm, "get_active_vlm_key", lambda: "smallvl")
    monkeypatch.setattr(vision_routing, "settings_model", lambda role: "Small-VL" if role == "vision" else "")
    monkeypatch.setattr("aifred.lib.vision_gpu_select.pick_vlm_gpu", lambda: 1)
    monkeypatch.setattr(vlm_stress_prewarm, "_query_gpu_uuid", lambda _gpu: "GPU-1")
    monkeypatch.setattr(vlm_vram_cache, "get", lambda _model, _ctx: 6000)

    def suffix() -> str:
        return resolve_effective_suffix(config, "Base", "llamacpp", speed_on=False, has_speed_variant=False,
                                        tts_active=False)

    assert suffix() == ""
    assert asyncio.run(vlm_stress_prewarm.resolve_vlm_reserve(4096)) == (None, 0)
    settings.update_settings({"image_model": {"reserve": True}})
    assert suffix() == "-vlm-smallvl"
    assert asyncio.run(vlm_stress_prewarm.resolve_vlm_reserve(4096)) == ("GPU-1", 6000 + VLM_HEADROOM_MIB)


def test_an_unknown_mode_is_refused_and_nothing_is_written(world: tuple[TestClient, dict[str, Any]]) -> None:
    client, _state = world
    assert client.patch("/image-model", json={"mode": "sometimes"}).status_code == 422
    assert client.patch("/image-model", json={"host": "elsewhere"}).status_code == 422    # not a field of the page
    assert not settings.SETTINGS_FILE.exists()


def test_vision_needs_the_image_model_while_it_is_on() -> None:
    """The plugin reports its need itself; the core asks only plugins that are on, so with it off nothing is held."""
    from aifred.plugins.tools.vigilantia import plugin

    assert plugin.needs_image_model is True

