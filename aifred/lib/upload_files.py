"""The files AIfred serves under ``/_upload/``: one table for the app that serves them (aifred/server.py).

The core's folders are listed here; a tool plugin brings its own as ``upload_folders`` (a list of ``UploadFolder``),
served whether it is on or off, as its folders were before they were its. The same report feeds the path tables of
``vision_utils`` (a URL to its file and back, what a channel may send) and the cleanup of a session's chat.

Every folder needs the login cookie (``AuthenticatedStaticFiles``), except the shared HTML previews:
a share link is meant to be opened without an AIfred login; its content is published by a deliberate
action of the user, and from outside the reverse proxy's login still protects it.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from starlette.applications import Starlette
from starlette.staticfiles import StaticFiles

from .authenticated_static import AuthenticatedStaticFiles
from .config import CHAT_OUTPUT_DIR, DATA_DIR
from .page_files import PAGE_URL, PageFiles


class UploadFolder(NamedTuple):
    """A folder served under ``/_upload/``. The last four fields say what the core does with a plugin's folder; the
    core's own folders are in the path tables of ``vision_utils`` by hand (their URLs name the session).

    A plugin's folder is system-wide: any session resolves its URLs (``vision_utils.url_to_file_path``)."""

    path: str            # URL path
    directory: Path      # on disk
    name: str            # route name
    needs_login: bool
    session_parent: Path | None = None  # holds a folder per session (<session id>/), which goes with the session's chat
    sendable: bool = False              # a channel's send tool may attach its files (resolve_outbound_attachment)
    thumbnails: bool = False            # small pictures: a message's gallery shows them side by side in one paragraph
    films: bool = False                 # its films (.mp4): a chat bubble plays one where its text names it (film_folders)
    page_area: str | None = None        # its pages read the files next to them under /_page/<token>/<this name>/ (lib/page_files)


# Where every folder is served: the reverse proxy has its rule for this path (and for PAGE_URL, where a page reads its neighbours).
UPLOAD_URL = "/_upload"
# The URL of the local documents (data/documents/): a file's URL is this + its path in the folder.
DOCUMENTS_URL = f"{UPLOAD_URL}/documents"
# The URL of the chats' output folders (data/chat_output/<session>/, lib/chat_output.py).
CHAT_OUTPUT_URL = f"{UPLOAD_URL}/chat_output"

UPLOAD_FOLDERS = (
    # Uploads of the user (mobile camera, file picker).
    UploadFolder(f"{UPLOAD_URL}/images", DATA_DIR / "upload/images", "uploaded_images", True),
    # Shared chats (share_chat): opened by recipients without a login.
    UploadFolder(f"{UPLOAD_URL}/html_preview", DATA_DIR / "html_preview", "html_preview", False),
    # What the tools of a chat made (pages, plots, screenshots), a folder per session.
    UploadFolder(CHAT_OUTPUT_URL, CHAT_OUTPUT_DIR, "chat_output", True, page_area="chat_output"),
    # Segments of a reading (24 h cleanup). A speaking channel reads them from disk, not through this path.
    UploadFolder(f"{UPLOAD_URL}/tts_audio", DATA_DIR / "tts_audio", "tts_audio", True),
    # The audio a bubble keeps (replay); deleted with its session.
    UploadFolder(f"{UPLOAD_URL}/audio", DATA_DIR / "audio", "session_audio", True),
    # Documents of the document search (the most sensitive content).
    UploadFolder(DOCUMENTS_URL, DATA_DIR / "documents", "uploaded_documents", True, page_area="documents"),
)


def plugin_upload_folders() -> list[UploadFolder]:
    """Every folder the tool plugins bring (``upload_folders``), on or off, in the plugins' order.

    Raises:
        RuntimeError: a URL path that is no folder of its own under ``UPLOAD_URL``, one that lies inside another's or
        holds another (the core's or a plugin's), a URL path or route name two plugins bring or one of the core's:
        which folder a URL opens must not be chance.
    """
    from .plugin_registry import reported_by_tool_plugins

    def of_the_core(key: str) -> bool:
        return any(key in (core.path, core.name) for core in UPLOAD_FOLDERS)

    reported = reported_by_tool_plugins("upload_folders", "upload folder", lambda folder: (folder.path, folder.name),
                                        taken_by_core=of_the_core)
    folders = [folder for _owner, folder in reported]
    served = [core.path for core in UPLOAD_FOLDERS]
    for folder in folders:
        name = folder.path.removeprefix(f"{UPLOAD_URL}/")
        if name == folder.path or not name or name.endswith("/"):
            raise RuntimeError(f"upload folder '{folder.path}' is no folder of its own under {UPLOAD_URL}/")
        for other in served:
            if folder.path.startswith(f"{other}/") or other.startswith(f"{folder.path}/"):
                raise RuntimeError(f"upload folder '{folder.path}' overlaps '{other}'")
        served.append(folder.path)
    return folders


def film_folders() -> list[str]:
    """The URL paths of the plugins' folders whose films a chat bubble plays in place (``UploadFolder.films``), on or
    off like the folders themselves: a text already written shows its film whether the plugin is on or not. The
    frontend reads them with the plugins' overview (``GET /plugins``)."""
    return [folder.path for folder in plugin_upload_folders() if folder.films]


def mount_upload_folders(app: Starlette) -> None:
    """Serve the core's folders and every plugin's (``plugin_upload_folders``) on ``app``, each created if missing. A
    build step like the API's (``api.build_api``), before the app serves its first request."""
    for entry in (*UPLOAD_FOLDERS, *plugin_upload_folders()):
        entry.directory.mkdir(parents=True, exist_ok=True)
        files = AuthenticatedStaticFiles if entry.needs_login else StaticFiles
        app.mount(entry.path, files(directory=str(entry.directory)), name=entry.name)
    app.mount(PAGE_URL, PageFiles(), name="page_files")
