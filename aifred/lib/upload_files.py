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
from .config import DATA_DIR


class UploadFolder(NamedTuple):
    """A folder served under ``/_upload/``. The last three fields say what the core does with a plugin's folder; the
    core's own folders are in the path tables of ``vision_utils`` by hand (their URLs name the session).

    A plugin's folder is system-wide: any session resolves its URLs (``vision_utils.url_to_file_path``)."""

    path: str            # URL path
    directory: Path      # on disk
    name: str            # route name
    needs_login: bool
    session_parent: Path | None = None  # holds a folder per session (<session id>/), which goes with the session's chat
    sendable: bool = False              # a channel's send tool may attach its files (resolve_outbound_attachment)
    thumbnails: bool = False            # small pictures: a message's gallery shows them side by side in one paragraph


# The URL of the local documents (data/documents/): a file's URL is this + its path in the folder.
DOCUMENTS_URL = "/_upload/documents"

UPLOAD_FOLDERS = (
    # Uploads of the user (mobile camera, file picker).
    UploadFolder("/_upload/images", DATA_DIR / "upload/images", "uploaded_images", True),
    # Shared chats (share_chat): opened by recipients without a login.
    UploadFolder("/_upload/html_preview", DATA_DIR / "html_preview", "html_preview", False),
    # Results of interactive code execution.
    UploadFolder("/_upload/sandbox_output", DATA_DIR / "sandbox_output", "sandbox_output", True),
    # Segments of a reading (24 h cleanup). A speaking channel reads them from disk, not through this path.
    UploadFolder("/_upload/tts_audio", DATA_DIR / "tts_audio", "tts_audio", True),
    # The audio a bubble keeps (replay); deleted with its session.
    UploadFolder("/_upload/audio", DATA_DIR / "audio", "session_audio", True),
    # Documents of the document search (the most sensitive content).
    UploadFolder(DOCUMENTS_URL, DATA_DIR / "documents", "uploaded_documents", True),
)


def plugin_upload_folders() -> list[UploadFolder]:
    """Every folder the tool plugins bring (``upload_folders``), on or off, in the plugins' order.

    Raises:
        RuntimeError: a URL path or route name two plugins bring, or one of the core's: which folder a URL opens must
        not be chance.
    """
    from .plugin_registry import tool_plugins_on_or_off

    owners: dict[str, str] = {}
    found: list[UploadFolder] = []
    for plugin in tool_plugins_on_or_off():
        folders: list[UploadFolder] = getattr(plugin, "upload_folders", None) or []
        for folder in folders:
            for key in (folder.path, folder.name):
                if any(key in (core.path, core.name) for core in UPLOAD_FOLDERS):
                    raise RuntimeError(f"plugin '{plugin.name}' brings the upload folder '{key}', a name of the core's")
                if key in owners:
                    raise RuntimeError(f"upload folder '{key}' is brought by both plugins '{owners[key]}' and '{plugin.name}'")
                owners[key] = plugin.name
            found.append(folder)
    return found


def mount_upload_folders(app: Starlette) -> None:
    """Serve the core's folders and every plugin's (``plugin_upload_folders``) on ``app``, each created if missing. A
    build step like the API's (``api.build_api``), before the app serves its first request."""
    for entry in (*UPLOAD_FOLDERS, *plugin_upload_folders()):
        entry.directory.mkdir(parents=True, exist_ok=True)
        files = AuthenticatedStaticFiles if entry.needs_login else StaticFiles
        app.mount(entry.path, files(directory=str(entry.directory)), name=entry.name)
