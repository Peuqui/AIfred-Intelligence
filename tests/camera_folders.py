"""The camera plugin's served folders in a test's own tree: each media folder of data/vigilantia/ is an upload folder
of its own (Vigilantia's ``upload_folders``), so a test that wants the path tables (URL ↔ file, what a channel may
send) to point into ``root`` moves each of them there."""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest

MEDIA_FOLDERS = ("TOOLCALL_IMAGES_DIR", "MOTION_DIR", "PHOTOS_DIR", "FILMS_DIR", "RECORDINGS_DIR")


def serve_camera_folders_from(monkeypatch: pytest.MonkeyPatch, plugin: ModuleType, root: Path) -> None:
    """Point the plugin's media folders (``plugin``: the module ``aifred.plugins.tools.vigilantia.tools``) into ``root``,
    each under its own name as in data/vigilantia/ (``root/toolcall``, ``root/motion`` …)."""
    for constant in MEDIA_FOLDERS:
        monkeypatch.setattr(plugin, constant, root / getattr(plugin, constant).name)
