"""AuthenticatedStaticFiles: serves only with a valid login cookie."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from aifred.lib.auth import sign_username
from aifred.lib.authenticated_static import AuthenticatedStaticFiles
from aifred.lib.auth import USERNAME_COOKIE_NAME


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    (tmp_path / "secret.jpg").write_bytes(b"\xff\xd8\xff\xe0imagedata")
    app = Starlette()
    app.mount("/_upload/vigilantia", AuthenticatedStaticFiles(directory=str(tmp_path)))
    return TestClient(app)


def test_rejects_without_cookie(client: TestClient) -> None:
    resp = client.get("/_upload/vigilantia/secret.jpg")
    assert resp.status_code == 403


def test_rejects_forged_cookie(client: TestClient) -> None:
    client.cookies.set(USERNAME_COOKIE_NAME, "admin.deadbeef")  # wrong signature
    resp = client.get("/_upload/vigilantia/secret.jpg")
    assert resp.status_code == 403


def test_serves_with_valid_cookie(client: TestClient) -> None:
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    resp = client.get("/_upload/vigilantia/secret.jpg")
    assert resp.status_code == 200
    assert resp.content == b"\xff\xd8\xff\xe0imagedata"


def test_missing_file_still_needs_auth_first(client: TestClient) -> None:
    # No cookie → 403 even for a non-existent path (don't leak existence).
    resp = client.get("/_upload/vigilantia/nope.jpg")
    assert resp.status_code == 403


def test_a_page_opens_sandboxed_however_it_is_reached(client: TestClient, tmp_path: Path) -> None:
    # 18.11.2026: a page an agent wrote, opened by a link under /_upload/, ran with the login cookie.
    from aifred.lib.config import PAGE_SANDBOX

    (tmp_path / "spiel.html").write_text("<script>fetch('/api/sessions')</script>")
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    page = client.get("/_upload/vigilantia/spiel.html")
    assert page.status_code == 200 and page.headers["content-security-policy"] == PAGE_SANDBOX
    # Anything else is served as before.
    assert "content-security-policy" not in client.get("/_upload/vigilantia/secret.jpg").headers


def test_every_upload_folder_needs_the_login_except_shared_previews(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import upload_files
    from aifred.lib.config import DATA_DIR

    # The core's folders and the plugins' re-rooted under tmp_path, so nothing lands in the tests' data folder.
    def rooted(entries: list[upload_files.UploadFolder]) -> list[upload_files.UploadFolder]:
        return [entry._replace(directory=tmp_path / entry.directory.relative_to(DATA_DIR)) for entry in entries]

    core, brought = rooted(list(upload_files.UPLOAD_FOLDERS)), rooted(upload_files.plugin_upload_folders())
    monkeypatch.setattr(upload_files, "UPLOAD_FOLDERS", tuple(core))
    monkeypatch.setattr(upload_files, "plugin_upload_folders", lambda: brought)
    app = Starlette()
    upload_files.mount_upload_folders(app)
    client = TestClient(app)
    for entry in (*core, *brought):
        (entry.directory / "file.txt").write_text(entry.name)
        expected = 403 if entry.needs_login else 200
        assert client.get(f"{entry.path}/file.txt").status_code == expected, entry.path
    assert [entry.path for entry in (*core, *brought) if not entry.needs_login] == ["/_upload/html_preview"]
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    assert client.get("/_upload/audio/file.txt").text == "session_audio"
