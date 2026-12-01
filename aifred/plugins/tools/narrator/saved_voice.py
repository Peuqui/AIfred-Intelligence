"""The narrator's saved voice per engine (settings.json, ``narrator_voices``): the one place that reads and writes it.
What a caller makes of it is its own rule: the audio page shows it only while the engine offers it (``api.py``), the
tools take it as it is (``__init__.py``)."""

from __future__ import annotations

from ....lib import settings

NARRATOR_VOICES = "narrator_voices"


def saved_voice(engine: str) -> str:
    """The voice saved for ``engine``; empty when none is."""
    return str(settings.persisted_settings().get(NARRATOR_VOICES, {}).get(engine, ""))


def save_voice(engine: str, voice: str) -> bool:
    """Save ``voice`` for ``engine``, the other engines' voices kept. False when settings.json could not be written."""
    return settings.update_settings({NARRATOR_VOICES: {**settings.persisted_settings().get(NARRATOR_VOICES, {}), engine: voice}})
