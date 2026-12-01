"""The core's tool groups: the tools the core brings itself, beside the plugins' (Paket 7, 01.12.2026).

One list, read wherever tools are put together or shown by group: the agent editor (``plugin_registry.
tool_groups_on_offer``), the toolkit of a turn (``agent_memory.prepare_agent_toolkit``), the legend of a delegation
(the sub-agent plugin's ``delegation_legend``), the instructions of the system prompt (``prompt_loader``, layer 10) and
the status line of a call (``turn_service``). A new group of the core is added here and nowhere else.

The memory tools are no group of this list: they are bound to the agent's memory store and gated by the owner check
instead of the tier (``agent_memory.make_toolkit``); the editor lists them first by their tiers (``MEMORY_TOOL_TIERS``),
a delegated run has none.

Which of a group's tools an agent gets, its tool list in agents.json decides (``prepare_agent_toolkit``). What the model
reads lives as files: the descriptions and parameters in ``prompts/tools/``, the instructions per granted tool in
``prompts/<lang>/<instructions_area>/`` (``prompt_loader.load_tool_instructions``, the loader of the plugins).
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from .document_tools import document_tool_status, document_tools
from .function_calling import Tool
from .horarium_tools import horarium_tool_status, horarium_tools
from .image_describe import describe_image_tools
from .plugin_base import PluginContext


@dataclass(frozen=True)
class CoreToolGroup:
    """``name_key``, ``description_key``: the core's texts of the group (editor, legend). ``tools``: the group's tools
    for a context ([] where it offers none). ``instructions_area``: the folder of its instructions under
    ``prompts/<lang>/`` ("" for none). ``status``: the status line of one of its calls ("" for another tool)."""

    name_key: str
    description_key: str
    tools: Callable[[PluginContext], list[Tool]]
    instructions_area: str = ""
    status: Callable[[str, dict[str, Any], str], str] | None = None

    def name(self, lang: str) -> str:
        from .i18n import t

        return t(self.name_key, lang=lang)

    def description(self, lang: str) -> str:
        from .i18n import t

        return t(self.description_key, lang=lang)

    def instructions(self, lang: str | None, granted_tools: Collection[str]) -> str:
        """The instructions for the granted ones of the group's tools (``_intro`` once one of them is granted); ""
        for none or a group without instructions."""
        if not self.instructions_area:
            return ""
        from .prompt_loader import PROMPTS_DIR, load_tool_instructions

        area = self.instructions_area
        return load_tool_instructions(PROMPTS_DIR, lang, granted_tools, lambda: instructed_tools(area), area)


IMAGES = CoreToolGroup("tool_group_images", "tool_group_images_description", describe_image_tools)
DOCUMENTS = CoreToolGroup(
    "tool_group_documents", "tool_group_documents_description", document_tools,
    instructions_area="document_tools", status=document_tool_status,
)
HORARIUM = CoreToolGroup(
    "tool_group_horarium", "tool_group_horarium_description", horarium_tools,
    instructions_area="horarium_tools", status=horarium_tool_status,
)

# In this order in the editor (after the memory), in the toolkit, in the legend and in the system prompt (after the
# plugins' there).
CORE_TOOL_GROUPS: tuple[CoreToolGroup, ...] = (IMAGES, DOCUMENTS, HORARIUM)


@functools.cache
def instructed_tools(area: str) -> frozenset[str]:
    """The tools the instructions of ``area`` are about: every tool a fragment of ``prompts/<lang>/<area>/`` names, alone
    or in a workflow (``a+b``; horarium_update has only its workflow with horarium_list). A test holds them equal to the
    group's tools. Read off the files, not by building the tools: building search_documents asks every plugin, switched
    off too, for its folders (``document_tools.separate_corpora_note``), and a system prompt must not load a plugin
    that is off."""
    from .prompt_loader import PROMPTS_DIR, prompt_languages

    return frozenset(tool for lang in prompt_languages() for path in (PROMPTS_DIR / lang / area).glob("*.txt")
                     if path.stem != "_intro" for tool in path.stem.split("+"))


def core_tool_status(tool_name: str, arguments: dict[str, Any], lang: str) -> str:
    """The status line of a call of a core group's tool; "" for any other tool."""
    for group in CORE_TOOL_GROUPS:
        if group.status is not None and (status := group.status(tool_name, arguments, lang)):
            return status
    return ""
