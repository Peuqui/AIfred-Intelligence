"""The read-only lookups in the llama-swap config parse it once per change of the file: they ran once per TTS engine
and agent at every turn start, about 17 ms each, on the event loop (04.12.2026: up to 2.2 s)."""

import os
from pathlib import Path

import pytest

from aifred.lib.calibration import llamaswap_io


def _config(path: Path, models: list[str]) -> None:
    path.write_text("models:\n" + "".join(f"  {name}:\n    cmd: run -c 4096\n" for name in models), encoding="utf-8")


def test_the_config_is_parsed_once_until_it_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "config.yaml"
    _config(config, ["m", "m-tts-xtts"])
    reads: list[Path] = []
    real_read = llamaswap_io._read_yaml

    def counting(path: Path) -> dict:
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(llamaswap_io, "_read_yaml", counting)
    for _ in range(5):
        assert llamaswap_io.has_llamaswap_tts_variant(config, "m", "xtts")
        assert llamaswap_io.has_llamaswap_base(config, "m")
    assert len(reads) == 1

    _config(config, ["m"])   # another size, and a later time
    os.utime(config, ns=(config.stat().st_atime_ns, config.stat().st_mtime_ns + 1_000_000))
    assert not llamaswap_io.has_llamaswap_tts_variant(config, "m", "xtts")
    assert len(reads) == 2
