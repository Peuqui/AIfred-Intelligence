"""The file requester's server (lib/api/files.py, VueFinder's contract) on a temporary area: listing, folders,
rename, delete (a link loses only itself, a folder its content without following links), copy and move, upload
without overwriting, search with VueFinder's size filter, links only to folders inside the area, nothing outside
the area or beyond its actions."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from httpx2 import Response
from starlette.testclient import TestClient

from aifred.lib import file_areas
from aifred.lib.file_areas import ACTIONS, FileArea


@pytest.fixture
def area(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "sandbox"
    (root / "Hörbücher" / "Kafka").mkdir(parents=True)
    (root / "Hörbücher" / "Kafka" / "Prozess.mp3").write_bytes(b"x" * 2048)
    (root / "Musik").mkdir()
    (root / "Musik" / "gross.flac").write_bytes(b"y" * (11 << 20))
    outside = tmp_path / "draussen"
    outside.mkdir()
    (outside / "geheim.txt").write_text("geheim", encoding="utf-8")
    (root / "Ausgang").symlink_to(outside)          # an admin's mount: may point out, may not be the target of a new link
    monkeypatch.setitem(file_areas.AREAS, "test", FileArea(lambda: str(root), ACTIONS))
    monkeypatch.setitem(file_areas.AREAS, "lesen", FileArea(lambda: str(root), frozenset({"preview", "download", "search"})))
    yield root


@pytest.fixture
def client(area: Path) -> Iterator[TestClient]:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    with TestClient(api_app) as test_client:
        test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        yield test_client


def _names(listing: dict) -> list[str]:
    return [entry["basename"] for entry in listing["files"]]


def test_a_folder_lists_folders_first_with_vuefinders_fields(client: TestClient) -> None:
    root = client.get("/files/test").json()
    assert root["dirname"] == "test://" and root["storages"] == ["test"]
    assert _names(root) == ["Ausgang", "Hörbücher", "Musik"]
    kafka = client.get("/files/test", params={"path": "test://Hörbücher/Kafka"}).json()
    entry = kafka["files"][0]
    assert (entry["path"], entry["dir"], entry["type"], entry["extension"], entry["file_size"]) == (
        "test://Hörbücher/Kafka/Prozess.mp3", "test://Hörbücher/Kafka", "file", "mp3", 2048,
    )
    assert entry["mime_type"] == "audio/mpeg"


def test_folders_are_made_renamed_and_never_overwritten(client: TestClient, area: Path) -> None:
    made = client.post("/files/test/create-folder", json={"path": "test://", "name": "Neu"}).json()
    assert "Neu" in _names(made) and (area / "Neu").is_dir()
    assert client.post("/files/test/create-folder", json={"path": "test://", "name": "Neu"}).status_code == 409
    assert client.post("/files/test/create-folder", json={"path": "test://", "name": "a/b"}).status_code == 422
    renamed = client.post("/files/test/rename", json={"path": "test://", "item": "test://Neu", "name": "Hörspiele"}).json()
    assert "Hörspiele" in _names(renamed) and not (area / "Neu").exists()


def test_deleting_a_link_keeps_its_target_and_a_folder_goes_with_its_content(client: TestClient, area: Path) -> None:
    result = client.post("/files/test/delete", json={"path": "test://", "items": [
        {"path": "test://Ausgang", "type": "dir"}, {"path": "test://Hörbücher", "type": "dir"},
    ]}).json()
    assert sorted(entry["basename"] for entry in result["deleted"]) == ["Ausgang", "Hörbücher"]
    assert _names(result) == ["Musik"]
    assert (area.parent / "draussen" / "geheim.txt").read_text(encoding="utf-8") == "geheim"
    assert client.post("/files/test/delete", json={"path": "test://", "items": [{"path": "test://", "type": "dir"}]}).status_code == 422


def test_copy_and_move_stay_in_the_area_and_refuse_a_name_in_use(client: TestClient, area: Path) -> None:
    client.post("/files/test/copy", json={"sources": ["test://Hörbücher/Kafka"], "destination": "test://Musik"})
    assert (area / "Musik" / "Kafka" / "Prozess.mp3").is_file() and (area / "Hörbücher" / "Kafka").is_dir()
    assert client.post("/files/test/copy", json={"sources": ["test://Hörbücher/Kafka"], "destination": "test://Musik"}).status_code == 409
    client.post("/files/test/move", json={"sources": ["test://Musik/gross.flac"], "destination": "test://Hörbücher"})
    assert (area / "Hörbücher" / "gross.flac").is_file() and not (area / "Musik" / "gross.flac").exists()
    assert client.post("/files/test/move", json={"sources": ["test://Hörbücher"], "destination": "test://Hörbücher/Kafka"}).status_code == 422


def test_an_upload_lands_in_the_folder_and_overwrites_nothing(client: TestClient, area: Path) -> None:
    sent = client.post("/files/test/upload", data={"path": "test://Musik"}, files={"file": ("neu.ogg", b"ogg")})
    assert sent.status_code == 200 and (area / "Musik" / "neu.ogg").read_bytes() == b"ogg"
    again = client.post("/files/test/upload", data={"path": "test://Musik"}, files={"file": ("neu.ogg", b"anders")})
    assert again.status_code == 409 and (area / "Musik" / "neu.ogg").read_bytes() == b"ogg"


def test_search_finds_names_below_and_filters_by_size(client: TestClient) -> None:
    deep = client.get("/files/test/search", params={"path": "test://", "filter": "PROZ", "deep": "1"}).json()
    assert [entry["path"] for entry in deep["files"]] == ["test://Hörbücher/Kafka/Prozess.mp3"]
    flat = client.get("/files/test/search", params={"path": "test://", "filter": "proz"}).json()
    assert flat["files"] == []
    large = client.get("/files/test/search", params={"path": "test://", "filter": "", "deep": "1", "size": "large"}).json()
    assert [entry["basename"] for entry in large["files"]] == ["gross.flac"]


def test_a_link_points_only_to_a_folder_inside_the_area(client: TestClient, area: Path) -> None:
    made = client.post("/files/test/symlink", json={"path": "test://Musik", "name": "Kafka-Link", "target": "test://Hörbücher/Kafka"}).json()
    assert "Kafka-Link" in _names(made)
    assert (area / "Musik" / "Kafka-Link").resolve() == (area / "Hörbücher" / "Kafka").resolve()
    out = client.post("/files/test/symlink", json={"path": "test://", "name": "Raus", "target": "test://Ausgang"})
    assert out.status_code == 422 and not (area / "Raus").exists()      # a folder reached through a link leading out


def test_nothing_outside_the_area_and_no_action_it_does_not_allow(client: TestClient) -> None:
    assert client.get("/files/test", params={"path": "test://../draussen"}).status_code == 422
    assert client.get("/files/test", params={"path": "lesen://Musik"}).status_code == 422     # another area's path
    assert client.get("/files/nirgends").status_code == 404
    assert client.post("/files/lesen/create-folder", json={"path": "lesen://", "name": "X"}).status_code == 403
    assert client.get("/files/lesen/download", params={"path": "lesen://Hörbücher/Kafka/Prozess.mp3"}).content == b"x" * 2048
    preview = client.get("/files/lesen/preview", params={"path": "lesen://Hörbücher/Kafka/Prozess.mp3"})
    assert preview.headers["content-type"] == "audio/mpeg" and preview.headers["content-disposition"].startswith("inline")


def test_the_requester_learns_root_and_actions_of_the_area(client: TestClient, area: Path) -> None:
    assert client.get("/files/lesen/info").json() == {"root": str(area), "actions": ["download", "preview", "search"]}


def test_the_voices_area_is_the_tts_suites_folder_and_takes_no_links(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    voices = tmp_path / "voices"
    (voices / "Sokrates").mkdir(parents=True)
    monkeypatch.setattr("aifred.lib.tts_client.get_tts_client", lambda: SimpleNamespace(voices_dir=lambda: voices))
    assert _names(client.get("/files/voices").json()) == ["Sokrates"]
    assert "symlink" not in client.get("/files/voices/info").json()["actions"]
    refused = client.post("/files/voices/symlink", json={"path": "voices://", "name": "x", "target": "voices://Sokrates"})
    assert refused.status_code == 403 and not (voices / "x").exists()


def test_a_sessions_chat_outputs_open_only_for_its_owner(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import config, session_storage

    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path / "sessions")
    (tmp_path / "sessions").mkdir()
    session_storage._session_meta_cache.clear()
    monkeypatch.setattr(config, "CHAT_OUTPUT_DIR", tmp_path / "chat_output")
    mine, theirs = "a" * 32, "b" * 32
    session_storage.save_session(mine, {"data": {"chat_history": []}}, owner="ki")
    session_storage.save_session(theirs, {"data": {"chat_history": []}}, owner="anderer")
    (tmp_path / "chat_output" / mine).mkdir(parents=True)
    (tmp_path / "chat_output" / mine / "plot-1a2b3c.png").write_bytes(b"png")
    listing = client.get(f"/files/chat-output-{mine}").json()
    assert _names(listing) == ["plot-1a2b3c.png"] and listing["dirname"] == f"chat-output-{mine}://"
    assert client.get(f"/files/chat-output-{theirs}").status_code == 404          # someone else's session
    assert client.get("/files/chat-output-keine-sitzung").status_code == 404
    upload = client.post(f"/files/chat-output-{mine}/upload", data={"path": f"chat-output-{mine}://"}, files={"file": ("x.txt", b"x")})
    assert upload.status_code == 403                                            # only the tools make outputs
    session_storage._session_meta_cache.clear()


def test_the_documents_area_changes_through_the_file_manager_so_the_index_follows(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aifred.lib import config, document_indexing, file_manager
    from aifred.lib.file_manager import FileOpResult

    documents = tmp_path / "documents"
    (documents / "Akten").mkdir(parents=True)
    (documents / "Akten" / "brief.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(config, "DOCUMENTS_DIR", documents)
    calls: list[tuple] = []

    done = FileOpResult(True, "ok")

    def record(name: str, result: FileOpResult = done):
        async def asynchronous(*args, **kwargs):
            calls.append((name, args))
            return result

        def synchronous(*args, **kwargs):
            calls.append((name, args))
            return result
        return asynchronous if name.startswith("delete") else synchronous

    for name in ("rename", "move_file", "copy_file", "create_folder", "delete_file", "delete_folder"):
        monkeypatch.setattr(file_manager, name, record(name))
    monkeypatch.setattr(file_manager, "save_upload", record("save_upload", FileOpResult(True, "ok", {"rel_path": "Akten/neu.pdf"})))
    monkeypatch.setattr(document_indexing, "queue_files", lambda items: calls.append(("queue_files", tuple(items))))
    monkeypatch.setattr(document_indexing, "local_item", lambda path: path)

    assert _names(client.get("/files/documents", params={"path": "documents://Akten"}).json()) == ["brief.pdf"]
    client.post("/files/documents/rename", json={"path": "documents://Akten", "item": "documents://Akten/brief.pdf", "name": "antwort.pdf"})
    client.post("/files/documents/delete", json={"path": "documents://", "items": [{"path": "documents://Akten", "type": "dir"}]})
    client.post("/files/documents/upload", data={"path": "documents://Akten"}, files={"file": ("neu.pdf", b"%PDF")})
    assert [call[0] for call in calls] == ["rename", "delete_folder", "save_upload", "queue_files"]
    assert calls[0][1] == ("Akten", "brief.pdf", "antwort.pdf") and calls[1][1] == ("", "Akten")
    assert calls[3][1] == ("Akten/neu.pdf",)
    assert "symlink" not in client.get("/files/documents/info").json()["actions"]


def test_a_refusal_of_the_file_manager_reaches_the_requester_in_words(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aifred.lib import config, file_manager
    from aifred.lib.file_manager import FileOpResult
    from aifred.lib.user_error import Invalid

    monkeypatch.setattr(config, "DOCUMENTS_DIR", tmp_path)
    refusal = Invalid("type_not_allowed", name="x.exe", type=".exe", allowed=".pdf")
    monkeypatch.setattr(file_manager, "save_upload", lambda *_args: FileOpResult(False, str(refusal), {}, refusal))
    answer = client.post("/files/documents/upload", data={"path": "documents://"}, files={"file": ("x.exe", b"MZ")})
    assert answer.status_code == 422 and "x.exe" in answer.json()["detail"]


def test_the_text_of_an_area_file_is_read_by_the_index_parsers(client: TestClient, area: Path) -> None:
    (area / "Notiz.md").write_text("Erst denken", encoding="utf-8")
    text = client.get("/files/test/text", params={"path": "test://Notiz.md"})
    assert text.status_code == 200 and text.json() == {"name": "Notiz.md", "text": "Erst denken"}
    assert client.get("/files/test/text", params={"path": "test://Musik/gross.flac"}).status_code == 422     # no parser
    assert client.get("/files/test/text", params={"path": "test://Musik"}).status_code == 422                # a folder
    assert client.get("/files/test/text", params={"path": "test://../x.md"}).status_code in (403, 422)       # outside the area
    assert client.get("/files/test/text", params={"path": "andere://Notiz.md"}).status_code == 422
    assert client.get("/files/lesen/text", params={"path": "lesen://Notiz.md"}).status_code == 200          # "preview" is the action


def test_a_damaged_area_file_has_a_reason_instead_of_a_text(client: TestClient, area: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import document_store

    def damaged(_file: Path) -> str:
        raise ValueError("kein gültiges Archiv")

    (area / "Kaputt.md").write_text("x", encoding="utf-8")
    monkeypatch.setitem(document_store.PARSERS, ".md", damaged)
    refused = client.get("/files/test/text", params={"path": "test://Kaputt.md"})
    assert refused.status_code == 422 and "kein gültiges Archiv" in refused.json()["detail"]


def test_the_text_needs_the_preview_action(client: TestClient, area: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (area / "Notiz.md").write_text("x", encoding="utf-8")
    monkeypatch.setitem(file_areas.AREAS, "ohne", FileArea(lambda: str(area), frozenset({"download"})))
    assert client.get("/files/ohne/text", params={"path": "ohne://Notiz.md"}).status_code == 403


def test_an_area_shows_a_page_isolated_and_media_inline_with_its_type(client: TestClient, area: Path) -> None:
    from aifred.lib.config import PAGE_CSP

    (area / "Seite.html").write_text("<p>Hallo</p>", encoding="utf-8")
    page = client.get("/files/test/preview", params={"path": "test://Seite.html"})
    assert page.text == "<p>Hallo</p>" and page.headers["content-security-policy"] == PAGE_CSP
    assert page.headers["content-disposition"].startswith("inline")
    music = client.get("/files/test/preview", params={"path": "test://Hörbücher/Kafka/Prozess.mp3"})
    assert music.headers["content-type"] == "audio/mpeg" and music.headers["content-disposition"].startswith("inline")
    assert "content-security-policy" not in music.headers


def test_an_area_file_of_a_text_type_without_a_parser_previews_as_raw_text(client: TestClient, area: Path) -> None:
    (area / "skript.py").write_text("print(1)\n", encoding="utf-8")
    assert client.get("/files/test/text", params={"path": "test://skript.py"}).json() == {"name": "skript.py", "text": "print(1)\n"}


def test_the_documents_area_lists_each_files_place_in_the_index_as_the_documents_page_does(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aifred.lib import config, file_manager

    documents = tmp_path / "documents"
    (documents / "Akten").mkdir(parents=True)
    (documents / "Akten" / "brief.pdf").write_bytes(b"%PDF")
    (documents / "Akten" / "neu.md").write_text("x", encoding="utf-8")
    (documents / "Akten" / "bild.png").write_bytes(b"png")           # no parser
    (documents / "Akten" / "Unter").mkdir()
    monkeypatch.setattr(config, "DOCUMENTS_DIR", documents)
    monkeypatch.setattr(file_manager, "DOCUMENTS_DIR", documents)
    calls: list[int] = []

    def indexed() -> dict[str, int]:                                   # a stand-in for the index (one query per listing)
        calls.append(1)
        return {"Akten/brief.pdf": 7}

    monkeypatch.setattr(file_manager, "chunks_per_document", indexed)
    files = {entry["basename"]: entry for entry in client.get("/files/documents", params={"path": "documents://Akten"}).json()["files"]}
    assert {name: (entry["indexable"], entry["index_chunks"]) for name, entry in files.items()} == {
        "brief.pdf": (True, 7), "neu.md": (True, 0), "bild.png": (False, 0), "Unter": (False, 0),
    }
    page = {item["name"]: item for item in file_manager.list_directory("Akten").metadata["items"]}
    assert all((page[name]["indexable"], page[name]["chunks"]) == (entry["indexable"], entry["index_chunks"]) for name, entry in files.items())
    assert len(calls) == 2                                              # one per listing (this one and the page's), not per file
    found = client.get("/files/documents/search", params={"path": "documents://", "filter": "brief", "deep": "1"}).json()["files"]
    assert [(entry["indexable"], entry["index_chunks"]) for entry in found] == [(True, 7)]


def test_an_area_without_an_index_lists_no_index_state(client: TestClient) -> None:
    entries = client.get("/files/test/search", params={"path": "test://", "filter": "", "deep": "1"}).json()["files"]
    assert entries and all(entry["indexable"] is False and entry["index_chunks"] == 0 for entry in entries)


def test_the_reading_ways_are_methods_of_the_areas_ops(area: Path) -> None:
    import asyncio

    from functools import partial

    from aifred.lib.file_ops import FolderOps
    from aifred.lib.page_files import PageOpener
    from aifred.lib.user_error import Invalid

    (area / "Notiz.md").write_text("Erst denken", encoding="utf-8")
    ops = FolderOps(str(area))
    view = partial(ops.view, opener=PageOpener("ki", b"/files/test/preview"))
    assert asyncio.run(ops.text("Notiz.md")).text == "Erst denken"
    assert asyncio.run(view("Notiz.md")).headers["content-disposition"].startswith("inline")
    assert asyncio.run(ops.download("Notiz.md")).headers["content-disposition"].startswith("attachment")
    for read in (view, ops.download, ops.text):
        with pytest.raises(Invalid):                                    # a folder is no file
            asyncio.run(read("Musik"))


def _zip(response: Response) -> zipfile.ZipFile:
    assert response.status_code == 200
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_a_folder_downloads_as_one_zip_named_like_it_with_all_below_it(client: TestClient, area: Path) -> None:
    (area / "Hörbücher" / "Notiz äöü.txt").write_text("Grüße", encoding="utf-8")
    (area / "Hörbücher" / "leer").mkdir()
    response = client.get("/files/test/download-folder", params={"path": "test://Hörbücher"})
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == "attachment; filename*=UTF-8''H%C3%B6rb%C3%BCcher.zip"
    archive = _zip(response)
    assert sorted(archive.namelist()) == [
        "Hörbücher/", "Hörbücher/Kafka/", "Hörbücher/Kafka/Prozess.mp3", "Hörbücher/Notiz äöü.txt", "Hörbücher/leer/",
    ]
    assert archive.read("Hörbücher/Kafka/Prozess.mp3") == b"x" * 2048
    # Compressed, not stored: ZipInfo.from_file brings "stored" along (STL and STEP shrink a lot).
    assert archive.getinfo("Hörbücher/Kafka/Prozess.mp3").compress_type == zipfile.ZIP_DEFLATED
    assert archive.read("Hörbücher/Notiz äöü.txt").decode("utf-8") == "Grüße"


def test_the_zip_of_the_root_is_named_like_the_area_folder_and_never_follows_a_link_out(client: TestClient, area: Path) -> None:
    (area / "Hörbücher" / "heimlich.txt").symlink_to(area.parent / "draussen" / "geheim.txt")
    (area / "Hörbücher" / "innen.txt").symlink_to(area / "Musik" / "gross.flac")
    archive = _zip(client.get("/files/test/download-folder"))
    names = archive.namelist()
    assert all(name.startswith("sandbox/") for name in names)
    assert not any("geheim" in name or "heimlich" in name or "Ausgang" in name for name in names)
    assert "sandbox/Musik/gross.flac" in names and "sandbox/Hörbücher/Kafka/Prozess.mp3" in names
    assert "sandbox/Hörbücher/innen.txt" in names


def test_a_folder_zip_needs_the_action_and_a_folder(client: TestClient, area: Path) -> None:
    assert client.get("/files/lesen/download-folder", params={"path": "lesen://Musik"}).status_code == 403
    assert client.get("/files/test/download-folder", params={"path": "test://gibt-es-nicht"}).status_code == 404
    assert client.get("/files/test/download-folder", params={"path": "test://Musik/gross.flac"}).status_code == 422
    assert client.get("/files/test/download-folder", params={"path": "test://../draussen"}).status_code == 422
    assert "download_folder" in client.get("/files/test/info").json()["actions"]
