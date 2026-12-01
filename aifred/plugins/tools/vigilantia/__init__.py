"""Vigilantia, the camera plugin. The plugin itself, its tools and what it reports to the core, is ``tools.py``.

The package hands it to the plugin registry (``plugin``, asked by ``plugin_registry``) only when asked, and imports
nothing else: a process that needs one module of the plugin must not load all of it with its endpoints. The face
worker runs as ``python -m aifred.plugins.tools.vigilantia.vision_filters.face_worker`` in a process of its own, and
Python initialises this package first (Peuqui 01.12.2026: the worker starts lean, as it did under aifred/lib).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .tools import VigilantiaPlugin

    plugin: VigilantiaPlugin


def __getattr__(name: str) -> VigilantiaPlugin:
    if name == "plugin":
        from .tools import plugin

        return plugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
