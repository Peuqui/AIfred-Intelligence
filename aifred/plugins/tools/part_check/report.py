"""The text the model reads: one block per part, then the penetration of the STEP pairs."""
from __future__ import annotations

from dataclasses import dataclass

from . import config
from .measure_worker import (
    FORMAT_STEP,
    KIND_BORE,
    KIND_PARTIAL,
    KIND_PIN,
    CylinderGroup,
    PartMeasurement,
)
from .numbers import plain_number
from .settings import PartCheckSettings

AXES = ("X", "Y", "Z")
KIND_TEXT = {KIND_BORE: ("bore", "bores"), KIND_PIN: ("pin", "pins"),
             KIND_PARTIAL: ("partial cylindrical surface", "partial cylindrical surfaces")}


def _length(value: float) -> str:
    return plain_number(value, config.LENGTH_DECIMALS)


def _area(value: float) -> str:
    return plain_number(value, config.AREA_DECIMALS)


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def header(settings: PartCheckSettings) -> str:
    volume = " × ".join(_length(size) for size in (settings.build_x_mm, settings.build_y_mm, settings.build_z_mm))
    return (f"Part check. Lengths in mm, areas in mm², volumes in mm³. Build volume {volume} mm (X × Y × Z); overhang "
            f"limit {plain_number(settings.overhang_angle_deg, 1)}° from the vertical.")


def fit_text(size: list[float], settings: PartCheckSettings) -> str:
    """Whether the part fits the build volume as it lies (its bounding box, Z up) and after a 90° turn about Z."""
    limit = (settings.build_x_mm, settings.build_y_mm, settings.build_z_mm)
    tolerance = config.FIT_TOLERANCE_MM
    as_stored = all(own <= allowed + tolerance for own, allowed in zip(size, limit))
    turned = (size[1], size[0], size[2])
    rotated = all(own <= allowed + tolerance for own, allowed in zip(turned, limit))
    text = f"fits as stored: {_yes_no(as_stored)}; fits after a 90° rotation about Z: {_yes_no(rotated)}"
    if not as_stored:
        excess = [f"{axis} {_length(own)} > {_length(allowed)} (by {_length(own - allowed)})"
                  for axis, own, allowed in zip(AXES, size, limit) if own > allowed + tolerance]
        text += f"; as stored too large in {', '.join(excess)}" if excess else ""
    return text


def _cylinder_line(group: CylinderGroup) -> str:
    singular, plural = KIND_TEXT[group.kind]
    return f"  Ø {_length(group.diameter_mm)}, axis {group.axis}: {group.count} {singular if group.count == 1 else plural}"


def _mesh_lines(measurement: PartMeasurement) -> list[str]:
    mesh = measurement.mesh
    assert mesh is not None
    lines = [f"Mesh: {mesh.triangles} triangles"
             + (f", {mesh.degenerate_triangles} degenerate (ignored)" if mesh.degenerate_triangles else "")]
    if not measurement.closed:
        lines.append(f"NOT CLOSED: {mesh.open_edges} edges in only one triangle, {mesh.non_manifold_edges} edges in "
                     "more than two; volume and overhang are not reliable")
    elif not mesh.oriented_consistently:
        lines.append("Triangles wind inconsistently (neighbours disagree on inside and outside): the volume is not reliable")
    elif mesh.normals_inward:
        lines.append("The triangles wind inwards (normals point into the part): the volume is given as a positive number "
                     "and the overhang was computed with the normals turned")
    return lines


def format_part(name: str, measurement: PartMeasurement, settings: PartCheckSettings) -> str:
    size = [high - low for low, high in zip(measurement.bbox_min, measurement.bbox_max)]
    step = measurement.file_format == FORMAT_STEP
    valid = "valid: yes" if measurement.valid else "valid: NO (OpenCascade's check failed)"
    if step:
        status = f"{valid} | solids: {measurement.bodies} | closed (all shells): {_yes_no(measurement.closed)}"
    else:
        status = (f"valid: not checked (STL has no validity check) | bodies: {measurement.bodies} | closed (every edge "
                  f"in exactly two triangles): {_yes_no(measurement.closed)}")
    surface_share = (measurement.overhang_area_mm2 / measurement.area_mm2 * 100) if measurement.area_mm2 else 0.0
    box = " | ".join(f"{axis} {_length(low)} … {_length(high)} (size {_length(extent)})"
                     for axis, low, high, extent in zip(AXES, measurement.bbox_min, measurement.bbox_max, size))
    angle = plain_number(settings.overhang_angle_deg, 1)
    lines = [
        f"== {name} ==",
        f"Format: {measurement.file_format} | {status}",
        *(_mesh_lines(measurement) if measurement.mesh else []),
        (f"Volume: {plain_number(measurement.volume_mm3, config.VOLUME_DECIMALS)} mm³ | surface area: "
         f"{_area(measurement.area_mm2)} mm²"),
        f"Bounding box: {box}",
        f"Build volume: {fit_text(size, settings)}",
        (f"Overhang (downward-facing surface more than {angle}° from the vertical, print bed contact excluded): "
         f"{_area(measurement.overhang_area_mm2)} mm² ({plain_number(surface_share, config.PERCENT_DECIMALS)} % of the "
         f"surface); flat on the print bed: {_area(measurement.bed_contact_area_mm2)} mm²"),
    ]
    if step:
        lines.append("Cylindrical features (by diameter; a bore or pin only where the faces of one axis close the circle):"
                     if measurement.cylinders else "Cylindrical features: none")
        lines.extend(_cylinder_line(group) for group in measurement.cylinders)
    return "\n".join(lines)


def format_error(name: str, reason: str) -> str:
    return f"== {name} ==\nCOULD NOT BE MEASURED: {reason}"


@dataclass
class Penetration:
    """The shared volume of two STEP parts, or why it could not be computed."""

    first: str
    second: str
    shared_mm3: float
    smaller_part_mm3: float
    error: str = ""


def format_penetrations(pairs: list[Penetration], stl_names: list[str]) -> str:
    lines = ["== Penetration (volume two parts share, in the position the files store them) =="]
    for pair in pairs:
        label = f"{pair.first} ∩ {pair.second}: "
        if pair.error:
            lines.append(label + f"COULD NOT BE COMPUTED: {pair.error}")
            continue
        share = (f" ({plain_number(pair.shared_mm3 / pair.smaller_part_mm3 * 100, config.PERCENT_DECIMALS)} % of the "
                 "smaller part)" if pair.smaller_part_mm3 else "")
        lines.append(label + f"{plain_number(pair.shared_mm3, config.VOLUME_DECIMALS)} mm³{share}")
    if stl_names:
        lines.append("Not computed for STL files (boolean operations on meshes are not reliable): " + ", ".join(stl_names))
    return "\n".join(lines)
