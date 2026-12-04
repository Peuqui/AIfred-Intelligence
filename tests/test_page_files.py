"""/_page/<token>/<area>/<path> (lib/page_files): a page reads the files next to itself without the login cookie."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from aifred.lib import upload_files
from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username
from aifred.lib.config import PAGE_CSP
from aifred.lib.page_files import make_token


@pytest.fixture()
def areas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folders = tuple(
        upload_files.UploadFolder(f"/_upload/{name}", tmp_path / name, f"{name}_files", True, page_area=name)
        for name in ("documents", "chat_output")
    )
    monkeypatch.setattr(upload_files, "UPLOAD_FOLDERS", folders)
    monkeypatch.setattr(upload_files, "plugin_upload_folders", list)
    docs = tmp_path / "documents"
    (docs / "a" / "glb").mkdir(parents=True)
    (docs / "b").mkdir()
    (docs / "a" / "show.html").write_text("<p>a</p>")
    (docs / "a" / "glb" / "teil.glb").write_bytes(b"glTF-a")
    (docs / "b" / "secret.glb").write_bytes(b"glTF-b")
    (docs / "b" / "other.html").write_text("<p>b</p>")
    return tmp_path


@pytest.fixture()
def client(areas: Path) -> TestClient:
    app = Starlette()
    upload_files.mount_upload_folders(app)
    return TestClient(app, follow_redirects=False)


def _login(client: TestClient) -> None:
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))


def test_a_page_with_the_cookie_is_redirected_to_its_page_address(client: TestClient) -> None:
    _login(client)
    response = client.get("/_upload/documents/a/show.html")
    assert response.status_code == 307
    # relative to the request, so it holds behind a proxy prefix; resolved it is /_page/<token>/documents/a/show.html
    assert response.headers["location"].startswith("../../../_page/")
    followed = client.get(response.headers["location"].replace("../../../", "/", 1))
    assert followed.status_code == 200 and followed.text == "<p>a</p>"


def test_the_file_viewer_opens_a_page_of_an_area_at_its_page_address(areas: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The viewer's preview (/api/files/<area>/preview) showed a page itself, where it could not read its neighbours."""
    from urllib.parse import urljoin

    from aifred.lib import file_areas
    from aifred.lib.api.app import api_app
    from aifred.lib.file_areas import FileArea

    monkeypatch.setitem(file_areas.AREAS, "docs", FileArea(lambda: str(areas / "documents"), frozenset({"preview"})))
    with TestClient(api_app, follow_redirects=False) as viewer:
        _login(viewer)
        response = viewer.get("/files/docs/preview", params={"path": "docs://a/show.html"})
        picture = viewer.get("/files/docs/preview", params={"path": "docs://a/glb/teil.glb"})
    assert response.status_code == 307
    page = urljoin("http://aifred/files/docs/preview", response.headers["location"])
    assert page.startswith("http://aifred/_page/") and page.endswith("/documents/a/show.html")
    assert picture.status_code == 200 and picture.content == b"glTF-a"


def test_a_page_without_the_cookie_stays_forbidden(client: TestClient) -> None:
    assert client.get("/_upload/documents/a/show.html").status_code == 403


def test_other_files_are_not_redirected(client: TestClient) -> None:
    _login(client)
    response = client.get("/_upload/documents/a/glb/teil.glb")
    assert response.status_code == 200 and response.content == b"glTF-a"


def test_the_token_reads_the_files_below_the_pages_folder_without_cookie(client: TestClient) -> None:
    token = make_token("ki", "documents", "a")
    response = client.get(f"/_page/{token}/documents/a/glb/teil.glb")
    assert response.status_code == 200 and response.content == b"glTF-a"
    assert response.headers["access-control-allow-origin"] == "*"


def test_a_page_over_the_page_address_is_isolated_like_before(client: TestClient) -> None:
    token = make_token("ki", "documents", "a")
    response = client.get(f"/_page/{token}/documents/a/show.html")
    assert response.headers["content-security-policy"] == PAGE_CSP
    assert response.headers["access-control-allow-origin"] == "*"


def test_a_token_does_not_open_another_folder(client: TestClient) -> None:
    token = make_token("ki", "documents", "a")
    assert client.get(f"/_page/{token}/documents/b/secret.glb").status_code == 403


def test_a_token_does_not_open_another_area(client: TestClient, areas: Path) -> None:
    (areas / "chat_output" / "a").mkdir(parents=True)
    (areas / "chat_output" / "a" / "x.glb").write_bytes(b"x")
    token = make_token("ki", "documents", "a")
    assert client.get(f"/_page/{token}/chat_output/a/x.glb").status_code == 403


def test_a_token_does_not_leave_its_folder_by_dotdot(client: TestClient) -> None:
    token = make_token("ki", "documents", "a")
    assert client.get(f"/_page/{token}/documents/a/../b/secret.glb").status_code == 403
    assert client.get(f"/_page/{token}/documents/a/%2e%2e/b/secret.glb").status_code == 403


def test_a_symlink_out_of_the_folder_is_refused(client: TestClient, areas: Path) -> None:
    (areas / "documents" / "a" / "link.glb").symlink_to(areas / "documents" / "b" / "secret.glb")
    token = make_token("ki", "documents", "a")
    assert client.get(f"/_page/{token}/documents/a/link.glb").status_code == 403


def test_a_symlink_to_a_folder_outside_the_area_is_refused(client: TestClient, areas: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (outside / "o.txt").write_text("outside")
    (areas / "documents" / "a" / "out").symlink_to(outside)
    token = make_token("ki", "documents", "a")
    assert client.get(f"/_page/{token}/documents/a/out/o.txt").status_code == 403


def test_a_forged_token_is_refused(client: TestClient) -> None:
    token = make_token("ki", "documents", "a")
    payload, expires, mac = token.split(".")
    assert client.get(f"/_page/{payload}.{expires}.{'0' * len(mac)}/documents/a/glb/teil.glb").status_code == 403
    assert client.get(f"/_page/{payload}.{int(expires) + 99}.{mac}/documents/a/glb/teil.glb").status_code == 403
    assert client.get("/_page/nonsense/documents/a/glb/teil.glb").status_code == 403


def test_the_login_cookie_is_no_page_token(client: TestClient) -> None:
    assert client.get(f"/_page/{sign_username('ki')}/documents/a/glb/teil.glb").status_code == 403


def test_an_expired_token_is_refused(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    token = make_token("ki", "documents", "a")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 400 * 86400)
    assert client.get(f"/_page/{token}/documents/a/glb/teil.glb").status_code == 403


def test_the_page_address_only_reads(client: TestClient) -> None:
    token = make_token("ki", "documents", "a")
    assert client.post(f"/_page/{token}/documents/a/glb/teil.glb", content=b"x").status_code == 405
