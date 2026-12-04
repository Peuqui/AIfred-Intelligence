"""The files a turn wrote into the documents: one list per bubble being written, asked at one place.

``function_calling.ToolKit`` reports after each call what it changed in the documents (``tool_files``,
``document_changes``), whoever wrote it. ``TurnFiles`` keeps them for one bubble in the order of their first change
(a file deleted again leaves, a file changed again keeps its place). The pipeline closes the bubble with its list
(``bubble.KIND_RESULT_FILES``); while the bubble is written the turn service publishes it as the session event
``turn_files`` (``publish``), and ``files_of`` answers what the running bubble of a session has so far.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from . import document_changes, session_events
from .upload_files import DOCUMENTS_URL

EVENT_KIND = "turn_files"


@dataclass(frozen=True)
class TurnFile:
    path: str            # relative to the documents, POSIX
    url: str             # opens the file (a page opens at its /_page/ address through it)
    changed_at: float    # modification time, seconds since the epoch

    def to_dict(self) -> dict[str, str | float]:
        return {"path": self.path, "url": self.url, "changed_at": self.changed_at}


def file_url(path: str) -> str:
    return f"{DOCUMENTS_URL}/{quote(path)}"


class TurnFiles:
    """The files of one bubble, in the order of their first change."""

    def __init__(self) -> None:
        self._files: dict[str, TurnFile] = {}

    def note(self, changes: dict[str, str], mtimes: dict[str, int]) -> bool:
        """Take in what one call changed; whether the list is different now."""
        before = dict(self._files)
        for path, kind in changes.items():
            if kind == document_changes.DELETED:
                self._files.pop(path, None)
            else:
                self._files[path] = TurnFile(path, file_url(path), mtimes[path] / 1e9)
        return before != self._files

    def files(self) -> list[TurnFile]:
        return list(self._files.values())


_running: dict[str, list[TurnFile]] = {}


def files_of(session_id: str) -> list[TurnFile]:
    """The files of the bubble the session is writing now (empty when it writes none)."""
    return list(_running.get(session_id, []))


def forget(session_id: str) -> None:
    """The running bubble is saved (or about to start): its list is no longer the session's. No event: the clients
    drop theirs with the saved bubble (``message_added``)."""
    _running.pop(session_id, None)


def publish(session_id: str, files: list[TurnFile]) -> None:
    """Make ``files`` the running bubble's list and tell the session's clients (``turn_files``, the newest replaces
    the earlier ones; ``markup`` is the result line as the finished bubble has it). An empty list ends it."""
    from .bubble import result_files_markup

    if files:
        _running[session_id] = files
    else:
        _running.pop(session_id, None)
    entries = [file.to_dict() for file in files]
    session_events.publish(
        session_id, EVENT_KIND, {"files": entries, "markup": result_files_markup(entries)},
        replaces=frozenset({EVENT_KIND}),
    )
