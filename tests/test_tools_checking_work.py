"""The recensio's censor keeps the tools that check work without changing it: what each tool says of itself
(``Tool.checks_work``, ``ToolKit.for_checking``), not a list of names in the core (Paket 6a, Peuqui 01.12.2026: before,
``config.RECENSIO_CENSOR_TOOLS`` named the tools of four plugins)."""

from __future__ import annotations

from aifred.lib.agent_memory import AgentMemory
from aifred.lib.document_tools import document_tools
from aifred.lib.function_calling import Tool, ToolKit
from aifred.lib.image_describe import describe_image_tools
from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_ADMIN, TIER_READONLY
from aifred.plugins.tools.calculator import plugin as calculator
from aifred.plugins.tools.research import plugin as research
from aifred.plugins.tools.sandbox import plugin as sandbox

# The censor's tools as config.RECENSIO_CENSOR_TOOLS named them until Paket 6a.
BEFORE = {"read_file", "search_in_file", "list_files", "execute_code", "render_html",
          "web_search", "web_fetch", "calculate", "describe_image", "read_memory"}
# The calculator's other tools (02.12.2026): they compute from their arguments and change nothing, so the censor keeps
# them like calculate.
WITH_CALCULATOR_TOOLS = BEFORE | {"calculate_date", "convert_units"}
CTX = PluginContext(agent_id="aifred", lang="de", session_id="a" * 32, max_tier=TIER_ADMIN, source="browser", trust="owner")


def _core_tools() -> list[Tool]:
    """The core's own tools: the document tools, the picture describer and the memory tools (built without a ChromaDB
    connection)."""
    memory = AgentMemory.__new__(AgentMemory)
    return [*document_tools(CTX), *describe_image_tools(CTX), *memory.make_toolkit("aifred", CTX.session_id).tools]


def _tools(*plugins: object) -> list[Tool]:
    return [tool for plugin in plugins for tool in plugin.get_tools(CTX)]  # type: ignore[attr-defined]


def test_with_every_plugin_on_the_censor_keeps_the_same_tools_as_before() -> None:
    kit = ToolKit(tools=[*_tools(sandbox, research, calculator), *_core_tools()])
    assert WITH_CALCULATOR_TOOLS <= {tool.name for tool in kit.tools}           # all of them on offer
    assert {tool.name for tool in kit.for_checking().tools} == WITH_CALCULATOR_TOOLS


def test_a_plugin_off_takes_its_tools_away_without_an_error() -> None:
    kit = ToolKit(tools=[*_tools(sandbox, calculator), *_core_tools()])
    assert {tool.name for tool in kit.for_checking().tools} == WITH_CALCULATOR_TOOLS - {"web_search", "web_fetch"}


def test_a_tool_of_any_plugin_that_checks_work_comes_along_and_a_name_alone_does_not() -> None:
    def tool(name: str, checks_work: bool) -> Tool:
        return Tool(name=name, description="", parameters={}, executor=lambda: "", tier=TIER_READONLY,
                    checks_work=checks_work)

    kit = ToolKit(tools=[tool("lint_page", True), tool("read_file", False)], _session_id="s", _max_tier=TIER_ADMIN)
    checking = kit.for_checking()
    assert [t.name for t in checking.tools] == ["lint_page"]
    assert (checking.session_id, checking._max_tier) == ("s", TIER_ADMIN)   # the same context, fewer tools
