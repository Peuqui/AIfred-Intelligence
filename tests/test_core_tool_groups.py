"""The core's tool groups come from one list (core_tool_groups.CORE_TOOL_GROUPS, Paket 7): the agent editor, the
toolkit of a turn, the legend of a delegation, the instructions of the system prompt and the status line of a call
read it. Before, each of them listed the images and the document tools itself."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from aifred.lib import agent_config, core_tool_groups, plugin_registry
from aifred.lib.function_calling import Tool
from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_READONLY

CTX = PluginContext(agent_id="aifred", lang="de", session_id="s", llm_history=[])


async def _nothing() -> str:
    return ""


def _fake_group() -> SimpleNamespace:
    """A group none of the places knows by name: if it shows up everywhere, everywhere reads the list."""
    tool = Tool(name="fake_tool", description="d", parameters={"type": "object", "properties": {}}, executor=_nothing,
                tier=TIER_READONLY)
    return SimpleNamespace(
        name=lambda lang: f"Fake {lang}", description=lambda lang: f"about fake {lang}", tools=lambda ctx: [tool],
        instructions=lambda lang, granted: "FAKE INSTRUCTIONS" if "fake_tool" in granted else "",
        status=lambda name, args, lang: "fake status" if name == "fake_tool" else "",
    )


@pytest.fixture
def only_the_fake_group(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(core_tool_groups, "CORE_TOOL_GROUPS", (_fake_group(),))
    monkeypatch.setattr(plugin_registry, "collect_plugin_tools", lambda ctx: [])
    monkeypatch.setattr(plugin_registry, "discover_tools", list)
    agents: dict[str, Any] = {"aifred": SimpleNamespace(tools=["fake_tool"], display_name="AIfred")}
    monkeypatch.setattr(agent_config, "get_agent_config", agents.get)


def test_the_editor_reads_the_list(only_the_fake_group: None) -> None:
    groups = plugin_registry.tool_groups_on_offer(CTX)
    assert [(group["name_de"], group["name_en"], group["names"]) for group in groups][1:] == [
        ("Fake de", "Fake en", ["fake_tool"])]


def test_the_toolkit_reads_the_list(only_the_fake_group: None) -> None:
    from aifred.lib.agent_memory import prepare_agent_toolkit

    _, toolkit = asyncio.run(prepare_agent_toolkit("aifred", "q", memory_enabled=False))
    assert toolkit is not None and [tool.name for tool in toolkit.tools] == ["fake_tool"]


def test_the_legend_reads_the_list(only_the_fake_group: None) -> None:
    from aifred.plugins.tools import subagent

    legend = subagent.delegation_legend(CTX, subagent._parse_settings({}), 0, ["aifred"]).splitlines()
    assert "- aifred (AIfred): Fake de" in legend and "- Fake de: about fake de" in legend


def test_the_system_prompt_and_the_status_line_read_the_list(only_the_fake_group: None) -> None:
    from aifred.lib.prompt_loader import _merge_prompt_layers
    from aifred.lib.turn_service import _tool_call_status

    assert "FAKE INSTRUCTIONS" in _merge_prompt_layers(None, "task", ["fake_tool"], lang="de")
    assert "FAKE INSTRUCTIONS" not in _merge_prompt_layers(None, "task", ["other_tool"], lang="de")
    assert _tool_call_status("fake_tool", {}, "de") == "fake status"


def test_the_groups_of_the_core() -> None:
    """The groups the places listed themselves before, in the editor's order."""
    assert [group.name_key for group in core_tool_groups.CORE_TOOL_GROUPS] == [
        "tool_group_images", "tool_group_documents"]
    assert [group.instructions_area for group in core_tool_groups.CORE_TOOL_GROUPS] == ["", "document_tools"]
