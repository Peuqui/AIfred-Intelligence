"""The entry of a chat (set_entry_file): the file the result bar opens first. One per chat, a file of the documents, not
necessarily written in the turn; a vanished file is no entry; move and rename carry it along; the clients hear about a
change through the session_entry event, and the running bubble's list is not touched.

Before, there was no entry: the tool, the field ``entry`` of the session, the event and its announcement did not exist,
so each test here failed on the old code.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from aifred.lib import core_tool_groups, document_changes, document_store, session_events, session_storage, turn_files
from aifred.lib import document_tools, file_manager as fm
from aifred.lib.function_calling import Tool
from aifred.lib.plugin_base import PluginContext
from document_tool_calls import tool_answer


@pytest.fixture
def chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A chat in a temp session folder and an empty documents folder, the index switched off."""
    documents = tmp_path / "documents"
    documents.mkdir()
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path / "sessions")
    (tmp_path / "sessions").mkdir()
    for module in (fm, document_changes, document_tools):
        monkeypatch.setattr(module, "DOCUMENTS_DIR", documents)
    monkeypatch.setattr(document_store, "get_document_store", lambda: None)
    session_id = uuid.uuid4().hex
    session_storage.create_empty_session(session_id, owner="owner")
    return session_id


def _tool(session_id: str, name: str) -> Tool:
    ctx = PluginContext(agent_id="aifred", lang="de", session_id=session_id, source="browser", trust="external")
    return next(tool for tool in document_tools.document_tools(ctx) if tool.name == name)


def _write(relative: str, text: str = "x") -> None:
    path = document_changes.DOCUMENTS_DIR / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_the_tool_sets_the_entry_of_the_chat(chat: str) -> None:
    _write("projekt/viewer.html")
    answer = tool_answer(_tool(chat, "set_entry_file"), path="projekt/viewer.html")
    assert answer == {"entry": "projekt/viewer.html"}
    assert session_storage.get_session_entry(chat) == "projekt/viewer.html"


def test_a_missing_file_is_refused_and_no_entry_is_set(chat: str) -> None:
    answer = tool_answer(_tool(chat, "set_entry_file"), path="fehlt.html")
    assert answer == {"error": "File not found: fehlt.html"}
    assert session_storage.get_session_entry(chat) is None


@pytest.mark.parametrize("path", ["../geheim.txt", "/etc/passwd"])
def test_a_path_outside_the_documents_is_refused(chat: str, path: str) -> None:
    _write("../geheim.txt")
    answer = tool_answer(_tool(chat, "set_entry_file"), path=path)
    assert "error" in answer
    assert session_storage.get_session_entry(chat) is None


def test_a_second_entry_replaces_the_first(chat: str) -> None:
    _write("eins.html")
    _write("zwei.py")
    tool = _tool(chat, "set_entry_file")
    tool_answer(tool, path="eins.html")
    tool_answer(tool, path="zwei.py")
    assert session_storage.get_session_entry(chat) == "zwei.py"


def test_the_entry_is_listed_without_any_turn_having_written_it(chat: str) -> None:
    _write("alt.txt")
    _write("viewer.html")
    tool_answer(_tool(chat, "set_entry_file"), path="viewer.html")
    files = turn_files.session_files([], chat, session_storage.get_session_entry(chat))
    assert [file.path for file in files] == ["viewer.html"]


def test_a_vanished_entry_is_no_entry(chat: str) -> None:
    _write("viewer.html")
    tool_answer(_tool(chat, "set_entry_file"), path="viewer.html")
    (document_changes.DOCUMENTS_DIR / "viewer.html").unlink()
    assert turn_files.session_files([], chat, session_storage.get_session_entry(chat)) == []
    assert turn_files.live_entry(session_storage.get_session_entry(chat)) is None


def test_the_entry_joins_the_files_of_the_bubbles_once(chat: str) -> None:
    _write("a.txt")
    _write("b.html")
    history = [{"files": [{"path": "a.txt"}, {"path": "b.html"}]}]
    tool_answer(_tool(chat, "set_entry_file"), path="b.html")
    files = turn_files.session_files(history, chat, session_storage.get_session_entry(chat))
    assert sorted(file.path for file in files) == ["a.txt", "b.html"]


def test_moving_the_entry_file_moves_the_entry(chat: str) -> None:
    _write("notiz.html")
    _write("ordner/platzhalter.txt")
    tool_answer(_tool(chat, "set_entry_file"), path="notiz.html")
    answer = tool_answer(_tool(chat, "move_file"), path="notiz.html", target_path="ordner")
    assert answer["to"] == "ordner/notiz.html"
    assert session_storage.get_session_entry(chat) == "ordner/notiz.html"


def test_renaming_a_folder_moves_the_entry_inside_it(chat: str) -> None:
    _write("projekt/viewer.html")
    tool_answer(_tool(chat, "set_entry_file"), path="projekt/viewer.html")
    tool_answer(_tool(chat, "rename"), path="projekt", new_name="werk")
    assert session_storage.get_session_entry(chat) == "werk/viewer.html"


def test_a_file_that_is_not_the_entry_leaves_it_alone(chat: str) -> None:
    _write("viewer.html")
    _write("andere.txt")
    tool_answer(_tool(chat, "set_entry_file"), path="viewer.html")
    tool_answer(_tool(chat, "rename"), path="andere.txt", new_name="neu.txt")
    assert session_storage.get_session_entry(chat) == "viewer.html"


def test_the_clients_hear_the_new_entry_with_its_file_and_only_the_newest(chat: str) -> None:
    _write("eins.html")
    _write("zwei.html")
    tool = _tool(chat, "set_entry_file")
    tool_answer(tool, path="eins.html")
    tool_answer(tool, path="zwei.html")
    events = [event for event in session_events.replay_after(chat, 0) if event.kind == turn_files.ENTRY_EVENT_KIND]
    assert len(events) == 1
    assert events[0].data["entry"] == "zwei.html"
    assert events[0].data["file"]["path"] == "zwei.html"


def test_the_announcement_of_a_vanished_entry_carries_no_entry(chat: str) -> None:
    turn_files.announce_entry(chat, "weg.html")
    (event,) = [event for event in session_events.replay_after(chat, 0) if event.kind == turn_files.ENTRY_EVENT_KIND]
    assert event.data == {"entry": None, "file": None}


def test_the_announcement_leaves_the_running_bubble_as_it_is(chat: str) -> None:
    _write("viewer.html")
    turn_files.publish(chat, [turn_files.turn_file("bericht.txt", 1.0)], [])
    tool_answer(_tool(chat, "set_entry_file"), path="viewer.html")
    assert [file.path for file in turn_files.files_of(chat)] == ["bericht.txt"]
    turn_files.forget(chat)


def test_the_group_scriptorium_offers_the_tool() -> None:
    ctx = PluginContext(agent_id="aifred", lang="de", session_id="s", source="browser", trust="external")
    assert "set_entry_file" in {tool.name for tool in core_tool_groups.DOCUMENTS.tools(ctx)}
