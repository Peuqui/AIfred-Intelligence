"""The core is always there, Vigilantia may be off or missing (Paket 5c-4: its code left aifred/lib). In a copy of the
code tree, once with the plugin's ``.disabled`` marker and once without its folder, a fresh process builds the server
app, asks every plugin's start hook and describes a picture of a conversation with the core's ``describe_image``.
Switched off, its privacy endpoints still answer (seeing and deleting what it stored about people) while the others
refuse; missing, none of its endpoints exists. A separate process, because the plugin registry and the API are built
once per process and the test process has loaded the plugin already."""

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
import asyncio, json, sys
layout = sys.argv[1]
sys.path.insert(0, layout)
import aifred
assert aifred.__file__.startswith(layout), aifred.__file__

from starlette.testclient import TestClient

from aifred.lib import plugin_background, plugin_registry, vision_analyzer, vision_routing, vision_utils
from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username
from aifred.lib.image_describe import describe_image_tools
from aifred.lib.plugin_base import PluginContext
from aifred.lib.vision_analyzer import VisionAnalysis
from aifred.server import create_app

seen = {"plugins": sorted(plugin.name for plugin in plugin_registry.tool_plugins_on_or_off()),
        "on": plugin_registry.is_plugin_enabled("vigilantia")}
app = create_app([])
asyncio.run(plugin_background.start_up_plugins())
seen["parts"] = sorted(plugin_background.wanted_parts())
with TestClient(app) as client:
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    seen["health"] = client.get("/api/health").status_code
    seen["stored"] = client.get("/api/vigilantia/stored").status_code
    seen["delete"] = client.post("/api/vigilantia/casus/events/delete", json={}).status_code
    seen["live"] = client.get("/api/vigilantia/live").status_code
asyncio.run(plugin_background.shut_down_plugins())

# describe_image: a picture of the conversation, the describer faked (no image model in a test).
session = "a" * 32
picture = vision_utils.UPLOAD_IMAGES_DIR / session / "dog.jpg"
picture.parent.mkdir(parents=True, exist_ok=True)
picture.write_bytes(b"\xff\xd8\xff\xe0 not decoded by the fake")
vision_routing.image_describer = lambda main_model: vision_routing.Describer("describer", evicts_chat_model=False)

async def analyze(frames, prompt, *, while_held, model, max_pixels):
    return VisionAnalysis(text="Ein Hund.", model=model, prompt=prompt, n_frames=len(frames), duration_ms=1.0,
                          metadata={"stats": {}})

vision_analyzer.analyze_sequence = analyze
import aifred.lib.config as config
config.get_effective_model_from_settings = lambda agent_id: "main-model"
(tool,) = describe_image_tools(PluginContext(agent_id="aifred", lang="de", session_id=session, source="browser"))
seen["described"] = json.loads(asyncio.run(tool.executor(image_urls=[vision_utils.get_image_url(picture)])))["description"]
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


def _run(root: Path, data: Path) -> dict[str, Any]:
    env = {**os.environ, "AIFRED_DATA_DIR": str(data), "AIFRED_CLI_MODE": "1", "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, "-c", CHECK, str(root)], capture_output=True, text=True, env=env,
                          cwd=root, timeout=240, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    seen: dict[str, Any] = json.loads(done.stdout.strip().splitlines()[-1])
    return seen


@pytest.fixture
def plugin_folder(tmp_path: Path) -> Path:
    return _layout(tmp_path) / "aifred" / "plugins" / "tools" / "vigilantia"


def test_with_vigilantia_off_the_core_starts_describes_and_deletes(plugin_folder: Path, tmp_path: Path) -> None:
    (plugin_folder / ".disabled").touch()
    seen = _run(tmp_path / "tree", tmp_path / "data")
    assert "vigilantia" in seen["plugins"] and seen["on"] is False                       # loaded for its reports, off
    assert "vigilantia_gc" in seen["parts"] and "vigilantia_supervisor" not in seen["parts"]  # the privacy part only
    assert (seen["health"], seen["stored"], seen["delete"], seen["live"]) == (200, 200, 200, 409)
    assert seen["described"] == "Ein Hund."


def test_without_vigilantia_the_core_starts_and_describes(plugin_folder: Path, tmp_path: Path) -> None:
    shutil.rmtree(plugin_folder)
    seen = _run(tmp_path / "tree", tmp_path / "data")
    assert "vigilantia" not in seen["plugins"]
    assert not any(part.startswith("vigilantia") for part in seen["parts"])
    assert (seen["health"], seen["stored"], seen["delete"], seen["live"]) == (200, 404, 404, 404)
    assert seen["described"] == "Ein Hund."
