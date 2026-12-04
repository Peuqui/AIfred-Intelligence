"""The event stream per session (lib/session_events.py) and the browser bus on top of it.

Before the hub, the browser bus held one queue per session: a second tab took the stream from the
first, and a full queue dropped events silently.
"""

import asyncio
import threading
from collections.abc import Iterator

import pytest

from aifred.lib import browser_push, session_events, turn_service

SESSION = "test-session-events"


@pytest.fixture(autouse=True)
def _fresh_channel() -> Iterator[None]:
    session_events._channels.pop(SESSION, None)
    yield
    session_events._channels.pop(SESSION, None)
    session_events._home_loop = None


def test_every_subscriber_gets_every_event() -> None:
    async def scenario() -> tuple[list[int], list[int]]:
        async with session_events.subscribe(SESSION) as (_, first), session_events.subscribe(SESSION) as (_, second):
            for n in range(3):
                session_events.publish(SESSION, "token", {"n": n})
            return [first.get_nowait().data["n"] for _ in range(3)], [second.get_nowait().data["n"] for _ in range(3)]

    assert asyncio.run(scenario()) == ([0, 1, 2], [0, 1, 2])


def test_a_late_subscriber_gets_the_missed_events_once() -> None:
    session_events.publish(SESSION, "a", {})
    (first,) = session_events.replay_after(SESSION, 0)
    session_events.publish(SESSION, "b", {})

    async def scenario() -> tuple[list[str], int]:
        async with session_events.subscribe(SESSION, after_id=first.id) as (missed, queue):
            return [event.kind for event in missed], queue.qsize()

    assert asyncio.run(scenario()) == (["b"], 0)


def test_ids_keep_rising_across_a_clear() -> None:
    session_events.publish(SESSION, "a", {})
    (before,) = session_events.replay_after(SESSION, 0)
    session_events.clear_replay(SESSION)
    session_events.publish(SESSION, "b", {})
    (after,) = session_events.replay_after(SESSION, 0)
    assert (after.kind, after.id > before.id) == ("b", True)


def test_a_client_behind_a_cleared_replay_may_have_missed_events() -> None:
    """08.11.2026: a tablet that slept through a turn reconnected behind the emptied replay and showed a chat with
    gaps until it was reloaded. The stream then begins with resync."""
    session_events.publish(SESSION, "message_added", {})
    seen = session_events.last_event_id(SESSION)
    session_events.publish(SESSION, "message_added", {})
    assert not session_events.missed_beyond_replay(SESSION, seen)      # the replay still holds what came after
    session_events.clear_replay(SESSION)                                # a new turn
    session_events.publish(SESSION, "turn_started", {})
    assert session_events.missed_beyond_replay(SESSION, seen)
    assert not session_events.missed_beyond_replay(SESSION, session_events.last_event_id(SESSION))


def test_a_client_from_before_a_server_start_may_have_missed_events() -> None:
    """After a start the ids begin again at 1: a client's last id lies beyond the newest."""
    session_events.publish(SESSION, "token", {})
    assert session_events.missed_beyond_replay(SESSION, 523)
    assert not session_events.missed_beyond_replay(SESSION, 0)     # the first connection of a fresh page


def test_clear_keeps_the_kinds_asked_for() -> None:
    session_events.publish(SESSION, "token", {})
    session_events.publish(SESSION, "status", {})
    session_events.clear_replay(SESSION, keep=frozenset({"status"}))
    assert [event.kind for event in session_events.replay_after(SESSION, 0)] == ["status"]


def test_an_event_replaces_earlier_ones_of_the_given_kinds() -> None:
    session_events.publish(SESSION, "tts", {"url": "1"})
    session_events.publish(SESSION, "title", {})
    session_events.publish(SESSION, "bubble_audio", {}, replaces=frozenset({"tts"}))
    assert [event.kind for event in session_events.replay_after(SESSION, 0)] == ["title", "bubble_audio"]


def test_sessions_with_subscribers_lists_only_listened_sessions() -> None:
    async def scenario() -> tuple[bool, bool]:
        async with session_events.subscribe(SESSION):
            listening = SESSION in session_events.sessions_with_subscribers()
        return listening, SESSION in session_events.sessions_with_subscribers()

    assert asyncio.run(scenario()) == (True, False)


def test_each_kind_carries_its_own_fields() -> None:
    # lib/speech.ts reads them as they are, nothing is packed into a text field.
    browser_push.browser_push(SESSION, "tts", url="http://x/1.wav")
    browser_push.browser_push(SESSION, "tts_pause", ms=500)
    browser_push.browser_push(SESSION, "tts_speak", utterance={"text": "Hallo.", "language": "de"})
    browser_push.browser_push(SESSION, "stop")
    assert [(event.kind, event.data) for event in session_events.replay_after(SESSION, 0)] == [
        ("tts", {"url": "http://x/1.wav"}),
        ("tts_pause", {"ms": 500}),
        ("tts_speak", {"utterance": {"text": "Hallo.", "language": "de"}}),
        ("stop", {}),
    ]


def test_a_publish_from_another_thread_is_handed_to_the_home_loop() -> None:
    """Channels and the scheduler run in the hub thread with a loop of their own."""

    async def scenario() -> tuple[str, int, bool]:
        session_events.bind_home_loop(asyncio.get_running_loop())
        async with session_events.subscribe(SESSION) as (_, queue):
            seen_from: list[bool] = []

            def from_hub_thread() -> None:
                session_events.publish(SESSION, "token", {"text": "x"})
                seen_from.append(queue.qsize() == 0)   # not touched from this thread

            worker = threading.Thread(target=from_hub_thread)
            worker.start()
            worker.join()
            event = await asyncio.wait_for(queue.get(), timeout=2)
            return event.kind, len(session_events.replay_after(SESSION, 0)), seen_from[0]

    assert asyncio.run(scenario()) == ("token", 1, True)


def _kinds_and_texts(events: list[session_events.SessionEvent]) -> list[tuple[str, str]]:
    return [(event.kind, str(event.data.get("text", event.data.get("agent", event.data.get("phase", ""))))) for event in events]


def test_a_page_opened_in_the_middle_of_a_turn_gets_the_answer_so_far_in_one_piece() -> None:
    session_events.publish(SESSION, "turn_started", {"user_entry": {}})
    session_events.publish(SESSION, "agent_started", {"agent": "codine"})
    for piece in ("Ein ", "brauner ", "Hund"):
        session_events.publish(SESSION, "token", {"text": piece})
    session_events.publish(SESSION, "tool_status", {"text": "Suche"}, replaces=frozenset({"tool_status"}))
    session_events.publish(SESSION, "debug", {"line": "x"})
    assert _kinds_and_texts(turn_service.running_turn_events(SESSION)) == [
        ("agent_started", "codine"), ("token", "Ein brauner Hund"), ("tool_status", "Suche"),
    ]


def test_runs_of_tokens_keep_their_order_and_the_id_of_their_last_piece() -> None:
    session_events.publish(SESSION, "turn_started", {"user_entry": {}})
    session_events.publish(SESSION, "agent_started", {"agent": "codine"})
    session_events.publish(SESSION, "token", {"text": "Ich "})
    session_events.publish(SESSION, "token", {"text": "suche."})
    session_events.publish(SESSION, "tool_status", {"text": "Suche"}, replaces=frozenset({"tool_status"}))
    session_events.publish(SESSION, "token", {"text": "Gefunden."})
    tokens = [event.id for event in session_events.replay_after(SESSION, 0) if event.kind == "token"]
    last_of_first, last_of_second = tokens[1], tokens[2]
    live = turn_service.running_turn_events(SESSION)
    assert _kinds_and_texts(live) == [
        ("agent_started", "codine"), ("token", "Ich suche."), ("tool_status", "Suche"), ("token", "Gefunden."),
    ]
    assert [event.id for event in live if event.kind == "token"] == [last_of_first, last_of_second]


def test_a_long_answer_is_joined_in_linear_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Adding piece by piece copied the text for every token: a page opening in an hours-long run stopped the event
    loop for up to 4.5 s (04.12.2026). 100,000 pieces take seconds that way, a few milliseconds joined once."""
    import time

    events = [session_events.SessionEvent(1, "turn_started", {}), session_events.SessionEvent(2, "agent_started", {"agent": "codine"})]
    events += [session_events.SessionEvent(3 + n, "token", {"text": "0123456789"}) for n in range(100_000)]
    monkeypatch.setattr(session_events, "replay_after", lambda session_id, after: events)
    started = time.perf_counter()
    live = turn_service.running_turn_events(SESSION)
    assert time.perf_counter() - started < 0.5
    assert len(live[-1].data["text"]) == 1_000_000


def test_only_the_answer_of_the_agent_that_speaks_now_is_replayed() -> None:
    """The history holds the finished replies of the earlier agents of a debate."""
    session_events.publish(SESSION, "turn_started", {"user_entry": {}})
    session_events.publish(SESSION, "agent_started", {"agent": "sokrates"})
    session_events.publish(SESSION, "token", {"text": "erste Antwort"})
    session_events.publish(SESSION, "message_added", {"entry": {}})
    session_events.publish(SESSION, "agent_started", {"agent": "salomo"})
    session_events.publish(SESSION, "token", {"text": "zweite"})
    assert _kinds_and_texts(turn_service.running_turn_events(SESSION)) == [("agent_started", "salomo"), ("token", "zweite")]


def test_the_phase_of_a_turn_without_text_yet_is_replayed() -> None:
    session_events.publish(SESSION, "turn_started", {"user_entry": {}})
    session_events.publish(SESSION, "turn_phase", {"phase": "images"}, replaces=frozenset({"turn_phase"}))
    assert _kinds_and_texts(turn_service.running_turn_events(SESSION)) == [("turn_phase", "images")]


def test_a_finished_answer_is_not_replayed() -> None:
    session_events.publish(SESSION, "turn_started", {"user_entry": {}})
    session_events.publish(SESSION, "agent_started", {"agent": "codine"})
    session_events.publish(SESSION, "token", {"text": "fertig"})
    session_events.publish(SESSION, "message_added", {"entry": {}})
    assert turn_service.running_turn_events(SESSION) == []


def test_a_bubble_from_outside_the_turn_keeps_the_answer_so_far_replayed() -> None:
    """An alert or a job's part (message_added with ends_turn False) does not save the running answer to the history."""
    session_events.publish(SESSION, "turn_started", {"user_entry": {}})
    session_events.publish(SESSION, "agent_started", {"agent": "codine"})
    session_events.publish(SESSION, "token", {"text": "Ein "})
    session_events.publish(SESSION, "message_added", {"entry": {}, "ends_turn": False})
    session_events.publish(SESSION, "token", {"text": "Hund"})
    assert _kinds_and_texts(turn_service.running_turn_events(SESSION)) == [("agent_started", "codine"), ("token", "Ein Hund")]
