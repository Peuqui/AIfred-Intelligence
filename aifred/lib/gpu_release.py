"""The release API STT-Suite and TTS-Suite share (``POST /gpu/release``, described in GPU-Orc's
``docs/release-api.md``): one result per item, the same outcomes for both suites."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# Outcomes after which the item is off the cards: ended for good, or nothing ran.
RELEASE_DONE_OUTCOMES = ("released", "not_running")


@dataclass(frozen=True)
class GpuReleaseResult:
    """What the service did for one item of a GPU release. ``item``: STT ``gpu-worker`` or
    ``diarize-worker``, TTS the engine. ``outcome``: ``released`` (the process with the CUDA context
    has provably ended), ``not_running`` (nothing to release), ``busy`` (a transcription or reading
    holds it, or it is starting; left alone without ``force``), ``failed`` (the end could not be
    proven, ``detail`` says what still runs)."""

    item: str
    outcome: str
    detail: str


class GpuReleaseItem(Protocol):
    """Something of AIfred's that can hold a card, as a tool plugin reports it (``gpu_release_items``). Both methods
    block (nvidia-smi, ending a process): the API calls them in a thread."""

    def holders(self) -> list[dict[str, object]]:
        """What it holds on the cards right now, in the release API's form (``item``, ``gpu_uuids``, ``memory_mib``,
        ``busy``); empty when it holds nothing. Never starts anything."""
        ...

    def release(self, *, force: bool, reason: str) -> GpuReleaseResult:
        """End it and prove its card free (``RELEASE_DONE_OUTCOMES``, ``busy`` or ``failed``)."""
        ...


def gpu_release_items() -> dict[str, GpuReleaseItem]:
    """Every item the tool plugins report (``gpu_release_items``: name → item), on or off: what a plugin started while
    it was on may still hold a card after its switch, and GPU-Orc must be able to free it.

    Raises:
        RuntimeError: a name two plugins report; which of them a release ends must not be chance.
    """
    from .plugin_registry import reported_by_tool_plugins

    reported = reported_by_tool_plugins("gpu_release_items", "GPU release item", lambda entry: (entry[0],), verb="reported")
    return {name: item for _owner, (name, item) in reported}
