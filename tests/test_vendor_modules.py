"""The ES modules under assets/vendor (three.js, three-mesh-bvh, three-bvh-csg, Rapier): all imports resolve, the import
map the tool text offers is the one the check knows, and the classic three.js script is gone."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from aifred.lib.config import PROJECT_ROOT, VENDOR_DIR

TOOL_TEXT = PROJECT_ROOT / "aifred" / "plugins" / "tools" / "sandbox" / "prompts" / "tools" / "execute_code.txt"


def _checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_vendor_imports", PROJECT_ROOT / "scripts" / "check_vendor_imports.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_import_of_every_vendor_module_resolves() -> None:
    assert _checker().unresolved_imports(VENDOR_DIR) == []


def test_the_check_reports_an_import_that_leads_to_no_file(tmp_path: Path) -> None:
    (tmp_path / "three").mkdir()
    (tmp_path / "three" / "three.module.js").write_text("export const REVISION = '187';")
    (tmp_path / "three" / "addons").mkdir()
    (tmp_path / "three" / "addons" / "A.js").write_text(
        "import { REVISION } from 'three';\n"
        "import { B } from './B.js';\n"                       # no such file
        "import { gpu } from 'three/webgpu';\n"               # a bare name outside the import map
        "// import { c } from './in-a-comment.js';\n"
        "export const a = import('three/addons/C.js');\n"      # no such file
    )
    problems = _checker().unresolved_imports(tmp_path)
    assert problems == [
        "three/addons/A.js → ./B.js", "three/addons/A.js → three/webgpu", "three/addons/A.js → three/addons/C.js",
    ]


def test_the_import_map_of_the_tool_text_is_the_one_the_check_knows() -> None:
    text = TOOL_TEXT.read_text(encoding="utf-8")
    for specifier, path in _checker().IMPORT_MAP.items():
        assert f'"{specifier}":"{{VENDOR_BASE}}/{path}"' in text, specifier
        assert (VENDOR_DIR / path).exists() if not specifier.endswith("/") else (VENDOR_DIR / path).is_dir()


def test_the_version_file_says_the_revision_that_is_there() -> None:
    version = (VENDOR_DIR / "three" / "VERSION").read_text(encoding="utf-8").strip()
    core = (VENDOR_DIR / "three" / "three.core.js").read_text(encoding="utf-8")
    assert f"const REVISION = '{version.split('.')[1]}';" in core


CLASSIC_THREE = "three" + ".min.js"


def test_the_classic_three_script_is_neither_there_nor_offered() -> None:
    assert not (VENDOR_DIR / CLASSIC_THREE).exists()
    offering = [
        str(path.relative_to(PROJECT_ROOT))
        for folder in ("aifred", "scripts", "docs/de", "docs/en", "frontend/src")
        for path in (PROJECT_ROOT / folder).rglob("*")
        if path.is_file() and "node_modules" not in path.parts and path.suffix in {".py", ".txt", ".md", ".sh", ".json", ".ts", ".vue"}
        and CLASSIC_THREE in path.read_text(encoding="utf-8", errors="ignore")
        and path.name != "test_vendor_modules.py"
    ]
    assert offering == []


@pytest.mark.parametrize("name", ["three-mesh-bvh", "three-bvh-csg"])
def test_a_bvh_library_comes_without_its_workers_and_without_webgpu(name: str) -> None:
    assert not (VENDOR_DIR / name / "workers").exists() and not (VENDOR_DIR / name / "webgpu").exists()
