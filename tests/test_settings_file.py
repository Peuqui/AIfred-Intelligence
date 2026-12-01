"""settings.json: an unreadable file is an error (no silent defaults), every writer goes through one lock."""
from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fake_tts_service import FakeTTSService, install_fake_service

from aifred.lib import agent_bundle, prompt_loader, server_startup, settings

TUNING = {"temperature": 0.7, "top_k": 40, "top_p": 0.9, "min_p": 0.05, "repeat_penalty": 1.1,
          "personality": False, "reasoning": True, "speed_mode": True, "thinking_by_model": {"m": "on"}}
AGENT = {"display_name": "Codine", "emoji": "🧑‍💻", "description": "", "role": "agent", "color": "#7d8590", "tools": []}


@pytest.mark.parametrize("content", ["{ kaputt", "[1, 2]", "\"text\""])
def test_an_unusable_file_raises_with_path_and_reason(content: str) -> None:
    settings.SETTINGS_FILE.write_text(content, encoding="utf-8")
    for read in (settings.load_settings, settings.persisted_settings):
        with pytest.raises(settings.SettingsFileError, match="settings.json cannot be read"):
            read()


def test_a_missing_file_is_a_fresh_system_with_the_defaults() -> None:
    assert not settings.SETTINGS_FILE.exists()
    assert settings.load_settings() == {}
    assert settings.persisted_settings() == settings.get_default_settings()


def test_the_server_does_not_start_with_an_unreadable_file() -> None:
    import asyncio

    async def enter() -> None:
        async with server_startup.settings_check_lifespan():
            pass

    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    with pytest.raises(settings.SettingsFileError):
        asyncio.run(enter())
    assert server_startup.settings_check_lifespan in server_startup.SERVER_LIFESPANS


def test_concurrent_updates_of_different_keys_lose_none(monkeypatch: pytest.MonkeyPatch) -> None:
    real_write = settings.write_text_atomic

    def slow_write(path: Path, text: str) -> None:   # widens the read-modify-write window
        time.sleep(0.002)
        real_write(path, text)

    monkeypatch.setattr(settings, "write_text_atomic", slow_write)
    rounds = 15

    def worker(prefix: str) -> None:
        for number in range(rounds):
            assert settings.update_settings({f"{prefix}{number}": number})

    threads = [threading.Thread(target=worker, args=(prefix,)) for prefix in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    expected = {f"{prefix}{number}": number for prefix in ("a", "b") for number in range(rounds)}
    assert json.loads(settings.SETTINGS_FILE.read_text()) == expected


def test_an_import_keeps_a_change_made_while_the_bundle_was_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeTTSService([])
    fake.voices_dir = str(tmp_path / "voices")
    install_fake_service(monkeypatch, tmp_path, fake)
    for lang in ("de", "en"):
        (tmp_path / "prompts" / lang).mkdir(parents=True)
    monkeypatch.setattr(prompt_loader, "PROMPTS_DIR", tmp_path / "prompts")
    agents: dict[str, Any] = {"codine": AGENT}
    monkeypatch.setattr(agent_bundle, "load_agents_raw", lambda: dict(agents))
    settings.SETTINGS_FILE.write_text(json.dumps({"agent_tuning": {"codine": TUNING}, "user_name": "Alt"}))
    bundle = agent_bundle.export_bundle(["codine"])
    agents.clear()

    def save_agents_while_someone_changes_settings(saved_agents: dict[str, Any]) -> None:
        agents.update(saved_agents)
        assert settings.update_settings({"user_name": "Neu"})   # between reading the bundle and writing the settings

    monkeypatch.setattr(agent_bundle, "save_agents_raw", save_agents_while_someone_changes_settings)
    agent_bundle.import_bundle(io.BytesIO(bundle).getvalue())
    written = json.loads(settings.SETTINGS_FILE.read_text())
    assert written["user_name"] == "Neu"
    assert written["agent_tuning"] == {"codine": TUNING}


def test_concurrent_changes_of_different_entries_of_one_nested_key_lose_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real callers: the narrator's voice per engine and an agent's voice per engine, each by two threads on one key."""
    from aifred.lib import tts_settings
    from aifred.plugins.tools.narrator.saved_voice import save_voice

    real_write = settings.write_text_atomic

    def slow_write(path: Path, text: str) -> None:
        time.sleep(0.002)
        real_write(path, text)

    monkeypatch.setattr(settings, "write_text_atomic", slow_write)
    rounds = 8
    saved: list[bool] = []

    def narrator(prefix: str) -> None:
        saved.extend(save_voice(f"{prefix}{number}", f"voice{number}") for number in range(rounds))

    def agent(prefix: str) -> None:
        saved.extend(tts_settings.save_agent_voice(f"{prefix}{number}", "xtts", {"voice": f"v{number}"}) for number in range(rounds))

    threads = [threading.Thread(target=target, args=(prefix,)) for target in (narrator, agent) for prefix in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert saved == [True] * (4 * rounds)
    written = json.loads(settings.SETTINGS_FILE.read_text())
    assert written["narrator_voices"] == {f"{prefix}{number}": f"voice{number}" for prefix in ("a", "b") for number in range(rounds)}
    assert written["tts_agent_voices_per_engine"]["xtts"] == {
        f"{prefix}{number}": {"voice": f"v{number}"} for prefix in ("a", "b") for number in range(rounds)}


def test_an_unreadable_file_reaches_the_ui_as_a_readable_message_with_the_path() -> None:
    from starlette.testclient import TestClient

    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    client = TestClient(api_app)
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    answer = client.get("/settings")
    assert answer.status_code == 500
    detail = answer.json()["detail"]
    assert str(settings.SETTINGS_FILE) in detail and "lässt sich nicht lesen" in detail


@pytest.mark.parametrize(("header", "expected"), [
    ("en", "cannot be read"), ("de", "lässt sich nicht lesen"),
    (None, "lässt sich nicht lesen"),        # a caller without a UI: the default language of config.py
    ("xx", "lässt sich nicht lesen"),        # not a UI language
])
def test_the_unreadable_message_is_worded_in_the_language_the_caller_sends(header: str | None, expected: str) -> None:
    from starlette.testclient import TestClient

    from aifred.lib.api.app import UI_LANGUAGE_HEADER, api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    client = TestClient(api_app)
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    answer = client.get("/settings", headers={UI_LANGUAGE_HEADER: header} if header else {})
    assert answer.status_code == 500 and expected in answer.json()["detail"]


def test_a_latin1_file_is_an_unreadable_file_not_a_raw_decode_error() -> None:
    settings.SETTINGS_FILE.write_bytes('{"user_name": "Jürgen"}'.encode("latin-1"))
    with pytest.raises(settings.SettingsFileError, match="cannot be read"):
        settings.load_settings()


def test_reset_to_defaults_repairs_an_unreadable_file() -> None:
    """The one writer that does not read first: the reset is the way out of a broken file (the user asked for the defaults)."""
    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    assert settings.reset_to_defaults()
    assert settings.load_settings() == json.loads(json.dumps(settings.get_default_settings()))


def test_an_import_into_an_unreadable_settings_file_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeTTSService([])
    fake.voices_dir = str(tmp_path / "voices")
    install_fake_service(monkeypatch, tmp_path, fake)
    for lang in ("de", "en"):
        (tmp_path / "prompts" / lang).mkdir(parents=True)
    monkeypatch.setattr(prompt_loader, "PROMPTS_DIR", tmp_path / "prompts")
    agents: dict[str, Any] = {"codine": AGENT}
    monkeypatch.setattr(agent_bundle, "load_agents_raw", lambda: dict(agents))
    bundle = agent_bundle.export_bundle(["codine"])
    agents.clear()
    written: list[dict[str, Any]] = []
    monkeypatch.setattr(agent_bundle, "save_agents_raw", written.append)
    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    with pytest.raises(settings.SettingsFileError):
        agent_bundle.import_bundle(bundle)
    assert written == [] and not list((tmp_path / "prompts").rglob("*.txt"))


def test_an_import_without_tuning_or_voices_does_not_touch_the_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeTTSService([])
    fake.voices_dir = str(tmp_path / "voices")
    install_fake_service(monkeypatch, tmp_path, fake)
    for lang in ("de", "en"):
        (tmp_path / "prompts" / lang).mkdir(parents=True)
    monkeypatch.setattr(prompt_loader, "PROMPTS_DIR", tmp_path / "prompts")
    agents: dict[str, Any] = {"codine": AGENT}
    monkeypatch.setattr(agent_bundle, "load_agents_raw", lambda: dict(agents))
    bundle = agent_bundle.export_bundle(["codine"])
    agents.clear()
    monkeypatch.setattr(agent_bundle, "save_agents_raw", lambda saved: None)
    agent_bundle.import_bundle(bundle)
    assert not settings.SETTINGS_FILE.exists()


def test_a_request_without_login_gets_the_readable_message_too_when_the_file_is_broken() -> None:
    from starlette.testclient import TestClient

    from aifred.lib.api.app import UI_LANGUAGE_HEADER, api_app

    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    answer = TestClient(api_app).get("/settings", headers={UI_LANGUAGE_HEADER: "en"})   # no cookie: the login gate answers
    assert answer.status_code == 500
    assert "cannot be read" in answer.json()["detail"] and str(settings.SETTINGS_FILE) in answer.json()["detail"]


def test_an_unreadable_file_is_no_runtime_or_os_error_a_handler_of_those_could_swallow() -> None:
    """speech_synthesis (RuntimeError: the device stays silent) and the vision tool (RuntimeError: "VLM call failed")
    must not take it for a failure of their own."""
    assert not issubclass(settings.SettingsFileError, (RuntimeError, OSError))
