"""The files a turn wrote into the documents: one list per bubble being written, asked at one place.

``function_calling.ToolKit`` reports after each call what it changed in the documents (``tool_files``,
``document_changes``), whoever wrote it. ``TurnFiles`` keeps them for one bubble in the order of their first change
(a file deleted again leaves, a file changed again keeps its place). The pipeline closes the bubble with its list
(``bubble.KIND_RESULT_FILES``); while the bubble is written the turn service publishes it as the session event
``turn_files`` (``publish``), and ``files_of`` answers what the running bubble of a session has so far.
The saved bubble keeps its list as the field ``files`` of its entry (``artifact_files``); ``session_files`` joins them
all to the files of the whole session (what is still there), for the bar of results above the input field. The
session's entry (``set_entry_file``, the field ``entry`` of the session) is no list of its own: ``session_files`` takes
its file in, ``announce_entry`` tells the clients its new state as the event ``session_entry``.
"""

from __future__ import annotations

import mimetypes
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from . import document_changes, session_events
from .page_files import PAGE_SUFFIXES
from .upload_files import DOCUMENTS_URL

EVENT_KIND = "turn_files"
ENTRY_EVENT_KIND = "session_entry"


@dataclass(frozen=True)
class TurnFile:
    path: str            # relative to the documents, POSIX
    url: str             # opens the file (a page opens at its /_page/ address through it)
    changed_at: float    # modification time, seconds since the epoch
    page: bool           # a page (PAGE_SUFFIXES): what the result bar offers first
    opens: bool          # the browser shows it in a tab (``opens_in_browser``); any other file the bar saves (⬇)

    def to_dict(self) -> dict[str, str | float | bool]:
        return {"path": self.path, "url": self.url, "changed_at": self.changed_at, "page": self.page, "opens": self.opens}


# What a tab shows, by the type the folders serve a file with (mimetypes, as Starlette's FileResponse): pages, pictures,
# PDF, plain text and JSON. Everything else (STEP, GLB, a script) the bar saves with ⬇: a click on such a link opened a
# tab that only downloaded it, and nobody could tell beforehand (Peuqui 04.12.2026).
_OPENING_TYPES = frozenset({"text/html", "application/pdf", "text/plain", "application/json"})


def opens_in_browser(path: str) -> bool:
    served = mimetypes.guess_type(path)[0] or ""
    return served in _OPENING_TYPES or served.startswith("image/")


def file_url(path: str) -> str:
    return f"{DOCUMENTS_URL}/{quote(path)}"


def turn_file(path: str, changed_at: float) -> TurnFile:
    return TurnFile(path, file_url(path), changed_at, path.lower().endswith(PAGE_SUFFIXES), opens_in_browser(path))


def _on_disk(path: str) -> TurnFile | None:
    """The file as it is now in the documents; None when it is gone."""
    on_disk = document_changes.DOCUMENTS_DIR / path
    return turn_file(path, on_disk.stat().st_mtime) if on_disk.is_file() else None


class TurnFiles:
    """The files of one bubble, in the order of their first change, and the paths it deleted (the clients drop those
    from their list of the session's files)."""

    def __init__(self) -> None:
        self._files: dict[str, TurnFile] = {}
        self._deleted: set[str] = set()

    def note(self, changes: dict[str, str], mtimes: dict[str, int]) -> bool:
        """Take in what one call changed; whether the list is different now."""
        before = (dict(self._files), set(self._deleted))
        for path, kind in changes.items():
            if kind == document_changes.DELETED:
                self._files.pop(path, None)
                self._deleted.add(path)
            else:
                self._files[path] = turn_file(path, mtimes[path] / 1e9)
                self._deleted.discard(path)
        return before != (self._files, self._deleted)

    def files(self) -> list[TurnFile]:
        return list(self._files.values())

    def deleted(self) -> list[str]:
        return sorted(self._deleted)


_running: dict[str, list[TurnFile]] = {}


def files_of(session_id: str) -> list[TurnFile]:
    """The files of the bubble the session is writing now (empty when it writes none)."""
    return list(_running.get(session_id, []))


def forget(session_id: str) -> None:
    """The running bubble is saved (or about to start): its list is no longer the session's. No event: the clients
    drop theirs with the saved bubble (``message_added``)."""
    _running.pop(session_id, None)


def publish(session_id: str, files: list[TurnFile], deleted: list[str]) -> None:
    """Make ``files`` the running bubble's list and tell the session's clients (``turn_files``, the newest replaces
    the earlier ones; ``deleted`` the paths the bubble deleted). An empty list ends it."""
    if files:
        _running[session_id] = files
    else:
        _running.pop(session_id, None)
    entries = [file.to_dict() for file in files]
    session_events.publish(
        session_id, EVENT_KIND, {"files": entries, "deleted": deleted},
        replaces=frozenset({EVENT_KIND}),
    )


def artifact_files(artifacts: Iterable[Any]) -> list[dict[str, Any]]:
    """The files of a finished bubble: what its result artifact (``bubble.KIND_RESULT_FILES``) lists; the entry keeps them."""
    from .bubble import KIND_RESULT_FILES

    return [file for artifact in artifacts if artifact.kind == KIND_RESULT_FILES for file in artifact.data["files"]]


def live_entry(entry: str | None) -> str | None:
    """The session's entry as the clients may show it: None when it has none or its file is gone."""
    return entry if entry and (document_changes.DOCUMENTS_DIR / entry).is_file() else None


def session_files(chat_history: Iterable[Mapping[str, Any]], session_id: str, entry: str | None) -> list[TurnFile]:
    """Every file of the session still in the documents: the ``files`` of all its bubbles, the running bubble's and the
    entry (which no turn may have written), each path once, with the modification time it has now (a file written again
    since is newer than the bubble says)."""
    paths = dict.fromkeys(
        [file["path"] for bubble in chat_history for file in bubble.get("files", [])]
        + [file.path for file in files_of(session_id)]
        + ([entry] if entry else []),
    )
    found = (_on_disk(path) for path in paths)
    return [file for file in found if file is not None]


def announce_entry(session_id: str, entry: str | None) -> None:
    """The session's entry is ``entry`` now (None: none). The clients get it as it is on disk and its file (None once it
    is gone): the file joins their list, the bar opens the entry first. Replaces the earlier announcement; the running
    bubble's list is not touched."""
    shown = live_entry(entry)
    file = _on_disk(shown) if shown else None
    session_events.publish(
        session_id, ENTRY_EVENT_KIND, {"entry": shown, "file": file.to_dict() if file else None},
        replaces=frozenset({ENTRY_EVENT_KIND}),
    )
