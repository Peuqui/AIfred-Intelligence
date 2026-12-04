"""Blocking work of tools and of the turn path runs in worker threads, not on the event loop (04.12.2026: the watchdog
logged "Event loop does not answer" for lookups of the Bible, the session file, the documents folder, DNS ...).

Pattern: the blocking helper is replaced by a recorder of its thread; the test asserts it was not the loop's thread."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import document_changes, file_manager, session_storage
from aifred.lib.function_calling import Tool, ToolKit
from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_ADMIN

CTX = PluginContext(agent_id="aifred", lang="de", session_id="a" * 32, max_tier=TIER_ADMIN, source="browser", trust="owner")


def _recorder(threads: list[threading.Thread], result: Any) -> Any:
    def record(*_args: Any, **_kwargs: Any) -> Any:
        threads.append(threading.current_thread())
        return result

    return record


def _tool(plugin: Any, name: str) -> Tool:
    tool: Tool = next(tool for tool in plugin.get_tools(CTX) if tool.name == name)
    return tool


def _run_off_loop(threads: list[threading.Thread], call: Any) -> None:
    async def main() -> threading.Thread:
        await call()
        return threading.current_thread()

    loop_thread = asyncio.run(main())
    assert threads, "the blocking helper was never called"
    assert all(thread is not loop_thread for thread in threads)


def test_bible_lookup_runs_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools import bible

    threads: list[threading.Thread] = []
    monkeypatch.setattr(bible, "resolve", _recorder(threads, {"text": "x"}))
    tool = _tool(bible.plugin, "search_bible")
    _run_off_loop(threads, lambda: tool.executor(query="Joh 3,16"))


def test_judaica_lookup_runs_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools import judaica

    threads: list[threading.Thread] = []
    monkeypatch.setattr(judaica, "resolve", _recorder(threads, {"text": "x"}))
    tool = _tool(judaica.plugin, "search_judaica")
    _run_off_loop(threads, lambda: tool.executor(query="Berachot 2a"))


def test_unit_conversion_runs_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.plugins.tools.calculator import plugin
    from aifred.plugins.tools.calculator import units

    threads: list[threading.Thread] = []
    monkeypatch.setattr(units, "convert", _recorder(threads, 1.0))
    tool = _tool(plugin, "convert_units")
    _run_off_loop(threads, lambda: tool.executor(value=1, from_unit="m", to_unit="cm"))


def test_every_tool_call_snapshots_the_documents_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[threading.Thread] = []
    monkeypatch.setattr(document_changes, "snapshot", _recorder(threads, {}))

    async def noop() -> str:
        return "ok"

    kit = ToolKit([Tool(name="noop", description="d", parameters={"type": "object", "properties": {}}, executor=noop)])

    async def call() -> None:
        async for _ in kit.execute_streaming("noop", "{}"):
            pass

    _run_off_loop(threads, call)


def test_delete_file_and_folder_unlink_off_the_loop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(file_manager, "DOCUMENTS_DIR", tmp_path)
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "ordner").mkdir()
    (tmp_path / "ordner" / "b.txt").write_text("x")
    threads: list[threading.Thread] = []
    real_unlink, real_rmtree = Path.unlink, file_manager.shutil.rmtree

    def unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        threads.append(threading.current_thread())
        real_unlink(self, *args, **kwargs)

    def rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        threads.append(threading.current_thread())
        real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(file_manager.shutil, "rmtree", rmtree)

    async def call() -> None:
        assert (await file_manager.delete_file("", "a.txt", from_index=False)).success
        assert (await file_manager.delete_folder("", "ordner", recursive=True, from_index=False)).success

    _run_off_loop(threads, call)
    assert len(threads) == 2


def test_web_fetch_validates_the_url_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import security
    from aifred.plugins.tools import research

    threads: list[threading.Thread] = []

    def rejecting(url: str) -> str:
        threads.append(threading.current_thread())
        raise security.UnsafeURLError("test")

    monkeypatch.setattr(security, "validate_external_url", rejecting)
    tool = _tool(research.plugin, "web_fetch")

    async def call() -> None:
        async for _ in tool.executor(url="http://example.invalid/"):
            pass

    _run_off_loop(threads, call)


def test_session_loads_of_the_chat_api_run_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib.api import chat, sessions

    threads: list[threading.Thread] = []
    monkeypatch.setattr(sessions, "stored_session", _recorder(threads, {"data": {"chat_history": []}}))

    async def call() -> None:
        await chat.get_chat_status("a" * 32)

    _run_off_loop(threads, call)


def test_pending_message_checks_of_the_turn_run_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from aifred.lib import turn_service

    threads: list[threading.Thread] = []
    monkeypatch.setattr(session_storage, "peek_pending_message", _recorder(threads, None))
    source = turn_service._SessionInterjections(SimpleNamespace(session_id="s"), SimpleNamespace())  # type: ignore[arg-type]
    _run_off_loop(threads, source.waiting)


def test_opening_a_session_builds_its_answer_off_the_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A long chat (12 MB) turned into JSON by FastAPI held the loop for half a second (04.12.2026)."""
    import json

    from aifred.lib.api import sessions

    session_id = "b" * 32
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path)
    session_storage._session_meta_cache.clear()
    session_storage.create_empty_session(session_id, owner="mp")
    stored = session_storage.load_session(session_id)
    monkeypatch.setattr(sessions, "owned_session", lambda _request, _session_id: stored)
    threads: list[threading.Thread] = []
    real_dump = sessions.SessionDetail.model_dump_json

    def dump(self: Any, *args: Any, **kwargs: Any) -> str:
        threads.append(threading.current_thread())
        return real_dump(self, *args, **kwargs)

    monkeypatch.setattr(sessions.SessionDetail, "model_dump_json", dump)
    answers: list[Any] = []

    async def call() -> None:
        answers.append(await sessions.sessions_open(session_id, None))  # type: ignore[arg-type]

    _run_off_loop(threads, call)
    body = json.loads(answers[0].body)
    assert body["session_id"] == session_id and body["chat_history"] == []
    session_storage._session_meta_cache.clear()


def test_an_announcement_records_its_bubble_off_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from aifred.lib import message_processor, plugin_registry
    from aifred.lib.tts_voices import Sender

    threads: list[threading.Thread] = []
    monkeypatch.setattr(message_processor, "record_autonomous_turn",
                        _recorder(threads, SimpleNamespace(session_id="s", timestamp="t")))
    monkeypatch.setattr(plugin_registry, "require_channel_on", lambda _channel: None)

    async def unreached(*_args: Any, **_kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(message_processor, "announce_to_channel", unreached)

    async def call() -> None:
        await message_processor.announce_into_rooms("freeecho2", ["Küche"], "Hallo", Sender("Test", None), {})

    _run_off_loop(threads, call)
