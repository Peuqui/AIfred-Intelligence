"""The tools of the documents folder are core (lib/document_tools.py, Peuqui 01.12.2026: files are a basic function the
core needs in many places, a job's notes among them). With every tool plugin switched off they are there: in an agent's
toolkit, with their instructions in its system prompt and their status lines. Checked in a copy of the code tree with
every plugin's ``.disabled`` marker, in a fresh process (the registry is built once per process)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from code_tree import copy_code_tree, run_in_code_tree

CHECK = r"""
import asyncio, json, sys
layout = sys.argv[1]
sys.path.insert(0, layout)
import aifred
assert aifred.__file__.startswith(layout), aifred.__file__

from aifred.lib import plugin_registry, turn_service
from aifred.lib.agent_memory import prepare_agent_toolkit
from aifred.lib.prompt_loader import agent_system_prompt, conversation_situation

_memory, toolkit = asyncio.run(prepare_agent_toolkit("aifred", "Was steht in der Akte?", "de", memory_enabled=False,
                                                     session_id="a" * 32, source="scheduler", trust="owner"))
names = [tool.name for tool in toolkit.tools] if toolkit else []
prompt = agent_system_prompt("aifred", conversation_situation("de"), "de", answer_channel="browser", external=False,
                             tools=names, memory=False)
print(json.dumps({
    "plugins": [plugin.name for plugin in plugin_registry.discover_tools()],
    "tools": names,
    "instructions": "read_file" in prompt and "write_file" in prompt,
    "status": turn_service._tool_call_status("read_file", {"filename": "jobs/akte.md"}, "de"),
}))
"""


def test_with_every_tool_plugin_off_the_document_tools_are_there(tmp_path: Path) -> None:
    tools_folder = copy_code_tree(tmp_path)
    for folder in tools_folder.iterdir():
        if (folder / "__init__.py").exists() and not folder.name.startswith("_"):
            (folder / ".disabled").touch()
    seen = run_in_code_tree(tmp_path, CHECK)
    assert seen["plugins"] == []
    # aifred's list in the repository's agents.json grants these three; a job of the owner gets them
    assert {"read_file", "write_file", "search_documents"} <= set(seen["tools"])
    assert seen["instructions"] is True
    assert seen["status"] == "📄 jobs/akte.md"


class _Found:
    """A file_manager result (success with metadata)."""

    def __init__(self, **metadata: object) -> None:
        self.success, self.detail, self.metadata = True, "", metadata


@pytest.mark.parametrize(("corpora", "note"), [
    (["bibel", "judaica"], ", the bibel and judaica corpora are only searched with folder='bibel' or folder='judaica' — "),
    ([], " — "),
])
def test_a_search_without_hits_names_the_folders_the_plugins_report(
    monkeypatch: pytest.MonkeyPatch, corpora: list[str], note: str,
) -> None:
    """The folders left out of a search without a folder are the plugins' to report (separate_document_folders); the
    core's text names none of its own (before: "the Bible and Judaica corpora", in the plugin)."""
    from aifred.lib import document_store, file_manager
    from aifred.lib.document_tools import document_tools
    from aifred.lib.plugin_base import PluginContext

    async def no_hits(*_args: object, **_kwargs: object) -> _Found:
        return _Found(results=[], has_more=False)

    monkeypatch.setattr(file_manager, "search_index", no_hits)
    monkeypatch.setattr(file_manager, "list_indexed", lambda: _Found(documents=[{"folder": "x"}]))
    monkeypatch.setattr(document_store, "separate_document_folders", lambda: corpora)
    tool = next(tool for tool in document_tools(PluginContext(agent_id="a", lang="en", session_id="s"))
                if tool.name == "search_documents")
    message = json.loads(asyncio.run(tool.executor(query="q")))["message"]
    assert f"The index has 1 documents{note}try different keywords" in message
