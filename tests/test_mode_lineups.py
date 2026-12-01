"""The line-up of every discussion mode (lib/mode_lineups.py): each mode remembers who sits where, the last choice
wins (in the session and globally), a session entering a mode takes the global line-up, and there are no defaults."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import session_storage
from aifred.lib.mode_lineups import apply_config_changes, current_author, public_config
from aifred.lib.settings import persisted_settings
from aifred.lib.user_error import Invalid

FIRST = "a" * 32
SECOND = "b" * 32
THIRD = "c" * 32


@pytest.fixture
def sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path)
    session_storage._session_meta_cache.clear()
    for session in (FIRST, SECOND, THIRD):
        session_storage.create_empty_session(session, owner="ki")
    yield
    session_storage._session_meta_cache.clear()


def _public(session: str) -> dict[str, Any]:
    return public_config(session_storage.get_session_config(session))


def test_a_new_session_has_no_line_up_at_all(sessions: None) -> None:
    assert persisted_settings()["last_lineups"] == {} and "debate_seats" not in persisted_settings()
    assert _public(FIRST) == {
        "active_agent": "aifred", "multi_agent_mode": "standard", "symposion_agents": [], "incognito": False,
        "interjections": True, "debate_seats": {},
    }
    apply_config_changes(FIRST, {"multi_agent_mode": "recensio"})
    shown = _public(FIRST)
    assert (shown["active_agent"], shown["debate_seats"]) == (None, {})           # nobody: nothing is made up
    apply_config_changes(FIRST, {"multi_agent_mode": "symposion"})
    assert _public(FIRST)["symposion_agents"] == [] and _public(FIRST)["active_agent"] is None


def test_the_critic_of_one_mode_does_not_change_the_critic_of_another(sessions: None) -> None:
    apply_config_changes(FIRST, {"multi_agent_mode": "critical_review", "active_agent": "aifred", "debate_seats": {"critic": "sokrates"}})
    apply_config_changes(FIRST, {"multi_agent_mode": "recensio", "active_agent": "salomo", "debate_seats": {"critic": "salomo"}})
    recensio = _public(FIRST)
    assert (recensio["active_agent"], recensio["debate_seats"]) == ("salomo", {"critic": "salomo"})
    apply_config_changes(FIRST, {"multi_agent_mode": "critical_review"})
    review = _public(FIRST)
    assert (review["active_agent"], review["debate_seats"]) == ("aifred", {"critic": "sokrates"})
    apply_config_changes(FIRST, {"multi_agent_mode": "tribunal"})
    assert _public(FIRST)["debate_seats"] == {}                                    # never chosen there: empty


def test_an_update_applies_to_the_mode_it_switches_to(sessions: None) -> None:
    apply_config_changes(FIRST, {"multi_agent_mode": "tribunal", "debate_seats": {"critic": "sokrates", "judge": "salomo"}})
    assert _public(FIRST)["debate_seats"] == {"critic": "sokrates", "judge": "salomo"}
    assert session_storage.get_session_config(FIRST)["lineups"] == {"tribunal": {"critic": "sokrates", "judge": "salomo"}}


def test_the_last_choice_wins_for_a_session_that_enters_the_mode_and_for_a_new_one(sessions: None) -> None:
    apply_config_changes(FIRST, {"multi_agent_mode": "recensio", "active_agent": "sokrates", "debate_seats": {"critic": "salomo"}})
    assert persisted_settings()["last_lineups"] == {"recensio": {"main": "sokrates", "critic": "salomo"}}
    apply_config_changes(SECOND, {"multi_agent_mode": "recensio"})                 # a session with no line-up of its own
    assert (_public(SECOND)["active_agent"], _public(SECOND)["debate_seats"]) == ("sokrates", {"critic": "salomo"})
    apply_config_changes(SECOND, {"multi_agent_mode": "standard"})
    assert _public(SECOND)["active_agent"] == "aifred"
    apply_config_changes(SECOND, {"multi_agent_mode": "recensio", "debate_seats": {"critic": "sokrates"}})   # the last choice
    apply_config_changes(THIRD, {"multi_agent_mode": "recensio"})                  # a new session
    assert _public(THIRD)["debate_seats"] == {"critic": "sokrates"} and _public(THIRD)["active_agent"] == "sokrates"


def test_a_session_keeps_its_own_line_up_when_another_one_chooses(sessions: None) -> None:
    apply_config_changes(FIRST, {"multi_agent_mode": "recensio", "debate_seats": {"critic": "sokrates"}})
    apply_config_changes(SECOND, {"multi_agent_mode": "recensio", "debate_seats": {"critic": "salomo"}})
    apply_config_changes(FIRST, {"multi_agent_mode": "standard"})
    apply_config_changes(FIRST, {"multi_agent_mode": "recensio"})                  # reopened as it was left
    assert _public(FIRST)["debate_seats"] == {"critic": "sokrates"}


def test_the_symposion_list_is_a_line_up_too(sessions: None) -> None:
    apply_config_changes(FIRST, {"multi_agent_mode": "symposion", "symposion_agents": ["sokrates", "salomo"]})
    apply_config_changes(SECOND, {"multi_agent_mode": "symposion"})
    assert _public(SECOND)["symposion_agents"] == ["sokrates", "salomo"]
    apply_config_changes(SECOND, {"symposion_agents": ["aifred"]})
    assert _public(FIRST)["symposion_agents"] == ["sokrates", "salomo"]


def test_the_standard_agent_comes_back_after_a_debate_mode(sessions: None) -> None:
    apply_config_changes(FIRST, {"active_agent": "sokrates"})
    apply_config_changes(FIRST, {"multi_agent_mode": "recensio", "active_agent": "salomo"})
    assert current_author(session_storage.get_session_config(FIRST)) == "salomo"
    apply_config_changes(FIRST, {"multi_agent_mode": "standard"})
    assert _public(FIRST)["active_agent"] == "sokrates"
    assert persisted_settings()["last_lineups"] == {"recensio": {"main": "salomo"}}     # standard is no line-up


def test_a_place_the_mode_does_not_have_is_refused_and_nothing_is_stored(sessions: None) -> None:
    apply_config_changes(FIRST, {"multi_agent_mode": "recensio", "debate_seats": {"critic": "sokrates"}})
    before = session_storage.get_session_config(FIRST)["lineups"]
    for changes in ({"debate_seats": {"judge": "salomo"}}, {"symposion_agents": ["salomo"]},
                    {"debate_seats": {"critic": "vision"}}, {"active_agent": "gibt-es-nicht"}, {"multi_agent_mode": "devils_advocate"}):
        with pytest.raises(Invalid):
            apply_config_changes(FIRST, changes)
    assert session_storage.get_session_config(FIRST)["lineups"] == before
    assert persisted_settings()["last_lineups"] == {"recensio": {"critic": "sokrates"}}
    apply_config_changes(FIRST, {"multi_agent_mode": "standard"})
    with pytest.raises(Invalid):
        apply_config_changes(FIRST, {"debate_seats": {"critic": "sokrates"}})

