"""The one-time move of the camera plugin's data at its rename (scripts/migrate_vision_to_vigilantia.py, Paket 5c-3): the
database with the persons' face embeddings and the face crops must never be lost, so a copy is made and compared before
anything moves, and what arrives is compared with what left. Everything here runs in a tree of its own (``tmp_path``)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from aifred.lib import alert_bus, config
from aifred.plugins.tools.vigilantia import config as plugin_config


def _script() -> ModuleType:
    path = Path(__file__).resolve().parent.parent / "scripts" / "migrate_vision_to_vigilantia.py"
    spec = importlib.util.spec_from_file_location("migrate_vision_to_vigilantia", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module         # its dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


SCRIPT = _script()


def STOPPED() -> bool:      # the service's state, as a test sets it
    return False


def RUNNING() -> bool:
    return True


FACES = {"enroll/face_1/0001.jpg": b"\xff\xd8enrolled", "enroll/face_2/0001.jpg": b"\xff\xd8second",
         "cam_door/2026-11-30/12-00-00-000_person.jpg": b"\xff\xd8dated"}
RULES = [{"rule_id": "vision-person", "producer": "vision", "category": "person", "sinks": ["telegram"]},
         {"rule_id": "own-id", "producer": "vision", "category": "face_known", "sinks": []},
         {"rule_id": "mail-x", "producer": "mail", "category": "x", "sinks": []}]


def _database(path: Path) -> None:
    """A database like the camera's: persons, their embeddings, events; the last row lies only in the write-ahead log,
    as after a service that ended without writing its log back."""
    holding = path.with_name("holding.db")
    holding.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(holding)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript("""
            CREATE TABLE faces (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE face_embeddings (id INTEGER PRIMARY KEY, face_id INTEGER, embedding BLOB);
            CREATE TABLE events (id INTEGER PRIMARY KEY, frame_path TEXT);
            INSERT INTO faces (name) VALUES ('A'), ('B');
            INSERT INTO face_embeddings (face_id, embedding) VALUES (1, x'0102'), (2, x'0304');
            INSERT INTO events (frame_path) VALUES ('/x/motion/a.jpg');
        """)
        connection.commit()
    with closing(sqlite3.connect(holding)) as connection:
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("INSERT INTO face_embeddings (face_id, embedding) VALUES (1, x'0506')")
        connection.commit()
        # Copied while the writer still holds it: the new row is only in holding.db-wal.
        shutil.copy2(holding, path)
        shutil.copy2(holding.with_name("holding.db-wal"), path.with_name(path.name + "-wal"))
    for leftover in (holding, holding.with_name("holding.db-wal"), holding.with_name("holding.db-shm")):
        leftover.unlink(missing_ok=True)


@pytest.fixture
def layout(tmp_path: Path) -> Any:
    layout = SCRIPT.Layout(data_dir=tmp_path / "data", plugins_dir=tmp_path / "plugins")
    _database(layout.old_db)
    for name, content in FACES.items():
        (layout.old_faces / name).parent.mkdir(parents=True, exist_ok=True)
        (layout.old_faces / name).write_bytes(content)
    layout.old_preview.write_text('{"fps": 2}')
    layout.alert_rules.write_text(json.dumps(RULES))
    (layout.data_dir / "vigilantia" / "motion" / "cam_door").mkdir(parents=True)     # the camera's pictures are there
    layout.new_plugin_dir.mkdir(parents=True)
    (layout.new_plugin_dir / "__init__.py").write_text("")                         # the code is the renamed one
    (layout.old_plugin_dir / "__pycache__").mkdir(parents=True)
    (layout.old_plugin_dir / "__pycache__" / "__init__.cpython-312.pyc").write_bytes(b"old")
    (layout.old_plugin_dir / "settings.json").write_text('{"vigilantia_armed": true}')
    (layout.old_plugin_dir / "settings.json.bak-image-model").write_text("{}")
    (layout.old_plugin_dir / ".disabled").write_text("")
    return layout


def _tree(root: Path) -> dict[str, tuple[int, int]]:
    return {path.relative_to(root).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
            for path in sorted(root.rglob("*"))}


def _rows(db: Path) -> dict[str, int]:
    with closing(sqlite3.connect(db)) as connection:
        return {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("faces", "face_embeddings", "events")}


def _faces(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_the_layout_of_this_install_is_the_codes() -> None:
    layout = SCRIPT.this_install()
    assert (layout.new_db, layout.new_faces, layout.new_preview) == (
        plugin_config.VIGILANTIA_DB_PATH, plugin_config.VIGILANTIA_FACES_DIR, plugin_config.VIGILANTIA_PREVIEW_FILE)
    assert layout.alert_rules == alert_bus.rules_path()
    assert layout.new_plugin_dir == Path(__file__).resolve().parents[1] / "aifred/plugins/tools/vigilantia"
    assert (layout.old_dir, layout.old_plugin_dir.name) == (config.DATA_DIR / "vision", "vision")


def test_a_dry_run_writes_nothing(layout: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(tmp_path)
    assert SCRIPT.migrate(layout, dry_run=True, running=STOPPED) is None
    assert _tree(tmp_path) == before
    printed = capsys.readouterr().out
    assert f"{layout.old_faces} -> {layout.new_faces}: 3 file(s)" in printed
    assert "2 rule(s) of producer 'vision'" in printed and "dry run: nothing written" in printed


def test_a_dry_run_names_what_would_stop_the_run(layout: Any, tmp_path: Path,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(tmp_path)
    SCRIPT.migrate(layout, dry_run=True, running=RUNNING)
    assert "stops: the service" in capsys.readouterr().out and _tree(tmp_path) == before


def test_everything_moves_and_arrives_whole(layout: Any, tmp_path: Path) -> None:
    backup = SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _faces(layout.new_faces) == FACES
    assert _rows(layout.new_db) == {"faces": 2, "face_embeddings": 3, "events": 1}        # the log's row too
    assert layout.new_preview.read_text() == '{"fps": 2}'
    assert sorted(entry.name for entry in layout.new_plugin_dir.iterdir()) == [
        ".disabled", "__init__.py", "settings.json", "settings.json.bak-image-model"]
    assert not layout.old_dir.exists() and not layout.old_preview.exists() and not layout.old_plugin_dir.exists()
    rules = json.loads(layout.alert_rules.read_text())
    assert [(rule["rule_id"], rule["producer"]) for rule in rules] == [
        ("vigilantia-person", "vigilantia"), ("own-id", "vigilantia"), ("mail-x", "mail")]
    # The backup holds everything as it was.
    assert _faces(backup / "data/vision/faces") == FACES
    assert _rows(backup / "data/vision/vision.db") == {"faces": 2, "face_embeddings": 3, "events": 1}
    assert json.loads((backup / "data/alert_rules.json").read_text()) == RULES
    assert (backup / "plugin/settings.json").read_text() == '{"vigilantia_armed": true}'


def test_the_backup_is_complete_before_anything_moves(layout: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    real_move = SCRIPT._move
    seen: list[Path] = []

    def checking_move(given_layout: Any, moves: list[Any]) -> None:
        backups = sorted(given_layout.data_dir.glob("vision.bak-*"))
        assert len(backups) == 1 and layout.old_faces.exists()
        assert _faces(backups[0] / "data/vision/faces") == FACES
        assert _rows(backups[0] / "data/vision/vision.db")["face_embeddings"] == 3
        seen.append(backups[0])
        real_move(given_layout, moves)

    monkeypatch.setattr(SCRIPT, "_move", checking_move)
    assert SCRIPT.migrate(layout, dry_run=False, running=STOPPED) == seen[0]


@pytest.mark.parametrize("existing", ["new_db", "new_faces", "new_preview"])
def test_an_existing_target_stops_the_run(layout: Any, tmp_path: Path, existing: str) -> None:
    target = getattr(layout, existing)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("fresh")
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_a_plugin_file_already_at_the_new_place_stops_the_run(layout: Any, tmp_path: Path) -> None:
    (layout.new_plugin_dir / "settings.json").write_text("{}")
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_a_running_service_stops_the_run(layout: Any, tmp_path: Path) -> None:
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=RUNNING)
    assert _tree(tmp_path) == before


def test_something_unknown_in_the_old_folder_stops_the_run(layout: Any, tmp_path: Path) -> None:
    (layout.old_dir / "notes.txt").write_text("?")
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_the_old_code_still_in_place_stops_the_run(layout: Any, tmp_path: Path) -> None:
    (layout.old_plugin_dir / "__init__.py").write_text("")
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_what_arrives_differently_stops_the_run_and_the_copy_stays(layout: Any,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    real_rename = os.rename

    def damaging_rename(source: Path, target: Path) -> None:
        real_rename(source, target)
        if Path(target).name == "faces":
            (Path(target) / "enroll/face_1/0001.jpg").write_bytes(b"damaged")

    monkeypatch.setattr(SCRIPT.os, "rename", damaging_rename)
    with pytest.raises(SystemExit, match="differs from what was at"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    backup = next(layout.data_dir.glob("vision.bak-*"))
    assert _faces(backup / "data/vision/faces") == FACES
    assert json.loads(layout.alert_rules.read_text()) == RULES          # nothing renamed after a failed check


def test_nothing_to_move(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    layout = SCRIPT.Layout(data_dir=tmp_path / "data", plugins_dir=tmp_path / "plugins")
    layout.data_dir.mkdir()
    assert SCRIPT.migrate(layout, dry_run=False, running=RUNNING) is None
    assert capsys.readouterr().out == "nothing to move\n"


# ── What the run checks besides (review of 5c-3) ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("shown", "running"), [
    ("LoadState=loaded\nActiveState=inactive\n", False),
    ("LoadState=loaded\nActiveState=failed\n", False),
    ("LoadState=loaded\nActiveState=active\n", True),
    ("LoadState=loaded\nActiveState=activating\n", True),
    ("LoadState=not-found\nActiveState=inactive\n", True),          # no such unit: its state is unknown
    ("", True),
])
def test_the_service_counts_as_running_unless_systemd_says_it_stopped(monkeypatch: pytest.MonkeyPatch, shown: str,
                                                                       running: bool) -> None:
    asked: list[list[str]] = []

    def run(command: list[str], **_options: Any) -> subprocess.CompletedProcess[str]:
        asked.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=shown)

    monkeypatch.setattr(SCRIPT.subprocess, "run", run)
    assert SCRIPT.service_running() is running
    assert asked[0][-1] == config.AIFRED_SERVICE_NAME


def test_a_process_holding_the_database_stops_the_run(layout: Any, tmp_path: Path,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    with closing(sqlite3.connect(layout.old_db)) as holding:
        holding.execute("SELECT COUNT(*) FROM faces").fetchone()
        before = _tree(tmp_path)
        with pytest.raises(SystemExit, match="nothing written"):
            SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
        assert f"stops: process {os.getpid()} holds {layout.old_db.resolve()}" in capsys.readouterr().out
        assert _tree(tmp_path) == before


def test_a_database_the_new_code_made_empty_is_named_with_what_to_remove(layout: Any, tmp_path: Path,
                                                                        capsys: pytest.CaptureFixture[str]) -> None:
    from aifred.plugins.tools.vigilantia.vision_store import VisionStore

    layout.new_db.parent.mkdir(parents=True, exist_ok=True)
    VisionStore(layout.new_db)                                 # as the new code does at its start
    (layout.new_faces / "enroll").mkdir(parents=True)
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    printed = capsys.readouterr().out
    assert f"stops: {layout.new_db} is empty: the new code made it at its start" in printed
    assert f"remove by hand: {layout.new_db}" in printed
    assert f"stops: {layout.new_faces} is empty: the new code made it" in printed
    assert _tree(tmp_path) == before                           # nothing removed by the script


def test_a_database_with_rows_at_the_new_place_is_no_empty_one(layout: Any, capsys: pytest.CaptureFixture[str]) -> None:
    _database(layout.new_db)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    printed = capsys.readouterr().out
    assert f"stops: {layout.new_db} exists already" in printed and "is empty" not in printed


def test_a_sidecar_at_the_new_place_stops_the_run(layout: Any, tmp_path: Path) -> None:
    layout.new_db.parent.mkdir(parents=True, exist_ok=True)
    layout.new_db.with_name(layout.new_db.name + "-wal").write_bytes(b"")
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_a_missing_new_plugin_stops_the_run(layout: Any, tmp_path: Path) -> None:
    (layout.new_plugin_dir / "__init__.py").unlink()
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_an_unknown_folder_in_the_old_plugin_folder_stops_the_run(layout: Any, tmp_path: Path) -> None:
    (layout.old_plugin_dir / "frontend").mkdir()
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_rules_of_the_new_producer_stop_the_run(layout: Any, tmp_path: Path) -> None:
    layout.alert_rules.write_text(json.dumps([*RULES, {"rule_id": "vigilantia-person", "producer": "vigilantia",
                                                       "category": "person", "sinks": []}]))
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _tree(tmp_path) == before


def test_other_rows_after_the_move_stop_the_run(layout: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    real_move = SCRIPT._move

    def losing_a_row(given_layout: Any, moves: list[Any]) -> None:
        real_move(given_layout, moves)
        with closing(sqlite3.connect(layout.new_db)) as connection:
            connection.execute("DELETE FROM face_embeddings WHERE id = 1")
            connection.commit()

    monkeypatch.setattr(SCRIPT, "_move", losing_a_row)
    with pytest.raises(SystemExit, match="other rows than before the move"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert _rows(next(layout.data_dir.glob("vision.bak-*")) / "data/vision/vision.db")["face_embeddings"] == 3


def _stopping_after_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run that ends after the database moved, before the faces do (a crash, a full disk)."""
    real_rename = os.rename

    def stopping_rename(source: Path, target: Path) -> None:
        if Path(source).name == "faces":
            raise OSError("stopped halfway")
        real_rename(source, target)

    monkeypatch.setattr(SCRIPT.os, "rename", stopping_rename)


def test_a_run_again_after_one_that_stopped_halfway_finishes(layout: Any, monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    with monkeypatch.context() as halfway:
        _stopping_after_the_database(halfway)
        with pytest.raises(OSError, match="stopped halfway"):
            SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert layout.new_db.exists() and layout.old_faces.exists()
    SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    backups = sorted(layout.data_dir.glob("vision.bak-*"))
    assert len(backups) == 2                     # each run's own; the last line names both, each holds the faces
    assert capsys.readouterr().out.splitlines()[-1].startswith(f"backup(s) {backups[0]}, {backups[1]}: ")
    assert _rows(layout.new_db) == {"faces": 2, "face_embeddings": 3, "events": 1}
    assert _faces(layout.new_faces) == FACES and not layout.old_dir.exists()
    assert [rule["producer"] for rule in json.loads(layout.alert_rules.read_text())] == ["vigilantia", "vigilantia", "mail"]


def test_a_run_again_compares_the_database_the_earlier_run_moved(layout: Any, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    with monkeypatch.context() as halfway:
        _stopping_after_the_database(halfway)
        with pytest.raises(OSError, match="stopped halfway"):
            SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    with closing(sqlite3.connect(layout.new_db)) as connection:     # damaged between the runs
        connection.execute("DELETE FROM faces WHERE id = 2")
        connection.commit()
    before = _tree(tmp_path)
    with pytest.raises(SystemExit, match="nothing written"):
        SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert f"stops: {layout.new_db} differs from its copy in" in capsys.readouterr().out
    assert _tree(tmp_path) == before


def test_the_run_ends_with_the_word_to_delete_the_backup(layout: Any, capsys: pytest.CaptureFixture[str]) -> None:
    backup = SCRIPT.migrate(layout, dry_run=False, running=STOPPED)
    assert capsys.readouterr().out.rstrip().endswith(
        f"backup(s) {backup}: the whole face database, beyond the retention and the deleting of persons; "
        "delete once the result is checked")
