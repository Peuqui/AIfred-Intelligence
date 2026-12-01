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


def test_a_worker_stopped_by_an_unreadable_settings_file_does_not_run_toward_its_permanent_death(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from aifred.lib import message_hub

    calls: list[int] = []
    crashes = message_hub._MAX_RESTART_ATTEMPTS + 2   # more than the hub allows a worker

    async def factory() -> None:
        calls.append(1)
        if len(calls) > crashes:
            settings.SETTINGS_FILE.write_text("{}", encoding="utf-8")   # repaired meanwhile
        settings.load_settings()

    async def no_sleep(_seconds: float) -> None:
        return None

    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    monkeypatch.setattr(message_hub.asyncio, "sleep", no_sleep)
    worker = message_hub._Worker("t", factory)
    asyncio.run(message_hub.MessageHub()._run_worker(worker))
    assert worker.restart_count == 0 and len(calls) == crashes + 1


def test_the_settings_check_starts_before_the_process_tasks_and_the_hub() -> None:
    lifespans = list(server_startup.SERVER_LIFESPANS)
    assert lifespans.index(server_startup.settings_check_lifespan) < lifespans.index(server_startup.process_tasks_lifespan)
    assert lifespans.index(server_startup.settings_check_lifespan) < lifespans.index(server_startup.message_hub_lifespan)


def test_another_refusal_and_an_unreadable_request_are_readable_json_too() -> None:
    from starlette.testclient import TestClient

    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    client = TestClient(api_app)
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
    refusal = client.get("/agents/choices")            # a route that reads the settings first
    invalid = client.post("/auth/login", json={})   # a request that cannot be read (its route asks nothing of the settings)
    for answer in (refusal, invalid):
        assert answer.headers["content-type"].startswith("application/json")
        assert isinstance(answer.json()["detail"], str)
    assert refusal.status_code == 500 and str(settings.SETTINGS_FILE) in refusal.json()["detail"]
    assert invalid.status_code == 500 and str(settings.SETTINGS_FILE) in invalid.json()["detail"]


def test_an_unreachable_data_folder_is_the_same_readable_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    folder = tmp_path / "locked"
    folder.mkdir()
    (folder / "settings.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(settings, "SETTINGS_FILE", folder / "settings.json")
    folder.chmod(0)
    try:
        if os.access(folder, os.X_OK):
            pytest.skip("the folder stays reachable (running as root)")
        for read in (settings.load_settings, settings.persisted_settings):
            with pytest.raises(settings.SettingsFileError, match="settings.json cannot be read"):
                read()
    finally:
        folder.chmod(0o700)


def test_a_file_that_cannot_be_opened_is_the_same_readable_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    file = tmp_path / "settings.json"
    file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(settings, "SETTINGS_FILE", file)
    file.chmod(0)
    try:
        if os.access(file, os.R_OK):
            pytest.skip("the file stays readable (running as root)")
        with pytest.raises(settings.SettingsFileError, match="settings.json cannot be read"):
            settings.load_settings()
    finally:
        file.chmod(0o600)


def test_the_ui_language_is_a_known_one_or_the_default() -> None:
    from aifred.lib.config import DEFAULT_LANGUAGE
    from aifred.lib.i18n import TranslationManager

    assert [TranslationManager.known_or_default(lang) for lang in ("en", "de", "xx", None, "")] == [
        "en", "de", DEFAULT_LANGUAGE, DEFAULT_LANGUAGE, DEFAULT_LANGUAGE]
    assert TranslationManager.texts_of("xx") is None and TranslationManager.texts_of("en") is not None
