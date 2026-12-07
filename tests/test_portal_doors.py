"""The doors of the Portal channel: the table of the plugin's form (rows in ``doors.json``, a password per door in the
credential broker), what it refuses, and the cameras built from it. Never the machine's own file or .env (fixture
``portal_doors``)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import plugin_admin
from aifred.lib.credential_broker import broker
from aifred.lib.plugin_base import TableSetting, TableRow
from aifred.lib.user_error import Invalid, Missing
from aifred.plugins.channels.portal_channel import PortalChannel_instance, backchannel, doors

FRONT_PASSWORD = "pw-front-d41c"
BACK_PASSWORD = "pw-back-77ab"
FRONT: TableRow = {
    "name": "Haustür", "host": "192.168.0.251", "port": "", "speaker_stream": "", "mic_stream": "", "volume": "",
    "source": "", "user": "admin", "password": FRONT_PASSWORD,
}
BACK: TableRow = {
    "name": "Garten", "host": "garden.test", "port": 8554, "speaker_stream": "speaker", "mic_stream": "mic", "volume": 60,
    "source": "", "user": "gardener", "password": BACK_PASSWORD,
}


def row(**changes: Any) -> TableRow:
    return {**FRONT, **changes}


def doors_table() -> TableSetting:
    """The table of the doors (the plugin keeps the messages inward in a table of its own)."""
    return next(table for table in PortalChannel_instance.table_settings if table.key == "doors")


def save(*rows: TableRow) -> None:
    doors_table().save(list(rows))


def stored_password(name: str) -> str:
    return broker.get(doors.password_service(name), "password")


def env_text(portal_doors: Path) -> str:
    return (portal_doors.parent / ".env").read_text()


# ---- saving -----------------------------------------------------------------------------------------------------


def test_the_doors_are_saved_without_their_password_and_read_back_with_it(portal_doors: Path) -> None:
    save(FRONT, BACK)
    assert json.loads(portal_doors.read_text(encoding="utf-8")) == [
        {"name": "Haustür", "host": "192.168.0.251", "user": "admin"},
        {"name": "Garten", "host": "garden.test", "port": 8554, "speaker_stream": "speaker", "mic_stream": "mic", "volume": 60,
         "user": "gardener"},
    ]
    assert FRONT_PASSWORD not in portal_doors.read_text(encoding="utf-8") and BACK_PASSWORD not in portal_doors.read_text(encoding="utf-8")
    assert doors_table().load() == [
        {**FRONT, "port": "", "volume": ""}, {**BACK, "port": 8554, "volume": 60},
    ]
    assert doors.door_names() == ["Haustür", "Garten"]


def test_a_door_has_the_defaults_for_what_its_row_leaves_empty_and_takes_what_it_sets(portal_doors: Path) -> None:
    save(FRONT, BACK)
    assert doors.door("Haustür") == backchannel.Camera(
        "192.168.0.251", 554, "admin", FRONT_PASSWORD, "h264Preview_01_main", "h264Preview_01_sub",
    )
    assert doors.door("Garten") == backchannel.Camera("garden.test", 8554, "gardener", BACK_PASSWORD, "speaker", "mic")


def test_the_cells_are_trimmed_and_a_port_typed_as_text_is_a_number(portal_doors: Path) -> None:
    save(row(name="  Haustür ", host=" 192.168.0.251", port=" 8554 ", user="admin "))
    assert doors.door("Haustür").port == 8554 and doors.door("Haustür").host == "192.168.0.251"


def test_an_unknown_door_is_missing_and_says_which(portal_doors: Path) -> None:
    save(FRONT)
    with pytest.raises(Missing, match="Keller"):
        doors.door("Keller")


@pytest.mark.parametrize(("bad", "needle"), [
    (row(name=""), "needs a name"),
    (row(name="   "), "needs a name"),
    (row(host=""), "Haustür"),
    (row(user=""), "Haustür"),
    (row(port=0), "1 to 65535"),
    (row(port=65536), "1 to 65535"),
    (row(port=-1), "1 to 65535"),
    (row(port=554.5), "1 to 65535"),
    (row(port="abc"), "1 to 65535"),
])
def test_a_wrong_row_is_refused_with_its_reason_and_nothing_is_written(portal_doors: Path, bad: TableRow, needle: str) -> None:
    with pytest.raises(Invalid, match=needle) as refused:
        save(BACK, bad)                     # the first row is fine: nothing of it may be kept
    assert FRONT_PASSWORD not in str(refused.value)
    assert not portal_doors.exists() and stored_password("Garten") == ""
    assert BACK_PASSWORD not in env_text(portal_doors)


def test_a_missing_host_and_user_name_what_is_missing(portal_doors: Path) -> None:
    with pytest.raises(Invalid, match="address"):
        save(row(host=""))
    with pytest.raises(Invalid, match="user"):
        save(row(user=""))


def test_a_name_twice_is_refused(portal_doors: Path) -> None:
    with pytest.raises(Invalid, match="Haustür.*more than once"):
        save(FRONT, row(host="other.test"))
    assert not portal_doors.exists()


# ---- the password -----------------------------------------------------------------------------------------------


def test_a_new_password_goes_to_the_broker_under_the_door_not_into_the_file(portal_doors: Path) -> None:
    save(FRONT, BACK)
    assert stored_password("Haustür") == FRONT_PASSWORD and stored_password("Garten") == BACK_PASSWORD
    assert doors.password_service("Haustür") != doors.password_service("Garten")
    assert FRONT_PASSWORD in env_text(portal_doors)         # persisted in the (test's) .env as every credential is


def test_an_empty_password_cell_keeps_the_stored_password_of_the_door(portal_doors: Path) -> None:
    save(FRONT, BACK)
    save(row(password="", host="new-host.test"), {**BACK, "password": ""})
    assert doors.door("Haustür").host == "new-host.test" and doors.door("Haustür").password == FRONT_PASSWORD
    assert doors.door("Garten").password == BACK_PASSWORD


def test_a_password_typed_again_replaces_the_stored_one(portal_doors: Path) -> None:
    save(FRONT)
    save(row(password="pw-changed"))
    assert doors.door("Haustür").password == "pw-changed"


def test_a_new_door_without_a_password_is_refused_naming_the_door_not_a_password(portal_doors: Path) -> None:
    save(FRONT)
    with pytest.raises(Invalid) as refused:
        save(FRONT, {**BACK, "password": ""})
    assert "Garten" in str(refused.value) and "password" in str(refused.value)
    assert FRONT_PASSWORD not in str(refused.value) and BACK_PASSWORD not in str(refused.value)
    assert doors.door_names() == ["Haustür"]                # the old state stays


def test_a_renamed_door_without_a_new_password_is_refused_and_nothing_changes(portal_doors: Path) -> None:
    save(FRONT)
    with pytest.raises(Invalid, match="Vordertür"):
        save(row(name="Vordertür", password=""))
    assert doors.door_names() == ["Haustür"] and stored_password("Haustür") == FRONT_PASSWORD
    save(row(name="Vordertür", password="pw-new-name"))      # with a password it is a rename
    assert doors.door_names() == ["Vordertür"] and doors.door("Vordertür").password == "pw-new-name"
    assert stored_password("Haustür") == ""                  # the old name took its password along


def test_a_deleted_door_takes_its_password_with_it_and_keeps_the_others(portal_doors: Path) -> None:
    save(FRONT, BACK)
    save({**BACK, "password": ""})
    assert doors.door_names() == ["Garten"]
    assert stored_password("Haustür") == "" and FRONT_PASSWORD not in env_text(portal_doors)
    assert stored_password("Garten") == BACK_PASSWORD
    save()
    assert doors.door_names() == [] and stored_password("Garten") == "" and BACK_PASSWORD not in env_text(portal_doors)


def test_a_door_whose_password_is_gone_is_an_error_naming_it(portal_doors: Path) -> None:
    save(FRONT)
    broker.forget(doors.password_service("Haustür"), "password")
    with pytest.raises(Invalid, match="Haustür"):
        doors.door("Haustür")


# ---- the file ---------------------------------------------------------------------------------------------------


def test_the_reader_refuses_what_the_save_refuses(portal_doors: Path) -> None:
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "", "user": "admin"}]), encoding="utf-8")
    with pytest.raises(Invalid, match="Haustür"):
        doors.door_names()
    portal_doors.write_text(json.dumps([{"name": "A", "host": "h", "user": "u"}, {"name": "A", "host": "h", "user": "u"}]), encoding="utf-8")
    with pytest.raises(Invalid, match="more than once"):
        doors.door_names()


def test_no_file_is_no_doors(portal_doors: Path) -> None:
    assert doors.door_names() == [] and not doors.has_complete_door()


def test_the_channel_is_configured_with_one_complete_door(portal_doors: Path) -> None:
    assert not PortalChannel_instance.is_configured()
    save(FRONT)
    assert PortalChannel_instance.is_configured()
    broker.forget(doors.password_service("Haustür"), "password")
    assert not PortalChannel_instance.is_configured()


def test_a_door_is_as_loud_as_its_row_says_and_full_loud_when_the_row_leaves_it_empty(portal_doors: Path) -> None:
    save(FRONT, BACK)
    assert doors.door_volume("Haustür") == 1.0 and doors.door_volume("Garten") == 0.6
    with pytest.raises(Missing):
        doors.door_volume("Keller")


@pytest.mark.parametrize("volume", [0, 101, 55.5, "laut", -10])
def test_a_volume_outside_1_to_100_is_refused_naming_the_door(portal_doors: Path, volume: object) -> None:
    with pytest.raises(Invalid, match="Haustür"):
        save(row(volume=volume))
    assert not portal_doors.exists()


# ---- the source of the alerts a door takes as a visit ------------------------------------------------------------


def test_a_door_takes_the_alerts_of_the_source_its_row_names_and_none_otherwise(portal_doors: Path) -> None:
    save(FRONT, row(name="Garten", host="garden.test", user="gardener", password="pw-garden", source=" cam/rtsp_reolink "))
    assert doors.door_source("Garten") == "cam/rtsp_reolink"
    assert doors.door_source("Haustür") == ""              # an empty cell: this door takes no alert as a visit
    with pytest.raises(Missing):
        doors.door_source("Keller")


def test_a_source_is_read_back_with_the_row_and_survives_a_save_without_it(portal_doors: Path) -> None:
    save(FRONT)
    assert doors_table().load()[0]["source"] == ""
    save(row(source="cam/rtsp_reolink", password=""))
    assert doors_table().load()[0]["source"] == "cam/rtsp_reolink"
    save(row(source="", password=""))                      # cleared: the door takes no alerts as visits again
    assert doors_table().load()[0]["source"] == "" and doors.door_source("Haustür") == ""


# ---- the form ---------------------------------------------------------------------------------------------------


def test_the_form_has_the_doors_as_a_table_and_the_language_and_the_settings_as_its_fields(portal_doors: Path) -> None:
    assert [(column.key, column.is_number, column.is_password) for column in doors_table().columns] == [
        ("name", False, False), ("host", False, False), ("port", True, False), ("speaker_stream", False, False),
        ("mic_stream", False, False), ("volume", True, False), ("source", False, False), ("user", False, False),
        ("password", False, True),
    ]
    assert [field.env_key for field in PortalChannel_instance.credential_fields][:3] == ["PORTAL_LANGUAGE", "PORTAL_START_TONE", "PORTAL_END_TONE"]


def test_the_form_never_shows_a_password_and_says_which_doors_hold_one(portal_doors: Path) -> None:
    save(FRONT, BACK)
    portal = plugin_admin.form("portal", "de")
    (table,) = [table for table in portal.tables if table.key == "doors"]
    assert table.rows[0]["password"] == "" and table.rows[1]["password"] == ""
    assert table.stored == [["password"], ["password"]]
    assert [row_["name"] for row_ in table.rows] == ["Haustür", "Garten"]
    assert FRONT_PASSWORD not in repr(portal) and BACK_PASSWORD not in repr(portal)
    assert doors.door("Haustür").password == FRONT_PASSWORD         # the plugin's own copy was not blanked


def test_the_table_explains_itself_in_both_languages(portal_doors: Path) -> None:
    for lang, heading, name_column, parts in (
        ("de", "Türen", "Name (= Raum)", ("Name ist der Raum", "leeres Feld behält", "umbenennt", "neu eingeben",
                                        "Quelle", "Vigilantia")),
        ("en", "Doors", "Name (= room)", ("name is the room", "empty field keeps", "Renaming", "entered again",
                                          "source", "Vigilantia")),
    ):
        (table,) = [table for table in plugin_admin.form("portal", lang).tables if table.key == "doors"]
        assert table.label == heading and table.columns[0].label == name_column
        assert all(part in table.hint for part in parts), (lang, table.hint)
        assert all(column.label != column.key for column in table.columns)


def test_every_refusal_is_worded_in_both_languages_without_a_password(portal_doors: Path) -> None:
    refusals = [
        Invalid("door_needs_name", catalog=doors.PLUGIN_DIR),
        *(Invalid(key, catalog=doors.PLUGIN_DIR, door="Haustür")
          for key in ("door_needs_host", "door_needs_user", "door_name_duplicate", "door_needs_password")),
        Invalid("door_port_range", catalog=doors.PLUGIN_DIR, door="Haustür", low=1, high=65535),
        Missing("no_door", catalog=doors.PLUGIN_DIR, door="Haustür"),
    ]
    for refusal in refusals:
        for lang in ("de", "en"):
            text = refusal.message(lang)
            assert text and not text.startswith("error_") and "{" not in text
        assert "Haustür" in refusal.message("de") or refusal.key == "door_needs_name"


# ---- the audio test script --------------------------------------------------------------------------------------


def script_camera(*argv: str) -> backchannel.Camera:
    """The camera the script would use for ``argv`` (``probe`` is only the mode here, nothing is contacted)."""
    from aifred.plugins.channels.portal_channel.scripts import door_audio_test

    parser_args = door_audio_test.parse_args(["probe", *argv])
    return door_audio_test.camera_of(parser_args)


def test_the_script_takes_the_only_door(portal_doors: Path) -> None:
    save(FRONT)
    assert script_camera() == doors.door("Haustür")


def test_the_script_takes_the_door_it_is_told_to(portal_doors: Path) -> None:
    save(FRONT, BACK)
    assert script_camera("--door", "Garten") == doors.door("Garten")


def test_the_script_with_several_doors_and_no_choice_lists_their_names(portal_doors: Path) -> None:
    save(FRONT, BACK)
    with pytest.raises(ValueError, match="Haustür, Garten"):
        script_camera()


def test_the_script_names_an_unknown_door(portal_doors: Path) -> None:
    save(FRONT)
    with pytest.raises(KeyError, match="Keller"):
        script_camera("--door", "Keller")


def test_the_script_replaces_single_values_of_the_door_for_one_run(portal_doors: Path) -> None:
    save(FRONT)
    camera = script_camera("--host", "other.test", "--port", "8554", "--speaker-path", "sp", "--user", "me", "--password", "pw")
    assert camera == backchannel.Camera("other.test", 8554, "me", "pw", "sp", "h264Preview_01_sub")


def test_the_script_works_without_any_door_when_the_command_line_gives_the_login(portal_doors: Path) -> None:
    assert script_camera("--host", "cam.test", "--user", "me", "--password", "pw") == backchannel.Camera(
        "cam.test", 554, "me", "pw", "h264Preview_01_main", "h264Preview_01_sub",
    )
    with pytest.raises(ValueError, match="host, user, password"):
        script_camera()
