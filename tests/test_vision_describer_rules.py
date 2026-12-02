"""Regel A (image_describer) und Regel B (plugin_image_describer) aus vision_routing."""

import pytest
from fake_gpu_orc import FakeGpuOrc, install_fake_gpu_orc

from aifred.lib import config, gpu_orc_client, vision_routing, vision_utils, vision_vram_check
from aifred.lib.calibration import llamaswap_io
from aifred.lib.vision_routing import (
    NoVisionModelError,
    plugin_image_describer,
    image_describer,
    sees_images_itself,
)
from aifred.lib.user_error import UserError
from aifred.lib.vision_vram_check import VRAMCheckResult

MAIN = "Big-Text-Model"
MAIN_SEEING = "Big-Vision-Model"
VLM = "Small-VL-4B"
VISIOND = f"{VLM}-visiond"
VISION_LLM = "Chat-VL-8B"


@pytest.fixture
def world(monkeypatch):
    def configure(*, fits: bool | dict = True, loaded: list[str] | None = None,
                  vision_llm: str = VISION_LLM, visiond_for: dict | None = None,
                  placements: list[str] | None = None, free: dict | None = None,
                  loading: str | None = None):
        seeing = {MAIN_SEEING, VISIOND, f"{VISION_LLM}-visiond", VLM}
        monkeypatch.setattr(vision_utils, "is_vision_model_sync", lambda m: m in seeing)
        monkeypatch.setattr(vision_utils, "has_native_vision", lambda m: m in seeing)
        profiles = visiond_for if visiond_for is not None else {VLM: VISIOND}
        monkeypatch.setattr(vision_routing, "visiond_profile_for", lambda m: profiles.get(m))
        monkeypatch.setattr(
            llamaswap_io, "parse_llamaswap_config",
            lambda _path: {name: {} for name in [*profiles.values(), *(placements or [])]},
        )
        monkeypatch.setattr(
            vision_vram_check, "check_visiond_fits",
            lambda p: VRAMCheckResult(
                fits=fits.get(p, False) if isinstance(fits, dict) else fits,
                needed_mb=9488, free_mb=(free or {}).get(p, 0), gpu_index=-1,
                reason=UserError("vram_needs", model=p, needed=9488, free=0, gpus=1),
            ),
        )
        monkeypatch.setattr(vision_routing, "loaded_llamaswap_profiles", lambda: loaded or [])
        monkeypatch.setattr(vision_routing, "load_in_progress",
                            lambda: UserError("vram_model_loading", models=loading) if loading else None)
        monkeypatch.setattr(vision_routing, "settings_model",
                            lambda role: vision_llm if role == "vision" else MAIN)
        monkeypatch.setattr(config, "get_effective_model_from_settings",
                            lambda role: f"{vision_llm}-tts" if role == "vision" else MAIN)
    return configure


# ── Regel A ──────────────────────────────────────────────────────────

def test_chat_seeing_main_model_describes_itself_when_the_list_has_nobody(world):
    world()
    d = image_describer(MAIN_SEEING)
    assert (d.model, d.evicts_chat_model) == (MAIN_SEEING, False)


def test_a_model_sees_images_itself_only_when_it_has_eyes(world):
    world()
    assert sees_images_itself(MAIN_SEEING) is True
    assert sees_images_itself(MAIN) is False
    assert sees_images_itself("") is False


def test_chat_blind_main_uses_vision_llm_in_parallel_when_it_fits(world):
    world(fits=True, visiond_for={VISION_LLM: f"{VISION_LLM}-visiond"})
    d = image_describer(MAIN)
    assert (d.model, d.evicts_chat_model) == (f"{VISION_LLM}-visiond", False)


def test_chat_blind_main_evicts_with_effective_vision_variant_when_not_fitting(world):
    world(fits=False, visiond_for={VISION_LLM: f"{VISION_LLM}-visiond"})
    d = image_describer(MAIN)
    assert (d.model, d.evicts_chat_model) == (f"{VISION_LLM}-tts", True)


def test_chat_blind_main_without_vision_llm_raises(world):
    world(vision_llm="")
    with pytest.raises(NoVisionModelError):
        image_describer(MAIN)


# ── Regel B ──────────────────────────────────────────────────────────

def test_plugin_images_vlm_fits_beside_loaded_model(world):
    world(fits=True, loaded=[MAIN_SEEING])
    d = plugin_image_describer(VLM, explicit=False)
    assert (d.model, d.evicts_chat_model) == (VISIOND, False)


def test_plugin_images_aifreds_own_seeing_model_describes_when_vlm_does_not_fit(world, monkeypatch):
    world(fits=False, loaded=[MAIN_SEEING])
    monkeypatch.setattr(config, "get_effective_model_from_settings",
                        lambda role: f"{VISION_LLM}-tts" if role == "vision" else MAIN_SEEING)
    d = plugin_image_describer(VLM, explicit=False)
    assert (d.model, d.evicts_chat_model) == (MAIN_SEEING, False)


def test_plugin_images_says_which_describers_it_skipped(world, monkeypatch):
    """15.11.2026: the main model described a plugin's images for minutes and nothing said why the describers before
    it in the list did not."""
    world(fits=False, loaded=[MAIN_SEEING])
    monkeypatch.setattr(config, "get_effective_model_from_settings",
                        lambda role: f"{VISION_LLM}-tts" if role == "vision" else MAIN_SEEING)
    said: list[str] = []
    monkeypatch.setattr(vision_routing, "debug", said.append)
    plugin_image_describer(VLM, explicit=False)
    assert len(said) == 1
    assert f"describing with {MAIN_SEEING}" in said[0]
    assert "local: VLM 'Small-VL-4B-visiond' needs 9488 MiB" in said[0]


def test_plugin_images_says_nothing_when_the_first_describer_works(world, monkeypatch):
    world(fits=True, loaded=[MAIN_SEEING])
    said: list[str] = []
    monkeypatch.setattr(vision_routing, "debug", said.append)
    plugin_image_describer(VLM, explicit=False)
    assert said == []


def test_plugin_images_never_uses_another_sessions_seeing_model(world):
    """14.11.2026: a seeing model of another session (vllm-research's test model) is no "main model"."""
    world(fits=False, loaded=[MAIN_SEEING])   # AIfred's own model is MAIN, which is not loaded
    with pytest.raises(NoVisionModelError):
        plugin_image_describer(VLM, explicit=False)


def test_plugin_images_automatic_never_evicts(world):
    world(fits=False, loaded=[MAIN])
    with pytest.raises(NoVisionModelError):
        plugin_image_describer(VLM, explicit=False)


def test_plugin_images_explicit_request_evicts_with_vision_llm(world):
    world(fits=False, loaded=[MAIN])
    d = plugin_image_describer(VLM, explicit=True)
    assert (d.model, d.evicts_chat_model) == (f"{VISION_LLM}-tts", True)


def test_plugin_images_other_visiond_describer_does_not_count_as_seeing_main(world):
    other = f"{VISION_LLM}-visiond"
    world(fits=False, loaded=[other, MAIN], visiond_for={VLM: VISIOND, VISION_LLM: other})
    with pytest.raises(NoVisionModelError):
        plugin_image_describer(VLM, explicit=False)


# ── Platzierung (fitting_visiond) ────────────────────────────────────

GPU0, GPU1 = f"{VISIOND}-gpu0", f"{VISIOND}-gpu1"


def test_placement_home_preferred_when_it_fits(world):
    world(fits={VISIOND: True, GPU0: True}, placements=[GPU0], free={VISIOND: 9000, GPU0: 20000})
    assert plugin_image_describer(VLM, explicit=False).model == VISIOND


def test_placement_on_another_card_when_home_is_full(world):
    world(fits={GPU0: True, GPU1: True}, placements=[GPU0, GPU1], loaded=[MAIN],
          free={GPU0: 9300, GPU1: 12000})
    d = plugin_image_describer(VLM, explicit=False)
    assert (d.model, d.evicts_chat_model) == (GPU1, False)


def test_loaded_placement_is_reused(world):
    world(fits=False, placements=[GPU0, GPU1], loaded=[MAIN, GPU0])
    assert plugin_image_describer(VLM, explicit=False).model == GPU0


def test_no_placement_fits_automatic_path_raises(world):
    world(fits=False, placements=[GPU0, GPU1], loaded=[MAIN])
    with pytest.raises(NoVisionModelError):
        plugin_image_describer(VLM, explicit=False)


def test_plugin_images_without_visiond_profile_keeps_model_unchanged(world):
    world(visiond_for={})
    d = plugin_image_describer("qwen3-vl:4b", explicit=False)
    assert (d.model, d.evicts_chat_model) == ("qwen3-vl:4b", False)


def test_plugin_images_llamaswap_model_without_visiond_never_evicts_automatically(world):
    world(visiond_for={}, loaded=[MAIN])
    with pytest.raises(NoVisionModelError):
        plugin_image_describer(VLM, explicit=False)


# ── Ein Sprachmodell lädt ────────────────────────────────────────────

def test_no_describer_is_loaded_while_a_main_model_loads(world):
    world(fits=True, loading=MAIN)
    visiond, fit = vision_routing.fitting_visiond(VLM)
    assert visiond is None
    assert fit is not None and MAIN in fit.message


def test_loaded_describer_keeps_working_while_a_main_model_loads(world):
    world(fits=True, loaded=[VISIOND, MAIN], loading=MAIN)
    assert plugin_image_describer(VLM, explicit=False).model == VISIOND


def test_automatic_plugin_image_path_names_the_loading_model(world):
    world(fits=True, loading=MAIN)
    with pytest.raises(NoVisionModelError, match=MAIN):
        plugin_image_describer(VLM, explicit=False)


def test_explicit_request_does_not_evict_a_loading_model(world):
    world(fits=True, loading=MAIN)
    with pytest.raises(NoVisionModelError, match=MAIN):
        plugin_image_describer(VLM, explicit=True)


def test_chat_image_does_not_evict_a_loading_model(world):
    world(fits=True, loading=MAIN)
    with pytest.raises(NoVisionModelError, match=MAIN):
        image_describer(MAIN)


def test_the_traffic_light_is_gpu_orcs(monkeypatch) -> None:
    fake = FakeGpuOrc()
    install_fake_gpu_orc(monkeypatch, fake)
    assert vision_routing.load_in_progress() is None
    fake.loading = [MAIN]
    assert str(vision_routing.load_in_progress()) == f"'{MAIN}' is loading"


def test_a_gpu_orc_that_says_nothing_is_no_green_light(monkeypatch) -> None:
    monkeypatch.setattr(gpu_orc_client, "_default_client", gpu_orc_client.GpuOrcClient("http://127.0.0.1:9"))
    progress = vision_routing.load_in_progress()
    assert progress is not None and "GPU-Orc gives no information" in str(progress)


def test_the_local_describer_stays_in_the_chats_list_with_the_vision_plugin_off(world, monkeypatch):
    """5c-2b: describing the chat's images is core. With the Vigilantia plugin off (no plugin needs the image model) this
    machine's entry still names the Vision-LLM and describes first; until then it dropped out and the seeing main model
    described instead."""
    from aifred.lib import plugin_registry

    world(fits=True, visiond_for={VISION_LLM: f"{VISION_LLM}-visiond"})
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda _name: False)
    monkeypatch.setattr(plugin_registry, "discover_tools", list)
    d = image_describer(MAIN_SEEING)
    assert (d.model, d.evicts_chat_model) == (f"{VISION_LLM}-visiond", False)
