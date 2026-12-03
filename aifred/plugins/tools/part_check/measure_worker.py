"""The child process of the part check: measures ONE part file, or the penetration of two STEP files, and writes the
result as JSON to stdout.

Run as a script by ``worker_process`` (``python -I measure_worker.py``, the request as JSON on stdin), never in the
server: reading a foreign file with OpenCascade can crash the process. ``-I`` leaves out the script's folder and the
environment, so this file stands alone: it imports no module of the plugin or of aifred. The parent imports it only for
the data classes below (the request's ``Parameters``, the result's ``PartMeasurement``), which keeps the JSON between
the two in one definition; ``build123d`` is imported inside the functions that need it, so the parent never loads it.

A file the parent should report as unusable (not a STEP file, a truncated STL) is a ``PartFileError``: the child answers
``{"error": ...}`` and exits normally. Anything else (a signal, an exception) is the parent's "the child died".
"""
from __future__ import annotations

import json
import math
import os
import re
import resource
import struct
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

KIND_BORE = "bore"
KIND_PIN = "pin"
KIND_PARTIAL = "partial"
AXIS_VERTICAL = "vertical"
AXIS_HORIZONTAL = "horizontal"
AXIS_INCLINED = "inclined"

FORMAT_STEP = "STEP"
FORMAT_STL = "STL"
TASK_MEASURE = "measure"
TASK_PENETRATION = "penetration"

STL_HEADER_BYTES = 84           # 80 bytes of text and the 4-byte triangle count
STL_TRIANGLE_BYTES = 50         # normal, three corners (12 floats), 2 bytes of attributes
STL_ASCII_VERTEX = re.compile(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)")


class PartFileError(Exception):
    """The file cannot be measured (its content, not a fault of the child); the message goes to the model."""


@dataclass(frozen=True)
class Parameters:
    """What the measurement needs from the plugin's config and settings (config.py, settings.py)."""

    memory_limit_mb: int
    overhang_angle_deg: float
    bed_contact_tolerance_mm: float
    stl_vertex_decimals: int
    tessellation_tolerance_mm: float
    tessellation_angular_tolerance_rad: float
    overhang_sine_epsilon: float
    full_circle_min_degrees: float
    axis_aligned_tolerance_degrees: float
    cylinder_rounding_decimals: int


@dataclass
class CylinderGroup:
    """``count`` cylindrical features of one diameter and axis direction; ``kind`` is bore or pin only where the faces
    of an axis together close the circle, otherwise partial (a fillet, a slot end, a bore cut open: not guessed)."""

    diameter_mm: float
    kind: str
    axis: str
    count: int


@dataclass
class MeshFacts:
    """What only a triangle mesh has (an STL file)."""

    triangles: int
    degenerate_triangles: int
    open_edges: int                 # edges with one triangle
    non_manifold_edges: int         # edges with more than two
    oriented_consistently: bool     # every directed edge once: neighbouring triangles wind alike
    normals_inward: bool            # closed and consistent, but the winding points into the part


@dataclass
class PartMeasurement:
    file_format: str                # FORMAT_STEP or FORMAT_STL
    valid: bool | None              # STEP: OpenCascade's check; None for STL (it has none)
    bodies: int                     # STEP: solids; STL: connected bodies of the mesh
    closed: bool                    # STEP: every shell closed; STL: every edge in exactly two triangles
    volume_mm3: float
    area_mm2: float
    bbox_min: list[float]
    bbox_max: list[float]
    overhang_area_mm2: float
    bed_contact_area_mm2: float
    cylinders: list[CylinderGroup]
    mesh: MeshFacts | None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PartMeasurement:
        mesh = data["mesh"]
        return cls(**{**data, "cylinders": [CylinderGroup(**group) for group in data["cylinders"]],
                      "mesh": MeshFacts(**mesh) if mesh is not None else None})


# ── Mesh (numpy): STL files, and the tessellation of a STEP part ─────────────────────────────────────────────────────

def read_stl(path: Path) -> np.ndarray:
    """The triangles of a binary or ASCII STL file as an array (n, 3, 3) of float64."""
    data = path.read_bytes()
    if len(data) >= STL_HEADER_BYTES:
        (count,) = struct.unpack("<I", data[80:STL_HEADER_BYTES])
        if len(data) == STL_HEADER_BYTES + STL_TRIANGLE_BYTES * count:
            record = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("attributes", "<u2")])
            return np.frombuffer(data, dtype=record, count=count, offset=STL_HEADER_BYTES)["corners"].astype(np.float64)
    if b"facet" not in data or b"vertex" not in data:
        raise PartFileError("not an STL file: the size matches no binary STL (header count × 50 bytes + 84) and the "
                            "text has no 'facet'/'vertex' lines of an ASCII STL")
    corners = STL_ASCII_VERTEX.findall(data)
    if not corners or len(corners) % 3:
        raise PartFileError(f"ASCII STL with {len(corners)} vertex lines, not a multiple of 3 (cut off?)")
    return np.array(corners, dtype="S").astype(np.float64).reshape(-1, 3, 3)


def signed_volume(triangles: np.ndarray) -> float:
    return float(np.einsum("ij,ij->i", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])).sum() / 6)


def surface_area(triangles: np.ndarray) -> float:
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    return float(np.linalg.norm(cross, axis=1).sum() / 2)


def connected_bodies(faces: np.ndarray, corner_count: int) -> int:
    """Number of groups of triangles that share corners. Labels fly to the smallest label of a triangle's corners; the
    roots then hop (``labels[labels]``), so a long strip takes about log2(length) rounds, not its length."""
    labels = np.arange(corner_count)
    while True:
        smallest = labels[faces].min(axis=1)
        merged = labels.copy()
        for column in range(3):
            np.minimum.at(merged, labels[faces[:, column]], smallest)
        merged = merged[merged]
        if np.array_equal(merged, labels):
            return int(np.unique(labels[np.unique(faces)]).size)
        labels = merged


def mesh_facts(triangles: np.ndarray, vertex_decimals: int) -> tuple[MeshFacts, int, bool]:
    """The mesh's topology: the facts, the number of connected bodies, and whether the mesh is closed (every edge in
    exactly two triangles)."""
    rounded = np.round(triangles.reshape(-1, 3), vertex_decimals)
    corners, inverse = np.unique(rounded, axis=0, return_inverse=True)
    faces = inverse.reshape(-1, 3)
    degenerate = (faces[:, 0] == faces[:, 1]) | (faces[:, 1] == faces[:, 2]) | (faces[:, 2] == faces[:, 0])
    faces = faces[~degenerate]
    corner_count = len(corners)
    directed = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]).astype(np.int64)
    undirected_keys = np.sort(directed, axis=1) @ np.array([corner_count, 1], dtype=np.int64)
    per_edge = np.unique(undirected_keys, return_counts=True)[1]
    per_directed_edge = np.unique(directed @ np.array([corner_count, 1], dtype=np.int64), return_counts=True)[1]
    closed = len(faces) > 0 and bool((per_edge == 2).all())
    oriented = bool((per_directed_edge == 1).all())
    facts = MeshFacts(
        triangles=len(triangles), degenerate_triangles=int(degenerate.sum()),
        open_edges=int((per_edge == 1).sum()), non_manifold_edges=int((per_edge > 2).sum()),
        oriented_consistently=oriented, normals_inward=False)
    return facts, connected_bodies(faces, corner_count) if len(faces) else 0, closed


def overhang_areas(triangles: np.ndarray, normals_inward: bool, parameters: Parameters) -> tuple[float, float]:
    """``(overhang, bed contact)`` in mm²: the area of the triangles facing down. Bed contact: all corners at the lowest
    point (within the tolerance). Overhang: the rest of them whose surface is more than the overhang angle off the
    vertical (a vertical wall is 0°, a horizontal ceiling 90°), so the sine of that angle is -normal_z."""
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    doubled_area = np.linalg.norm(cross, axis=1)
    normal_z = np.divide(cross[:, 2], doubled_area, out=np.zeros(len(cross)), where=doubled_area > 0)
    if normals_inward:
        normal_z = -normal_z
    area = doubled_area / 2
    downward = normal_z < 0
    heights = triangles[:, :, 2]
    on_bed = heights.max(axis=1) <= heights.min() + parameters.bed_contact_tolerance_mm
    steep = -normal_z > math.sin(math.radians(parameters.overhang_angle_deg)) + parameters.overhang_sine_epsilon
    return float(area[downward & steep & ~on_bed].sum()), float(area[downward & on_bed].sum())


def measure_stl(path: Path, parameters: Parameters) -> PartMeasurement:
    triangles = read_stl(path)
    if len(triangles) == 0:
        raise PartFileError("the STL file contains no triangles")
    facts, bodies, closed = mesh_facts(triangles, parameters.stl_vertex_decimals)
    volume = signed_volume(triangles)
    facts.normals_inward = closed and facts.oriented_consistently and volume < 0
    overhang, bed_contact = overhang_areas(triangles, facts.normals_inward, parameters)
    corners = triangles.reshape(-1, 3)
    return PartMeasurement(
        file_format=FORMAT_STL, valid=None, bodies=bodies, closed=closed, volume_mm3=abs(volume),
        area_mm2=surface_area(triangles), bbox_min=corners.min(axis=0).tolist(), bbox_max=corners.max(axis=0).tolist(),
        overhang_area_mm2=overhang, bed_contact_area_mm2=bed_contact, cylinders=[], mesh=facts)


# ── STEP (build123d / OpenCascade) ──────────────────────────────────────────────────────────────────────────────────

def load_step(path: Path) -> Any:
    from build123d import import_step

    shape = import_step(str(path))
    if not shape.faces():
        # OpenCascade answers a file it cannot read with an empty shape, not with an error.
        raise PartFileError("OpenCascade read no geometry from the file: it is not a STEP file or holds no shapes")
    return shape


def axis_kind(direction_z: float, parameters: Parameters) -> str:
    tolerance = math.radians(parameters.axis_aligned_tolerance_degrees)
    if abs(direction_z) >= math.cos(tolerance):
        return AXIS_VERTICAL
    return AXIS_HORIZONTAL if abs(direction_z) <= math.sin(tolerance) else AXIS_INCLINED


def cylinder_groups(shape: Any, parameters: Parameters) -> list[CylinderGroup]:
    """The cylindrical faces, one feature per axis: the faces on one axis (same diameter, same side of the material)
    are added up in degrees. A feature that closes the circle is a bore (the material outside) or a pin (the material
    inside); one that does not is only a partial cylindrical surface."""
    from build123d import GeomType
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # type: ignore[import-untyped]
    from OCP.BRepTools import BRepTools  # type: ignore[import-untyped]

    decimals = parameters.cylinder_rounding_decimals
    degrees_by_axis: dict[tuple[Any, ...], float] = {}
    for face in shape.faces():
        if face.geom_type != GeomType.CYLINDER:
            continue
        cylinder = BRepAdaptor_Surface(face.wrapped).Cylinder()
        axis = cylinder.Axis()
        direction = np.array([axis.Direction().X(), axis.Direction().Y(), axis.Direction().Z()])
        location = np.array([axis.Location().X(), axis.Location().Y(), axis.Location().Z()])
        if direction[np.flatnonzero(np.abs(direction) > 1e-9)[0]] < 0:
            direction = -direction                              # the same axis, whichever way OpenCascade points it
        point = face.position_at(0.5, 0.5)
        surface_point = np.array([point.X, point.Y, point.Z])
        foot = location + np.dot(surface_point - location, direction) * direction
        normal = face.normal_at(point)
        convex = float(np.dot([normal.X, normal.Y, normal.Z], surface_point - foot)) > 0
        offset = location - np.dot(location, direction) * direction     # the axis line, independent of its start point
        u_min, u_max, _, _ = BRepTools.UVBounds_s(face.wrapped)
        key = (convex, round(cylinder.Radius(), decimals), *(round(float(x), decimals) + 0.0 for x in direction),
               *(round(float(x), decimals) + 0.0 for x in offset))
        degrees_by_axis[key] = degrees_by_axis.get(key, 0.0) + math.degrees(u_max - u_min)
    counts: dict[tuple[float, str, str], int] = {}
    for (convex, radius, *direction_and_offset), degrees in degrees_by_axis.items():
        complete = degrees >= parameters.full_circle_min_degrees
        kind = (KIND_PIN if convex else KIND_BORE) if complete else KIND_PARTIAL
        group = (round(2 * radius, decimals), kind, axis_kind(direction_and_offset[2], parameters))
        counts[group] = counts.get(group, 0) + 1
    return [CylinderGroup(diameter, kind, axis, count) for (diameter, kind, axis), count in sorted(counts.items())]


def step_triangles(shape: Any, parameters: Parameters) -> np.ndarray:
    vertices, indices = shape.tessellate(parameters.tessellation_tolerance_mm, parameters.tessellation_angular_tolerance_rad)
    points = np.array([(vertex.X, vertex.Y, vertex.Z) for vertex in vertices])
    triangles: np.ndarray = points[np.array(indices)]
    return triangles


def measure_step(path: Path, parameters: Parameters) -> PartMeasurement:
    from OCP.BRep import BRep_Tool  # type: ignore[import-untyped]

    shape = load_step(path)
    solids = shape.solids()
    shells = shape.shells()
    box = shape.bounding_box()
    overhang, bed_contact = overhang_areas(step_triangles(shape, parameters), False, parameters)
    return PartMeasurement(
        file_format=FORMAT_STEP, valid=bool(shape.is_valid), bodies=len(solids),
        closed=bool(shells) and all(BRep_Tool.IsClosed_s(shell.wrapped) for shell in shells),
        volume_mm3=sum(solid.volume for solid in solids), area_mm2=shape.area,
        bbox_min=[box.min.X, box.min.Y, box.min.Z], bbox_max=[box.max.X, box.max.Y, box.max.Z],
        overhang_area_mm2=overhang, bed_contact_area_mm2=bed_contact,
        cylinders=cylinder_groups(shape, parameters), mesh=None)


def penetration_volume(path_a: Path, path_b: Path) -> float:
    """Volume (mm³) the two parts share, in the position the files store them."""
    common = load_step(path_a) & load_step(path_b)
    return 0.0 if common is None else sum(solid.volume for solid in common.solids())


# ── Entry ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def limit_resources(memory_limit_mb: int) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (memory_limit_mb * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def answer(request: dict[str, Any], parameters: Parameters) -> dict[str, Any]:
    paths = [Path(path) for path in request["paths"]]
    if request["task"] == TASK_PENETRATION:
        return {"penetration_mm3": penetration_volume(*paths)}
    measure = measure_step if request["format"] == FORMAT_STEP else measure_stl
    return {"measurement": asdict(measure(paths[0], parameters))}


def main() -> None:
    # OpenCascade writes its messages to stdout (C level): the JSON goes to a copy of the real stdout, and fd 1 now
    # leads to stderr.
    result_stream = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    request = json.load(sys.stdin)
    parameters = Parameters(**request["parameters"])
    limit_resources(parameters.memory_limit_mb)
    try:
        result = answer(request, parameters)
    except PartFileError as refusal:
        result = {"error": str(refusal)}
    json.dump(result, result_stream)
    result_stream.flush()


if __name__ == "__main__":
    main()
