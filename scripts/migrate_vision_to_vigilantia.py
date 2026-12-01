#!/usr/bin/env python3
"""Once, at the rename of the camera plugin from ``vision`` to ``vigilantia`` (Paket 5c-3, 01.12.2026): what it keeps
moves to the places the code reads now (``plugin_config.VIGILANTIA_*``, the plugin's folder ``plugins/tools/vigilantia/``).

    data/vision/vision.db (with -wal/-shm, if there)  -> data/vigilantia/vigilantia.db
    data/vision/faces/                                -> data/vigilantia/faces/
    data/vision_preview.json                          -> data/vigilantia/preview.json
    plugins/tools/vision/ (settings.json, .disabled …) -> plugins/tools/vigilantia/
    data/alert_rules.json: producer "vision" -> "vigilantia", rule_id "vision-…" -> "vigilantia-…"

The database holds the persons and their face embeddings, faces/ their crops: they must never be lost. So before
anything moves, a full copy of everything above goes to ``data/vision.bak-<date>-<time>/`` (the database through
SQLite's backup, consistent with its write-ahead log) and is compared with the original (every file's SHA-256, the
database's rows per table and its integrity check). The moves are renames on one filesystem; after them the same
comparison runs at the new places. Then the emptied ``data/vision/`` and the old plugin folder (only its
``__pycache__`` is left) go away. The backup holds the whole face database and is beyond the retention and the deleting
of persons: delete it once the result is checked.

It stops before writing anything when the service runs or a process holds the database open, when a target exists
already (one the new code made empty at its start is named as such, with what to remove by hand), when
``data/vision/`` or the old plugin folder holds something it does not know, when the rule file holds rules of the new
producer already, or when the code is not the renamed one yet. A run again after one that stopped halfway compares
what the earlier one moved with its backup first. ``--dry-run`` only prints the plan and what would stop it. It prints
paths, numbers of files and sizes, never a value of a file or a name of a person.

On the Mini, in this order: stop the service (before updating the code: its unit restarts it, and the running process
loads modules anew), update the code, ``--dry-run``, the run, start the service.

    venv/bin/python scripts/migrate_vision_to_vigilantia.py [--dry-run]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

# Before any aifred import: a helper script is not the service and must not reset its debug log.
os.environ.setdefault("AIFRED_CLI_MODE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aifred.lib import alert_bus, config
from aifred.lib.atomic_write import write_text_atomic
from aifred.plugins.tools.vigilantia import config as plugin_config
from aifred.plugins.tools.vigilantia import vision_settings

# The names before the rename: this script is the one place that still knows them.
OLD_NAME = "vision"
OLD_DB_NAME = "vision.db"
OLD_FACES_NAME = "faces"
OLD_PREVIEW_NAME = "vision_preview.json"
SQLITE_SIDECARS = ("-wal", "-shm")
PYCACHE = "__pycache__"
BACKUP_PREFIX = f"{OLD_NAME}.bak-"
STOPPED_STATES = ("inactive", "failed")


@dataclass(frozen=True)
class Layout:
    """Where the data lie: ``data_dir`` is ``config.DATA_DIR`` and ``plugins_dir`` the folder of the tool plugins in a
    real run; a test gives its own. The new places are the code's (config, the plugin's name), below these roots."""

    data_dir: Path
    plugins_dir: Path

    def _in_data(self, path: Path) -> Path:
        return self.data_dir / path.relative_to(config.DATA_DIR)

    @property
    def old_dir(self) -> Path:
        return self.data_dir / OLD_NAME

    @property
    def old_db(self) -> Path:
        return self.old_dir / OLD_DB_NAME

    @property
    def old_faces(self) -> Path:
        return self.old_dir / OLD_FACES_NAME

    @property
    def old_preview(self) -> Path:
        return self.data_dir / OLD_PREVIEW_NAME

    @property
    def old_plugin_dir(self) -> Path:
        return self.plugins_dir / OLD_NAME

    @property
    def new_db(self) -> Path:
        return self._in_data(plugin_config.VIGILANTIA_DB_PATH)

    @property
    def new_faces(self) -> Path:
        return self._in_data(plugin_config.VIGILANTIA_FACES_DIR)

    @property
    def new_preview(self) -> Path:
        return self._in_data(plugin_config.VIGILANTIA_PREVIEW_FILE)

    @property
    def new_plugin_dir(self) -> Path:
        return self.plugins_dir / plugin_config.VIGILANTIA_PLUGIN

    @property
    def alert_rules(self) -> Path:
        return self._in_data(alert_bus.rules_path())


def this_install() -> Layout:
    return Layout(data_dir=config.DATA_DIR, plugins_dir=vision_settings.VISION_SETTINGS_PATH.parent.parent)


def service_running() -> bool:
    """Whether AIfred's service runs (or its state cannot be told: then it counts as running)."""
    shown = subprocess.run(["systemctl", "show", "-p", "LoadState", "-p", "ActiveState", config.AIFRED_SERVICE_NAME],
                           capture_output=True, text=True, check=True).stdout
    state = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    return state.get("LoadState") != "loaded" or state.get("ActiveState") not in STOPPED_STATES


def holders(paths: list[Path]) -> dict[int, list[str]]:
    """The processes of this user that hold one of ``paths`` open: PID → the paths. Read from /proc; another user's
    process is not readable and not looked at (AIfred runs as this user)."""
    wanted = {str(path.resolve()) for path in paths if path.exists()}
    found: dict[int, list[str]] = {}
    for fd_dir in Path("/proc").glob("[0-9]*/fd"):
        try:
            descriptors = list(fd_dir.iterdir())
        except (PermissionError, FileNotFoundError):     # another user's process, or one that ended meanwhile
            continue
        opened = set()
        for descriptor in descriptors:
            try:
                opened.add(os.readlink(descriptor))
            except (PermissionError, FileNotFoundError):  # closed meanwhile
                continue
        if opened & wanted:
            found[int(fd_dir.parent.name)] = sorted(opened & wanted)
    return found


# ── What is there ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def manifest(folder: Path) -> dict[str, str]:
    """Every file below ``folder``: its path relative to it → its SHA-256."""
    return {path.relative_to(folder).as_posix(): _sha256(path) for path in sorted(folder.rglob("*")) if path.is_file()}


def _size(path: Path) -> tuple[int, int]:
    """Number of files and bytes of a file or of a folder's files."""
    files = [path] if path.is_file() else [entry for entry in path.rglob("*") if entry.is_file()]
    return len(files), sum(entry.stat().st_size for entry in files)


def _sidecars(db: Path) -> list[Path]:
    return [db.with_name(db.name + suffix) for suffix in SQLITE_SIDECARS if db.with_name(db.name + suffix).exists()]


def _plugin_files(layout: Layout) -> list[Path]:
    """What the code does not bring in the old plugin folder (its settings, its switch, older copies of its settings)."""
    if not layout.old_plugin_dir.is_dir():
        return []
    return sorted(entry for entry in layout.old_plugin_dir.iterdir() if entry.name != PYCACHE)


def _rules(layout: Layout) -> list[dict[str, Any]]:
    """The rules in the rule file (none without the file)."""
    if not layout.alert_rules.exists():
        return []
    entries = json.loads(layout.alert_rules.read_text(encoding="utf-8"))
    return [entry for entry in entries if isinstance(entry, dict)]


def _old_rules(layout: Layout) -> list[dict[str, Any]]:
    return [rule for rule in _rules(layout) if rule.get("producer") == OLD_NAME]


def _unwritten_log(db: Path) -> bool:
    """Whether rows of ``db`` may still lie in its write-ahead log only (reading them would write the log back)."""
    log = db.with_name(db.name + SQLITE_SIDECARS[0])
    return log.exists() and log.stat().st_size > 0


def _counted_without_writing(db: Path) -> dict[str, int]:
    """Rows per table, read without writing anything (no log, no index beside it): for the checks before a run."""
    with closing(sqlite3.connect(f"file:{db}?immutable=1", uri=True)) as connection:
        tables = [name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}


def _row_counts(db: Path) -> dict[str, int]:
    """Rows per table, and the integrity check must say "ok"."""
    with closing(sqlite3.connect(db)) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise SystemExit(f"{db}: the integrity check fails, nothing more is done")
        tables = [name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}


def _made_empty_by_the_new_code(layout: Layout, target: Path) -> bool:
    """A target the new code makes at its start when nothing is there: the database without a row in any table, the
    face folder without a file."""
    if target == layout.new_db:
        if _unwritten_log(target):
            return False
        try:
            return not any(_counted_without_writing(target).values())
        except sqlite3.DatabaseError:       # no database at all: nothing the new code made
            return False
    if target == layout.new_faces:
        return target.is_dir() and not any(entry.is_file() for entry in target.rglob("*"))
    return False


@dataclass(frozen=True)
class Move:
    source: Path
    target: Path


def planned_moves(layout: Layout) -> list[Move]:
    """Every move whose source is there, in the order they run."""
    moves = [Move(layout.old_db, layout.new_db), Move(layout.old_faces, layout.new_faces),
             Move(layout.old_preview, layout.new_preview)]
    moves = [move for move in moves if move.source.exists()]
    moves += [Move(entry, layout.new_plugin_dir / entry.name) for entry in _plugin_files(layout)]
    return moves


def blockers(layout: Layout, moves: list[Move], running: Callable[[], bool]) -> list[str]:
    """What stops the run before it writes anything."""
    found = []
    if running():
        found.append(f"the service {config.AIFRED_SERVICE_NAME} runs (or its state is unknown): stop it first")
    database = [layout.old_db, *_sidecars(layout.old_db)]
    for pid, paths in holders(database).items():
        found.append(f"process {pid} holds {', '.join(paths)} open: end it first")
    known = {OLD_DB_NAME, OLD_FACES_NAME, *(OLD_DB_NAME + suffix for suffix in SQLITE_SIDECARS)}
    if layout.old_dir.is_dir():
        unknown = sorted(entry.name for entry in layout.old_dir.iterdir() if entry.name not in known)
        if unknown:
            found.append(f"{layout.old_dir} holds what this script does not know: {', '.join(unknown)}")
    plugin_files = _plugin_files(layout)
    if any(entry.name == "__init__.py" for entry in plugin_files):
        found.append(f"{layout.old_plugin_dir} still holds the plugin's code: update the code first")
    elif plugin_files and not (layout.new_plugin_dir / "__init__.py").exists():
        found.append(f"{layout.new_plugin_dir} holds no plugin: update the code first")
    folders = [entry.name for entry in plugin_files if entry.is_dir()]
    if folders:
        found.append(f"{layout.old_plugin_dir} holds folders this script does not know: {', '.join(folders)}")
    for move in moves:
        targets = [move.target]
        if move.source == layout.old_db:
            targets += [move.target.with_name(move.target.name + suffix) for suffix in SQLITE_SIDECARS]
        if move.target.exists() and _made_empty_by_the_new_code(layout, move.target):
            made = [target for target in targets if target.exists()]
            found.append(f"{move.target} is empty: the new code made it at its start (the service ran before this "
                         f"script). Check it, then remove by hand: {', '.join(map(str, made))}")
        else:
            found += [f"{target} exists already" for target in targets if target.exists()]
    if any(rule.get("producer") == plugin_config.VIGILANTIA_PLUGIN for rule in _rules(layout)):
        found.append(f"{layout.alert_rules} holds rules of producer '{plugin_config.VIGILANTIA_PLUGIN}' already")
    found += _earlier_run_differs(layout)
    return found


def _earlier_run_differs(layout: Layout) -> list[str]:
    """After a run that stopped halfway: what it moved already must equal its copy in the newest backup."""
    backups = sorted(layout.data_dir.glob(f"{BACKUP_PREFIX}*"))
    if not backups:
        return []
    differing = []
    for source, target in ((layout.old_db, layout.new_db), (layout.old_faces, layout.new_faces),
                           (layout.old_preview, layout.new_preview)):
        copy = _backup_copy(layout, source, backups[-1])
        if source.exists() or not target.exists() or not copy.exists():
            continue
        if source == layout.old_db:
            same = not _unwritten_log(target) and _counted_without_writing(target) == _counted_without_writing(copy)
        else:
            same = _fingerprint(target) == _fingerprint(copy)
        if not same:
            differing.append(f"{target} differs from its copy in {backups[-1]} (moved by an earlier run)")
    return differing


# ── The run ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _backup_copy(layout: Layout, source: Path, backup_dir: Path) -> Path:
    """Where the copy of ``source`` goes: ``data/…`` as below the data folder, ``plugin/<name>`` for the plugin's files."""
    if source.is_relative_to(layout.data_dir):
        return backup_dir / "data" / source.relative_to(layout.data_dir)
    return backup_dir / "plugin" / source.name


def _backup(layout: Layout, moves: list[Move], backup_dir: Path) -> dict[str, int] | None:
    """Copy every source into ``backup_dir`` and compare the copies; the database's row counts (``None``: no database)."""
    backup_dir.mkdir()
    counts = None
    for move in moves:
        copy = _backup_copy(layout, move.source, backup_dir)
        copy.parent.mkdir(parents=True, exist_ok=True)
        if move.source == layout.old_db:
            # SQLite's backup: one consistent copy, with what the write-ahead log still holds. Closing the source
            # (opened for writing) also writes the log back into the file, so the file alone is the database.
            with closing(sqlite3.connect(move.source)) as source, closing(sqlite3.connect(copy)) as copied:
                source.backup(copied)
            counts = _row_counts(move.source)
            if _row_counts(copy) != counts:
                raise SystemExit(f"{copy}: the copy of the database has other rows than {move.source}, nothing moved")
        elif move.source.is_dir():
            shutil.copytree(move.source, copy)
            if manifest(copy) != manifest(move.source):
                raise SystemExit(f"{copy}: the copy differs from {move.source}, nothing moved")
        else:
            shutil.copy2(move.source, copy)
            if _sha256(copy) != _sha256(move.source):
                raise SystemExit(f"{copy}: the copy differs from {move.source}, nothing moved")
    if layout.alert_rules.exists():
        copy = _backup_copy(layout, layout.alert_rules, backup_dir)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(layout.alert_rules, copy)
        if _sha256(copy) != _sha256(layout.alert_rules):
            raise SystemExit(f"{copy}: the copy differs from {layout.alert_rules}, nothing moved")
    return counts


def _fingerprint(path: Path) -> dict[str, str] | str:
    """A folder's manifest, a file's SHA-256."""
    return manifest(path) if path.is_dir() else _sha256(path)


def _move(layout: Layout, moves: list[Move]) -> None:
    """Rename every source to its target and compare what arrived with what left."""
    before = {move.source: _fingerprint(move.source) for move in moves}
    for move in moves:
        move.target.parent.mkdir(parents=True, exist_ok=True)
        if move.source == layout.old_db:
            for sidecar in _sidecars(move.source):
                os.rename(sidecar, move.target.with_name(move.target.name + sidecar.name.removeprefix(OLD_DB_NAME)))
        os.rename(move.source, move.target)
    for move in moves:
        if _fingerprint(move.target) != before[move.source]:
            raise SystemExit(f"{move.target} differs from what was at {move.source}: the copy is in the backup")


def _rename_rules(layout: Layout) -> int:
    """The old producer's rules carry the plugin's name now; returns how many."""
    entries = json.loads(layout.alert_rules.read_text(encoding="utf-8"))
    renamed = 0
    for entry in entries:
        if isinstance(entry, dict) and entry.get("producer") == OLD_NAME:
            entry["producer"] = plugin_config.VIGILANTIA_PLUGIN
            rule_id = str(entry.get("rule_id") or "")
            if rule_id.startswith(f"{OLD_NAME}-"):
                entry["rule_id"] = f"{plugin_config.VIGILANTIA_PLUGIN}-{rule_id.removeprefix(f'{OLD_NAME}-')}"
            renamed += 1
    write_text_atomic(layout.alert_rules, json.dumps(entries, indent=2, ensure_ascii=False) + "\n")
    return renamed


def _clear_old_folders(layout: Layout) -> None:
    """What is left of the old places: the emptied data folder, the plugin folder's compiled cache."""
    if layout.old_dir.is_dir():
        layout.old_dir.rmdir()          # OSError when it is not empty: nothing unknown may go silently
    if layout.old_plugin_dir.is_dir():
        if (layout.old_plugin_dir / PYCACHE).is_dir():
            shutil.rmtree(layout.old_plugin_dir / PYCACHE)
        layout.old_plugin_dir.rmdir()


def migrate(layout: Layout, dry_run: bool, running: Callable[[], bool] = service_running) -> Path | None:
    """Move everything; returns the backup folder (``None``: a dry run, or nothing to move)."""
    moves = planned_moves(layout)
    rules = _old_rules(layout)
    for move in moves:
        files, size = _size(move.source)
        print(f"{move.source} -> {move.target}: {files} file(s), {size} bytes")
    if rules:
        print(f"{layout.alert_rules}: {len(rules)} rule(s) of producer '{OLD_NAME}' become '{plugin_config.VIGILANTIA_PLUGIN}'")
    if not moves and not rules:
        print("nothing to move")
        return None
    stopping = blockers(layout, moves, running)
    for reason in stopping:
        print(f"stops: {reason}")
    if dry_run:
        print("dry run: nothing written")
        return None
    if stopping:
        raise SystemExit("nothing written")
    backup_dir = layout.data_dir / f"{BACKUP_PREFIX}{datetime.now():%Y%m%d-%H%M%S-%f}"
    counts = _backup(layout, moves, backup_dir)
    print(f"backup: {backup_dir}")
    _move(layout, moves)
    if counts is not None and _row_counts(layout.new_db) != counts:
        raise SystemExit(f"{layout.new_db}: other rows than before the move: the copy is in {backup_dir}")
    if rules:
        print(f"{layout.alert_rules}: {_rename_rules(layout)} rule(s) renamed")
    _clear_old_folders(layout)
    print("moved")
    # An earlier run that stopped halfway left its backup too: each holds the faces.
    backups = ", ".join(str(path) for path in sorted(layout.data_dir.glob(f"{BACKUP_PREFIX}*")))
    print(f"backup(s) {backups}: the whole face database, beyond the retention and the deleting of persons; "
          f"delete once the result is checked")
    return backup_dir


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="only print what would move and what would stop it")
    arguments = parser.parse_args()
    migrate(this_install(), arguments.dry_run)
