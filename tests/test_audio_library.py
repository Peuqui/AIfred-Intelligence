"""The player's sources and settings (the plugin's audio_library.py, /audio/sources, /audio/settings): the sources with
their index counts, a folder of the sandbox added (never one a symlink leads outside of, never by ``..``), only a known
source removed or indexed (the folder a symlink points to stays), the settings checked before they are written, and
reading a source anew as a run of the server with its outcome in words. Index, settings file and media folder are the
test's own."""

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from aifred.plugins.tools.audio_player import audio_index as audio_index_module
from aifred.plugins.tools.audio_player import audio_library, config, player_settings
from aifred.lib.user_error import Conflict, Invalid, Missing


class _Index:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {"Musik": 12}
        self.scanned: list[tuple[str, str, bool]] = []

    def stats(self) -> dict:
        return {"total": sum(self.counts.values()), "per_source": dict(self.counts)}

    def remove_source(self, source: str) -> int:
        return self.counts.pop(source, 0)

    def scan_source(self, source: str, root_path: str, on_progress: object = None, force: bool = False) -> SimpleNamespace:
        self.scanned.append((source, root_path, force))
        return SimpleNamespace(scanned=40, inserted=3, updated=1, deleted=2, elapsed_sec=1.25)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """A sandbox with two folders and a symlink leading out of it; data/media/audio/ with the source "Musik" (a
    symlink into the sandbox); the settings file naming the sandbox."""
    sandbox, media, outside = tmp_path / "mnt", tmp_path / "media", tmp_path / "outside"
    for folder in (sandbox / "Hörbücher", sandbox / "Musik" / "Jazz", media, outside):
        folder.mkdir(parents=True)
    (sandbox / "escape").symlink_to(outside)
    (media / "Musik").symlink_to(sandbox / "Musik")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"picker": {"root": str(sandbox)}, "sources": {"Radio": {"type": "http_stream", "url": "http://radio/x"}}}))
    index = _Index()
    monkeypatch.setattr(config, "MEDIA_AUDIO_DIR", media)
    monkeypatch.setattr(player_settings, "SETTINGS_PATH", settings)
    monkeypatch.setattr(audio_index_module, "audio_index", index)
    monkeypatch.setattr(audio_library, "_indexing", audio_library.Indexing())
    return {"sandbox": sandbox, "media": media, "settings": settings, "index": index}


def test_the_sources_with_their_index_counts(world: dict) -> None:
    listed = {source.label: source for source in audio_library.sources()}
    assert (listed["Musik"].type, listed["Musik"].is_symlink, listed["Musik"].indexed) == ("local_folder", True, 12)
    assert (listed["Radio"].type, listed["Radio"].target) == ("http_stream", "http://radio/x")


def test_a_folder_of_the_sandbox_becomes_a_source_and_nothing_leads_outside(world: dict) -> None:
    assert audio_library.add_source("Hörbücher") == "Hörbücher"
    assert (world["media"] / "Hörbücher").resolve() == (world["sandbox"] / "Hörbücher").resolve()
    assert audio_library.add_source("Musik/Jazz") == "Jazz"
    assert audio_library.add_source("Hörbücher") == "Hörbücher_2"          # the name was taken
    for bad in ("escape", "../outside"):
        with pytest.raises(ValueError):
            audio_library.add_source(bad)
    with pytest.raises(Missing):              # no such folder: not found (the API answers 404), not invalid
        audio_library.add_source("nothing")
    assert not (world["media"] / "escape").exists()


def test_a_folder_named_like_a_stream_gets_a_number_instead_of_being_hidden(world: dict) -> None:
    (world["sandbox"] / "Radio").mkdir()
    assert audio_library.add_source("Radio") == "Radio_2"       # the stream "Radio" would hide a folder of its name
    assert {source.label: source.type for source in audio_library.sources()}["Radio_2"] == "local_folder"


def test_only_a_known_source_is_removed_and_its_target_stays(world: dict) -> None:
    for unknown in ("../mnt", "nothing"):
        with pytest.raises(KeyError):
            audio_library.remove_source(unknown)
    assert audio_library.remove_source("Musik") == 12
    assert not (world["media"] / "Musik").exists() and (world["sandbox"] / "Musik" / "Jazz").is_dir()


def test_a_stream_is_added_with_a_trimmed_name_and_address(world: dict) -> None:
    assert audio_library.add_stream("  swr3 ", " https://liveradio.swr.de/swr3 ") == "swr3"
    saved = json.loads(world["settings"].read_text())
    assert saved["sources"]["swr3"] == {"type": "http_stream", "url": "https://liveradio.swr.de/swr3"}
    assert saved["sources"]["Radio"]["url"] == "http://radio/x" and saved["picker"]["root"] == str(world["sandbox"])   # the rest stays
    assert {source.label: source.type for source in audio_library.sources()}["swr3"] == "http_stream"


def test_a_stream_without_a_usable_name_or_address_is_refused_and_nothing_is_written(world: dict) -> None:
    before = world["settings"].read_text()
    for label, url in (("", "http://x/y"), ("   ", "http://x/y"), ("a/b", "http://x/y"), ("ok", ""), ("ok", "ftp://x/y"),
                       ("ok", "x/y"), ("ok", "http://"), ("ok", "https:///path")):
        with pytest.raises(Invalid) as refusal:
            audio_library.add_stream(label, url)
        assert refusal.value.message("de") and refusal.value.message("en")     # every reason has its text in both languages
    assert world["settings"].read_text() == before


def test_a_stream_cannot_take_the_name_of_a_folder_or_another_stream(world: dict) -> None:
    before = world["settings"].read_text()
    for taken in ("Musik", "Radio"):
        with pytest.raises(Conflict) as refusal:
            audio_library.add_stream(taken, "http://x/y")
        assert taken in refusal.value.message("de") and taken in refusal.value.message("en")
    assert world["settings"].read_text() == before


def test_a_stream_is_removed_from_the_settings_without_an_index(world: dict) -> None:
    assert audio_library.remove_source("Radio") == 0
    saved = json.loads(world["settings"].read_text())
    assert saved["sources"] == {} and saved["picker"]["root"] == str(world["sandbox"])
    assert (world["media"] / "Musik").is_symlink() and world["index"].counts == {"Musik": 12}
    with pytest.raises(KeyError):
        audio_library.remove_source("Radio")
    with pytest.raises(KeyError):
        audio_library.clear_index("Radio")


def test_the_settings_are_checked_before_they_are_written(world: dict, tmp_path: Path) -> None:
    before = world["settings"].read_text()
    for bad in ({"root": "relative/path"}, {"root": str(tmp_path / "nothing")}):
        with pytest.raises(ValueError):
            audio_library.change_settings(**bad)
    assert world["settings"].read_text() == before
    audio_library.change_settings(root=str(tmp_path / "outside"))
    assert audio_library.picker_root() == str(tmp_path / "outside")
    assert json.loads(world["settings"].read_text())["sources"]["Radio"]["type"] == "http_stream"   # the rest stays


def test_reading_a_source_is_one_run_at_a_time_and_tells_its_outcome(world: dict) -> None:
    async def scenario() -> str:
        run = audio_library.start_indexing("Musik", force=True)
        running = audio_library.indexing().message("de")
        with pytest.raises(audio_library.IndexingRunning):
            audio_library.start_indexing("Musik")
        await run
        return running

    assert asyncio.run(scenario()) == "⏳ Lese Musik ein …"
    assert world["index"].scanned == [("Musik", str(world["sandbox"] / "Musik"), True)]
    assert audio_library.indexing().message("de") == "✅ Musik: 40 Dateien gesehen, 3 neu, 1 geändert, 2 entfernt (1,2 s)"
    with pytest.raises(KeyError):
        audio_library.start_indexing("Radio")


@pytest.fixture
def client(world: dict) -> Iterator[TestClient]:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import sign_username
    from aifred.lib.auth import USERNAME_COOKIE_NAME

    with TestClient(api_app) as test_client:
        test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        yield test_client


def test_the_sources_over_the_api(client: TestClient, world: dict) -> None:
    library = client.get("/audio/sources").json()
    assert [source["label"] for source in library["sources"]] == ["Musik", "Radio"] and library["indexing"] == ""
    added = client.post("/audio/sources", json={"path": "Hörbücher"})
    assert added.status_code == 201 and "Hörbücher" in added.json()["message"]
    assert client.post("/audio/sources", json={"path": "escape"}).status_code == 422
    assert client.delete("/audio/sources/nothing").status_code == 404
    assert client.delete("/audio/sources/Musik/index").json()["message"] == "🗑️ Musik: 12 Index-Einträge gelöscht"
    assert client.put("/audio/settings", json={"picker_root": "relative/path"}).status_code == 422
    outside = str(world["sandbox"].parent / "outside")
    assert client.put("/audio/settings", json={"picker_root": outside}).json()["picker_root"] == outside
    assert client.put("/audio/settings", json={"tts_list_max": 7}).status_code == 422     # the cut of lists is the speech's now


def test_streams_over_the_api(client: TestClient, world: dict) -> None:
    added = client.post("/audio/streams", json={"label": "swr3", "url": "https://liveradio.swr.de/swr3"})
    assert added.status_code == 201 and "swr3" in added.json()["message"]
    assert [source["label"] for source in client.get("/audio/sources").json()["sources"]] == ["Musik", "Radio", "swr3"]
    assert client.post("/audio/streams", json={"label": "swr3", "url": "http://x/y"}).status_code == 409     # the name is taken
    assert client.post("/audio/streams", json={"label": "Musik", "url": "http://x/y"}).status_code == 409
    for bad in ({"label": "", "url": "http://x/y"}, {"label": "a/b", "url": "http://x/y"}, {"label": "ok", "url": "ftp://x/y"}):
        assert client.post("/audio/streams", json=bad).status_code == 422
    assert client.post("/audio/streams", json={"label": "ok", "url": "http://x/y", "extra": 1}).status_code == 422
    removed = client.delete("/audio/sources/swr3")
    assert removed.status_code == 200 and "swr3" in removed.json()["message"]
    assert client.delete("/audio/sources/swr3").status_code == 404
    assert [source["label"] for source in client.get("/audio/sources").json()["sources"]] == ["Musik", "Radio"]


def test_off_means_off_for_everything_only_the_player_uses(client: TestClient, world: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sources, sandbox, its file area and the player's buttons (POST /sessions/{id}/media: music only, the spoken
    reply's buttons never leave the browser) answer 409 while the plugin is off."""
    from aifred.lib import plugin_registry

    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: name != "audio_player")
    assert client.get("/audio/sources").status_code == 409
    assert client.put("/audio/settings", json={"picker_root": "/"}).status_code == 409
    assert client.post("/audio/sources", json={"path": "Hörbücher"}).status_code == 409
    assert client.post("/audio/streams", json={"label": "swr3", "url": "http://x/y"}).status_code == 409
    assert client.post("/sessions/any/media", json={"action": "pause"}).status_code == 409
    assert client.get("/files/audio/info").status_code == 409      # its file area: the sandbox of the sources
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: True)
    assert client.get("/audio/sources").status_code == 200
    assert client.get("/files/audio/info").json()["root"] == str(world["sandbox"])
