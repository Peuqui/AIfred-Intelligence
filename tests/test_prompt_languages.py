"""Which languages the prompts are offered in: the UI languages, not every folder under prompts/."""

from aifred.lib.i18n import TranslationManager
from aifred.lib.prompt_loader import PROMPTS_DIR, prompt_languages, prompt_path


def test_the_tool_descriptions_folder_is_no_language() -> None:
    """prompts/tools holds the tool descriptions; the agent editor offered it as a language (01.12.2026)."""
    assert (PROMPTS_DIR / "tools").is_dir()
    assert "tools" not in prompt_languages()
    assert prompt_path("tools", "describe_image.txt") is None


def test_every_ui_language_with_prompts_is_offered() -> None:
    assert prompt_languages() == [lang for lang in TranslationManager.languages() if (PROMPTS_DIR / lang).is_dir()]
    assert {"de", "en"} <= set(prompt_languages())
