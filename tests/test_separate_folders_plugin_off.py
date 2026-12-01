"""A plugin switched off still keeps its corpus out of the general document search (``separate_document_folders`` is
asked on or off, Paket 6a: as before, when the core named the folders itself); a plugin that is missing claims nothing.
In a copy of the code tree, once with the Bible plugin's ``.disabled`` marker and once without its folder, so the
check does not depend on the switches of the machine the tests run on."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from code_tree import copy_code_tree, run_in_code_tree

# Runs in the layout: prints what it saw as one JSON line.
CHECK = r"""
import json, sys
layout = sys.argv[1]
sys.path.insert(0, layout)
import aifred
assert aifred.__file__.startswith(layout), aifred.__file__

from aifred.lib import plugin_registry
from aifred.lib.document_store import separate_document_folders

print(json.dumps({"on": plugin_registry.is_plugin_enabled("bible"), "folders": separate_document_folders()}))
"""


@pytest.fixture
def bible_folder(tmp_path: Path) -> Path:
    return copy_code_tree(tmp_path) / "bible"


def test_the_bible_plugin_switched_off_keeps_its_corpus_out(bible_folder: Path, tmp_path: Path) -> None:
    (bible_folder / ".disabled").touch()
    seen = run_in_code_tree(tmp_path, CHECK)
    assert seen["on"] is False
    assert "bibel" in seen["folders"]


def test_without_the_bible_plugin_its_folder_is_searched_like_any_other(bible_folder: Path, tmp_path: Path) -> None:
    shutil.rmtree(bible_folder)
    seen = run_in_code_tree(tmp_path, CHECK)
    assert "bibel" not in seen["folders"] and "judaica" in seen["folders"]
