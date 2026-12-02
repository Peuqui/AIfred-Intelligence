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
    """The groups the places listed themselves before, in the editor's order, and the Horarium (Paket 7: its chat tools
    were the plugin horarium)."""
    assert [group.name_key for group in core_tool_groups.CORE_TOOL_GROUPS] == [
        "tool_group_images", "tool_group_documents", "tool_group_horarium"]
    assert [group.instructions_area for group in core_tool_groups.CORE_TOOL_GROUPS] == [
        "", "document_tools", "horarium_tools"]


@pytest.mark.parametrize("lang", ["de", "en"])
def test_each_core_tool_with_instructions_has_its_fragment(lang: str) -> None:
    """The intro's gate reads a group's tools off its fragments (instructed_tools): they are the group's tools."""
    ctx = PluginContext(agent_id="aifred", lang=lang, session_id="s", source="browser", trust="owner")
    for group in core_tool_groups.CORE_TOOL_GROUPS:
        if group.instructions_area:
            assert core_tool_groups.instructed_tools(group.instructions_area) == {tool.name for tool in group.tools(ctx)}


def test_the_horarium_gets_its_instructions_and_status_lines_from_the_core() -> None:
    from aifred.lib.prompt_loader import PROMPTS_DIR

    intro = (PROMPTS_DIR / "de" / "horarium_tools" / "_intro.txt").read_text(encoding="utf-8").strip()
    assert core_tool_groups.HORARIUM.instructions("de", {"horarium_list"}).startswith(intro)
    # horarium_update has no fragment of its own, only the workflow with horarium_list: alone it still brings the intro,
    # as it did in the plugin (whose own tools were the tools it built).
    assert core_tool_groups.HORARIUM.instructions("de", {"horarium_update"}) == intro
    assert core_tool_groups.HORARIUM.instructions("de", {"read_file"}) == ""
    assert core_tool_groups.core_tool_status("horarium_delete", {"job_id": 3}, "en") == "Deleting job 3"


def test_every_core_group_says_its_status_line_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """The picture describer's line came from a table in turn_service beside the group: now each group brings its own,
    and without the groups no core tool has one (the memory tools are no group and keep theirs)."""
    from aifred.lib.i18n import t
    from aifred.lib.turn_service import _tool_call_status

    assert _tool_call_status("describe_image", {}, "de") == t("tool_describe_image", lang="de") != ""
    monkeypatch.setattr(core_tool_groups, "CORE_TOOL_GROUPS", ())
    monkeypatch.setattr(plugin_registry, "discover_tools", list)
    assert [_tool_call_status(name, {}, "de") for name in ("describe_image", "read_file", "horarium_list")] == ["", "", ""]
    assert _tool_call_status("store_memory", {}, "de") == t("tool_memory", lang="de")
