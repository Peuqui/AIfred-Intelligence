"""The narrator's own endpoints (plugins/tools/narrator/api.py), mounted from its report like any plugin's: its voice
per engine (GET/PUT /speech/narrator/{engine}) answers 409 while the plugin is off (14.11.2026: off means off), the
rest of the speech endpoints go on; while it is on, it reads and saves the voice as it did in the core."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from aifred.lib import plugin_registry, settings, tts_service


@pytest.fixture
def client() -> TestClient:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    test_client = TestClient(api_app)
    test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    return test_client


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary settings.json; the TTS service offers Bettina, Butler and Anton on xtts. The plugin is on."""
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"ui_language": "de"}))
    monkeypatch.setattr(settings, "SETTINGS_FILE", file)
    monkeypatch.setattr(tts_service, "voice_names", lambda engine: {"xtts": ["Bettina", "★ Butler", "Anton"]}[engine])
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: True)
    return file


def test_the_narrators_voice_is_refused_while_the_plugin_is_off(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: name != "narrator")
    assert client.get("/speech/narrator/edge").status_code == 409
    assert client.put("/speech/narrator/edge", json={"voice": "Katja"}).status_code == 409
    assert client.get("/speech/recognition").status_code != 409


def test_the_narrator_reads_with_a_voice_its_engine_offers(client: TestClient, saved: Path) -> None:
    assert client.get("/speech/narrator/xtts").json() == {"engine": "xtts", "voice": "Bettina", "voices": ["Bettina", "★ Butler", "Anton"]}
    assert client.put("/speech/narrator/xtts", json={"voice": "Nemo"}).status_code == 422
    assert client.put("/speech/narrator/xtts", json={"voice": "Anton"}).json()["voice"] == "Anton"
    assert json.loads(saved.read_text())["narrator_voices"] == {"xtts": "Anton"}
    assert client.get("/speech/narrator/xtts").json()["voice"] == "Anton"


def test_a_saved_voice_the_engine_no_longer_offers_shows_as_its_first(client: TestClient, saved: Path) -> None:
    """The page's rule (unchanged from the core): the saved voice only while the engine offers it. The tool
    ``narrate_file`` takes the saved one as it is (tests/test_narrator_voices.py)."""
    saved.write_text(json.dumps({"ui_language": "de", "narrator_voices": {"xtts": "Gone"}}))
    assert client.get("/speech/narrator/xtts").json()["voice"] == "Bettina"


def test_the_api_description_has_the_narrators_endpoints_and_models() -> None:
    """The frontend's types come from the built API's description (scripts/export_openapi.py → npm run api-types): the
    plugin's router is in it, so its frontend part finds ``NarratorVoice`` there."""
    from aifred.lib.api import build_api

    description = build_api().openapi()
    assert "/speech/narrator/{engine}" in description["paths"]
    assert {"NarratorVoice", "NarratorChange"} <= description["components"]["schemas"].keys()


def test_page_and_tool_read_one_saved_voice_each_by_its_own_rule(client: TestClient, saved: Path) -> None:
    """One store (saved_voice.py) for the page and the tools: a voice saved on the page keeps the other engines'
    voices; the tool takes the saved voice as it is, the page only while the engine offers it."""
    import asyncio

    from aifred.plugins.tools.narrator import _narrator_voice
    from aifred.plugins.tools.narrator.saved_voice import saved_voice

    saved.write_text(json.dumps({"ui_language": "de", "narrator_voices": {"edge": "Katja"}}))
    client.put("/speech/narrator/xtts", json={"voice": "Anton"})
    assert json.loads(saved.read_text())["narrator_voices"] == {"edge": "Katja", "xtts": "Anton"}
    assert saved_voice("xtts") == "Anton" and asyncio.run(_narrator_voice("xtts")) == "Anton"

    saved.write_text(json.dumps({"ui_language": "de", "narrator_voices": {"xtts": "Gone"}}))
    assert asyncio.run(_narrator_voice("xtts")) == "Gone"                       # the tool: as it is
    assert client.get("/speech/narrator/xtts").json()["voice"] == "Bettina"    # the page: only while offered
