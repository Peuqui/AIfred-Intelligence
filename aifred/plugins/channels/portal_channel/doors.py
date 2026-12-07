"""The doors of the Portal channel: a list, one camera each. The rows (name, address, port, streams, the source of
the alerts the door takes as a visit, user) live in ``doors.json`` beside this module (machine-local, not in
settings.json), edited as a table in the plugin's form; the password of a door lives in the credential broker
(AIfred's .env), never in the file.

The name of a door is the room an announcement names, and the key of its password: ``PORTAL_DOOR_<hash of the name>_PASSWORD``.
A hash, not the name itself: a name may hold spaces, umlauts and anything else a form takes, an environment variable may
not, and two different names must never meet in one variable (a slug would join "Haus Tür" and "Haus-Tür"). The
price: a password hangs on the exact name, so a renamed door needs its password entered again (the form refuses it
otherwise) and a deleted door takes its password with it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ....lib.atomic_write import write_text_atomic
from ....lib.credential_broker import broker
from ....lib.plugin_base import TableRow
from ....lib.user_error import Invalid, Missing
from .backchannel import Camera
from .config import (
    DEFAULT_MIC_STREAM,
    DEFAULT_PORT,
    DEFAULT_SPEAKER_STREAM,
    PLUGIN_DIR,
    SERVICE,
)

DOORS_FILE = Path(__file__).parent / "doors.json"   # read at the call, so tests can point it elsewhere
PORT_RANGE = (1, 65535)
# The loudness of a door in percent of what is sent (the amplitude): only quieter, the camera's own setting is the top.
# Empty is 100, the sound as it is (05.12.2026: the neighbour in the garden hears every announcement at the door).
VOLUME_RANGE = (1, 100)
PASSWORD_KEY = "password"


def password_service(name: str) -> str:
    """The credential broker's service of a door's password (see the module doc for why a hash)."""
    return f"{SERVICE}_door_{hashlib.sha256(name.encode('utf-8')).hexdigest()[:16]}"


def _whole_number(value: object, low: int, high: int) -> int | None:
    """The whole number a cell holds: ``None`` for an empty cell (the default applies), ``ValueError`` outside
    ``low``..``high`` or for anything that is no whole number."""
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None
        value = float(value)    # ValueError for text that is no number
    if isinstance(value, bool) or not isinstance(value, int | float) or not float(value).is_integer() \
            or not low <= value <= high:
        raise ValueError(value)
    return int(value)


def _text(row: Mapping[str, object], key: str) -> str:
    return str(row.get(key, "")).strip()


def _checked_entry(row: Mapping[str, object]) -> dict[str, str | int]:
    """What the file holds of a door, from a table row or a file entry: the one check for saving and for reading.
    Empty optional cells are left out (the defaults apply when the camera is built). ``Invalid`` names the door and
    what it lacks; the password is no part of the entry."""
    name = _text(row, "name")
    if not name:
        raise Invalid("door_needs_name", catalog=PLUGIN_DIR)
    entry: dict[str, str | int] = {"name": name}
    if not (host := _text(row, "host")):
        raise Invalid("door_needs_host", catalog=PLUGIN_DIR, door=name)
    if not (user := _text(row, "user")):
        raise Invalid("door_needs_user", catalog=PLUGIN_DIR, door=name)
    entry["host"], entry["user"] = host, user
    try:
        port = _whole_number(row.get("port", ""), *PORT_RANGE)
    except ValueError:
        raise Invalid("door_port_range", catalog=PLUGIN_DIR, door=name, low=PORT_RANGE[0], high=PORT_RANGE[1]) from None
    if port is not None:
        entry["port"] = port
    try:
        volume = _whole_number(row.get("volume", ""), *VOLUME_RANGE)
    except ValueError:
        raise Invalid("door_volume_range", catalog=PLUGIN_DIR, door=name, low=VOLUME_RANGE[0], high=VOLUME_RANGE[1]) from None
    if volume is not None:
        entry["volume"] = volume
    for key in ("speaker_stream", "mic_stream", "source"):
        if value := _text(row, key):
            entry[key] = value
    return entry


def _checked_entries(rows: list[Any]) -> list[dict[str, str | int]]:
    """The checked entries of a list of rows, names unique (``Invalid`` for a name twice)."""
    entries = [_checked_entry(row) for row in rows]
    names = [str(entry["name"]) for entry in entries]
    for name in names:
        if names.count(name) > 1:
            raise Invalid("door_name_duplicate", catalog=PLUGIN_DIR, door=name)
    return entries


def _read_entries() -> list[dict[str, str | int]]:
    """The doors of the file, checked as saving checks them (a typo must not make a door vanish silently); no file is
    no doors."""
    if not DOORS_FILE.exists():
        return []
    return _checked_entries(json.loads(DOORS_FILE.read_text(encoding="utf-8")))


def door_names() -> list[str]:
    """The names of the doors, in the order of the table."""
    return [str(entry["name"]) for entry in _read_entries()]


def _camera(entry: Mapping[str, str | int]) -> Camera:
    name = str(entry["name"])
    password = broker.get(password_service(name), PASSWORD_KEY)
    if not password:
        raise Invalid("door_needs_password", catalog=PLUGIN_DIR, door=name)
    return Camera(
        str(entry["host"]), int(entry.get("port", DEFAULT_PORT)), str(entry["user"]), password,
        str(entry.get("speaker_stream", DEFAULT_SPEAKER_STREAM)), str(entry.get("mic_stream", DEFAULT_MIC_STREAM)),
    )


def _find(name: str) -> dict[str, str | int]:
    """The entry of the door ``name``. ``Missing`` (a ``KeyError``) for a name that is no door."""
    entry = next((entry for entry in _read_entries() if entry["name"] == name), None)
    if entry is None:
        raise Missing("no_door", catalog=PLUGIN_DIR, door=name)
    return entry


def door(name: str) -> Camera:
    """The camera of the door ``name``. ``Missing`` for a name that is no door, ``Invalid`` for a door without a
    stored password."""
    return _camera(_find(name))


def door_volume(name: str) -> float:
    """The factor the samples of the door ``name`` are scaled with (1.0 for an empty cell). ``Missing`` for a name
    that is no door."""
    return int(_find(name).get("volume", VOLUME_RANGE[1])) / 100


def door_source(name: str) -> str:
    """The source of the alerts the door ``name`` takes as a visit, as the alert bus names it (``""``: none — the door
    is announced to, but no message starts a visit). ``Missing`` for a name that is no door."""
    return str(_find(name).get("source", ""))


def has_complete_door() -> bool:
    """Whether at least one door has everything it needs (address and user are in every entry of the file; the password
    is the one thing that can be missing, e.g. a .env restored from an older copy)."""
    return any(broker.is_set(password_service(str(entry["name"])), PASSWORD_KEY) for entry in _read_entries())


# ── The table of the form ──────────────────────────────────────────────────────────────────────────────────────────


def door_rows() -> list[TableRow]:
    """The doors as table rows; the password cell holds the stored password (the core blanks it before the browser)."""
    return [
        {
            "name": entry["name"], "host": entry["host"], "port": entry.get("port", ""),
            "speaker_stream": entry.get("speaker_stream", ""), "mic_stream": entry.get("mic_stream", ""),
            "volume": entry.get("volume", ""), "source": entry.get("source", ""),
            "user": entry["user"], "password": broker.get(password_service(str(entry["name"])), PASSWORD_KEY),
        }
        for entry in _read_entries()
    ]


def save_door_rows(rows: list[TableRow]) -> None:
    """Check the rows of the form and keep them: the entries in ``doors.json``, a new password in the broker. A row's
    empty password cell keeps the password stored under its name; none stored is ``Invalid`` (naming the door, never a
    password). A door that is gone takes its stored password with it. Everything is checked before anything is written."""
    entries = _checked_entries(list(rows))
    new_passwords = {}
    for row in rows:
        name = _text(row, "name")
        if typed := str(row.get(PASSWORD_KEY) or ""):
            new_passwords[name] = typed
        elif not broker.is_set(password_service(name), PASSWORD_KEY):
            raise Invalid("door_needs_password", catalog=PLUGIN_DIR, door=name)
    previous = door_names()
    for name, password in new_passwords.items():
        broker.persist(password_service(name), PASSWORD_KEY, password)
    write_text_atomic(DOORS_FILE, json.dumps(entries, indent=2, ensure_ascii=False) + "\n")
    kept = {str(entry["name"]) for entry in entries}
    for name in previous:
        if name not in kept:
            broker.forget(password_service(name), PASSWORD_KEY)


# ── Speaking at a camera ────────────────────────────────────────────────────────────────────────────────────────────


def door_host_of(address: str) -> str:
    """The host an address names, so a page's address and the table's host can meet: whitespace and case gone, a
    scheme cut (everything before ``"://"``, with it), a path cut (everything from the first ``"/"``), credentials
    cut (everything up to the last ``"@"``), a port cut — after the last ``":"`` of a ``[v6]:port`` (inside the
    brackets) or of an address with exactly one ``":"``; a bare IPv6 (several ``":"``, no brackets) has no port
    written in it and stays as it is. The table's ``host`` cell is already a bare host, but it is cut the same way,
    so an entry typed with a port or a scheme still matches."""
    host = address.strip().lower()
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0]
    if "@" in host:
        host = host.rsplit("@", 1)[1]
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    return host


def speaker_room_for_address(address: str) -> str | None:
    """The door whose camera is reached at ``address`` (``door_host_of`` on both sides), None when none is: the
    door's name is the room an announcement is spoken in. What a page showing a camera asks as its address is
    answered from the door table here — the one place that knows the doors."""
    host = door_host_of(address)
    return next((str(entry["name"]) for entry in _read_entries() if door_host_of(str(entry["host"])) == host), None)
