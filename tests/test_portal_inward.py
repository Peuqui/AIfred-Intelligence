"""The messages a visit hands inward (the Portal plugin's table „Nachricht nach innen"): the rows are saved into and
read back from the plugin's own file, a row names a channel that exists (never the portal itself), and the form shows
the table with the channels as a dropdown and its explanation in both languages. The doors' table:
``test_portal_doors.py``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import plugin_admin, plugin_registry
from aifred.lib.plugin_base import TableRow
from aifred.lib.user_error import Invalid
from aifred.plugins.channels.portal_channel import PortalChannel_instance, inward

ROW: TableRow = {"channel": "freeecho2", "target": "*"}


def row(**changes: Any) -> TableRow:
    return {**ROW, **changes}


def save(*rows: TableRow) -> None:
    inward_table().save(list(rows))


def inward_table():
    """The table of the messages inward (the plugin keeps the doors in a table of its own)."""
    return next(table for table in PortalChannel_instance.table_settings if table.key == "inward")


class _Channel:
    def __init__(self, name: str) -> None:
        self.name = name


@pytest.fixture
def channels(monkeypatch: pytest.MonkeyPatch) -> None:
    """The channels of the machine, stand-ins: the portal itself and two others, named as the interface names them."""
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: {"portal": _Channel("portal"), "freeecho2": _Channel("freeecho2"), "email": _Channel("email")})
    monkeypatch.setattr(plugin_registry, "plugin_label", lambda plugin: plugin.name.title())


@pytest.fixture
def inward_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "inward.json"
    monkeypatch.setattr(inward, "INWARD_FILE", path)
    return path


# ---- saving and reading -----------------------------------------------------------------------------------------


def test_rows_are_saved_into_the_file_and_read_back_by_the_one_reader(inward_file: Path) -> None:
    save(ROW, row(channel="email", target=""))
    assert json.loads(inward_file.read_text(encoding="utf-8")) == [
        {"channel": "freeecho2", "target": "*"}, {"channel": "email", "target": ""},
    ]
    assert inward.inward_rows() == [ROW, row(channel="email", target="")]
    assert inward_table().load() == [ROW, row(channel="email", target="")]


def test_no_file_is_no_rows(inward_file: Path) -> None:
    assert inward.inward_rows() == []


def test_the_cells_are_trimmed_and_an_empty_target_is_the_channel_s_default(inward_file: Path) -> None:
    save(row(channel=" freeecho2 ", target="  "))
    assert inward.inward_rows() == [row(target="")]


def test_the_reader_refuses_what_the_save_refuses(inward_file: Path) -> None:
    inward_file.write_text(json.dumps([{"channel": "", "target": ""}]), encoding="utf-8")
    with pytest.raises(Invalid, match="channel"):
        inward.inward_rows()


# ---- what a row may name ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("bad", "needle"), [
    (row(channel=""), "channel"),
    (row(channel="portal"), "portal"),
    (row(channel="gibt-es-nicht"), "gibt-es-nicht"),
])
def test_a_wrong_row_is_refused_with_its_reason_and_nothing_is_written(channels, inward_file: Path, bad: TableRow, needle: str) -> None:
    with pytest.raises(Invalid, match=needle):
        save(ROW, bad)                      # the first row is fine: nothing of it may be kept
    assert not inward_file.exists()


def test_the_options_are_every_channel_but_the_portal_itself_with_their_names(channels) -> None:
    assert inward.channel_options() == [("freeecho2", "Freeecho2"), ("email", "Email")]


# ---- the form ---------------------------------------------------------------------------------------------------


def test_the_form_shows_the_table_with_its_columns_and_the_translated_placeholder(channels) -> None:
    for lang, heading, channel_label, target_label, placeholder in (
        ("de", "Nachricht nach innen", "Kanal", "Ziel", "leer = Vorgabe des Kanals, * = alle Räume"),
        ("en", "Message inward", "Channel", "Target", "empty = the channel's default, * = every room"),
    ):
        (table,) = [table for table in plugin_admin.form("portal", lang).tables if table.key == "inward"]
        assert table.label == heading and table.hint
        assert [(column.key, column.label, column.options) for column in table.columns] == [
            ("channel", channel_label, [("freeecho2", "Freeecho2"), ("email", "Email")]),
            ("target", target_label, []),
        ]
        assert table.columns[1].placeholder == placeholder


def test_the_rows_the_form_sends_are_what_the_plugin_keeps(channels, inward_file: Path) -> None:
    """The form's save hands the plugin its rows (the core's table path is tested in ``test_plugin_admin.py``): what
    reaches ``save_rows`` is what the file holds."""
    inward_table().save([ROW, row(channel="email", target="Küche")])
    assert json.loads(inward_file.read_text(encoding="utf-8")) == [
        {"channel": "freeecho2", "target": "*"}, {"channel": "email", "target": "Küche"},
    ]
