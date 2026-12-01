"""The player's own texts: its i18n.json, read like the core's ``t()`` reads the core's (a count picks ``<key>_plural``
for any number but one and fills ``{count}``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ....lib.plugin_base import plugin_i18n_text

PLUGIN_DIR = Path(__file__).resolve().parent


def text(key: str, lang: str, *, count: int | None = None, **values: Any) -> str:
    if count is not None:
        key = key if count == 1 else f"{key}_plural"
        values["count"] = count
    return plugin_i18n_text(PLUGIN_DIR, key, lang).format(**values)
