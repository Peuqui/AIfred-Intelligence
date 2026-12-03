"""CAD in the sandbox (Laboratorium): build123d on OpenCascade.

Contract: execute_code promises build123d for 3D-printable parts. Inside the real sandbox (bwrap, its memory limit
SANDBOX_MAX_RAM_MB, no network) a part is built, exported to STEP, STL and 3MF, and the STEP file reads back as the
same solid. The kernel is a large native library: an update of it, or a smaller memory limit, would break here first.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from aifred.plugins.tools.sandbox import execution

SESSION_ID = "0123456789abcdef0123456789abcdef"

_PART = r'''
import json, os
from build123d import *
with BuildPart() as plate:
    Box(80, 40, 5)
    fillet(plate.edges().filter_by(Axis.Z), radius=4)
    with Locations(plate.faces().sort_by(Axis.Z)[-1]):
        with GridLocations(60, 20, 2, 2):
            CounterBoreHole(radius=2.2, counter_bore_radius=4, counter_bore_depth=2)
solid = plate.part
export_step(solid, "plate.step")
export_stl(solid, "plate.stl")
mesher = Mesher()
mesher.add_shape(solid)
mesher.write("plate.3mf")
size = solid.bounding_box().size
print(json.dumps({
    "valid": solid.is_valid,
    "volume": solid.volume,
    "size": [size.X, size.Y, size.Z],
    "step_volume": import_step("plate.step").volume,
    "bytes": {name: os.path.getsize(name) for name in ("plate.step", "plate.stl", "plate.3mf")},
}))
'''


def test_a_part_is_built_and_exported_to_step_stl_and_3mf_inside_the_sandbox() -> None:
    result = asyncio.run(execution.execute_sandboxed_code(_PART, session_id=SESSION_ID))
    assert result.exit_code == 0, result.stderr
    part = json.loads(result.stdout)
    assert part["valid"]
    assert part["size"] == [80.0, 40.0, 5.0]
    # 80 × 40 × 5 less four rounded corners (r 4) and four counterbores (r 2.2 through, r 4 for 2 mm), worked by hand
    corners = 4 * (4 ** 2 - 3.141592653589793 * 4 ** 2 / 4) * 5
    counterbores = 4 * 3.141592653589793 * (2.2 ** 2 * 3 + 4 ** 2 * 2)
    assert abs(part["volume"] - (80 * 40 * 5 - corners - counterbores)) < 0.01
    assert abs(part["step_volume"] - part["volume"]) < 0.01
    assert all(size > 0 for size in part["bytes"].values())


_ENCLOSURE = r'''
import json, os
from build123d import *
with BuildPart() as box:
    Box(200, 150, 80)
    fillet(box.edges().filter_by(Axis.Z), radius=6)
    with Locations((0, 0, 2)):
        Box(196, 146, 80, mode=Mode.SUBTRACT)
    with GridLocations(8, 8, 20, 15):
        Cylinder(2.5, 100, mode=Mode.SUBTRACT)
solid = box.part
export_step(solid, "box.step")
export_stl(solid, "box.stl", tolerance=0.01, angular_tolerance=0.2)
print(json.dumps({"valid": solid.is_valid, "stl": os.path.getsize("box.stl")}))
'''


def test_an_enclosure_with_300_holes_fits_the_memory_limit() -> None:
    """OpenCascade starts a thread per CPU, each with its own malloc arena: without MALLOC_ARENA_MAX the first
    fillet of this part crashed the run (exit 139) against RLIMIT_AS, and its STL needs about 1 GB on top."""
    result = asyncio.run(execution.execute_sandboxed_code(_ENCLOSURE, session_id=SESSION_ID))
    assert result.exit_code == 0, result.stderr
    part = json.loads(result.stdout)
    assert part["valid"]
    assert part["stl"] > 0


_GUIDE_DIR = Path(execution.__file__).parent / "prompts"
_GUIDE_NAME = "execute_code+execute_code_write+render_html.txt"


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_example_in_the_cad_guide_builds_the_volume_it_expects(lang: str) -> None:
    """The guide tells the model to measure against an expectation worked out beforehand; its own example must
    pass that check in the real sandbox (a build123d update that changes a selector or a plane breaks it here)."""
    guide = (_GUIDE_DIR / lang / _GUIDE_NAME).read_text(encoding="utf-8")
    example = re.search(r"```python\n(.*?)```", guide, re.DOTALL)
    assert example is not None
    code = re.sub(r'export_step\(part, "documents/[^"]+"\)', 'export_step(part, "part.step")', example.group(1))
    code += 'import json\nprint(json.dumps({"valid": part.is_valid, "solids": len(part.solids()), ' \
        '"volume": part.volume, "expected": expected}))\n'
    result = asyncio.run(execution.execute_sandboxed_code(code, session_id=SESSION_ID))
    assert result.exit_code == 0, result.stderr
    part = json.loads(result.stdout.strip().splitlines()[-1])
    assert part["valid"]
    assert part["solids"] == 1
    assert abs(part["volume"] - part["expected"]) < 0.1
