"""A folder with everything below it as ONE ZIP file, produced as a stream (the file requester's "download folder",
lib/file_ops.py): each file is read and compressed in chunks, so neither the folder nor the archive is ever whole in memory.
The paths in the archive start with the folder's own name. A symlink is never followed out of the folder: a link to a
folder is left out, a link to a file only when the file lies inside the folder (an admin's mount inside it would
otherwise open the whole filesystem to a download).
"""

from __future__ import annotations

import io
import os
import zipfile
from collections.abc import Iterator
from pathlib import Path

CHUNK_BYTES = 1 << 20


class _Collector(io.RawIOBase):
    """What the archive is written to: not seekable, so ZipFile writes sizes behind each file instead of going back."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, data: bytes | bytearray | memoryview) -> int:    # type: ignore[override]
        self.parts.append(bytes(data))
        return len(data)

    def take(self) -> bytes:
        taken = b"".join(self.parts)
        self.parts.clear()
        return taken


def _files_to_pack(folder: Path) -> Iterator[tuple[Path, str]]:
    """Every folder (``arcname`` ends in ``/``) and file below ``folder`` with its name in the archive, in name order."""
    inside = folder.resolve()
    for current, subfolders, names in os.walk(folder, followlinks=False):
        here = Path(current)
        subfolders[:] = sorted(name for name in subfolders if not (here / name).is_symlink())
        arc_here = here.relative_to(folder).as_posix()
        yield here, f"{folder.name}/" if arc_here == "." else f"{folder.name}/{arc_here}/"
        for name in sorted(names):
            file = here / name
            if file.is_symlink() and not file.resolve().is_relative_to(inside):
                continue
            if file.is_file():
                yield file, f"{folder.name}/{file.relative_to(folder).as_posix()}"


def zip_chunks(folder: Path) -> Iterator[bytes]:
    """The ZIP of ``folder`` in pieces, for a streaming response."""
    sink = _Collector()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, arcname in _files_to_pack(folder):
            if arcname.endswith("/"):
                archive.mkdir(arcname)
                continue
            info = zipfile.ZipInfo.from_file(path, arcname)
            info.compress_type = zipfile.ZIP_DEFLATED   # from_file says "stored"; only ZipFile.write applies the archive's
            with path.open("rb") as source, archive.open(info, "w", force_zip64=True) as target:
                while chunk := source.read(CHUNK_BYTES):
                    target.write(chunk)
                    if sink.parts:
                        yield sink.take()
            if sink.parts:
                yield sink.take()
    yield sink.take()
