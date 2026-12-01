#!/usr/bin/env python3
"""Once, at the move of the describer list into the core (lib/describer_list.py): the list ``describers`` moves from
the settings of the camera plugin (``vision_settings.VISION_SETTINGS_PATH``) into AIfred's settings.json
(``settings.SETTINGS_FILE``, under ``AIFRED_DATA_DIR``), and leaves the plugin's file.

The list is checked first (``describer_list.parse``); a copy of each file it changes goes beside it
(<name>.bak-describers). It stops loudly when settings.json already holds a list (nothing is written then). Without a
list in the plugin's settings there is nothing to move. ``--dry-run`` only prints. Run it with the service stopped.

    venv/bin/python scripts/migrate_describers_to_core.py [--dry-run]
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
from aifred.lib.describer_list import SETTINGS_KEY, parse

BACKUP_SUFFIX = ".bak-describers"


def _backup(path: Path) -> None:
    shutil.copy2(path, path.with_name(f"{path.name}{BACKUP_SUFFIX}"))


def migrate(dry_run: bool) -> list[dict[str, Any]] | None:
    """Move the list; returns it (``None``: the plugin's settings hold none, nothing to move)."""
    plugin_path, core_path = vision_settings.VISION_SETTINGS_PATH, settings.SETTINGS_FILE
    core: dict[str, Any] = {}
    if core_path.exists():
        loaded = settings.load_settings()
        if loaded is None:
            raise SystemExit(f"{core_path} cannot be read")
        core = loaded
    if SETTINGS_KEY in core:
        raise SystemExit(f"{core_path} already holds '{SETTINGS_KEY}': nothing written")
    listed = vision_settings.load_vision_settings().get(SETTINGS_KEY)
    if listed is None:
        print(f"{plugin_path}: no '{SETTINGS_KEY}', nothing to move")
        return None
    moved = [entry.as_json() for entry in parse(listed, plugin_path)]
    print(f"'{SETTINGS_KEY}' ({len(moved)} entries): {plugin_path} -> {core_path}")
    if dry_run:
        return moved
    if core_path.exists():
        _backup(core_path)
    _backup(plugin_path)
    if not settings.update_settings({SETTINGS_KEY: moved}):
        raise SystemExit(f"{core_path} could not be written")
    vision_settings.update_vision_settings(lambda stored: stored.pop(SETTINGS_KEY))
    return moved


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="only print what would move")
    arguments = parser.parse_args()
    moved = migrate(arguments.dry_run)
    if moved is not None:
        print("dry run: nothing written" if arguments.dry_run else "moved")
