"""Tests für ``execution._collect_images`` (Plugin sandbox): erfasst werden Figuren, die beim
Skriptende noch offen sind (``__plot_N.png``), UND PNGs, die das Skript selbst
schreibt (``plt.savefig("name.png")``) — sonst bekommt das Modell nie eine URL
und erfindet eine."""

from __future__ import annotations

from pathlib import Path

import pytest

from aifred.lib import config, sandbox
from aifred.plugins.tools.sandbox import execution

SESSION = "0123456789abcdef0123456789abcdef"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 64


@pytest.fixture
def dirs(tmp_path, monkeypatch) -> tuple[Path, Path]:
    output = tmp_path / "sandbox_output"
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(config, "SANDBOX_OUTPUT_DIR", output)
    return work, output


def test_hook_figure_is_collected_as_plot(dirs):
    work, output = dirs
    (work / "__plot_1.png").write_bytes(PNG)
    urls = execution._collect_images(work, SESSION)
    assert len(urls) == 1
    assert urls[0].startswith(f"/_upload/sandbox_output/{SESSION}/plot-")
    assert len(list((output / SESSION).iterdir())) == 1


def test_self_saved_png_is_collected_under_its_own_name(dirs):
    work, _output = dirs
    (work / "heizoel_28tage.png").write_bytes(PNG)
    urls = execution._collect_images(work, SESSION)
    assert len(urls) == 1
    assert "/heizoel_28tage-" in urls[0]
    assert sandbox.sandbox_output_path(urls[0]) is not None


def test_both_sources_together(dirs):
    work, _ = dirs
    (work / "__plot_1.png").write_bytes(PNG)
    (work / "eigenes.png").write_bytes(PNG + b"anders")
    assert len(execution._collect_images(work, SESSION)) == 2


def test_same_content_under_one_name_is_one_url(dirs):
    work, _ = dirs
    (work / "a.png").write_bytes(PNG)
    first = execution._collect_images(work, SESSION)
    second = execution._collect_images(work, SESSION)
    assert first == second


def test_no_png_gives_no_url(dirs):
    work, _ = dirs
    (work / "daten.csv").write_text("a,b\n1,2\n")
    assert execution._collect_images(work, SESSION) == []


def test_a_symlink_the_code_left_is_no_product(dirs, tmp_path):
    # The sandboxed code can point a symlink at any host path; collecting it (outside the sandbox)
    # copied that file into the session's output, where the page and the model could read it.
    work, output = dirs
    secret = tmp_path / "outside.txt"
    secret.write_text("nur-fuer-aifred-4711", encoding="utf-8")
    (work / "x.html").symlink_to(secret)
    (work / "y.png").symlink_to(secret)
    (work / "output.html").symlink_to(secret)
    (work / "echt.png").write_bytes(PNG)
    assert execution._collect_html(work, SESSION) == []
    (image,) = execution._collect_images(work, SESSION)
    assert "/echt-" in image
    assert all("nur-fuer-aifred" not in path.read_text(errors="replace") for path in (output / SESSION).iterdir())
