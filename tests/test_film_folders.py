"""The folders whose films (.mp4) a chat bubble plays in place: a plugin marks them in its ``upload_folders``
(``UploadFolder.films``), the server hands their URL paths to the frontend with the plugins' overview, which plays a
film only from them (frontend/src/lib/markdown.ts). On or off like the folders themselves: a text already written shows
its film whether the plugin is on or not."""

from __future__ import annotations

from pathlib import Path

import pytest

from aifred.lib import plugin_registry, upload_files
from aifred.lib.upload_files import UploadFolder


def test_only_folders_marked_as_films_are_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folders = [UploadFolder("/_upload/thing/films", tmp_path, "thing_films", True, films=True),
               UploadFolder("/_upload/thing/photos", tmp_path, "thing_photos", True)]
    monkeypatch.setattr(upload_files, "plugin_upload_folders", lambda: folders)
    assert upload_files.film_folders() == ["/_upload/thing/films"]


def test_the_core_has_no_film_folder() -> None:
    assert [folder.path for folder in upload_files.UPLOAD_FOLDERS if folder.films] == []


def test_vigilantia_names_its_films_and_recordings_on_or_off(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = ["/_upload/vigilantia/films", "/_upload/vigilantia/recordings"]
    assert upload_files.film_folders() == expected
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: name != "vigilantia")
    assert upload_files.film_folders() == expected
