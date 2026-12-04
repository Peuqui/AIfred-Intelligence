"""The document tools do their file and index work in a worker thread, not on the event loop: list_files asked
ChromaDB synchronously and stopped the loop for 2.4 s, every page and stream of the server with it (04.12.2026)."""

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import document_tools as document_tools_module
from aifred.lib import file_manager
from aifred.lib.document_tools import document_tools
from aifred.lib.file_manager import FileOpResult
from aifred.lib.function_calling import Tool
from aifred.lib.plugin_base import PluginContext


@pytest.fixture
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Tool]:
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "x.txt").write_text("hello", encoding="utf-8")
    monkeypatch.setattr(file_manager, "DOCUMENTS_DIR", folder)
    ctx = PluginContext(agent_id="aifred", lang="en", session_id="0123456789abcdef0123456789abcdef")
    return {tool.name: tool for tool in document_tools(ctx)}


def _run(tool: Tool, arguments: dict[str, Any]) -> threading.Thread:
    """Calls the tool on an event loop; returns the loop's thread."""
    async def call() -> threading.Thread:
        outcome = tool.executor(**arguments)
        if hasattr(outcome, "__aiter__"):
            async for _ in outcome:
                pass
        else:
            await outcome
        return threading.current_thread()

    return asyncio.run(call())


FILE_MANAGER_CALLS = [
    ("list_files", {"subfolder": ""}, "list_directory"),
    ("write_file", {"filename": "x.txt", "content": "a"}, "write_file"),
    ("patch_file", {"filename": "x.txt", "old_string": "hello", "new_string": "bye"}, "write_file"),
    ("create_folder", {"folder_name": "neu"}, "create_folder"),
    ("copy_file", {"path": "x.txt", "target_path": "y.txt"}, "copy_file"),
    ("list_indexed", {}, "list_indexed"),
    ("list_orphaned", {}, "list_orphaned"),
]


@pytest.mark.parametrize(("tool_name", "arguments", "function"), FILE_MANAGER_CALLS)
def test_the_file_manager_runs_off_the_event_loop(
    tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch, tool_name: str, arguments: dict[str, Any], function: str,
) -> None:
    threads: list[threading.Thread] = []

    def recorded(*_args: Any, **_kwargs: Any) -> FileOpResult:
        threads.append(threading.current_thread())
        return FileOpResult(False, "recorded")

    monkeypatch.setattr(file_manager, function, recorded)
    loop_thread = _run(tools[tool_name], arguments)
    assert threads and threads[0] is not loop_thread


@pytest.mark.parametrize(("tool_name", "arguments"), [
    ("read_file", {"filename": "x.txt"}),
    ("patch_file", {"filename": "x.txt", "old_string": "hello", "new_string": "bye"}),
    ("search_in_file", {"filename": "x.txt", "query": "hello"}),
])
def test_a_file_is_read_off_the_event_loop(
    tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch, tool_name: str, arguments: dict[str, Any],
) -> None:
    threads: list[threading.Thread] = []
    real_read_text = Path.read_text

    def recorded(self: Path, *args: Any, **kwargs: Any) -> str:
        threads.append(threading.current_thread())
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", recorded)
    monkeypatch.setattr(file_manager, "write_file", lambda *_a, **_k: FileOpResult(False, "not written"))
    loop_thread = _run(tools[tool_name], arguments)
    assert threads and all(thread is not loop_thread for thread in threads)


@pytest.mark.parametrize(("tool_name", "arguments"), [
    ("chromadb_stats", {}),
    ("chromadb_clear", {"collection_name": "c", "confirm": True}),
])
def test_chromadb_is_asked_off_the_event_loop(
    tools: dict[str, Tool], monkeypatch: pytest.MonkeyPatch, tool_name: str, arguments: dict[str, Any],
) -> None:
    threads: list[threading.Thread] = []

    def client() -> None:
        threads.append(threading.current_thread())
        raise ConnectionError("no ChromaDB in the test")

    monkeypatch.setattr(document_tools_module, "_chroma_client", client)
    loop_thread = _run(tools[tool_name], arguments)
    assert threads and threads[0] is not loop_thread
