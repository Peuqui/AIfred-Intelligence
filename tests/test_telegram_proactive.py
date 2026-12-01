"""Tests for the resolution of a local attachment (``vision_utils.local_media_path``), which the channels use before
they attach a file of an alert. The actual Bot send needs live verification."""

from __future__ import annotations

from pathlib import Path

from aifred.lib.vision_utils import local_media_path


class TestMediaResolution:
    def test_local_path_when_file_exists(self, tmp_path: Path):
        f = tmp_path / "frame.jpg"
        f.write_bytes(b"x")
        assert local_media_path(str(f)) == str(f)

    def test_missing_local_path_is_none(self):
        assert local_media_path("/nope/x.jpg") is None

    def test_url_is_no_local_path(self):
        assert local_media_path("https://example.com/x.jpg") is None

    def test_none_media(self):
        assert local_media_path(None) is None
