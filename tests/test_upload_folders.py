"""The folders under /_upload/ (lib/upload_files.py): the core's own and those a tool plugin brings (``upload_folders``,
5c-2a). Until then the core listed the camera's two folders itself and the path tables of vision_utils named them;
their URL paths and folders must stay exactly as they were (the reverse proxy has a rule for them)."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from aifred.lib import plugin_registry, upload_files, vision_utils
from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username
from aifred.lib.config import DATA_DIR
from aifred.lib.upload_files import UploadFolder

SID = "a" * 32

# Every folder as the core served it before 5c-2a: URL path, folder under data/, route name, login needed. Since 5c-3
# the camera's folders are served one by one at the same URLs (data/vigilantia/ also holds its database, which must
# never be served), and its face crops lie under vigilantia/ with their URL path kept.
# The chats' output folder is named chat_output since 6b (before: sandbox_output, renamed with its URL).
CAMERA_MEDIA = ("toolcall", "motion", "photos", "films", "recordings")
BEFORE = {
    ("/_upload/images", "upload/images", "uploaded_images", True),
    *((f"/_upload/vigilantia/{folder}", f"vigilantia/{folder}", f"vigilantia_{folder}", True) for folder in CAMERA_MEDIA),
    ("/_upload/html_preview", "html_preview", "html_preview", False),
    ("/_upload/chat_output", "chat_output", "chat_output", True),
    ("/_upload/tts_audio", "tts_audio", "tts_audio", True),
    ("/_upload/audio", "audio", "session_audio", True),
    ("/_upload/face_crops", "vigilantia/faces", "face_crops", True),
    ("/_upload/documents", "documents", "uploaded_documents", True),
}


def _served(folders: list[UploadFolder]) -> set[tuple[str, str, str, bool]]:
    return {(f.path, f.directory.relative_to(DATA_DIR).as_posix(), f.name, f.needs_login) for f in folders}


def test_the_served_folders_are_the_ones_before() -> None:
    assert _served([*upload_files.UPLOAD_FOLDERS, *upload_files.plugin_upload_folders()]) == BEFORE


def test_the_camera_folders_are_served_with_their_plugin_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Off, the camera's folders are served as before (deleting and privacy are not this step's)."""
    monkeypatch.setattr(plugin_registry, "discover_tools", list)       # every tool plugin off
    assert {f.path for f in upload_files.plugin_upload_folders()} == {
        *(f"/_upload/vigilantia/{folder}" for folder in CAMERA_MEDIA), "/_upload/face_crops"}


class _Bringing:
    def __init__(self, name: str, *folders: UploadFolder) -> None:
        self.name = name
        self.upload_folders = list(folders)


@pytest.fixture
def brought(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> UploadFolder:
    folder = UploadFolder("/_upload/thing", tmp_path / "thing", "thing_files", True,
                          session_parent=tmp_path / "thing" / "per_session", sendable=True, thumbnails=True)
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: [_Bringing("thing", folder)])
    return folder


def test_a_plugins_folder_is_served_behind_the_login(brought: UploadFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upload_files, "UPLOAD_FOLDERS", ())
    app = Starlette()
    upload_files.mount_upload_folders(app)
    (brought.directory / "a.jpg").write_bytes(b"x")
    client = TestClient(app)
    assert client.get("/_upload/thing/a.jpg").status_code == 403
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    assert client.get("/_upload/thing/a.jpg").content == b"x"


def test_the_path_tables_know_a_plugins_folder(brought: UploadFolder) -> None:
    picture = brought.directory / "cam" / "a.jpg"
    picture.parent.mkdir(parents=True)
    picture.write_bytes(b"x")
    assert vision_utils.get_image_url(picture) == "/_upload/thing/cam/a.jpg"
    # system-wide: any session resolves it, a missing leading slash too
    assert vision_utils.url_to_file_path("_upload/thing/cam/a.jpg", "b" * 32) == picture.resolve()
    assert vision_utils.resolve_outbound_attachment("/_upload/thing/cam/a.jpg", SID, "telegram") == (picture.resolve(), None)


def test_a_folder_not_sendable_is_not_attached(brought: UploadFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off",
                        lambda: [_Bringing("thing", brought._replace(sendable=False))])
    picture = brought.directory / "a.jpg"
    picture.parent.mkdir(parents=True)
    picture.write_bytes(b"x")
    assert vision_utils.url_to_file_path("/_upload/thing/a.jpg", SID) == picture.resolve()
    path, error = vision_utils.resolve_outbound_attachment("/_upload/thing/a.jpg", SID, "telegram")
    assert path is None and error is not None


def test_a_sessions_folder_goes_with_its_chat(brought: UploadFolder, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(vision_utils, "UPLOAD_IMAGES_DIR", tmp_path / "images")
    assert brought.session_parent is not None
    mine, theirs = brought.session_parent / SID / "a.jpg", brought.session_parent / ("b" * 32) / "a.jpg"
    free = brought.directory / "motion" / "a.jpg"
    for path in (mine, theirs, free):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    assert vision_utils.cleanup_session_images(SID) == 1
    assert not mine.exists() and theirs.exists() and free.exists()


@pytest.mark.parametrize("folder", [
    UploadFolder("/_upload/images", Path("/x"), "other_name", True),       # a URL path of the core's
    UploadFolder("/_upload/other", Path("/x"), "session_audio", True),     # a route name of the core's
])
def test_a_folder_named_like_one_of_the_core_is_an_error(monkeypatch: pytest.MonkeyPatch, folder: UploadFolder) -> None:
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: [_Bringing("thing", folder)])
    with pytest.raises(RuntimeError, match="a name of the core's"):
        upload_files.plugin_upload_folders()


def test_one_folder_brought_by_two_plugins_is_an_error(brought: UploadFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off",
                        lambda: [_Bringing("one", brought), _Bringing("two", brought)])
    with pytest.raises(RuntimeError, match="brought by both plugins 'one' and 'two'"):
        upload_files.plugin_upload_folders()


@pytest.mark.parametrize(("path", "why"), [
    ("/elsewhere/thing", "no folder of its own under /_upload/"),
    ("/_upload", "no folder of its own under /_upload/"),
    ("/_upload/", "no folder of its own under /_upload/"),
    ("/_upload/thing/", "no folder of its own under /_upload/"),
    ("/_upload/images/thing", "overlaps '/_upload/images'"),          # inside a folder of the core's
])
def test_a_plugins_folder_lies_under_upload_and_apart_from_the_cores(
    monkeypatch: pytest.MonkeyPatch, path: str, why: str,
) -> None:
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off",
                        lambda: [_Bringing("thing", UploadFolder(path, Path("/x"), "thing_files", True))])
    with pytest.raises(RuntimeError, match=why):
        upload_files.plugin_upload_folders()


@pytest.mark.parametrize(("first", "second"), [("/_upload/thing", "/_upload/thing/inner"),
                                               ("/_upload/thing/inner", "/_upload/thing")])
def test_folders_of_two_plugins_that_overlap_are_an_error(monkeypatch: pytest.MonkeyPatch, first: str, second: str) -> None:
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: [
        _Bringing("one", UploadFolder(first, Path("/x"), "one_files", True)),
        _Bringing("two", UploadFolder(second, Path("/y"), "two_files", True)),
    ])
    with pytest.raises(RuntimeError, match=f"'{second}' overlaps '{first}'"):
        upload_files.plugin_upload_folders()


def test_a_folder_next_to_another_with_the_same_beginning_is_no_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    folder = UploadFolder("/_upload/images2", Path("/x"), "images2", True)
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: [_Bringing("thing", folder)])
    assert upload_files.plugin_upload_folders() == [folder]

