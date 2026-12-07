"""The messages a visit hands inward: rows of one channel and its target each, in a file of the plugin's own
(``inward.json``, machine-local, not in settings.json), edited as a table in the plugin's form. A row's target is free
text: empty is the channel's default, ``*`` is every room of a channel that speaks in rooms. Whether, when and how the
summary of a visit is delivered is the visit's business; this module is the form's rows and their file."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ....lib.atomic_write import write_text_atomic
from ....lib.plugin_base import TableRow
from ....lib.user_error import Invalid
from .config import PLUGIN_DIR, SERVICE

INWARD_FILE = Path(__file__).parent / "inward.json"   # read at the call, so tests can point it elsewhere


def _text(row: Mapping[str, object], key: str) -> str:
    return str(row.get(key, "")).strip()


def channel_options() -> list[tuple[str, str]]:
    """The channels a row can name: every channel but the portal itself, label = its name as the interface shows it."""
    from ....lib.plugin_registry import all_channels, plugin_label

    return [(name, plugin_label(plugin)) for name, plugin in all_channels().items() if name != SERVICE]


def _checked_rows(rows: list[Any]) -> list[dict[str, str]]:
    """The rows as the file holds them, from form rows or file entries: every row names a channel — never the portal
    itself and none that does not exist (``Invalid``) —, its target is free text (empty is the channel's default).
    Everything is checked before anything is written."""
    from ....lib.plugin_registry import all_channels

    checked: list[dict[str, str]] = []
    for row in rows:
        channel = _text(row, "channel")
        if not channel:
            raise Invalid("inward_needs_channel", catalog=PLUGIN_DIR)
        if channel == SERVICE:
            raise Invalid("inward_is_portal", catalog=PLUGIN_DIR)
        if channel not in all_channels():
            raise Invalid("inward_unknown_channel", catalog=PLUGIN_DIR, channel=channel)
        checked.append({"channel": channel, "target": _text(row, "target")})
    return checked


def inward_rows() -> list[TableRow]:
    """The rows of the file, checked as saving checks them (a typo must not make a row vanish silently); no file is no
    rows. The one read, for the form and for the delivery of a visit's summary."""
    if not INWARD_FILE.exists():
        return []
    return [dict(row) for row in _checked_rows(json.loads(INWARD_FILE.read_text(encoding="utf-8")))]


def save_rows(rows: list[TableRow]) -> None:
    """Check the rows of the form and keep them in ``inward.json``; a change applies from the next visit."""
    write_text_atomic(INWARD_FILE, json.dumps(_checked_rows(list(rows)), indent=2, ensure_ascii=False) + "\n")
