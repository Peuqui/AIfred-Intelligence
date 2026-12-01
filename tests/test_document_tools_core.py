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
    "horarium_instructions": "horarium_create" in prompt and "horarium_list" in prompt,
    "horarium_status": turn_service._tool_call_status("horarium_delete", {"job_id": 3}, "en"),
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
    # The Horarium's chat tools are core too (Paket 7): aifred's list grants all four.
    assert {"horarium_create", "horarium_list", "horarium_update", "horarium_delete"} <= set(seen["tools"])
    assert seen["horarium_instructions"] is True
    assert seen["horarium_status"] == "Deleting job 3"


class _Found:
    """A file_manager result (success with metadata)."""

    def __init__(self, **metadata: object) -> None:
        self.success, self.detail, self.metadata = True, "", metadata


ONE = "The folder 'bibel' (Biblia) is a corpus of its own, searched only when named."
TWO = "The folders 'bibel' (Biblia) and 'judaica' (Judaica) are corpora of their own, searched only when named."
THREE = ("The folders 'a' (A), 'b' (B) and 'c' (C) are corpora of their own, searched only when named.")


@pytest.mark.parametrize(("owners", "sentence"), [
    ([("bibel", "Biblia")], ONE),
    ([("bibel", "Biblia"), ("judaica", "Judaica")], TWO),
    ([("a", "A"), ("b", "B"), ("c", "C")], THREE),
    ([], ""),
])
def test_one_sentence_names_the_folders_the_plugins_report_wherever_the_model_reads_of_them(
    monkeypatch: pytest.MonkeyPatch, owners: list[tuple[str, str]], sentence: str,
) -> None:
    """The folders a search without a folder leaves out are the plugins' to report (separate_document_folders, with the
    reporting plugin's display name); one helper says it in search_documents' description, in its folder parameter and
    in its answer without hits. Before, all three named the Bible and Judaica corpora themselves (and Nextcloud), in the
    core. No plugin reporting one: the sentence is gone, no placeholder is left."""
    from aifred.lib import document_store, file_manager
    from aifred.lib.document_tools import document_tools, separate_corpora_note
    from aifred.lib.plugin_base import PluginContext

    async def no_hits(*_args: object, **_kwargs: object) -> _Found:
        return _Found(results=[], has_more=False)

    monkeypatch.setattr(file_manager, "search_index", no_hits)
    monkeypatch.setattr(file_manager, "list_indexed", lambda: _Found(documents=[{"folder": "x"}]))
    monkeypatch.setattr(document_store, "separate_document_folder_owners", lambda: owners)
    assert separate_corpora_note() == sentence
    tool = next(tool for tool in document_tools(PluginContext(agent_id="a", lang="en", session_id="s"))
                if tool.name == "search_documents")
    after = f" {sentence}" if sentence else ""
    folder = tool.parameters["properties"]["folder"]["description"]
    assert f"Omitting folder searches all documents.{after} A filename like" in tool.description
    assert folder.endswith(f"Omit to search all documents.{after}")
    message = json.loads(asyncio.run(tool.executor(query="q")))["message"]
    assert f"The index has 1 documents.{after} Try different keywords" in message
    for text in (tool.description, folder, message):
        assert "{" not in text and "Bible" not in text and "nextcloud" not in text.lower()


def test_the_real_plugins_report_their_corpora_by_name() -> None:
    from aifred.lib.document_tools import separate_corpora_note

    assert separate_corpora_note() == TWO
