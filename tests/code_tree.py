"""A copy of the code tree for the tests that switch a plugin off (its ``.disabled`` marker) or take its folder away,
and a fresh process that runs a check in it: the plugin registry and the API are built once per process, and the
test process has loaded every plugin already."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent


def copy_code_tree(tmp_path: Path) -> Path:
    """``tmp_path/tree``: aifred/ copied (without markers and caches), the rest the core reads beside it linked;
    ``tmp_path/data`` its own data folder with the files the repository keeps there. Returns the tree's tools
    folder (``aifred/plugins/tools``)."""
    root = tmp_path / "tree"
    shutil.copytree(REPO / "aifred", root / "aifred", ignore=shutil.ignore_patterns("__pycache__", ".disabled"))
    for name in ("prompts", "assets", "frontend"):
        (root / name).symlink_to(REPO / name)
    data = tmp_path / "data"
    data.mkdir()
    for tracked in ("agents.json", "non_scrapable_domains.txt", "user_mapping.json.example"):
        shutil.copy2(REPO / "data" / tracked, data / tracked)
    return root / "aifred" / "plugins" / "tools"


def run_in_code_tree(tmp_path: Path, check: str) -> dict[str, Any]:
    """Run ``check`` (Python source; gets the tree's root as ``sys.argv[1]``, prints what it saw as one JSON line last)
    in a fresh process in the copy ``copy_code_tree`` made."""
    root, data = tmp_path / "tree", tmp_path / "data"
    env = {**os.environ, "AIFRED_DATA_DIR": str(data), "AIFRED_CLI_MODE": "1", "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, "-c", check, str(root)], capture_output=True, text=True, env=env,
                          cwd=root, timeout=240, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    seen: dict[str, Any] = json.loads(done.stdout.strip().splitlines()[-1])
    return seen
