"""write_file and patch_file take any text file, whatever its suffix: the content decides (Peuqui 04.12.2026). Before only
.txt/.md/.csv/.json/.xml/.html were allowed, and Codine rewrote a .py by a script in the sandbox. A file that is not text
(a GLB, an Office file) is neither patched nor overwritten: text written into it would destroy it."""

from pathlib import Path

import pytest

from aifred.lib import file_manager
from aifred.lib.document_tools import document_tools
from aifred.lib.function_calling import Tool
from aifred.lib.plugin_base import PluginContext
from document_tool_calls import tool_answer

BINARY = b"glTF\x02\x00\x00\x00\xff\xfe\x80\x81binary"


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    documents = tmp_path / "documents"
    documents.mkdir()
    monkeypatch.setattr(file_manager, "DOCUMENTS_DIR", documents)
    return documents


@pytest.fixture
def tools(folder: Path) -> dict[str, Tool]:
    ctx = PluginContext(agent_id="codine", lang="en", session_id="0123456789abcdef0123456789abcdef")
    return {tool.name: tool for tool in document_tools(ctx)}


@pytest.mark.parametrize("name", ["cad/common.py", "app.js", "site.css", "conf.yaml", "teil.step", "ohne_endung"])
def test_any_text_file_is_written_and_patched(folder: Path, tools: dict[str, Tool], name: str) -> None:
    assert "written" in tool_answer(tools["write_file"], filename=name, content="a = 1\nb = 2\n")
    assert tool_answer(tools["patch_file"], filename=name, old_string="b = 2", new_string="b = 3")["patched"] == name
    assert (folder / name).read_text(encoding="utf-8") == "a = 1\nb = 3\n"


def test_a_file_that_is_not_text_is_not_patched(folder: Path, tools: dict[str, Tool]) -> None:
    (folder / "teil.glb").write_bytes(BINARY)
    assert "not valid UTF-8" in tool_answer(tools["patch_file"], filename="teil.glb", old_string="glTF", new_string="x")["error"]
    assert (folder / "teil.glb").read_bytes() == BINARY


def test_a_file_that_is_not_text_is_not_overwritten(folder: Path, tools: dict[str, Tool]) -> None:
    (folder / "bericht.docx").write_bytes(BINARY)
    assert "not a text file" in tool_answer(tools["write_file"], filename="bericht.docx", content="nur Text")["error"]
    assert (folder / "bericht.docx").read_bytes() == BINARY
