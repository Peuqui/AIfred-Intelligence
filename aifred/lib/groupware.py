"""The owner's groupware: a server that keeps appointments, contacts and tasks, as the core offers it to everyone else.

A tool plugin that reaches such a server reports it as its ``groupware`` (an object of :class:`Groupware`, None while
it is not set up); the core finds it among the enabled plugins and never imports a plugin. A plugin that is off or
missing offers none: ``groupware()`` is None, and whoever asks gets nothing (off means off). Who asks: a plugin that
keeps the same entries in a program of its own, which syncs with the server, and carries its own deletions over to it.
No plugin imports another for this.

The rows are those of the server's search: a plugin that asks compares them exactly itself, ``query`` only narrows
the search down (entries whose text contains it).
"""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol


class Groupware(Protocol):
    def events(self, date_from: date, date_to: date, query: str | None) -> list[dict[str, Any]]:
        """Appointments overlapping the days ``date_from`` to ``date_to``, a series expanded into its dates. Each row
        has ``id``, ``title``, ``start`` (a date for an all-day appointment, else an aware datetime) and
        ``recurring``."""
        ...

    def contacts(self, query: str | None) -> list[dict[str, Any]]:
        """Contacts; each row has ``id`` and ``name``."""
        ...

    def tasks(self, query: str | None, done: bool | None) -> list[dict[str, Any]]:
        """Tasks, done or not (``done`` None: both); each row has ``id``, ``title`` and ``list`` (the name of the
        task list it stands in)."""
        ...

    def delete_event(self, object_id: str) -> None:
        """Delete the appointment ``object_id`` (an ``id`` from ``events``); a recurring series is refused."""
        ...

    def delete_contact(self, object_id: str) -> None:
        """Delete the contact ``object_id`` (an ``id`` from ``contacts``)."""
        ...

    def delete_task(self, object_id: str) -> None:
        """Delete the task ``object_id`` (an ``id`` from ``tasks``)."""
        ...


def groupware() -> Groupware | None:
    """The groupware of the enabled, available tool plugin that reports one; None when none does.

    Raises:
        RuntimeError: two such plugins report one; on which server a deletion lands must not be chance.
    """
    from .plugin_registry import discover_tools

    offering = [(plugin.name, server) for plugin in discover_tools()
                if (server := getattr(plugin, "groupware", None)) is not None and plugin.is_available()]
    if len(offering) > 1:
        raise RuntimeError(f"more than one plugin reports a groupware: {', '.join(name for name, _ in offering)}")
    return offering[0][1] if offering else None
