"""The session API of the Vue app (lib/api/sessions.py, lib/api/login.py).

Every endpoint works on the logged-in user's own sessions. Until 07.11.2026 GET /api/sessions
listed the sessions of every account (list_sessions() without an owner returned all of them).
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.lib import document_changes, session_events, session_storage, session_trash, turn_service
from aifred.lib.api.app import api_app
from aifred.lib.auth import sign_username
from aifred.lib.auth import USERNAME_COOKIE_NAME

MINE = "a" * 32
THEIRS = "b" * 32


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path)
    monkeypatch.setattr(session_trash, "TRASH_DIR", tmp_path / "trash")
    session_storage._session_meta_cache.clear()
    session_storage.create_empty_session(MINE, owner="ki")
    session_storage.create_empty_session(THEIRS, owner="lord")
    test_client = TestClient(api_app)
    test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    yield test_client
    session_storage._session_meta_cache.clear()
    for session in (MINE, THEIRS):
        session_events._channels.pop(session, None)


def test_the_list_holds_only_the_users_sessions(client: TestClient) -> None:
    response = client.get("/sessions")
    assert response.status_code == 200
    assert [entry["session_id"] for entry in response.json()] == [MINE]


@pytest.mark.parametrize("session_id", [THEIRS, "c" * 32, "../../etc/passwd", "kurz"])
def test_a_session_that_is_not_the_users_does_not_exist(client: TestClient, session_id: str) -> None:
    assert client.get(f"/sessions/{session_id}").status_code == 404
    assert client.post(f"/sessions/{session_id}/messages", json={"text": "hallo"}).status_code == 404
    assert client.delete(f"/sessions/{session_id}").status_code == 404


def test_opening_a_session_gives_history_config_and_the_event_position(client: TestClient) -> None:
    session_events.publish(MINE, "debug", {"line": "x"})
    body = client.get(f"/sessions/{MINE}").json()
    assert (body["chat_history"], body["running"], body["config"]["active_agent"]) == ([], False, "aifred")
    assert body["last_event_id"] == session_events.last_event_id(MINE) > 0


def test_opening_a_session_names_its_entry_while_the_file_is_there(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    documents = tmp_path / "documents"
    documents.mkdir()
    (documents / "viewer.html").write_text("x")
    monkeypatch.setattr(document_changes, "DOCUMENTS_DIR", documents)
    session_storage.update_session_entry(MINE, "viewer.html")
    body = client.get(f"/sessions/{MINE}").json()
    assert body["entry"] == "viewer.html"
    assert [file["path"] for file in body["files"]] == ["viewer.html"]


def test_opening_a_session_whose_entry_file_is_gone_has_no_entry(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(document_changes, "DOCUMENTS_DIR", tmp_path / "documents")
    session_storage.update_session_entry(MINE, "weg.html")
    body = client.get(f"/sessions/{MINE}").json()
    assert body["entry"] is None
    assert body["files"] == []


def test_a_session_with_a_turn_that_runs_gives_the_answer_so_far(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aifred.lib.pipeline_registry.is_pipeline_running", lambda _session: True)
    session_events.publish(MINE, "turn_started", {"user_entry": {}})
    session_events.publish(MINE, "agent_started", {"agent": "aifred", "display_name": "AIfred", "emoji": "🎩"})
    session_events.publish(MINE, "token", {"text": "Hallo "})
    session_events.publish(MINE, "token", {"text": "Welt"})
    body = client.get(f"/sessions/{MINE}").json()
    assert [(event["kind"], event["data"].get("text")) for event in body["live_events"]] == [("agent_started", None), ("token", "Hallo Welt")]
    assert body["last_event_id"] == session_events.last_event_id(MINE)   # the stream goes on after what was handed over


def test_a_session_without_a_turn_has_no_live_events(client: TestClient) -> None:
    session_events.publish(MINE, "agent_started", {"agent": "aifred"})
    session_events.publish(MINE, "token", {"text": "übrig"})
    assert client.get(f"/sessions/{MINE}").json()["live_events"] == []


def test_a_new_session_belongs_to_the_user(client: TestClient) -> None:
    created = client.post("/sessions").json()["session_id"]
    session = session_storage.load_session(created)
    assert session is not None and session["owner"] == "ki"


def test_the_config_accepts_known_agents_and_modes_only(client: TestClient) -> None:
    assert client.patch(f"/sessions/{MINE}/config", json={"active_agent": "gibt-es-nicht"}).status_code == 422
    assert client.patch(f"/sessions/{MINE}/config", json={"multi_agent_mode": "devils_advocate"}).status_code == 422
    response = client.patch(f"/sessions/{MINE}/config", json={"active_agent": "sokrates"})
    assert response.status_code == 200 and response.json()["active_agent"] == "sokrates"
    assert session_storage.get_session_config(MINE)["active_agent"] == "sokrates"
    assert [event.kind for event in session_events.replay_after(MINE, 0)] == ["session_config"]


def test_the_debate_seats_and_the_author_are_per_mode_and_empty_until_chosen(client: TestClient) -> None:
    configure = lambda **changes: client.patch(f"/sessions/{MINE}/config", json=changes)
    shown = configure(multi_agent_mode="recensio").json()
    assert (shown["active_agent"], shown["debate_seats"]) == (None, {})              # no defaults
    response = configure(active_agent="salomo", debate_seats={"critic": "sokrates"})
    assert response.status_code == 200 and (response.json()["active_agent"], response.json()["debate_seats"]) == ("salomo", {"critic": "sokrates"})
    assert session_storage.get_session_config(MINE)["lineups"] == {"recensio": {"main": "salomo", "critic": "sokrates"}}
    assert session_storage.get_session_config(MINE)["active_agent"] == "aifred"       # standard's agent is untouched
    for seats in ({"critic": "vision"}, {"critic": "gibt-es-nicht"}, {"richter": "salomo"}, {"judge": "salomo"}):
        assert configure(debate_seats=seats).status_code == 422                        # recensio has no judge
    assert configure(symposion_agents=["salomo"]).status_code == 422                  # no symposion here
    assert session_storage.get_session_config(MINE)["lineups"] == {"recensio": {"main": "salomo", "critic": "sokrates"}}
    other = configure(multi_agent_mode="critical_review").json()
    assert (other["active_agent"], other["debate_seats"]) == (None, {})                # the other mode has its own
    standard = configure(multi_agent_mode="standard").json()
    assert (standard["active_agent"], standard["debate_seats"]) == ("aifred", {})
    assert configure(debate_seats={"critic": "sokrates"}).status_code == 422          # standard has no seats
    assert client.get(f"/sessions/{MINE}").json()["config"] == standard


def test_a_session_entering_a_mode_takes_the_last_choice_of_any_session(client: TestClient) -> None:
    client.patch(f"/sessions/{MINE}/config", json={"multi_agent_mode": "tribunal", "debate_seats": {"critic": "salomo", "judge": "sokrates"}})
    created = client.post("/sessions").json()["session_id"]
    assert client.get(f"/sessions/{created}").json()["config"]["debate_seats"] == {}   # a new session starts in standard
    entered = client.patch(f"/sessions/{created}/config", json={"multi_agent_mode": "tribunal"}).json()
    assert entered["debate_seats"] == {"critic": "salomo", "judge": "sokrates"}


def test_every_mode_names_the_seats_a_session_chooses_for_it(client: TestClient) -> None:
    modes = {entry["mode"]: entry["seats"] for entry in client.get("/debate/modes").json()}
    assert modes == {
        "standard": [], "critical_review": ["critic"], "recensio": ["critic"], "auto_consensus": ["critic", "judge"],
        "tribunal": ["critic", "judge"], "symposion": [],
    }


def test_the_config_model_names_every_field_of_a_session_config() -> None:
    from aifred.lib.api.sessions import SessionConfig

    from aifred.lib.mode_lineups import public_config

    assert set(SessionConfig.model_fields) == set(public_config(session_storage.DEFAULT_SESSION_CONFIG))


def test_a_session_turns_incognito_and_back(client: TestClient) -> None:
    assert client.get(f"/sessions/{MINE}").json()["config"]["incognito"] is False
    response = client.patch(f"/sessions/{MINE}/config", json={"incognito": True})
    assert response.status_code == 200 and response.json()["incognito"] is True
    assert session_storage.get_session_config(MINE)["incognito"] is True
    assert client.patch(f"/sessions/{MINE}/config", json={"incognito": "vielleicht"}).status_code == 422


def test_a_session_takes_interjections_by_default_and_turns_them_off_and_on(client: TestClient) -> None:
    assert session_storage.DEFAULT_SESSION_CONFIG["interjections"] is True
    assert client.get(f"/sessions/{MINE}").json()["config"]["interjections"] is True
    response = client.patch(f"/sessions/{MINE}/config", json={"interjections": False})
    assert response.status_code == 200 and response.json()["interjections"] is False
    assert session_storage.get_session_config(MINE)["interjections"] is False
    assert client.patch(f"/sessions/{MINE}/config", json={"interjections": True}).json()["interjections"] is True
    assert client.patch(f"/sessions/{MINE}/config", json={"interjections": "vielleicht"}).status_code == 422


def test_a_message_goes_to_the_turn_service(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []

    def submit(request: Any) -> bool:
        sent.append(request)
        return True

    monkeypatch.setattr(turn_service, "submit_turn", submit)
    response = client.post(f"/sessions/{MINE}/messages", json={"text": "Hallo"})
    assert (response.status_code, response.json()) == (202, {"queued": True})
    assert [(request.session_id, request.text) for request in sent] == [(MINE, "Hallo")]
    assert client.post(f"/sessions/{MINE}/messages", json={"text": "  "}).status_code == 422


def test_stopping_an_idle_session_cancels_nothing(client: TestClient) -> None:
    assert client.post(f"/sessions/{MINE}/stop").json() == {"cancelled": False}


def test_login_sets_a_cookie_page_script_cannot_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(session_storage, "account_exists", lambda user: user == "ki")
    monkeypatch.setattr(session_storage, "verify_account", lambda user, password: password == "richtig")
    anonymous = TestClient(api_app)
    assert anonymous.get("/sessions").status_code == 403
    assert anonymous.get("/auth/me").json() == {"user": None}
    assert anonymous.post("/auth/login", json={"username": "ki", "password": "falsch"}).status_code == 401
    assert anonymous.post("/auth/login", json={"username": "niemand", "password": "richtig"}).status_code == 401
    response = anonymous.post("/auth/login", json={"username": " KI ", "password": "richtig"})
    assert response.status_code == 200 and response.json() == {"user": "ki"}
    cookie = response.headers["set-cookie"]
    # Until 08.11.2026 without HttpOnly: the Reflex UI read the cookie from JavaScript.
    assert cookie.startswith(f"{USERNAME_COOKIE_NAME}=") and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert anonymous.get("/auth/me").json() == {"user": "ki"}
    # A 204 carries no body: until 14.11.2026 the logout sent "null", and uvicorn logged "Response content longer
    # than Content-Length" on every logout.
    response = anonymous.post("/auth/logout")
    assert response.status_code == 204 and response.content == b""
    assert anonymous.get("/auth/me").json() == {"user": None}


def test_the_agent_list_holds_the_agents_a_chat_can_address(client: TestClient) -> None:
    from aifred.lib.agent_config import load_agents

    listed = {entry["id"] for entry in client.get("/agents/summary").json()}
    assert listed == {agent_id for agent_id, config in load_agents().items() if config.role != "system"}
    assert "aifred" in listed


def test_the_shell_tells_the_ui_language_before_the_login() -> None:
    response = TestClient(api_app).get("/app/ui-settings")
    assert response.status_code == 200 and response.json()["ui_language"] in ("de", "en")


def test_an_entry_of_an_older_session_file_opens_with_its_fields(client: TestClient) -> None:
    session_storage.update_chat_data(MINE, chat_history=[{"role": "user", "content": "alt", "used_sources": []}])
    (entry,) = client.get(f"/sessions/{MINE}").json()["chat_history"]
    assert (entry["content"], entry["agent"], entry["used_sources"]) == ("alt", "", [])


def test_several_sessions_go_at_once_but_only_the_users_own(client: TestClient) -> None:
    second = client.post("/sessions").json()["session_id"]
    assert client.post("/sessions/delete", json={"session_ids": [MINE, THEIRS]}).status_code == 404
    assert session_storage.load_session(MINE) is not None                  # nothing of a refused request goes
    assert client.post("/sessions/delete", json={"session_ids": [MINE, second]}).status_code == 204
    assert client.get("/sessions").json() == []
    assert session_storage.load_session(THEIRS) is not None


def test_the_login_cookie_is_secure_over_https_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Behind nginx (HTTPS) the cookie is Secure; on plain HTTP (LAN, localhost, scripts) it cannot be, or the browser
    and Python's cookie jar would never send it back."""
    monkeypatch.setattr(session_storage, "account_exists", lambda user: user == "ki")
    monkeypatch.setattr(session_storage, "verify_account", lambda user, password: password == "richtig")
    credentials = {"username": "ki", "password": "richtig"}
    over_https = TestClient(api_app, base_url="https://testserver").post("/auth/login", json=credentials)
    assert "Secure" in over_https.headers["set-cookie"]
    plain = TestClient(api_app).post("/auth/login", json=credentials)
    assert "Secure" not in plain.headers["set-cookie"]


def test_the_list_names_the_channel_of_a_session_with_its_emoji(client: TestClient) -> None:
    channel_session = "c" * 32
    session_storage.create_empty_session(channel_session, owner="ki", channel="scheduler")
    try:
        by_id = {entry["session_id"]: entry for entry in client.get("/sessions").json()}
        assert (by_id[channel_session]["channel_label"], by_id[channel_session]["channel_emoji"]) == ("Horarium", "⏰")
        assert (by_id[MINE]["channel_label"], by_id[MINE]["channel_emoji"]) == ("", "")
    finally:
        session_events._channels.pop(channel_session, None)
