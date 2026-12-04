"""Deleting a chat cancels its turn and moves the file to the trash; the cancelled turn then rescues its partial
answer. Until 04.12.2026 that rescue wrote into the gone chat and failed with "owner is required": a Horarium job
whose chat was deleted ended as an error instead of as cancelled."""

from pathlib import Path

import pytest

from aifred.lib import session_storage, turn_service

SESSION = "c" * 32


@pytest.fixture(autouse=True)
def sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path / "sessions")
    (tmp_path / "sessions").mkdir()
    session_storage._session_meta_cache.clear()
    session_storage.create_empty_session(SESSION, owner="ki")


def test_partial_answer_of_a_deleted_chat_is_dropped() -> None:
    session_storage.get_session_path(SESSION).unlink()

    turn_service._save_partial(SESSION, "aifred", "halbe Antwort", "de")

    assert not session_storage.get_session_path(SESSION).exists()


def test_partial_answer_of_a_living_chat_is_kept() -> None:
    turn_service._save_partial(SESSION, "aifred", "halbe Antwort", "de")

    chat = (session_storage.load_session(SESSION) or {})["data"]["chat_history"]
    assert "halbe Antwort" in chat[-1]["content"]


def test_debug_lines_of_a_deleted_chat_do_not_bring_it_back() -> None:
    """The cancelled turn's debug scope ends after the file went; its flush created the chat again, empty."""
    from aifred.lib import debug_bus

    session_storage.get_session_path(SESSION).unlink()

    debug_bus._flush_to_session(SESSION, ["⏹️ Turn cancelled"])

    assert not session_storage.get_session_path(SESSION).exists()
