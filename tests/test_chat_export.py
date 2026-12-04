"""The chat export (lib/chat_export.py, POST /api/sessions/{id}/export): one standalone HTML file of a session.

Until 08.11.2026 only the Reflex interface could export (state/_export_mixin.py); the Vue app had nothing. The port
heads a reply with the agent's own name (the old export knew Sokrates and Salomo by name), keeps an embedded page
of the output isolated (without the attribute its script ran in AIfred's origin) and writes the page's /vendor/ libraries
into it (a standalone file has no server behind it).
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from aifred.lib import audio_processing, config, formatting, session_storage, vision_utils
from aifred.lib.api.app import api_app
from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username
from aifred.lib.chat_export import _download_name, export_session

SESSION = "a" * 32
OTHER = "b" * 32
PLOT = b"\x89PNG\r\n\x1a\nplot"
WAV = b"RIFFwave"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path / "sessions")
    monkeypatch.setattr(config, "CHAT_OUTPUT_DIR", tmp_path / "chat_output")
    monkeypatch.setattr(config, "DOCUMENTS_DIR", tmp_path / "documents")
    monkeypatch.setattr(config, "VENDOR_DIR", tmp_path / "vendor")
    monkeypatch.setattr(formatting, "_HTML_PREVIEW_DIR", tmp_path / "html_preview")
    monkeypatch.setattr(vision_utils, "UPLOAD_IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(audio_processing, "SESSION_AUDIO_DIR", tmp_path / "audio")
    (tmp_path / "sessions").mkdir()
    session_storage._session_meta_cache.clear()

    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "d3.min.js").write_text('var d3={version:"7"};var s="</script>";')
    output = tmp_path / "chat_output" / SESSION
    output.mkdir(parents=True)
    (output / "page-1.html").write_text('<script src="/vendor/d3.min.js"></script><p id="out">3D</p>')
    (output / "plot-1.png").write_bytes(PLOT)
    foreign = tmp_path / "chat_output" / OTHER
    foreign.mkdir()
    (foreign / "page-2.html").write_text("<p>fremd</p>")
    (tmp_path / "documents" / "Projekt").mkdir(parents=True)
    (tmp_path / "documents" / "Projekt" / "Mein Plan.html").write_text("<p>aus den Dokumenten</p>")
    (tmp_path / "images" / SESSION).mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (4, 4), "red").save(tmp_path / "images" / SESSION / "foto.jpg")
    (tmp_path / "audio" / SESSION).mkdir(parents=True)
    (tmp_path / "audio" / SESSION / "reply.wav").write_bytes(WAV)

    session_storage.create_empty_session(SESSION, owner="ki")
    session_storage.create_empty_session(OTHER, owner="lord")
    reply = (
        "Hier die **Antwort**.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n"
        "<details><summary>💭 Denkprozess</summary>überlegt</details>\n\n"
        f'<details data-output><summary>📊</summary><iframe src="/_upload/chat_output/{SESSION}/page-1.html" '
        'sandbox="allow-scripts" loading="lazy"></iframe></details>\n\n'
        f'<iframe src="/_upload/chat_output/{OTHER}/page-2.html" sandbox="allow-scripts"></iframe>\n\n'
        '<details data-output><summary>📊</summary><iframe src="/_upload/documents/Projekt/Mein%20Plan.html" '
        'sandbox="allow-scripts" loading="lazy"></iframe></details>\n\n'
        f'<details data-output><summary>📊</summary><iframe src="/_upload/documents/../chat_output/{OTHER}/page-2.html" '
        'sandbox="allow-scripts" loading="lazy"></iframe></details>\n\n'
        f'<img src="/_upload/chat_output/{SESSION}/plot-1.png" alt="Plot" />'
    )
    session_storage.update_chat_data(SESSION, [
        {"role": "user", "content": "Was ist das? <script>x</script>",
         "metadata": {"images": [{"name": "foto.jpg", "url": f"/_upload/images/{SESSION}/foto.jpg"}]}},
        {"role": "assistant", "content": reply, "agent": "pater", "agent_display_name": "Pater Tuck",
         "agent_emoji": "🍺", "metadata": {"audio_urls": [f"/_upload/audio/{SESSION}/reply.wav"],
                                         "playback_rate": "1.25x"}},
    ], llm_history=[])
    session_storage.update_session_title(SESSION, "Ein Bild")
    yield tmp_path
    session_storage._session_meta_cache.clear()


def _page(world: Path) -> str:
    done = export_session(SESSION)
    assert done.messages == 2 and done.download_name == "AIfred-Chat-Ein_Bild.html"
    saved = world / "html_preview" / Path(done.url).name
    return saved.read_text(encoding="utf-8")


def test_the_page_holds_the_chat_with_its_markdown_and_the_bubbles_html(world: Path) -> None:
    page = _page(world)
    assert "🍺 Pater Tuck" in page and "Sokrates" not in page
    assert "<strong>Antwort</strong>" in page and "<table>" in page
    assert "<details><summary>💭 Denkprozess</summary>überlegt</details>" in page
    assert "@@" not in page                                        # every placeholder of the page is filled


def test_the_export_folds_with_the_mark_of_the_interface(world: Path) -> None:
    from aifred.theme import fold_mark_css

    assert fold_mark_css() in _page(world)


def test_images_audio_and_plots_are_in_the_file(world: Path) -> None:
    page = _page(world)
    assert 'src="data:image/jpeg;base64,' in page                  # the user's image, from the entry's metadata
    assert "Was ist das? &lt;script&gt;x&lt;/script&gt;" in page   # the user's text as typed: tags are text, not markup
    assert 'src="data:image/png;base64,' in page                   # the output's plot
    assert 'src="data:audio/wav;base64,' in page and "this.playbackRate=1.25" in page


def test_an_output_page_comes_with_its_library_and_stays_isolated(world: Path) -> None:
    page = _page(world)
    start = page.index("<iframe srcdoc=")
    frame = page[start:page.index(">", page.index('sandbox="', start))]
    assert 'sandbox="allow-scripts"' in frame
    assert "version" in frame and "/vendor/d3.min.js" not in frame
    assert "&lt;\\/script&gt;" in frame                            # the library's own "</script>" ends nothing


def test_a_page_of_the_documents_folder_is_embedded_as_well(world: Path) -> None:
    """A page write_file wrote is embedded in the bubble (document_tools); in the export it comes as its content, as an
    output page does: a frame on /_upload/documents/ leads nowhere in a file on its own."""
    page = _page(world)
    frames = [page[start:page.index(">", page.index('sandbox="', start))] for start in
              (index for index in range(len(page)) if page.startswith("<iframe srcdoc=", index))]
    assert any("aus den Dokumenten" in frame and 'sandbox="allow-scripts"' in frame for frame in frames)
    assert '<iframe src="/_upload/documents/Projekt/' not in page


def test_a_page_of_the_documents_folder_takes_the_files_next_to_it_into_the_export(world: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import upload_files

    documents = config.DOCUMENTS_DIR
    monkeypatch.setattr(upload_files, "UPLOAD_FOLDERS",
                        (upload_files.UploadFolder("/_upload/documents", documents, "docs", True, page_area="documents"),))
    (documents / "Projekt" / "glb").mkdir()
    (documents / "Projekt" / "glb" / "teil.glb").write_bytes(b"glTF-teil")
    (documents / "Projekt" / "Mein Plan.html").write_text('<p>aus den Dokumenten</p><script>load("glb/teil.glb")</script>')
    page = _page(world)
    assert "Z2xURi10ZWls" in page and "glb/teil.glb" not in page      # base64 of "glTF-teil"


def test_an_output_page_of_another_session_is_not_embedded(world: Path) -> None:
    page = _page(world)
    assert "fremd" not in page                                      # not read
    assert f'<iframe src="/_upload/chat_output/{OTHER}/' not in page   # nor left as a frame that loads it


def test_the_download_name_is_plain_ascii() -> None:
    assert _download_name("Bär: 🎩 Test/1") == "AIfred-Chat-Br__Test1.html"
    assert _download_name("") == "AIfred-Chat.html"


def test_the_api_exports_only_the_users_own_session_with_a_chat(world: Path) -> None:
    client = TestClient(api_app)
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    answer = client.post(f"/sessions/{SESSION}/export")
    assert answer.status_code == 200 and answer.json()["url"].startswith("/_upload/html_preview/")
    assert client.post(f"/sessions/{OTHER}/export").status_code == 404
    session_storage.update_chat_data(SESSION, [], llm_history=[])
    assert client.post(f"/sessions/{SESSION}/export").status_code == 422


def test_a_request_of_someone_else_is_headed_by_its_sender() -> None:
    """A job's task is a request (role "user", 23.11.2026): plain text under its sender, not under the user's name."""
    from aifred.lib.chat_export import _message

    job = {"role": "user", "agent": "scheduler", "agent_emoji": "⏰", "agent_display_name": "Horarium · Deal-Check",
           "content": "Prüfe **die** Preise.", "metadata": {}}
    page = _message(job, SESSION, "Peuqui", "de", lambda text: f"<md>{text}</md>")
    assert "⏰ Horarium · Deal-Check</div>" in page
    assert "Peuqui" not in page and "🙋" not in page and "<md>" not in page
    own = _message({"role": "user", "content": "Und?", "metadata": {}}, SESSION, "Peuqui", "de", lambda text: text)
    assert "Peuqui 🙋</div>" in own
