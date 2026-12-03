"""Part check plugin (Officina) — measures finished 3D-printing parts: ``measure_part``.

Reads STEP and STL files of the documents folder: validity, volume, surface, bounding box, fit in the printer's build
volume, overhang, bores and pins (STEP), and the penetration of STEP parts into each other. Every file is read in a
child process (``worker_process``): OpenCascade can crash on a foreign file, and that must not take the server along.
The printer's build volume and design values are set in the plugin settings.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ....lib.function_calling import Tool
from ....lib.logging_utils import log_message
from ....lib.plugin_base import (
    CredentialField,
    PluginContext,
    load_plugin_instructions,
    load_plugin_settings,
    load_tool_description,
    load_tool_parameters,
    save_plugin_settings,
)
from ....lib.security import TIER_READONLY, in_owner_context
from . import config, settings
from .check import check_parts
from .settings import PartCheckSettings


@dataclass
class PartCheckPlugin:
    name: str = "part_check"

    # ── Plugin settings (settings.json next to this module) ──────────
    @property
    def credential_fields(self) -> list[CredentialField]:
        return settings.credential_fields()

    def _load_settings(self) -> dict[str, str]:
        return load_plugin_settings(__file__)

    def _save_settings(self, values: dict[str, str]) -> None:
        save_plugin_settings(__file__, values)

    def is_available(self) -> bool:
        return True

    # ── Tools ───────────────────────────────────────────────────────
    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        # The documents folder is the owner's (Peuqui 22.11.2026): a foreign sender, an AI-Connect peer or a
        # webhook gets no tool that reads it.
        if not in_owner_context(ctx.source, ctx.trust):
            return []
        current = PartCheckSettings.load(__file__)

        async def _measure_part(paths: list[str]) -> str:
            if not paths:
                return json.dumps({"error": "paths is empty: name at least one STEP or STL file of the documents area"})
            if len(paths) > config.MAX_PARTS_PER_CALL:
                return json.dumps({"error": f"{len(paths)} files in one call, at most {config.MAX_PARTS_PER_CALL}: "
                                            "the penetration of every STEP pair is a run of its own — split the call"})
            log_message(f"📐 measure_part: {', '.join(paths)}")
            return await check_parts(paths, current)

        return [Tool(
            name="measure_part",
            checks_work=True,  # measures and changes nothing: a reviewer keeps it (function_calling.Tool.checks_work)
            tier=TIER_READONLY,
            description=load_tool_description(__file__, "measure_part"),
            parameters=load_tool_parameters(__file__, "measure_part", values={"max_parts": config.MAX_PARTS_PER_CALL}),
            executor=_measure_part,
        )]

    def get_prompt_instructions(self, lang: str, granted_tools: set[str]) -> str:
        text = load_plugin_instructions(self, lang, granted_tools)
        for key, value in PartCheckSettings.load(__file__).placeholders().items():
            text = text.replace("{" + key + "}", value)
        return text

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        if tool_name == "measure_part":
            return f"📐 {', '.join(str(path) for path in tool_args.get('paths', []))}"
        return ""


plugin = PartCheckPlugin()
