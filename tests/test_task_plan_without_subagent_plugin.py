"""A task plan runs without the plugin ``subagent`` (Paket 6a, Peuqui 01.12.2026): Horarium's plan jobs go through the
core's plan engine (``lib/plan_engine.run_plan``), whose parts are ``lib/task_run.TaskSession`` runs; the plugin is only
the chat's tool shell around them (``delegate_task``, ``run_task_plan``).

In a copy of the code tree, once with the plugin's ``.disabled`` marker and once without its folder, a fresh process
runs a plan of two parts through the plan engine (the model faked: it records each position with the core's
``plan_record`` tool) and reports which modules of the plugin got loaded: none. A separate process, because the test
process has loaded the plugin already."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent

# Runs in the layout: prints what it saw as one JSON line.
CHECK = r"""
import asyncio, json, re, sys
from types import SimpleNamespace
layout = sys.argv[1]
sys.path.insert(0, layout)
import aifred
assert aifred.__file__.startswith(layout), aifred.__file__

import aifred.lib.task_run as run
from aifred.backends.base import LLMOptions
from aifred.lib import plugin_registry
from aifred.lib.function_calling import ToolKit
from aifred.lib.plan_engine import coverage_line, run_plan
from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_READONLY
from aifred.lib.task_plan import TaskPlan

plan = TaskPlan.from_payload({
    "frame": "Preise beobachten",
    "parts": [{"id": f"t{n}", "title": f"Teil {n}", "task": f"Suche {n}", "positions": [{"id": f"p{n}", "name": f"Ding {n}"}]}
              for n in (1, 2)],
    "columns": [{"name": "preis", "type": "zahl"}],
})


async def prepare(agent_id, user_query, **kwargs):
    return "", ToolKit(tools=[])


class Client:
    def __init__(self, **kwargs): ...
    async def close(self): ...


async def stream(client, model, messages, options, label, *, source, toolkit=None, compression=None):
    part = re.search(r"TEIL: Teil (\d)", messages[1]["content"]).group(1)
    arguments = {"position_id": f"p{part}", "status": "nicht_gefunden", "befund": "Kein Angebot."}
    yield {"type": "tool_call", "name": "plan_record", "arguments": json.dumps(arguments)}
    async for _item in toolkit.execute_streaming("plan_record", arguments):
        pass
    yield {"type": "content", "text": "Bericht"}
    yield {"type": "pipeline_result", "result": SimpleNamespace(
        text_clean="Bericht", artifacts=[], debug_msg="done",
        metrics={"work": {"prefill_tokens": 1, "prefill_s": 1.0, "decode_tokens": 1, "decode_s": 1.0}},
        metadata_dict={"ttft": 1.0, "tokens_per_sec": 1.0, "inference_time": 1.0, "source": "x", "backend_type": "llamacpp"},
    )}


run.prepare_agent_toolkit = prepare
run.resolve_run_params = lambda agent_id: run.RunParams("llamacpp", "http://x", "m", 8192, 0.5)
run.build_llm_options = lambda state, agent, model, temperature, num_ctx: LLMOptions(temperature=temperature, num_ctx=num_ctx)
run.LLMClient = Client
run.run_llm_stream = stream


async def drive():
    ctx = PluginContext(agent_id="aifred", lang="de", session_id="s", max_tier=TIER_READONLY, source="scheduler")
    async for event in run_plan(plan, ctx, allowed_tiers=frozenset({TIER_READONLY}), depth=0):
        if "plan_result" in event:
            return event["plan_result"]


result = asyncio.run(drive())
print(json.dumps({
    "plugins": sorted(plugin.name for plugin in plugin_registry.discover_tools()),
    "coverage": coverage_line(result, "de"),
    "failures": [outcome.failure for outcome in result.outcomes],
    "loaded": sorted(name for name in sys.modules if name.startswith("aifred.plugins.tools.subagent")),
}))
"""


def _run(tmp_path: Path) -> dict[str, Any]:
    root, data = tmp_path / "tree", tmp_path / "data"
    env = {**os.environ, "AIFRED_DATA_DIR": str(data), "AIFRED_CLI_MODE": "1", "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, "-c", CHECK, str(root)], capture_output=True, text=True, env=env,
                          cwd=root, timeout=240, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    seen: dict[str, Any] = json.loads(done.stdout.strip().splitlines()[-1])
    return seen


@pytest.fixture
def plugin_folder(tmp_path: Path) -> Path:
    """The code tree in tmp (aifred/ copied, the rest the core reads beside it linked); its own data folder."""
    root = tmp_path / "tree"
    shutil.copytree(REPO / "aifred", root / "aifred", ignore=shutil.ignore_patterns("__pycache__", ".disabled"))
    for name in ("prompts", "assets", "frontend"):
        (root / name).symlink_to(REPO / name)
    data = tmp_path / "data"
    data.mkdir()
    for tracked in ("agents.json", "non_scrapable_domains.txt", "user_mapping.json.example"):
        shutil.copy2(REPO / "data" / tracked, data / tracked)
    return root / "aifred" / "plugins" / "tools" / "subagent"


def test_with_the_subagent_plugin_off_a_task_plan_runs(plugin_folder: Path, tmp_path: Path) -> None:
    (plugin_folder / ".disabled").touch()
    seen = _run(tmp_path)
    assert "subagent" not in seen["plugins"]
    assert seen["failures"] == [None, None]
    assert seen["coverage"] == "2 von 2 Positionen geprüft"
    assert seen["loaded"] == []


def test_without_the_subagent_plugin_a_task_plan_runs(plugin_folder: Path, tmp_path: Path) -> None:
    shutil.rmtree(plugin_folder)
    seen = _run(tmp_path)
    assert "subagent" not in seen["plugins"]
    assert seen["failures"] == [None, None]
    assert seen["coverage"] == "2 von 2 Positionen geprüft"
    assert seen["loaded"] == []
