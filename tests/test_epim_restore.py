"""The EPIM plugin restores a backup in one place (``firebird.restore``): the maintenance (rebuild, test fixture) and
the deletion sync (``deletion_sync.py``, until Paket 8b a script in scripts/) call it. Before Paket 6a there were three
(the core's copy for the script and two in the maintenance)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from epim_testdb import copy_fixture, requires_fixture

from aifred.plugins.tools.epim import firebird, maintenance

REPO = Path(__file__).resolve().parent.parent
CALLERS = (REPO / "aifred" / "plugins" / "tools" / "epim" / "maintenance.py",
           REPO / "aifred" / "plugins" / "tools" / "epim" / "deletion_sync.py")


def _restore_calls(path: Path) -> list[str]:
    """``<object>.restore`` for every call of a method named restore in the file."""
    return [ast.unparse(node.func) for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "restore"]


@pytest.mark.parametrize("path", CALLERS, ids=lambda path: path.name)
def test_every_restore_of_a_caller_is_the_plugin_s_one(path: Path) -> None:
    calls = _restore_calls(path)
    assert calls and set(calls) == {"firebird.restore"}


@requires_fixture
def test_a_backup_restores_with_every_record(tmp_path: Path) -> None:
    source = copy_fixture(tmp_path)
    backup = tmp_path / "test.fbk"
    lines = maintenance._service_lines(lambda svc: svc.backup(str(source), str(backup), collect_garbage=0,
                                                              no_db_triggers=1))
    assert not [line for line in lines if "ERROR" in line.upper()]
    restored = tmp_path / "restored.epim"
    firebird.restore(backup, restored)
    assert maintenance.record_counts(restored) == maintenance.record_counts(source)
