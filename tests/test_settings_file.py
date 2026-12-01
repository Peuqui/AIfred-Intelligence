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
