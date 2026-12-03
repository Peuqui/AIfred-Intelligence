"""``measure_part``: resolve the files, have each measured in a child process, put the results in one text."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from ....lib import file_manager as fm
from ....lib.logging_utils import log_message
from . import config, report, worker_process
from .measure_worker import PartMeasurement
from .report import Penetration
from .settings import PartCheckSettings

FAILURES = (worker_process.WorkerFailed, worker_process.PartRefused)


@dataclass
class PartResult:
    name: str                               # as the model wrote it
    path: Path | None = None
    measurement: PartMeasurement | None = None
    error: str = ""

    @property
    def is_step(self) -> bool:
        return self.path is not None and self.path.suffix.lower() in config.STEP_SUFFIXES


def _resolve(name: str) -> PartResult:
    path, refusal = fm.safe_resolve(name)
    if refusal:
        return PartResult(name, error=str(refusal))
    if path is None or not path.is_file():
        return PartResult(name, error=f"File not found: {name}")
    if path.suffix.lower() not in (*config.STEP_SUFFIXES, *config.STL_SUFFIXES):
        return PartResult(name, error=f"{path.suffix or 'this file type'} is not supported — STEP "
                                      f"({', '.join(config.STEP_SUFFIXES)}) and STL ({', '.join(config.STL_SUFFIXES)}) only")
    return PartResult(name, path=path)


async def _measure(part: PartResult, parameters: worker_process.Parameters) -> None:
    if part.path is None:
        return
    try:
        part.measurement = await worker_process.measure(part.path, part.is_step, parameters)
    except FAILURES as failed:
        part.error = str(failed)
        log_message(f"📐 measure_part: {part.name} failed: {failed}", "warning")


async def _penetrations(steps: list[PartResult], parameters: worker_process.Parameters) -> list[Penetration]:
    """Every pair of the measured STEP parts, one child process each."""
    pairs: list[Penetration] = []
    for first, second in combinations(steps, 2):
        if first.path is None or second.path is None or first.measurement is None or second.measurement is None:
            continue
        smaller = min(first.measurement.volume_mm3, second.measurement.volume_mm3)
        try:
            shared = await worker_process.penetration_mm3(first.path, second.path, parameters)
        except FAILURES as failed:
            log_message(f"📐 measure_part: penetration {first.name} / {second.name} failed: {failed}", "warning")
            pairs.append(Penetration(first.name, second.name, 0.0, smaller, error=str(failed)))
        else:
            pairs.append(Penetration(first.name, second.name, shared, smaller))
    return pairs


async def check_parts(names: list[str], settings: PartCheckSettings) -> str:
    """The text for the model: a block per file, then the penetrations when two or more STEP parts were measured."""
    parameters = worker_process.worker_parameters(settings.overhang_angle_deg)
    parts = [_resolve(name) for name in names]
    for part in parts:
        await _measure(part, parameters)
    blocks = [report.header(settings)]
    for part in parts:
        blocks.append(report.format_part(part.name, part.measurement, settings) if part.measurement
                      else report.format_error(part.name, part.error))
    measured = [part for part in parts if part.measurement]
    if len(measured) > 1:
        steps = [part for part in measured if part.is_step]
        blocks.append(report.format_penetrations(
            await _penetrations(steps, parameters), [part.name for part in measured if not part.is_step]))
    return "\n\n".join(blocks)
