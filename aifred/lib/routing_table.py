"""Routing Table — maps channel conversations to AIfred sessions.

SQLite-backed mapping of (channel, channel_id) to session_id.
Thread-safe via sqlite3's built-in locking.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .config import DATA_DIR
from .logging_utils import log_message

_DB_PATH = DATA_DIR / "message_hub" / "routing.db"


@dataclass
class Route:
    """A single routing entry."""

    channel: str
    channel_id: str
    session_id: str
    created_at: str
    updated_at: str


# InboundMessage.metadata key a chat channel sets when the user answers a
# specific earlier message (a reply in a chat service): the route of that
# message wins over the chat's route.
REPLY_TO_MESSAGE_KEY = "reply_to_message_key"


def message_route_key(chat_id: str | int, message_id: str | int) -> str:
    """Route key of one sent message in a chat channel.
    Email threads route by Message-ID; chats by chat id, and a reply to one
    specific bot message by this key."""
    return f"msg:{chat_id}:{message_id}"


@dataclass(frozen=True)
class VoiceRoute:
    """A wake word whose words a speaking channel hands on to an outside service instead of AIfred's turn: the
    exchange goes into a session of its own per room. ``name`` is its key (in the route key); ``label`` the readable
    name of the service, which only the channel knows: the title of that session and the sender of its outcomes."""

    name: str
    label: str


def channel_route_key(channel_id: str, voice_route: VoiceRoute | None) -> str:
    """Route key of a channel conversation: the room itself, or, for the session of one voice route in that
    room, the route's name in front of the room: the room is free text, so it goes last and the key stays
    unambiguous."""
    return channel_id if voice_route is None else f"voice:{voice_route.name}:{channel_id}"


class RoutingTable:
    """SQLite-backed routing table for the Message Hub."""

    def register_sent_messages(
        self, channel: str, chat_id: str | int, message_ids: list, session_id: str | None,
    ) -> None:
        """Remember which session each sent message belongs to, so a reply to
        exactly that message returns to it (an announcement from a scheduler
        job lands in the job's session, not in the chat's). No session → nothing
        to remember."""
        if not session_id:
            return
        for message_id in message_ids:
            self.set_route(channel, message_route_key(chat_id, message_id), session_id)

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path or _DB_PATH
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS routes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(channel, channel_id)
                )
            """)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self._db_path), timeout=5)

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def get_route(self, channel: str, channel_id: str) -> Route | None:
        """Look up the session for a channel conversation."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT channel, channel_id, session_id, created_at, updated_at "
                "FROM routes WHERE channel = ? AND channel_id = ?",
                (channel, channel_id),
            ).fetchone()
        if row is None:
            return None
        return Route(*row)

    def set_route(self, channel: str, channel_id: str, session_id: str) -> None:
        """Create or update a route."""
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO routes (channel, channel_id, session_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel, channel_id)
                DO UPDATE SET session_id = excluded.session_id, updated_at = excluded.updated_at
                """,
                (channel, channel_id, session_id, now, now),
            )
        log_message(f"Routing: {channel}:{channel_id[:16]} -> session {session_id[:8]}")

    def delete_route(self, channel: str, channel_id: str) -> None:
        """Remove a route."""
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM routes WHERE channel = ? AND channel_id = ?",
                (channel, channel_id),
            )

    def routes_of_channel(self, channel: str) -> list[Route]:
        """Every route of one channel, in no order. A channel that wants to go over its conversations (a cleanup
        over the sessions of its own) asks this instead of reading the database itself."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT channel, channel_id, session_id, created_at, updated_at "
                "FROM routes WHERE channel = ?",
                (channel,),
            ).fetchall()
        return [Route(*row) for row in rows]

    def delete_routes_for_session(self, session_id: str) -> int:
        """Remove all routes pointing to a session. Returns count deleted."""
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM routes WHERE session_id = ?",
                (session_id,),
            )
            return cursor.rowcount

# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------
routing_table = RoutingTable()
