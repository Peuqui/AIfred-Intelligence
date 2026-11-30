"""Die Sprach-Weichen als Tabelle der Oberfläche: Zeilen lesen, prüfen und atomar in dieselbe Datei schreiben, die
``load_voice_routes`` liest; eine Prüfung für Datei und Oberfläche."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aifred.lib.user_error import Invalid
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel_instance, voice_routes
from aifred.plugins.channels.freeecho2_channel.voice_routes import load_voice_routes, save_voice_routes

ROW: dict[str, Any] = {"label": "Agent-Orc", "name": "orc", "url": "http://127.0.0.1:8770/api/voice", "token_file": "~/token", "timeout_seconds": 10}


def row(**changes: Any) -> dict[str, Any]:
    return {**ROW, **changes}


@pytest.fixture
def routes_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "voice_routes.json"
    monkeypatch.setattr(voice_routes, "ROUTES_FILE", path)
    return path


def test_saved_rows_are_read_back_by_the_reader(tmp_path: Path) -> None:
    path = tmp_path / "routes.json"
    rows = [ROW, row(name="hermes", url="https://hermes.example/voice", timeout_seconds=2.5)]
    save_voice_routes(rows, path)
    assert load_voice_routes(path) == {r["name"]: {k: v for k, v in r.items() if k != "name"} for r in rows}
    assert list(json.loads(path.read_text(encoding="utf-8"))) == ["orc", "hermes"]      # the order of the table stays


def test_no_rows_is_an_empty_table(tmp_path: Path) -> None:
    path = tmp_path / "routes.json"
    save_voice_routes([], path)
    assert load_voice_routes(path) == {}


def test_the_file_is_swapped_in_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "routes.json"
    written: list[Path] = []
    real = voice_routes.write_text_atomic

    def spy(target: Path, text: str) -> None:
        written.append(target)
        real(target, text)

    monkeypatch.setattr(voice_routes, "write_text_atomic", spy)
    save_voice_routes([ROW], path)
    assert written == [path] and [entry.name for entry in tmp_path.iterdir()] == ["routes.json"]      # no temporary file stays


@pytest.mark.parametrize(("bad", "needle"), [
    (row(name=""), "Name"),
    (row(name=" orc"), "Name"),
    (row(name=None), "Name"),
    (row(name="intercom"), "Durchsagen"),      # the intercom takes that wake agent before any route: it would never match
    ({k: v for k, v in ROW.items() if k != "token_file"}, "token_file"),
    ({k: v for k, v in ROW.items() if k != "label"}, "label"),
    (row(label=""), "Dienst"),
    (row(label=" Agent-Orc"), "Dienst"),
    (row(label="Agent-Orc "), "Dienst"),
    (row(label=None), "Dienst"),
    (row(label=5), "Dienst"),
    (row(url="ftp://host/x"), "Adresse"),
    (row(url="orc"), "Adresse"),
    (row(url="http://"), "Adresse"),
    (row(url=5), "Adresse"),
    (row(token_file=""), "Token-Datei"),
    (row(timeout_seconds=0), "Zeitlimit"),
    (row(timeout_seconds=-1), "Zeitlimit"),
    (row(timeout_seconds="10"), "Zeitlimit"),
    (row(timeout_seconds=""), "Zeitlimit"),
    (row(timeout_seconds=True), "Zeitlimit"),
])
def test_a_wrong_row_is_refused_with_its_reason_and_the_file_stays(tmp_path: Path, bad: dict[str, Any], needle: str) -> None:
    path = tmp_path / "routes.json"
    save_voice_routes([ROW], path)
    before = path.read_text(encoding="utf-8")
    with pytest.raises(Invalid) as refused:
        save_voice_routes([ROW, bad], path)
    assert needle in refused.value.message("de")
    assert path.read_text(encoding="utf-8") == before


def test_a_name_twice_is_refused(tmp_path: Path) -> None:
    with pytest.raises(Invalid, match="orc"):
        save_voice_routes([ROW, row(url="http://other/voice")], tmp_path / "routes.json")
    assert not (tmp_path / "routes.json").exists()


@pytest.mark.parametrize("bad", [row(timeout_seconds=0), row(url="ftp://x"), row(token_file=""), row(label="")])
def test_the_reader_refuses_what_the_save_refuses(tmp_path: Path, bad: dict[str, Any]) -> None:
    path = tmp_path / "routes.json"
    path.write_text(json.dumps({"orc": {k: v for k, v in bad.items() if k != "name"}}), encoding="utf-8")
    with pytest.raises(Invalid):
        load_voice_routes(path)


def test_the_plugin_offers_the_routes_as_a_table(routes_file: Path) -> None:
    (table,) = FreeEchoChannel_instance.table_settings
    assert [column.key for column in table.columns] == ["label", "name", "url", "token_file", "timeout_seconds"]
    assert [column.is_number for column in table.columns] == [False, False, False, False, True]
    assert table.load() == []
    table.save([ROW])
    assert table.load() == [ROW] and load_voice_routes(routes_file) == {"orc": {k: v for k, v in ROW.items() if k != "name"}}


def test_the_settings_form_of_the_plugin_explains_the_table_in_both_languages(routes_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import plugin_admin, plugin_registry

    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: FreeEchoChannel_instance)
    FreeEchoChannel_instance.table_settings[0].save([ROW])
    for lang, heading, hint, service in (
        ("de", "Sprach-Weichen", "Wake-Wort", "Dienst"), ("en", "Voice routes", "wake word", "Service"),
    ):
        (table,) = plugin_admin.form("freeecho2", lang).tables
        assert table.label == heading and hint in table.hint and "puck" in table.hint.lower()
        assert table.columns[0].label == service and table.columns[1].label.startswith("Name") and table.rows == [ROW]
        assert f"({service}" in table.hint or f"{service}:" in table.hint or f"{service} column" in table.hint
        assert all(column.label != column.key for column in table.columns)      # every heading is translated
