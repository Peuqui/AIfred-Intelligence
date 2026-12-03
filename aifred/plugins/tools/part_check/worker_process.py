"""Runs ``measure_worker.py`` in a child process and gives back what it answered, or says how it died.

Nothing a foreign file does to OpenCascade reaches the server: the child may crash (signal), run out of memory (its
RLIMIT_AS, set by the child itself) or run too long (killed here); each is one ``WorkerFailed`` with the reason, and the
server goes on.
"""
from __future__ import annotations

import asyncio
import json
import signal
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ....lib.logging_utils import log_message
from . import config
from .measure_worker import (
    FORMAT_STEP,
    FORMAT_STL,
    TASK_MEASURE,
    TASK_PENETRATION,
    Parameters,
    PartMeasurement,
)

# ``-I``: no user site, no environment variables, nothing of the working directory on the path (a file next to the
# part named like a module cannot be imported by the child).
WORKER_COMMAND = [sys.executable, "-I", str(Path(__file__).with_name("measure_worker.py"))]


class WorkerFailed(Exception):
    """The child gave no result: how it ended, as a text for the model."""


class PartRefused(Exception):
    """The child read the file and says it cannot be measured (not a STEP file, a cut-off STL): its reason."""


def worker_parameters(overhang_angle_deg: float) -> Parameters:
    return Parameters(
        memory_limit_mb=config.CHILD_MEMORY_LIMIT_MB,
        overhang_angle_deg=overhang_angle_deg,
        bed_contact_tolerance_mm=config.BED_CONTACT_TOLERANCE_MM,
        stl_vertex_decimals=config.STL_VERTEX_DECIMALS,
        tessellation_tolerance_mm=config.TESSELLATION_TOLERANCE_MM,
        tessellation_angular_tolerance_rad=config.TESSELLATION_ANGULAR_TOLERANCE_RAD,
        overhang_sine_epsilon=config.OVERHANG_SINE_EPSILON,
        full_circle_min_degrees=config.FULL_CIRCLE_MIN_DEGREES,
        axis_aligned_tolerance_degrees=config.AXIS_ALIGNED_TOLERANCE_DEGREES,
        cylinder_rounding_decimals=config.CYLINDER_ROUNDING_DECIMALS,
    )


def _how_it_ended(returncode: int, stderr: bytes) -> str:
    if returncode < 0:
        ended = f"the child process was killed by signal {signal.Signals(-returncode).name}"
    else:
        ended = f"the child process exited with code {returncode}"
    tail = stderr.decode("utf-8", errors="replace").strip()[-config.CHILD_STDERR_TAIL_CHARS:]
    limits = f"limits: {config.CHILD_MEMORY_LIMIT_MB} MB memory, {config.CHILD_TIMEOUT_SECONDS} s"
    return f"{ended} ({limits})" + (f"; its last output: {tail}" if tail else "")


async def _run(request: dict[str, Any]) -> dict[str, Any]:
    process = await asyncio.create_subprocess_exec(
        *WORKER_COMMAND, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={"MALLOC_ARENA_MAX": str(config.CHILD_MALLOC_ARENAS)})
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(json.dumps(request).encode()),
                                                config.CHILD_TIMEOUT_SECONDS)
    except TimeoutError as timeout:
        raise WorkerFailed(f"no result within {config.CHILD_TIMEOUT_SECONDS} s, the child process was killed") from timeout
    finally:
        if process.returncode is None:          # a timeout, or the tool call was cancelled
            process.kill()
            await process.wait()
    returncode = await process.wait()
    if returncode != 0:
        reason = _how_it_ended(returncode, stderr)
        log_message(f"📐 part check child failed: {reason}", "warning")
        raise WorkerFailed(reason)
    try:
        answer: dict[str, Any] = json.loads(stdout)
    except ValueError as invalid:
        raise WorkerFailed(f"the child process exited normally but wrote no JSON result: {invalid}") from invalid
    if "error" in answer:
        raise PartRefused(answer["error"])
    return answer


async def measure(path: Path, is_step: bool, parameters: Parameters) -> PartMeasurement:
    answer = await _run({"task": TASK_MEASURE, "format": FORMAT_STEP if is_step else FORMAT_STL,
                         "paths": [str(path)], "parameters": asdict(parameters)})
    return PartMeasurement.from_json(answer["measurement"])


async def penetration_mm3(path_a: Path, path_b: Path, parameters: Parameters) -> float:
    answer = await _run({"task": TASK_PENETRATION, "format": FORMAT_STEP, "paths": [str(path_a), str(path_b)],
                         "parameters": asdict(parameters)})
    return float(answer["penetration_mm3"])
