#!/usr/bin/env python3
"""Once, at the move of the image model's setting into the core (lib/image_model.py): ``vision_mode`` and the section
``vlm`` (``host``, ``keep_alive``, ``num_ctx``) move from the settings of the camera plugin
(``vision_settings.VISION_SETTINGS_PATH``) into AIfred's settings.json (``settings.SETTINGS_FILE``, under
``AIFRED_DATA_DIR``) as ``image_model`` (``mode``, ``host``, ``keep_alive``, ``num_ctx``), and leave the plugin's file.

The moved setting is checked first (``image_model.parse``): a plugin file that cannot be read or a value of the wrong
type (``num_ctx`` null …) stops it with a message that names the field, never the value, and nothing is written. A
copy of each file it changes goes beside it
(<name>.bak-image-model). It stops loudly when settings.json already holds ``image_model`` (nothing is written then).
Without the old keys in the plugin's settings there is nothing to move. ``--dry-run`` only prints. It prints the keys,
never their values. Run it with the service stopped.

    venv/bin/python scripts/migrate_image_model_to_core.py [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any

# Before any aifred import: a helper script is not the service and must not reset its debug log.
os.environ.setdefault("AIFRED_CLI_MODE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aifred.lib import settings, vision_settings
from aifred.lib.image_model import SETTINGS_KEY, parse

BACKUP_SUFFIX = ".bak-image-model"
OLD_MODE, OLD_SECTION = "vision_mode", "vlm"


def _backup(path: Path) -> None:
    shutil.copy2(path, path.with_name(f"{path.name}{BACKUP_SUFFIX}"))


def _moved(plugin: dict[str, Any], plugin_path: Path) -> dict[str, Any]:
    """The plugin's old keys as the core's setting, checked like the core reads it."""
    section = plugin.get(OLD_SECTION) or {}
    if not isinstance(section, dict):
        raise SystemExit(f"{plugin_path}: '{OLD_SECTION}' cannot be moved: it is no object but a {type(section).__name__}")
    moved = dict(section)
    if OLD_MODE in plugin:
        moved["mode"] = plugin[OLD_MODE]
    try:
        parse(moved)
    except ValueError as error:
        raise SystemExit(f"{plugin_path}: '{OLD_MODE}'/'{OLD_SECTION}' cannot be moved: {error}") from error
    return moved


def migrate(dry_run: bool) -> dict[str, Any] | None:
    """Move the setting; returns it (``None``: the plugin's settings hold none of the old keys, nothing to move)."""
    plugin_path, core_path = vision_settings.VISION_SETTINGS_PATH, settings.SETTINGS_FILE
    core: dict[str, Any] = {}
    if core_path.exists():
        loaded = settings.load_settings()
        if loaded is None:
            raise SystemExit(f"{core_path} cannot be read")
        core = loaded
    if SETTINGS_KEY in core:
        raise SystemExit(f"{core_path} already holds '{SETTINGS_KEY}': nothing written")
    try:
        plugin = vision_settings.load_vision_settings()
    except ValueError as error:
        raise SystemExit(f"{plugin_path} cannot be read: {error}") from error
    if OLD_MODE not in plugin and OLD_SECTION not in plugin:
        print(f"{plugin_path}: no '{OLD_MODE}' and no '{OLD_SECTION}', nothing to move")
        return None
    moved = _moved(plugin, plugin_path)
    print(f"'{SETTINGS_KEY}' (keys {sorted(moved)}): {plugin_path} -> {core_path}")
    if dry_run:
        return moved
    if core_path.exists():
        _backup(core_path)
    _backup(plugin_path)
    if not settings.update_settings({SETTINGS_KEY: moved}):
        raise SystemExit(f"{core_path} could not be written")

    def leave(stored: dict[str, Any]) -> None:
        stored.pop(OLD_MODE, None)
        stored.pop(OLD_SECTION, None)

    vision_settings.update_vision_settings(leave)
    return moved


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="only print what would move")
    arguments = parser.parse_args()
    moved = migrate(arguments.dry_run)
    if moved is not None:
        print("dry run: nothing written" if arguments.dry_run else "moved")
