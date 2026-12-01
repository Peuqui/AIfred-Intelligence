"""
Internationalization (i18n) Module for AIfred Intelligence

Provides UI string translation functionality. The actual translation
strings live in per-language JSON files next to this module (de.json,
en.json, ...) — one file per language, filename = language code.
"""

import json
from pathlib import Path

from ..config import DEFAULT_LANGUAGE
from ..prompt_loader import get_language


def _load_translations() -> dict[str, dict[str, str]]:
    """Load every <lang>.json in this package directory."""
    return {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(Path(__file__).parent.glob("*.json"))
    }


class TranslationManager:
    """Manages UI translations"""

    # Translation dictionary, loaded from the per-language JSON files
    _translations: dict[str, dict[str, str]] = _load_translations()

    @staticmethod
    def languages() -> list[str]:
        """The UI languages (one JSON file each), sorted."""
        return sorted(TranslationManager._translations)

    @staticmethod
    def texts_of(lang: str) -> dict[str, str] | None:
        """The core's texts in ``lang``; None when it is no UI language."""
        return TranslationManager._translations.get(lang)

    @staticmethod
    def known_or_default(lang: str | None) -> str:
        """``lang`` when it is a UI language, else the default language of config.py."""
        return lang if lang is not None and lang in TranslationManager._translations else DEFAULT_LANGUAGE

    @staticmethod
    def resolve_lang(lang: str | None) -> str:
        """Normalize a language argument to a key of ``_translations``."""
        if lang is None:
            lang = get_language()
            # If language is auto, default to German for now
            if lang == "auto":
                lang = "de"
        return TranslationManager.known_or_default(lang)

    @staticmethod
    def get_text(key: str, lang: str | None = None) -> str:
        """
        Get translated text for a given key

        Args:
            key: Translation key
            lang: Language code (de, en) or None for current language

        Returns:
            Translated string
        """
        lang = TranslationManager.resolve_lang(lang)
        translation = TranslationManager._translations[lang]

        if key in translation:
            return translation[key]

        # Fallback to English if key not found in current language
        if lang != "en" and key in TranslationManager._translations["en"]:
            return TranslationManager._translations["en"][key]

        # Final fallback: return the key itself
        return key


# Convenience function
def plural_key(key: str, count: int) -> str:
    """The key of a text for ``count`` things: ``key`` for one, ``<key>_plural`` for any other number (the rule of
    ``t`` and of ``plugin_base.plugin_text``)."""
    return key if count == 1 else f"{key}_plural"


def t(key: str, lang: str | None = None, count: int | None = None, **kwargs) -> str:
    """
    Convenience function to get translated text with optional formatting and pluralization.

    Args:
        key: Translation key (base key, without _plural suffix)
        lang: Language code (de, en) or None for current language
        count: If provided, auto-selects singular/plural key and adds {count} to format args
        **kwargs: Additional format arguments for placeholders like {name}, etc.

    Returns:
        Translated string (formatted if count or kwargs provided)

    Examples:
        t("greeting")  # Simple lookup
        t("sources_unavailable", count=3)  # Auto-pluralization: uses key + "_plural"
        t("sources_unavailable", count=1)  # Singular: uses key as-is
        t("welcome_user", lang="de", name="Max")  # With language + formatting
    """
    # Handle pluralization: count=1 → singular key, count>1 → key_plural
    if count is not None:
        actual_key = plural_key(key, count)
        kwargs["count"] = count
    else:
        actual_key = key

    template = TranslationManager.get_text(actual_key, lang)
    if kwargs:
        return template.format(**kwargs)
    return template


