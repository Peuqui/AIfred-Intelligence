"""What the sandbox plugin tells the model about a run's result (a page embedded, a plot or screenshot shown, HTML
printed instead of written) are prompt files of the plugin (prompts/en/notes/), not text in its code (Paket 7
follow-up, like the core's write_file note)."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from aifred.plugins.tools import sandbox
from aifred.plugins.tools.sandbox import execution

NOTES = Path(sandbox.__file__).parent / "prompts" / "en" / "notes"
NAMES = ("html_embedded", "plot_image_shown", "screenshot_shown", "html_in_stdout", "html_in_stdout_captured")


def test_the_notes_are_files_and_not_text_in_the_code() -> None:
    code = Path(sandbox.__file__).read_text(encoding="utf-8")
    literals = {node.value for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Constant)}
    for name in NAMES:
        text = (NOTES / f"{name}.txt").read_text(encoding="utf-8")
        assert text and text not in literals and sandbox._note(name) == text


def test_a_run_with_a_page_and_a_plot_carries_both_notes(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_run(code: str, session_id: str, allow_write: bool) -> execution.SandboxResult:
        return execution.SandboxResult(exit_code=0, images=["/_upload/a.png"], html_urls=["/_upload/a.html"])

    monkeypatch.setattr(execution, "execute_sandboxed_code", fake_run)
    tool = next(tool for tool in sandbox.get_sandbox_tools("s") if tool.name == "execute_code")
    answer = asyncio.run(tool.executor(code="print(1)"))
    assert sandbox._note("html_embedded") in answer and sandbox._note("plot_image_shown") in answer
