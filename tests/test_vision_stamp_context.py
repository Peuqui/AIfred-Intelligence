"""Der eingebrannte Zeitstempel der Vigilantia-Bilder (Ort, Linse, Zeit unten links) ist keine Aufschrift: jede
Vigilantia-Beschreibung sagt das dem Beschreiber. Live gesehen am 19.11.2026: „Auf einem Schild ist ‚Hauseingang‘
lesbar“."""

from __future__ import annotations

from aifred.plugins.tools.vigilantia.camera_prompts import get_vision_stamp_context_prompt
from aifred.plugins.tools.vigilantia.vision_event_analysis import build_vlm_prompt


def test_every_vigilantia_prompt_explains_the_burned_in_timestamp() -> None:
    prompt = build_vlm_prompt("Beschreibe das Vorkommnis.")
    assert get_vision_stamp_context_prompt() in prompt
    assert prompt.endswith("Beschreibe das Vorkommnis.")


def test_the_hint_exists_in_both_languages() -> None:
    assert "Zeitstempel" in get_vision_stamp_context_prompt("de")
    assert "timestamp" in get_vision_stamp_context_prompt("en")


def test_the_camera_prompts_live_in_the_plugin_in_both_languages() -> None:
    """Paket 5c-4: the camera's prompts are the plugin's (prompts/<lang>/camera/); the core's prompts/<lang>/vision/ keeps
    only the image agent's (describing images of the conversation, sandbox screenshots, the alert bus)."""
    from pathlib import Path

    from aifred.plugins.tools.vigilantia import camera_prompts
    from aifred.plugins.tools.vigilantia.config import PLUGIN_DIR

    root = Path(__file__).resolve().parent.parent
    assert sorted(path.name for path in root.glob("prompts/*/vision/vision_*.txt")) == []
    names = {lang: sorted(path.name for path in (PLUGIN_DIR / "prompts" / lang / "camera").glob("*.txt")) for lang in ("de", "en")}
    assert names["de"] == names["en"] and len(names["de"]) == 8
    for lang in ("de", "en"):
        texts = [camera_prompts.get_vision_ir_context_prompt(lang), camera_prompts.get_vision_continuous_prompt(lang),
                 camera_prompts.get_vision_event_single_prompt(lang), camera_prompts.get_vision_event_sequence_prompt(lang),
                 camera_prompts.get_vision_event_summary_prompt(lang),
                 camera_prompts.get_vision_identity_context_prompt(["Rex"], lang),
                 camera_prompts.get_vision_headcount_context_prompt(3, lang)]
        assert all(texts) and "Rex" in texts[5] and "3" in texts[6]
