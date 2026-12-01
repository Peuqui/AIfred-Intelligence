"""Tool instructions describe only the tools an agent was granted — Codine,
read-only over the Echo on 10.10.2026, was told about write_file and called it. The core's document tools
(lib/document_tools.py) and the plugins share the loader (prompt_loader.load_tool_instructions)."""
from __future__ import annotations

import pytest

from aifred.lib.document_tools import INSTRUCTIONS_AREA, document_tool_instructions
from aifred.lib.prompt_loader import PROMPTS_DIR

READ_ONLY = {"list_files", "read_file", "search_in_file", "search_documents", "list_indexed", "list_orphaned", "chromadb_stats"}
WRITING = ("write_file", "patch_file", "create_folder", "copy_file", "move_file", "rename", "delete_file",
           "delete_folder", "index_document", "chromadb_clear")
EVERY_TOOL = READ_ONLY | set(WRITING)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_a_read_only_agent_is_not_told_about_writing_tools(lang: str) -> None:
    text = document_tool_instructions(lang, READ_ONLY)
    assert "list_files" in text and "search_documents" in text
    assert [tool for tool in WRITING if tool in text] == []


@pytest.mark.parametrize("lang", ["de", "en"])
def test_a_full_toolkit_gets_every_document_tool(lang: str) -> None:
    text = document_tool_instructions(lang, EVERY_TOOL)
    assert all(tool in text for tool in WRITING)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_a_workflow_of_several_tools_comes_after_the_single_tools(lang: str) -> None:
    """write_file+index_document asks whether to index after writing: it belongs after the list of tools, not
    between them (the "+" sorted before the ".", so it stood before write_file)."""
    folder = PROMPTS_DIR / lang / INSTRUCTIONS_AREA
    single = (folder / "write_file.txt").read_text(encoding="utf-8").strip()
    workflow = (folder / "write_file+index_document.txt").read_text(encoding="utf-8").strip()
    text = document_tool_instructions(lang, EVERY_TOOL)
    assert text.index(single) < text.index(workflow)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_intro_comes_with_one_document_tool_and_not_without(lang: str) -> None:
    intro = (PROMPTS_DIR / lang / INSTRUCTIONS_AREA / "_intro.txt").read_text(encoding="utf-8").strip()
    assert document_tool_instructions(lang, {"read_file"}).startswith(intro)
    assert document_tool_instructions(lang, {"web_search"}) == ""
    assert document_tool_instructions(lang, set()) == ""


def test_the_sandbox_names_only_importable_libraries() -> None:
    import importlib.util
    import json
    from pathlib import Path

    from aifred.plugins.tools import sandbox

    names = sandbox._available_libraries()
    candidates = json.loads((Path(sandbox.__file__).parent / "prompts" / "tools" / "sandbox_libraries.json").read_text())
    for module, purpose in candidates.items():
        assert (purpose in names) == (importlib.util.find_spec(module) is not None), module
    descriptions = [tool.description for tool in sandbox.get_sandbox_tools() if tool.name.startswith("execute_code")]
    assert descriptions and all("{AVAILABLE_LIBRARIES}" not in d and names in d for d in descriptions)
