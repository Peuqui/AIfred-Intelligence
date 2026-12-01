"""The frame: one encoded image with its source, time and metadata.

A neutral data class of the core, imported by everything that hands images on (the image describer of the chat, the
screenshots of rendered pages, the camera pipeline). Importing it does nothing else: no source is scanned or registered (the
cameras' registry lives in ``frame_sources``).

The data model is deliberately a frame, not a camera: a video is a sequence of frames with the same
``metadata['sequence_id']``, a still image is a single frame. The pipeline above (motion filter, face detection,
image describer) sees only frames, whether they come from a live camera, a file or a message.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Frame:
    """``image_bytes`` is always encoded (JPEG/PNG): an adapter encodes raw frames before they go on, which keeps
    them small and fit for every consumer (storage, VLM, browser preview).

    Conventions for ``metadata``:

    * ``kind``: ``"rgb"`` | ``"ir"`` | ``"depth"``
    * ``sequence_id``: the same value over several frames = a sequence in time (video, burst). Missing = a still.
    * ``frame_idx``: 0-based index in the sequence.
    * ``prompt_context``: per-source briefing text for VLM calls.
    * fields of a channel are allowed (``fov``, ``position``, …).
    """

    source_id: str           # "cam/webcam0", "screen/desktop", "tg/<msg-id>"
    timestamp: datetime
    image_bytes: bytes
    format: str = "jpeg"     # "jpeg" | "png"
    width: int = 0
    height: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
