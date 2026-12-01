"""The audio index rebuilds an old full-text table without ``genre`` (audio_index._migrate_fts_add_genre). Until
5c-2b that branch failed at its first line: it imported log_message from a module the plugin does not have."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from aifred.plugins.tools.audio_player.audio_index import AudioIndex


def test_an_old_full_text_table_without_genre_is_rebuilt_with_it(tmp_path: Path) -> None:
    path = tmp_path / "audio_index.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE files (
                id INTEGER PRIMARY KEY, source TEXT NOT NULL, rel_path TEXT NOT NULL, filename TEXT NOT NULL,
                mtime INTEGER NOT NULL, size INTEGER NOT NULL, artist TEXT, album TEXT, title TEXT, year INTEGER,
                genre TEXT, duration REAL, track INTEGER, UNIQUE(source, rel_path));
            CREATE VIRTUAL TABLE files_fts USING fts5(artist, album, title, filename, rel_path,
                content='files', content_rowid='id');
            INSERT INTO files (source, rel_path, filename, mtime, size, genre) VALUES ('music', 'a.mp3', 'a.mp3', 1, 1, 'Jazz');
        """)
    AudioIndex(path)
    with sqlite3.connect(path) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(files_fts)")]
        found = conn.execute("SELECT rowid FROM files_fts WHERE files_fts MATCH 'genre:Jazz'").fetchall()
    assert "genre" in columns and found == [(1,)]
