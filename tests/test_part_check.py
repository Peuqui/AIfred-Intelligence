"""Part check plugin (Officina): measuring STEP and STL parts in a child process.

The parts are built with build123d in the test, with sizes that can be done by hand (a 40 × 30 × 5 plate: volume 6000,
surface 3100), and written as real STEP and STL files into the (temporary) documents folder; the STEP tests run the real
child process.
"""
from __future__ import annotations

import asyncio
import json
import re
import struct
import sys
import time
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any

import build123d as b
import numpy as np
import pytest

from aifred.lib import config as core_config
from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_READONLY
from aifred.plugins.tools.part_check import config, measure_worker, report, settings, worker_process
from aifred.plugins.tools.part_check import plugin as part_check
from aifred.plugins.tools.part_check.check import check_parts
from aifred.plugins.tools.part_check.measure_worker import PartMeasurement

PLUGIN_DIR = Path(measure_worker.__file__).parent
OWNER = PluginContext(agent_id="aifred", lang="de", session_id="a" * 32, source="browser", trust="owner")
FOREIGN = PluginContext(agent_id="aifred", lang="de", session_id="a" * 32, source="email", trust="external")
SETTINGS = settings.PartCheckSettings(350, 350, 400, 0.4, 1.2, 0.2, 45)
PARAMETERS = worker_process.worker_parameters(SETTINGS.overhang_angle_deg)
FOLDER = "part_check_test"


@pytest.fixture
def parts() -> Iterator[Path]:
    """A folder inside the documents folder for the test's files."""
    folder = core_config.DOCUMENTS_DIR / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    yield folder
    for path in folder.iterdir():
        path.unlink()
    folder.rmdir()


def run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine)


def measure_step(shape: b.Shape, folder: Path, name: str = "part.step") -> PartMeasurement:
    path = folder / name
    b.export_step(shape, str(path))
    return run(worker_process.measure(path, True, PARAMETERS))


def stl_file(shape: b.Shape, folder: Path, name: str = "part.stl", ascii_format: bool = False) -> Path:
    path = folder / name
    b.export_stl(shape, str(path), ascii_format=ascii_format)
    return path


def measure_stl(path: Path) -> PartMeasurement:
    return measure_worker.measure_stl(path, PARAMETERS)


def binary_stl_triangles(path: Path) -> np.ndarray:
    data = path.read_bytes()
    (count,) = struct.unpack("<I", data[80:84])
    return np.frombuffer(data, dtype=np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attr", "<u2")]),
                         count=count, offset=84).copy()


def write_binary_stl(path: Path, records: np.ndarray) -> None:
    path.write_bytes(b"\0" * 80 + struct.pack("<I", len(records)) + records.tobytes())


def plate() -> b.Shape:
    return b.Box(40, 30, 5)


def t_shape() -> b.Shape:
    """A stem 10 × 10 × 20 standing on the bed with a bar 40 × 10 × 5 on top: the bar's underside sticks out 15 mm on
    each side of the stem, 2 × 15 × 10 = 300 mm² facing down in mid-air."""
    stem = b.Pos(0, 0, 10) * b.Box(10, 10, 20)
    bar = b.Pos(0, 0, 22.5) * b.Box(40, 10, 5)
    return stem + bar


def trapezoid(top_extra: float) -> b.Shape:
    """A bar 20 mm long (Y) with a trapezoid section, 10 mm high, 10 mm wide at the bottom and 10 + 2 * top_extra at the
    top: its two sloping sides face down and lean out by top_extra over 10 mm of height."""
    section = b.Polygon((-5, 0), (5, 0), (5 + top_extra, 10), (-5 - top_extra, 10), align=None)
    return b.extrude(b.Plane.XZ * section, amount=20)


# ── The plate: the numbers by hand ───────────────────────────────────────────────────────────────────────────────────

def test_a_plate_in_step_has_the_hand_calculated_numbers(parts: Path) -> None:
    measured = measure_step(plate(), parts)
    assert (measured.file_format, measured.valid, measured.bodies, measured.closed) == ("STEP", True, 1, True)
    assert measured.volume_mm3 == pytest.approx(40 * 30 * 5)
    assert measured.area_mm2 == pytest.approx(2 * (40 * 30 + 40 * 5 + 30 * 5))
    assert measured.bbox_min == pytest.approx([-20, -15, -2.5])
    assert measured.bbox_max == pytest.approx([20, 15, 2.5])
    assert measured.bed_contact_area_mm2 == pytest.approx(40 * 30)
    assert (measured.overhang_area_mm2, measured.cylinders) == (0, [])


@pytest.mark.parametrize("ascii_format", [False, True])
def test_the_same_plate_as_stl_has_the_same_numbers(parts: Path, ascii_format: bool) -> None:
    from_step = measure_step(plate(), parts)
    from_stl = measure_stl(stl_file(plate(), parts, ascii_format=ascii_format))
    assert (from_stl.file_format, from_stl.valid, from_stl.bodies, from_stl.closed) == ("STL", None, 1, True)
    assert from_stl.volume_mm3 == pytest.approx(from_step.volume_mm3, rel=1e-6)
    assert from_stl.area_mm2 == pytest.approx(from_step.area_mm2, rel=1e-6)
    assert from_stl.bbox_min == pytest.approx(from_step.bbox_min, abs=1e-4)
    assert from_stl.bbox_max == pytest.approx(from_step.bbox_max, abs=1e-4)
    assert from_stl.bed_contact_area_mm2 == pytest.approx(40 * 30, rel=1e-6)


def test_the_text_for_the_model_names_every_measured_value_with_its_unit(parts: Path) -> None:
    b.export_step(plate(), str(parts / "plate.step"))
    text = run(check_parts([f"{FOLDER}/plate.step"], SETTINGS))
    for expected in ("Volume: 6000 mm³", "surface area: 3100 mm²", "X -20 … 20 (size 40)", "Z -2.5 … 2.5 (size 5)",
                     "valid: yes", "solids: 1", "closed (all shells): yes", "fits as stored: yes",
                     "Build volume 350 × 350 × 400 mm", "0 mm² (0 % of the surface)", "flat on the print bed: 1200 mm²"):
        assert expected in text, expected


# ── Closed ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_an_stl_without_one_triangle_is_not_closed(parts: Path) -> None:
    records = binary_stl_triangles(stl_file(plate(), parts))
    write_binary_stl(parts / "hole.stl", records[:-1])
    measured = measure_stl(parts / "hole.stl")
    assert not measured.closed
    assert measured.mesh is not None and measured.mesh.open_edges == 3        # the missing triangle's three edges
    text = report.format_part("hole.stl", measured, SETTINGS)
    assert "NOT CLOSED: 3 edges in only one triangle" in text


def test_two_loose_boxes_in_one_stl_are_two_bodies_and_a_shared_edge_makes_them_one(parts: Path) -> None:
    apart = b.Compound([b.Box(10, 10, 10), b.Pos(30, 0, 0) * b.Box(10, 10, 10)])
    assert measure_stl(stl_file(apart, parts, "apart.stl")).bodies == 2
    assert measure_stl(stl_file(b.Box(10, 10, 10), parts, "one.stl")).bodies == 1


def test_a_binary_stl_cut_off_in_the_middle_is_refused(parts: Path) -> None:
    path = stl_file(plate(), parts)
    path.write_bytes(path.read_bytes()[:-30])
    with pytest.raises(measure_worker.PartFileError, match="not an STL file"):
        measure_stl(path)


# ── Build volume ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_part_larger_than_the_build_volume_does_not_fit_in_either_position() -> None:
    text = report.fit_text([500, 30, 5], SETTINGS)
    assert text.startswith("fits as stored: no; fits after a 90° rotation about Z: no")
    assert "X 500 > 350 (by 150)" in text


def test_a_part_that_fits_only_turned_is_reported_as_such(parts: Path) -> None:
    narrow_printer = settings.PartCheckSettings(300, 100, 400, 0.4, 1.2, 0.2, 45)
    b.export_step(b.Box(250, 80, 10), str(parts / "long.step"))            # 250 along X
    b.export_step(b.Box(80, 250, 10), str(parts / "across.step"))          # 250 along Y: too long for Y = 100
    long_text = run(check_parts([f"{FOLDER}/long.step"], narrow_printer))
    across_text = run(check_parts([f"{FOLDER}/across.step"], narrow_printer))
    assert "fits as stored: yes; fits after a 90° rotation about Z: no" in long_text
    assert "fits as stored: no; fits after a 90° rotation about Z: yes" in across_text


def test_a_part_exactly_as_large_as_the_build_volume_fits() -> None:
    assert report.fit_text([350, 350, 400.000001], SETTINGS).startswith("fits as stored: yes")


# ── Overhang ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_bar_of_a_t_shape_is_overhang_and_a_cube_is_not(parts: Path) -> None:
    t_step = measure_step(t_shape(), parts)
    assert t_step.overhang_area_mm2 == pytest.approx(2 * 15 * 10)
    assert t_step.bed_contact_area_mm2 == pytest.approx(10 * 10)
    t_stl = measure_stl(stl_file(t_shape(), parts))
    assert t_stl.overhang_area_mm2 == pytest.approx(300, rel=1e-6)
    assert t_stl.bed_contact_area_mm2 == pytest.approx(100, rel=1e-6)
    cube = measure_step(b.Box(20, 20, 20), parts)
    assert (cube.overhang_area_mm2, cube.bed_contact_area_mm2) == (0, pytest.approx(400))


def test_a_45_degree_chamfer_is_no_overhang_and_a_flatter_slope_is(parts: Path) -> None:
    assert measure_stl(stl_file(trapezoid(10), parts, "chamfer.stl")).overhang_area_mm2 == 0     # 45° from the vertical
    steeper = measure_stl(stl_file(trapezoid(20), parts, "flat.stl"))                           # 63° from the vertical
    assert steeper.overhang_area_mm2 == pytest.approx(2 * np.hypot(20, 10) * 20, rel=1e-6)
    assert steeper.bed_contact_area_mm2 == pytest.approx(10 * 20, rel=1e-6)


def test_the_overhang_limit_is_the_setting_not_a_constant(parts: Path) -> None:
    path = stl_file(trapezoid(10), parts)
    strict = worker_process.worker_parameters(30)           # 45° is now beyond the limit
    assert measure_worker.measure_stl(path, strict).overhang_area_mm2 == pytest.approx(2 * np.hypot(10, 10) * 20, rel=1e-6)


def test_an_stl_wound_inwards_is_measured_as_the_part_it_is(parts: Path) -> None:
    records = binary_stl_triangles(stl_file(t_shape(), parts))
    records["corners"] = records["corners"][:, [0, 2, 1], :]            # every triangle the other way round
    write_binary_stl(parts / "inside_out.stl", records)
    measured = measure_stl(parts / "inside_out.stl")
    assert measured.closed and measured.mesh is not None and measured.mesh.normals_inward
    assert measured.volume_mm3 == pytest.approx(10 * 10 * 20 + 40 * 10 * 5, rel=1e-6)
    assert measured.overhang_area_mm2 == pytest.approx(300, rel=1e-6)
    assert "wind inwards" in report.format_part("inside_out.stl", measured, SETTINGS)


# ── Cylinders ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_cylindrical_faces_are_grouped_by_diameter_and_only_closed_circles_are_bores_or_pins(parts: Path) -> None:
    body = b.Box(60, 40, 10)
    body = body - b.Pos(-20, 12, 0) * b.Cylinder(2.5, 10)                                                   # bore Ø5, vertical
    body = body - b.Pos(0, 0, 0) * (b.Rot(Y=90) * b.Cylinder(3, 70))                                       # bore Ø6, horizontal
    body = body + b.Pos(20, -12, 5 + 3) * b.Cylinder(4, 6)                                                # pin Ø8, vertical
    body = b.fillet(body.edges().filter_by(b.Axis.Z).sort_by(b.Axis.X)[-1], radius=2)                       # one rounded corner
    groups = {(g.diameter_mm, g.kind, g.axis): g.count for g in measure_step(body, parts).cylinders}
    assert groups[(5.0, "bore", "vertical")] == 1
    assert groups[(6.0, "bore", "horizontal")] == 1
    assert groups[(8.0, "pin", "vertical")] == 1
    assert [kind for (diameter, kind, _), _count in groups.items() if diameter == 4.0] == ["partial"]
    assert len(groups) == 4


def test_a_half_pin_is_only_a_partial_cylindrical_surface(parts: Path) -> None:
    half = b.Cylinder(5, 10) & b.Pos(5, 0, 0) * b.Box(10, 20, 20)
    assert [(g.diameter_mm, g.kind, g.count) for g in measure_step(half, parts).cylinders] == [(10.0, "partial", 1)]


def test_the_text_says_bore_and_pin_in_words(parts: Path) -> None:
    b.export_step(plate() - b.Cylinder(2.5, 5), str(parts / "holed.step"))
    assert "Ø 5, axis vertical: 1 bore" in run(check_parts([f"{FOLDER}/holed.step"], SETTINGS))


# ── Penetration ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_two_overlapping_boxes_share_the_volume_of_their_overlap(parts: Path) -> None:
    b.export_step(b.Box(20, 20, 20), str(parts / "a.step"))
    b.export_step(b.Pos(10, 0, 0) * b.Box(20, 20, 20), str(parts / "b.step"))       # 10 × 20 × 20 inside both
    assert run(worker_process.penetration_mm3(parts / "a.step", parts / "b.step", PARAMETERS)) == pytest.approx(4000)
    text = run(check_parts([f"{FOLDER}/a.step", f"{FOLDER}/b.step"], SETTINGS))
    assert f"{FOLDER}/a.step ∩ {FOLDER}/b.step: 4000 mm³ (50 % of the smaller part)" in text


def test_two_separate_boxes_share_nothing(parts: Path) -> None:
    b.export_step(b.Box(20, 20, 20), str(parts / "a.step"))
    b.export_step(b.Pos(50, 0, 0) * b.Box(20, 20, 20), str(parts / "b.step"))
    assert run(worker_process.penetration_mm3(parts / "a.step", parts / "b.step", PARAMETERS)) == 0
    assert "∩ part_check_test/b.step: 0 mm³" in run(check_parts([f"{FOLDER}/a.step", f"{FOLDER}/b.step"], SETTINGS))


def test_stl_files_get_no_penetration_and_the_result_says_so(parts: Path) -> None:
    stl_file(b.Box(20, 20, 20), parts, "a.stl")
    stl_file(b.Pos(10, 0, 0) * b.Box(20, 20, 20), parts, "b.stl")
    b.export_step(b.Pos(10, 0, 0) * b.Box(20, 20, 20), str(parts / "c.step"))
    text = run(check_parts([f"{FOLDER}/a.stl", f"{FOLDER}/b.stl", f"{FOLDER}/c.step"], SETTINGS))
    assert "Not computed for STL files (boolean operations on meshes are not reliable): " \
           f"{FOLDER}/a.stl, {FOLDER}/b.stl" in text
    assert "∩" not in text                                   # one STEP part: no pair


# ── The files ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_path_outside_the_documents_folder_is_refused(parts: Path) -> None:
    outside = core_config.DOCUMENTS_DIR.parent / "outside.step"
    b.export_step(plate(), str(outside))
    for name in ("../outside.step", f"{FOLDER}/../../outside.step", str(outside)):
        text = run(check_parts([name], SETTINGS))
        assert "COULD NOT BE MEASURED" in text and "Volume" not in text, name
    outside.unlink()


def test_a_file_that_is_missing_or_of_another_type_is_reported_and_the_others_are_measured(parts: Path) -> None:
    (parts / "notes.txt").write_text("not a part", encoding="utf-8")
    b.export_step(plate(), str(parts / "plate.step"))
    text = run(check_parts([f"{FOLDER}/missing.step", f"{FOLDER}/notes.txt", f"{FOLDER}/plate.step"], SETTINGS))
    assert f"== {FOLDER}/missing.step ==\nCOULD NOT BE MEASURED: File not found" in text
    assert ".txt is not supported" in text
    assert "Volume: 6000 mm³" in text


def test_a_file_that_is_no_step_file_is_reported_with_the_reason_and_the_server_goes_on(parts: Path) -> None:
    (parts / "broken.step").write_text("this is not a step file\n", encoding="utf-8")
    b.export_step(plate(), str(parts / "plate.step"))
    text = run(check_parts([f"{FOLDER}/broken.step", f"{FOLDER}/plate.step"], SETTINGS))
    assert "COULD NOT BE MEASURED: OpenCascade read no geometry" in text
    assert "Volume: 6000 mm³" in text


# ── The child process ────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_crashing_child_is_reported_with_the_file_and_the_test_process_lives(
    parts: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    b.export_step(plate(), str(parts / "plate.step"))
    monkeypatch.setattr(worker_process, "WORKER_COMMAND", [sys.executable, "-I", "-c", "import os; os.abort()"])
    text = run(check_parts([f"{FOLDER}/plate.step"], SETTINGS))
    assert f"== {FOLDER}/plate.step ==\nCOULD NOT BE MEASURED: the child process was killed by signal SIGABRT" in text
    assert "limits: 4096 MB memory" in text


def test_a_child_that_segfaults_like_opencascade_did_is_reported(parts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b.export_step(plate(), str(parts / "plate.step"))
    segfault = "import ctypes; ctypes.string_at(0)"
    monkeypatch.setattr(worker_process, "WORKER_COMMAND", [sys.executable, "-I", "-c", segfault])
    assert "killed by signal SIGSEGV" in run(check_parts([f"{FOLDER}/plate.step"], SETTINGS))


def test_a_child_that_runs_too_long_is_killed(parts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b.export_step(plate(), str(parts / "plate.step"))
    monkeypatch.setattr(worker_process, "WORKER_COMMAND", [sys.executable, "-I", "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(config, "CHILD_TIMEOUT_SECONDS", 1)
    started = time.monotonic()
    text = run(check_parts([f"{FOLDER}/plate.step"], SETTINGS))
    assert "no result within 1 s, the child process was killed" in text
    assert time.monotonic() - started < 15


def test_a_child_that_dies_with_an_exception_says_what_it_last_wrote(parts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b.export_step(plate(), str(parts / "plate.step"))
    monkeypatch.setattr(worker_process, "WORKER_COMMAND", [sys.executable, "-I", "-c", "raise MemoryError('too big')"])
    text = run(check_parts([f"{FOLDER}/plate.step"], SETTINGS))
    assert "exited with code 1" in text and "MemoryError: too big" in text


def test_the_memory_limit_is_set_in_the_child(parts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the limit the real child would measure the plate; with 300 MB it cannot even import OpenCascade."""
    b.export_step(plate(), str(parts / "plate.step"))
    monkeypatch.setattr(config, "CHILD_MEMORY_LIMIT_MB", 300)
    text = run(check_parts([f"{FOLDER}/plate.step"], SETTINGS))
    assert "COULD NOT BE MEASURED" in text and "limits: 300 MB memory" in text and "Volume" not in text


# ── The tool ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_tool_checks_work_reads_only_and_belongs_to_the_owner() -> None:
    (tool,) = part_check.get_tools(OWNER)
    assert (tool.name, tool.tier, tool.checks_work) == ("measure_part", TIER_READONLY, True)
    assert tool.parameters["required"] == ["paths"]
    assert part_check.get_tools(FOREIGN) == []


def test_the_tool_refuses_no_files_and_too_many_without_starting_a_child() -> None:
    (tool,) = part_check.get_tools(OWNER)
    assert "paths is empty" in json.loads(run(tool.executor(paths=[])))["error"]
    too_many = [f"p{number}.step" for number in range(config.MAX_PARTS_PER_CALL + 1)]
    assert "at most 8" in json.loads(run(tool.executor(paths=too_many)))["error"]


def test_the_tool_measures_through_its_executor(parts: Path) -> None:
    b.export_step(plate(), str(parts / "plate.step"))
    (tool,) = part_check.get_tools(OWNER)
    assert "Volume: 6000 mm³" in run(tool.executor(paths=[f"{FOLDER}/plate.step"]))
    assert part_check.get_ui_status("measure_part", {"paths": ["a.step", "b.stl"]}, "de") == "📐 a.step, b.stl"


# ── Settings and instruction ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_defaults_are_the_printers_and_an_empty_value_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "load_plugin_settings", lambda _file: {})
    loaded = settings.PartCheckSettings.load("x")
    assert (loaded.build_x_mm, loaded.build_y_mm, loaded.build_z_mm) == (350, 350, 400)
    assert (loaded.nozzle_mm, loaded.min_wall_mm, loaded.clearance_mm, loaded.overhang_angle_deg) == (0.4, 1.2, 0.2, 45)
    monkeypatch.setattr(settings, "load_plugin_settings", lambda _file: {settings.NOZZLE_KEY: "0.6", settings.BUILD_Z_KEY: ""})
    changed = settings.PartCheckSettings.load("x")
    assert (changed.nozzle_mm, changed.build_z_mm) == (0.6, 400)


def test_every_setting_is_a_form_field_with_a_label_and_a_default() -> None:
    fields = part_check.credential_fields
    assert [field.env_key for field in fields] == list(settings.DEFAULTS)
    texts = json.loads((PLUGIN_DIR / "i18n.json").read_text(encoding="utf-8"))
    for field in fields:
        assert field.number is not None and field.default == settings.DEFAULTS[field.env_key]
        assert set(texts[field.label_key]) == {"de", "en"}
        assert not field.is_secret


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_instruction_fills_in_every_value_and_leaves_no_placeholder(lang: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "load_plugin_settings", lambda _file: {
        settings.NOZZLE_KEY: "0.6", settings.MIN_WALL_KEY: "1.8", settings.CLEARANCE_KEY: "0.25",
        settings.OVERHANG_ANGLE_KEY: "50", settings.BUILD_X_KEY: "220", settings.BUILD_Y_KEY: "200", settings.BUILD_Z_KEY: "250"})
    text = part_check.get_prompt_instructions(lang, {"measure_part"})
    for value in ("220 × 200 × 250 mm", "0.6 mm", "1.8 mm", "1.2 mm", "0.25 mm", "50°"):     # 1.2 = two nozzles of 0.6
        assert value in text, value
    assert not re.findall(r"\{\w+\}", text)
    assert part_check.get_prompt_instructions(lang, set()) == ""


def test_both_languages_use_the_same_placeholders_and_all_of_them_exist() -> None:
    known = set(SETTINGS.placeholders())
    used = {lang: set(re.findall(r"\{(\w+)\}", (PLUGIN_DIR / "prompts" / lang / "measure_part.txt").read_text(encoding="utf-8")))
            for lang in ("de", "en")}
    assert used["de"] == used["en"] and used["de"] <= known
    assert known <= used["de"], "a setting nobody reads"


def test_the_overhang_angle_and_the_build_volume_reach_the_measurement() -> None:
    assert worker_process.worker_parameters(50).overhang_angle_deg == 50
    assert "limit 50° from the vertical" in report.header(settings.PartCheckSettings(1, 2, 3, 0.4, 1.2, 0.2, 50))
    assert "Build volume 1 × 2 × 3 mm" in report.header(settings.PartCheckSettings(1, 2, 3, 0.4, 1.2, 0.2, 50))
