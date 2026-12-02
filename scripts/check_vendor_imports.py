#!/usr/bin/env python3
"""Checks that every ES module under assets/vendor can resolve all of its imports.

A module that imports a file which is not there fails silently in the browser (the page just stays blank), so
scripts/fetch_vendor_libs.sh runs this after every download and tests/test_vendor_modules.py runs it on the folder.

IMPORT_MAP is the one import map of the local modules (paths relative to the vendor folder); the tool texts of the
sandbox plugin offer pages exactly this map, a test compares them.

Usage: check_vendor_imports.py <vendor folder>   (exit status 1 and the unresolved imports on stderr if any fail)
"""

from __future__ import annotations

import posixpath
import re
import sys
from pathlib import Path

IMPORT_MAP = {
    "three": "three/three.module.js",
    "three/addons/": "three/addons/",
    "three-mesh-bvh": "three-mesh-bvh/index.js",
    "three-bvh-csg": "three-bvh-csg/index.js",
    "rapier": "rapier/rapier.module.js",
}
# The folders that hold modules (the classic libraries chart, d3 and plotly are plain scripts, not modules).
MODULE_FOLDERS = ("three", "three-mesh-bvh", "three-bvh-csg", "rapier")

# import … from "x", export … from "x", import "x" and import("x"); whole-line comments are dropped first.
_COMMENT_LINE = re.compile(r"^\s*(?://|/\*|\*).*$", re.MULTILINE)
_SPECIFIER = re.compile(
    r"""(?:\b(?:import|export)\b[^'";]*?\bfrom\s*|^\s*import\s*|\bimport\(\s*)(['"])([^'"\n]+)\1""",
    re.MULTILINE,
)


def _target(specifier: str, importer: str, vendor: Path) -> Path | None:
    """The file a specifier names; None for a bare name that is not in the import map."""
    if specifier.startswith(("./", "../")):
        return vendor / posixpath.normpath(posixpath.join(posixpath.dirname(importer), specifier))
    if specifier in IMPORT_MAP:
        return vendor / IMPORT_MAP[specifier]
    for key, value in IMPORT_MAP.items():
        if key.endswith("/") and specifier.startswith(key):
            return vendor / (value + specifier[len(key):])
    return None


def unresolved_imports(vendor: Path) -> list[str]:
    """``module → specifier`` for every import of a module below ``vendor`` that leads to no file."""
    problems = []
    for folder in MODULE_FOLDERS:
        for module in sorted((vendor / folder).rglob("*.js")):
            importer = module.relative_to(vendor).as_posix()
            code = _COMMENT_LINE.sub("", module.read_text(encoding="utf-8"))
            for match in _SPECIFIER.finditer(code):
                target = _target(match.group(2), importer, vendor)
                if target is None or not target.resolve().is_file():
                    problems.append(f"{importer} → {match.group(2)}")
    return problems


def main() -> int:
    problems = unresolved_imports(Path(sys.argv[1]))
    if problems:
        print("  ❌ Nicht auflösbare Imports:\n    " + "\n    ".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
