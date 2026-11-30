"""Tests for the session RMW lock (M4) — concurrent writers on one session file.

Session files are written from multiple threads (the server's main loop, message-hub
worker thread, debug bus). Every read-modify-write must hold
``session_storage.session_rmw_lock`` for the whole load→mutate→save sequence,
otherwise the later writer overwrites the earlier one (lost update).

These tests hammer the REAL call sites (save_inbound_to_session, turn_service._append,
debug_bus._flush_to_session) from parallel threads — without the lock they
lose entries and fail.
"""

import threading
from datetime import datetime, UTC

import pytest

from aifred.lib import session_storage
from aifred.lib.envelope import InboundMessage


@pytest.fixture
def session_dir(tmp_path, monkeypatch):
    """Redirect SESSION_DIR to a temp dir so tests never touch real sessions."""
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path)
    return tmp_path


def _make_message(text: str) -> InboundMessage:
    return InboundMessage(
        channel="telegram",
        channel_id="thread-1",
        sender="tester",
        text=text,
        timestamp=datetime.now(UTC),
    )


def _run_threads(workers: list) -> None:
    threads = [threading.Thread(target=w) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for t in threads:
        assert not t.is_alive()


class TestConcurrentSessionWrites:
    N_THREADS = 4
    N_ITER = 25

    def test_concurrent_user_appends_no_lost_update(self, session_dir):
        """N threads append user messages in parallel — nothing may get lost."""
        from aifred.lib.message_processor import save_inbound_to_session

        sid = "a" * 32
        session_storage.create_empty_session(sid, owner="mp")

        def worker(worker_id: int):
            for i in range(self.N_ITER):
                save_inbound_to_session(sid, _make_message(f"w{worker_id}-{i}"), from_user=True, voice=None)

        _run_threads([lambda w=w: worker(w) for w in range(self.N_THREADS)])

        session = session_storage.load_session(sid)
        assert session is not None
        expected = self.N_THREADS * self.N_ITER
        assert len(session["data"]["chat_history"]) == expected
        # save_inbound_to_session writes the CHAT history only (a routed voice turn
        # writes its wrapped llm_history entry itself).
        assert "llm_history" not in session["data"]

    def test_chat_and_debug_writers_do_not_clobber_each_other(self, session_dir):
        """A turn's appends and debug-bus flushes hit the same file:
        both fields must survive intact (the debug flush re-writes
        chat_history from its own load, and vice versa)."""
        from aifred.lib.debug_bus import _flush_to_session
        from aifred.lib.turn_service import _append

        sid = "b" * 32
        session_storage.create_empty_session(sid, owner="mp")

        def chat_worker(worker_id: int):
            for i in range(self.N_ITER):
                _append(
                    sid,
                    chat=[{"role": "assistant", "content": f"response w{worker_id}-{i}"}],
                    llm=[
                        {"role": "user", "content": f"<external_message>q w{worker_id}-{i}</external_message>"},
                        {"role": "assistant", "content": f"response w{worker_id}-{i}"},
                    ],
                )

        def debug_worker(worker_id: int):
            for i in range(self.N_ITER):
                _flush_to_session(sid, [f"debug w{worker_id}-{i}"])

        _run_threads(
            [lambda w=w: chat_worker(w) for w in range(2)]
            + [lambda w=w: debug_worker(w) for w in range(2)]
        )

        session = session_storage.load_session(sid)
        assert session is not None
        assert len(session["data"]["chat_history"]) == 2 * self.N_ITER
        assert len(session["data"]["debug_messages"]) == 2 * self.N_ITER
        # user + assistant pair per _append call
        assert len(session["data"]["llm_history"]) == 2 * 2 * self.N_ITER

    def test_rmw_lock_is_reentrant(self, session_dir):
        """The multi-step writers hold the lock and nest into the locked
        session_storage helpers — a non-reentrant lock would deadlock here."""
        sid = "c" * 32
        with session_storage.session_rmw_lock:
            assert session_storage.create_empty_session(sid, owner="mp") is True
            assert session_storage.update_session_title(sid, "titel") is True
        assert session_storage.get_session_title(sid) == "titel"
