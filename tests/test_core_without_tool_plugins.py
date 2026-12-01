"""The machinery behind a plugin's tools lives in the plugin (Paket 6a, Peuqui 01.12.2026: the core can do little more
than chat): the web search's pipeline (search APIs, ranking, scraper) lies in the plugin ``research``, running code in
bubblewrap and rendering pages in headless Chrome in the plugin ``sandbox``, the embedded Firebird of the EPIM database
in the plugin ``epim``. Switched off or missing, nothing of them is left in the core, and the core still starts and
answers a chat.

Two checks. First, by what only that machinery needs: no module of ``aifred/lib`` imports its libraries or starts its
program. Second, in a copy of the code tree, once with both plugins on, once with their ``.disabled`` markers and once
without their folders, a fresh process builds the server app, collects the tools a chat may get and runs one answer
through the core's LLM pipeline (a separate process: the plugin registry and the API are built once per process)."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent
LIB = REPO / "aifred" / "lib"

# Library → the plugins whose machinery alone uses it, as the reason.
PLUGIN_ONLY_LIBRARIES = {
    "trafilatura": "research: the scraper of the web search",
    "playwright": "research and sandbox: the scraper's browser fallback and the render browser",
    "fdb": "epim: the embedded Firebird of the EPIM database",
}
# Program a module starts → the plugin whose machinery alone runs it.
PLUGIN_ONLY_PROGRAMS = {"bwrap": "sandbox: the code execution"}

MOVED_OUT = ("research", "sandbox")
THEIR_TOOLS = {"web_search", "web_fetch", "execute_code", "execute_code_write", "render_html"}


def _imported_top_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def _strings(tree: ast.Module) -> set[str]:
    return {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}


def test_no_core_module_imports_the_machinery_of_a_plugin() -> None:
    found: list[str] = []
    for path in sorted(LIB.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found += [f"{path.relative_to(LIB)}: {name} ({PLUGIN_ONLY_LIBRARIES[name]})"
                  for name in sorted(_imported_top_names(tree) & PLUGIN_ONLY_LIBRARIES.keys())]
        found += [f"{path.relative_to(LIB)}: {name} ({PLUGIN_ONLY_PROGRAMS[name]})"
                  for name in sorted(_strings(tree) & PLUGIN_ONLY_PROGRAMS.keys())]
    assert found == []


# Runs in the layout: prints what it saw as one JSON line.
CHECK = r"""
import asyncio, json, sys
layout = sys.argv[1]
sys.path.insert(0, layout)
import aifred
assert aifred.__file__.startswith(layout), aifred.__file__

from starlette.testclient import TestClient

from aifred.backends.base import LLMOptions
from aifred.lib import plugin_registry
from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username
from aifred.lib.function_calling import ToolKit
from aifred.lib.llm_pipeline import run_llm_stream
from aifred.lib.plugin_base import PluginContext
from aifred.server import create_app

seen = {"plugins": sorted(plugin.name for plugin in plugin_registry.discover_tools())}
with TestClient(create_app([])) as client:
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    seen["health"] = client.get("/api/health").status_code

ctx = PluginContext(agent_id="aifred", lang="de", session_id="a" * 32, user_query="Wie spät ist es?", max_tier=4,
                    source="browser", trust="owner")
tools = [tool for _owner, offered in plugin_registry.collect_plugin_tools(ctx) for tool in offered]
seen["tools"] = sorted(tool.name for tool in tools)


class Client:
    backend_type = "vllm"

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        yield {"type": "content", "text": "Es ist Mittag."}
        yield {"type": "done", "metrics": {}}


async def answer():
    async for event in run_llm_stream(Client(), "model", [{"role": "user", "content": "Wie spät ist es?"}],
                                      LLMOptions(), "AIfred", source="browser",
                                      toolkit=ToolKit(tools=tools, _session_id=ctx.session_id, _source="browser")):
        if event["type"] == "pipeline_result":
            return event["result"].text_clean


seen["answer"] = asyncio.run(answer())
print(json.dumps(seen))
"""


def _layout(tmp_path: Path) -> Path:
    """The code tree in tmp (aifred/ copied, the rest the core reads beside it linked); its own data folder."""
    root = tmp_path / "tree"
    shutil.copytree(REPO / "aifred", root / "aifred", ignore=shutil.ignore_patterns("__pycache__", ".disabled"))
    for name in ("prompts", "assets", "frontend"):
        (root / name).symlink_to(REPO / name)
    data = tmp_path / "data"
    data.mkdir()
    for tracked in ("agents.json", "non_scrapable_domains.txt", "user_mapping.json.example"):
        shutil.copy2(REPO / "data" / tracked, data / tracked)
    return root


def _run(tmp_path: Path) -> dict[str, Any]:
    root, data = tmp_path / "tree", tmp_path / "data"
    env = {**os.environ, "AIFRED_DATA_DIR": str(data), "AIFRED_CLI_MODE": "1", "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, "-c", CHECK, str(root)], capture_output=True, text=True, env=env,
                          cwd=root, timeout=240, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    seen: dict[str, Any] = json.loads(done.stdout.strip().splitlines()[-1])
    return seen


@pytest.fixture
def plugin_folders(tmp_path: Path) -> list[Path]:
    tools = _layout(tmp_path) / "aifred" / "plugins" / "tools"
    return [tools / name for name in MOVED_OUT]


def test_with_research_and_sandbox_on_a_chat_gets_their_tools(plugin_folders: list[Path], tmp_path: Path) -> None:
    """The control: the check below sees the tools when they are there."""
    seen = _run(tmp_path)
    assert set(MOVED_OUT) <= set(seen["plugins"])
    assert THEIR_TOOLS <= set(seen["tools"])
    assert (seen["health"], seen["answer"]) == (200, "Es ist Mittag.")


def test_with_research_and_sandbox_off_the_core_starts_and_answers(plugin_folders: list[Path], tmp_path: Path) -> None:
    for folder in plugin_folders:
        (folder / ".disabled").touch()
    seen = _run(tmp_path)
    assert not set(MOVED_OUT) & set(seen["plugins"])
    assert not THEIR_TOOLS & set(seen["tools"])
    assert (seen["health"], seen["answer"]) == (200, "Es ist Mittag.")


def test_without_research_and_sandbox_the_core_starts_and_answers(plugin_folders: list[Path], tmp_path: Path) -> None:
    for folder in plugin_folders:
        shutil.rmtree(folder)
    seen = _run(tmp_path)
    assert not set(MOVED_OUT) & set(seen["plugins"])
    assert not THEIR_TOOLS & set(seen["tools"])
    assert (seen["health"], seen["answer"]) == (200, "Es ist Mittag.")
