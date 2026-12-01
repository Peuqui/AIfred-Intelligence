"""Tests für aifred.lib.vision_prewarm.

* The image model's space is held (``image_model.space_held``) when the core setting ``image_model.reserve`` asks for
  it or a tool plugin that is on reports ``needs_image_model`` (Vigilantia does) — never by the plugin's name.
* ``get_active_vlm_model()`` is the Vision-LLM of the main settings, held space or not: the chat's describer needs no
  plugin (until 5c-2b it was None with the vision plugin off, and the local describer dropped out of the chat's list).
* prewarm_vlm() only PRELOADS the VLM in ``live`` mode and while the space is held. ``on-demand`` keeps the reserved
  slot empty (loads lazily on first request), so it's a no-op; no held space → no-op too.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

import aifred.lib.plugin_registry as pr
import aifred.lib.settings as settings_module
import aifred.lib.vision_prewarm as vpw
from aifred.lib import image_model


def run(coro):
    return asyncio.run(coro)


class _Needing:
    name = "eye"
    needs_image_model = True


class _NotNeeding:
    name = "calculator"


@pytest.fixture()
def patched_settings(monkeypatch, tmp_path: Path):
    """The core setting ``image_model`` (``state["image_model"]``) and whether a plugin that is on needs the image model
    (``state["plugin_needs"]``)."""
    state: dict[str, Any] = {"image_model": {}, "plugin_needs": True, "visiond": None, "visiond_fits": True,
                             "vision_llm": "qwen3-vl:4b-instruct-q8_0"}

    monkeypatch.setattr(settings_module, "persisted_settings", lambda: {"backend_type": "ollama", "image_model": state["image_model"]})
    monkeypatch.setattr(pr, "discover_tools", lambda: [_Needing(), _NotNeeding()] if state["plugin_needs"] else [_NotNeeding()])
    # Describer-Auflösung isolieren (sonst liest sie die ECHTE llama-swap-
    # config): Default None = Ollama-Fallback-Pfad; Tests für den
    # llama-swap-Zweig setzen state["visiond"] auf einen Profilnamen,
    # state["visiond_fits"] False = keine Platzierung passt.
    import aifred.lib.vision_routing as vr
    from aifred.lib.user_error import UserError
    from aifred.lib.vision_vram_check import VRAMCheckResult

    def fitting(name):
        if state["visiond"] is None:
            return None, None
        fit = VRAMCheckResult(fits=state["visiond_fits"], needed_mb=0, free_mb=0, gpu_index=-1,
                              reason=UserError("vram_no_gpus"))
        return (state["visiond"] if state["visiond_fits"] else None), fit

    monkeypatch.setattr(vr, "fitting_visiond", fitting)
    # The image model is the Vision-LLM of the main settings (state["vision_llm"]), not a field of the setting.
    monkeypatch.setattr(vr, "settings_model", lambda role: state["vision_llm"] if role == "vision" else "")
    return state


class TestSpaceHeld:
    def test_no_plugin_needs_it_and_no_reserve(self, patched_settings):
        patched_settings["plugin_needs"] = False
        patched_settings["image_model"] = {"mode": "live"}
        assert image_model.space_held() is False

    def test_a_plugin_that_is_on_and_needs_it_holds_the_space(self, patched_settings):
        patched_settings["image_model"] = {"mode": "on-demand"}
        assert image_model.space_held() is True
        assert [plugin.name for plugin in image_model.plugins_needing_it()] == ["eye"]

    def test_the_core_setting_holds_the_space_without_any_plugin(self, patched_settings):
        """Until 5c-2b only the vision plugin's switch held it."""
        patched_settings["plugin_needs"] = False
        patched_settings["image_model"] = {"reserve": True}
        assert image_model.space_held() is True

    def test_the_image_model_is_the_vision_llm_with_the_plugin_off_too(self, patched_settings):
        """5c-2b: the chat's describer is core; with no plugin needing it the model is still this machine's."""
        patched_settings["vision_llm"] = "Vision-LLM-27B"
        assert vpw.get_active_vlm_model() == "Vision-LLM-27B"
        patched_settings["plugin_needs"] = False
        assert vpw.get_active_vlm_model() == "Vision-LLM-27B"
        patched_settings["vision_llm"] = ""
        assert vpw.get_active_vlm_model() is None

    def test_the_setting_has_defaults_and_refuses_an_unknown_mode(self, patched_settings):
        from aifred.lib.config import VISION_VLM_KEEP_ALIVE_DEFAULT, VLM_NUM_CTX

        assert image_model.image_model() == image_model.ImageModel(
            mode="on-demand", reserve=False, host=None, keep_alive=VISION_VLM_KEEP_ALIVE_DEFAULT, num_ctx=VLM_NUM_CTX)
        patched_settings["image_model"] = {"mode": "sometimes"}
        with pytest.raises(ValueError, match="image_model.mode"):
            image_model.image_model()

    def test_live_keeps_it_loaded_on_demand_takes_the_keep_alive(self, patched_settings):
        patched_settings["image_model"] = {"mode": "live", "keep_alive": "2h"}
        assert image_model.image_model().call_keep_alive() == -1
        patched_settings["image_model"] = {"mode": "on-demand", "keep_alive": "2h"}
        assert image_model.image_model().call_keep_alive() == "2h"


class TestPrewarm:
    def test_no_held_space_is_noop(self, patched_settings):
        patched_settings["plugin_needs"] = False
        patched_settings["image_model"] = {"mode": "live"}
        assert run(vpw.prewarm_vlm()) is True

    def test_the_describer_check_runs_off_the_event_loop(self, patched_settings, monkeypatch):
        # fitting_visiond asks llama-swap and GPU-Orc over HTTP: in the loop's thread it freezes the server.
        import threading

        import aifred.lib.vision_routing as vr
        patched_settings["image_model"] = {"mode": "live"}
        patched_settings["vision_llm"] = "Local-VL"
        asked: list[int] = []

        def fitting(name):
            asked.append(threading.get_ident())
            return None, None

        monkeypatch.setattr(vr, "fitting_visiond", fitting)

        async def scenario() -> int:
            await vpw.prewarm_vlm()
            return threading.get_ident()

        loop_thread = run(scenario())
        assert asked and loop_thread not in asked

    def test_on_demand_does_not_preload(self, patched_settings, monkeypatch):
        # on-demand: slot reserved but empty → no Ollama call, just True.
        patched_settings["image_model"] = {"mode": "on-demand", "keep_alive": "30m"}
        called: dict = {"hit": False}

        async def fake_generate(self, **kwargs):
            called["hit"] = True
            return {"done": True}

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
        assert run(vpw.prewarm_vlm()) is True
        assert called["hit"] is False  # on-demand must NOT preload

    def test_live_mode_forces_keep_alive_minus_one(
        self, patched_settings, monkeypatch
    ):
        patched_settings["image_model"] = {"mode": "live", "keep_alive": "30m"}
        captured: dict = {}

        async def fake_generate(self, **kwargs):
            captured.update(kwargs)
            return {"done": True}

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
        assert run(vpw.prewarm_vlm()) is True
        assert captured["model"] == "qwen3-vl:4b-instruct-q8_0"
        assert captured["prompt"] == ""
        # live → int -1, not "-1" (Ollama parses strings as a duration)
        assert captured["keep_alive"] == -1

    def test_visiond_profile_prewarms_via_llamaswap(
        self, patched_settings, monkeypatch
    ):
        # Existiert ein -visiond-Profil, lädt der Prewarm es per
        # Mini-Request über llama-swap statt über Ollama.
        patched_settings["image_model"] = {"mode": "live"}
        patched_settings["visiond"] = "Qwen3VL-4B-Instruct-Q8_0-visiond"
        captured: dict = {}

        class FakeResp:
            def raise_for_status(self):
                pass

        class FakeClient:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None):
                captured["url"] = url
                captured["json"] = json
                return FakeResp()

        import httpx
        monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
        assert run(vpw.prewarm_vlm()) is True
        assert captured["json"]["model"] == "Qwen3VL-4B-Instruct-Q8_0-visiond"
        assert captured["json"]["max_tokens"] == 1

    def test_no_fitting_placement_skips_the_load(self, patched_settings, monkeypatch):
        # Passt der Describer auf keiner Karte neben das Geladene, lädt der
        # Prewarm nichts (kein Request, der das Chat-LLM verdrängen würde).
        patched_settings["image_model"] = {"mode": "live"}
        patched_settings["visiond"] = "Qwen3VL-4B-Instruct-Q8_0-visiond"
        patched_settings["visiond_fits"] = False

        import httpx

        def no_client(*a, **k):
            raise AssertionError("prewarm must not send a request")

        monkeypatch.setattr(httpx, "AsyncClient", no_client)
        assert run(vpw.prewarm_vlm()) is False

    def test_returns_false_when_no_model_configured(self, patched_settings):
        # live mode reaches the model check (on-demand would no-op earlier).
        patched_settings["image_model"] = {"mode": "live"}
        patched_settings["vision_llm"] = ""
        assert run(vpw.prewarm_vlm()) is False

    def test_ollama_failure_returns_false(self, patched_settings, monkeypatch):
        patched_settings["image_model"] = {"mode": "live"}

        async def boom(self, **kwargs):
            raise ConnectionError("ollama unreachable")

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", boom)
        assert run(vpw.prewarm_vlm()) is False

    def test_keep_alive_override_wins(self, patched_settings, monkeypatch):
        # override bypasses the on-demand no-op and forces a load.
        patched_settings["image_model"] = {"mode": "on-demand", "keep_alive": "30m"}
        captured: dict = {}

        async def fake_generate(self, **kwargs):
            captured.update(kwargs)
            return {"done": True}

        import ollama
        monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
        run(vpw.prewarm_vlm(keep_alive_override="2h"))
        assert captured["keep_alive"] == "2h"


def test_the_prewarm_loads_with_the_context_of_the_setting(patched_settings, monkeypatch):
    """5c-2b: the pre-warm takes the context of the core setting like every analysis call (before: always VLM_NUM_CTX),
    clamped to VLM_NUM_CTX."""
    from aifred.lib.config import VLM_NUM_CTX

    captured: dict = {}

    async def fake_generate(self, **kwargs):
        captured.update(kwargs)
        return {"done": True}

    import ollama
    monkeypatch.setattr(ollama.AsyncClient, "generate", fake_generate)
    patched_settings["image_model"] = {"mode": "live", "num_ctx": 4096}
    assert run(vpw.prewarm_vlm()) is True
    assert captured["options"] == {"num_ctx": 4096}
    patched_settings["image_model"] = {"mode": "live", "num_ctx": VLM_NUM_CTX * 2}
    assert run(vpw.prewarm_vlm()) is True
    assert captured["options"] == {"num_ctx": VLM_NUM_CTX}
