"""The status line of a tool call ("📐 part.step", "⚙️ Code wird generiert…"): one place for the live line of a turn
(turn_service) and the note the bubble keeps where the call happened (llm_pipeline, bubble.KIND_TOOL_NOTE)."""

import json
from typing import Any

# The status lines of the memory tools (text keys), which are no core group; the core's groups say theirs themselves
# (core_tool_groups.core_tool_status), a plugin's tools have theirs from the plugin (get_ui_status).
_MEMORY_TOOL_STATUS = {
    "store_memory": "tool_memory", "update_memory": "tool_memory_update",
    "delete_memory": "tool_memory_delete", "read_memory": "tool_memory_read",
}


def parse_tool_arguments(arguments: str) -> dict[str, Any]:
    """The arguments of a call as the model wrote them; a call whose arguments are no JSON object has none here."""
    try:
        parsed = json.loads(arguments) if arguments else {}
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def tool_call_status(tool_name: str, arguments: dict[str, Any], lang: str) -> str:
    """The status line of a tool call: a memory tool's, a core group's, else the first plugin's that describes it."""
    from .core_tool_groups import core_tool_status
    from .plugin_registry import discover_tools

    if tool_name in _MEMORY_TOOL_STATUS:
        from .i18n import t
        return t(_MEMORY_TOOL_STATUS[tool_name], lang=lang)
    status = core_tool_status(tool_name, arguments, lang)
    if status:
        return status
    for plugin in discover_tools():
        status = plugin.get_ui_status(tool_name, arguments, lang)
        if status:
            return status
    return ""
