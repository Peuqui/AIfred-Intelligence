"""``Frame`` lives in a neutral core module (``aifred/lib/frame.py``): the chat's image describer and the description of
the screenshots in a chat's output build frames without loading the camera registry ``frame_sources``, whose import scans the V4L2 devices
(5c-1, 01.12.2026). Checked in a fresh interpreter, because in this one another test may have loaded it already."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

CHILD = """
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from aifred.lib import chat_output, vision_analyzer, vision_routing, vision_utils

assert "aifred.plugins.tools.vigilantia.frame_sources" not in sys.modules, "importing chat_output and vision_analyzer loaded frame_sources"

image = Path(sys.argv[1])
seen = []

async def analyze(frames, _prompt, **_kwargs):
    seen.extend(type(frame).__module__ for frame in frames)
    return SimpleNamespace(text="a screenshot", duration_ms=1.0)

vision_analyzer.analyze_sequence = analyze
vision_routing.image_describer = lambda _model: SimpleNamespace(model="vlm", evicts_chat_model=False)
vision_utils.url_to_file_path = lambda _url, _session: image

async def run():
    async for _event in chat_output.describe_screenshots(f"{chat_output.OUTPUT_IMAGE_URL_MARKER}/_upload/x.png", "s", "m"):
        pass

asyncio.run(run())
assert "aifred.plugins.tools.vigilantia.frame_sources" not in sys.modules, "describing a screenshot loaded frame_sources"
assert seen == ["aifred.lib.frame"], seen
"""


def test_describing_a_screenshot_scans_no_camera(tmp_path: Path) -> None:
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG not decoded here")
    done = subprocess.run([sys.executable, "-c", CHILD, str(image)], capture_output=True, text=True, timeout=120, check=False,
                          cwd=Path(__file__).resolve().parent.parent)
    assert done.returncode == 0, done.stderr[-2000:]
