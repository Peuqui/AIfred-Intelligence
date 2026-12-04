"""The end of a bubble and what stands in it: the result line (files the turn wrote), one preview per page (the last
call's), one gallery for the screenshots (Tool.preview_url_argument, Tool.screenshots, turn_files).

Contract:
- ToolKit reports what a call changed in the documents (``tool_files``), whoever wrote it; the pipeline closes every
  bubble with those files, in the order of their first change, a deleted one not a link, each once.
- Each bubble part (a message the user sent between two tool rounds splits the bubble) has its own files.
- A page a tool shows more than once is one preview in the bubble, where the last call was; the tool note of every call stays.
- Screenshots of a tool that says so are ONE collapsed gallery with their number; a plot stays by itself.
- The running bubble's files are the session's ``turn_files`` event and ask-able at one place (turn_files.files_of).
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aifred.lib import document_changes, session_events, turn_files
from aifred.lib.bubble import (
    KIND_OUTPUT_HTML,
    KIND_OUTPUT_IMAGE,
    KIND_RESULT_FILES,
    KIND_SCREENSHOTS,
    KIND_TOOL_NOTE,
    render_bubble,
)
from aifred.lib.chat_output import OUTPUT_IMAGE_URL_MARKER
from aifred.lib.config import DOCUMENTS_DIR
from aifred.lib.function_calling import Tool, ToolKit
from aifred.lib.llm_pipeline import run_llm_stream
from aifred.lib.upload_files import DOCUMENTS_URL

SHOT = "/_upload/chat_output/s1/screenshot-{}.png"


def _tool(name: str, **flags: Any) -> Tool:
    return Tool(name=name, description="x", parameters={}, executor=lambda **kw: "ok", **flags)


KIT = ToolKit(tools=[
    _tool("execute_code_write", tier=2),
    _tool("render_html", preview_url_argument="html_url", screenshots=True, tier=2),
    _tool("execute_code", tier=2),
])


class _Script:
    """A backend that plays the chunks it is given (what the tool loop yields)."""

    backend_type = "vllm"

    def __init__(self, *chunks: dict[str, Any]) -> None:
        self.chunks = chunks

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        for chunk in self.chunks:
            yield chunk
        yield {"type": "done", "metrics": {}}


def _run(*chunks: dict[str, Any]) -> tuple[list[dict[str, Any]], Any]:
    async def go() -> list[dict[str, Any]]:
        return [event async for event in run_llm_stream(
            _Script(*chunks), "m", [], SimpleNamespace(enable_thinking=False), "Codine",  # type: ignore[arg-type]
            source="browser", toolkit=KIT, note_language="de",
        )]
    events = asyncio.run(go())
    return events, next(event["result"] for event in events if event["type"] == "pipeline_result")


def _html(result: Any) -> str:
    return render_bubble(result.text, result.artifacts, model_name="Codine (m)")


def _call(name: str, arguments: str = "{}") -> list[dict[str, Any]]:
    return [{"type": "tool_call", "name": name, "arguments": arguments}]


def _files(changes: dict[str, str], mtime: int = 5_000_000_000) -> dict[str, Any]:
    return {"type": "tool_files", "name": "execute_code_write", "changes": changes,
            "mtimes": {path: mtime for path, kind in changes.items() if kind != document_changes.DELETED}}


@pytest.fixture
def page(request: pytest.FixtureRequest) -> str:
    """An HTML page in the documents (the conftest's own data folder), its address."""
    name = f"result_bubble_{request.node.name}.html"
    path = Path(DOCUMENTS_DIR) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<html><body>x</body></html>", encoding="utf-8")
    return f"{DOCUMENTS_URL}/{name}"


# ---- Part 1: the result line -------------------------------------------------------------------


def test_toolkit_reports_the_files_a_call_wrote_after_its_result(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(document_changes, "DOCUMENTS_DIR", tmp_path)

    def write(code: str = "") -> str:
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "seite.html").write_text("x", encoding="utf-8")
        return "ok"

    kit = ToolKit(tools=[Tool(name="execute_code_write", description="x", parameters={}, executor=write, tier=2)],
                  _source="browser", _max_tier=4)

    async def go() -> list[dict[str, Any]]:
        return [item async for item in kit.execute_streaming("execute_code_write", {})]

    items = asyncio.run(go())
    assert [item["type"] for item in items] == ["tool_result", "tool_files"]
    assert items[1]["changes"] == {"a/seite.html": "new"}
    assert items[1]["mtimes"]["a/seite.html"] > 0


def test_a_bubble_ends_with_the_files_of_its_turn_each_once_in_the_order_of_first_change_none_deleted() -> None:
    _, result = _run(
        {"type": "content", "text": "Ich baue."},
        *_call("execute_code_write"), _files({"b.html": "new", "wo/c.css": "new"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
        *_call("execute_code_write"), _files({"a.html": "new", "b.html": "changed"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
        *_call("execute_code_write"), _files({"wo/c.css": "deleted"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
        {"type": "content", "text": "Fertig."},
    )
    last = result.artifacts[-1]
    assert last.kind == KIND_RESULT_FILES
    assert [file["path"] for file in last.data["files"]] == ["b.html", "a.html"]
    html = _html(result)
    assert html.rstrip().endswith("</div>") and html.rindex("Fertig.") < html.rindex('class="result-files"')
    assert re.findall(r'<a href="([^"]+)"', html[html.rindex('class="result-files"'):]) == [
        f"{DOCUMENTS_URL}/b.html", f"{DOCUMENTS_URL}/a.html",
    ]
    assert "c.css" not in html
    assert "Ergebnis" in html or "Result" in html


def test_a_turn_that_wrote_nothing_has_no_result_line() -> None:
    _, result = _run({"type": "content", "text": "Hallo."})
    assert KIND_RESULT_FILES not in [a.kind for a in result.artifacts]
    assert "result-files" not in _html(result)


def test_file_names_are_escaped_and_addresses_quoted() -> None:
    _, result = _run(*_call("execute_code_write"), _files({'x"<b>/ä y.html': "new"}),
                     {"type": "tool_result", "name": "execute_code_write", "result": "ok"})
    html = _html(result)
    assert "<b>/" not in html.split('class="result-files"')[1].split("</a>")[0].replace("<b>Ergebnis:</b>", "").replace("<b>Result:</b>", "")
    assert "%C3%A4%20y.html" in html


def test_each_bubble_part_after_an_interjection_has_its_own_files() -> None:
    events, result = _run(
        *_call("execute_code_write"), _files({"eins.html": "new"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
        {"type": "interjection_split"},
        *_call("execute_code_write"), _files({"zwei.html": "new"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
    )
    part = next(event for event in events if event["type"] == "bubble_part")
    assert [f["path"] for f in part["artifacts"][-1].data["files"]] == ["eins.html"]
    assert [f["path"] for f in result.artifacts[-1].data["files"]] == ["zwei.html"]


def test_the_pipeline_tells_the_files_while_the_turn_runs() -> None:
    events, _ = _run(
        *_call("execute_code_write"), _files({"a.html": "new"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
        *_call("execute_code_write"), _files({"a.html": "changed"}),   # same file again: nothing new to tell
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
        *_call("execute_code_write"), _files({"b.html": "new"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
    )
    told = [[file.path for file in event["files"]] for event in events if event["type"] == "turn_files"]
    assert told == [["a.html"], ["a.html", "b.html"]]


def test_turn_files_publish_the_session_event_and_answer_the_query() -> None:
    session = "result-bubble-session"
    files = [turn_files.TurnFile("a.html", f"{DOCUMENTS_URL}/a.html", 5.0)]
    turn_files.publish(session, files)
    turn_files.publish(session, files + [turn_files.TurnFile("b.html", f"{DOCUMENTS_URL}/b.html", 6.0)])
    events = [e for e in session_events.replay_after(session, 0) if e.kind == turn_files.EVENT_KIND]
    assert len(events) == 1                                   # the newest replaces the earlier ones
    assert [f["path"] for f in events[0].data["files"]] == ["a.html", "b.html"]
    assert events[0].data["files"][0] == {"path": "a.html", "url": f"{DOCUMENTS_URL}/a.html", "changed_at": 5.0}
    assert 'class="result-files"' in events[0].data["markup"]
    assert [f.path for f in turn_files.files_of(session)] == ["a.html", "b.html"]
    turn_files.forget(session)
    assert turn_files.files_of(session) == []


def test_a_page_that_opens_mid_turn_gets_the_files_so_far() -> None:
    from aifred.lib.turn_service import running_turn_events

    session = "result-bubble-late"
    session_events.publish(session, "agent_started", {"agent": "codine"})
    turn_files.publish(session, [turn_files.TurnFile("a.html", f"{DOCUMENTS_URL}/a.html", 5.0)])
    assert [e.kind for e in running_turn_events(session)] == ["agent_started", "turn_files"]


# ---- Part 2: one preview per page ---------------------------------------------------------------


def test_render_html_twice_for_one_page_leaves_one_preview_where_the_last_call_was(page: str) -> None:
    args = f'{{"html_url": "{page}"}}'
    _, result = _run(
        {"type": "content", "text": "Erst."},
        *_call("render_html", args), {"type": "tool_result", "name": "render_html", "result": "BROWSER CONSOLE: no messages"},
        {"type": "content", "text": "Dann geändert."},
        *_call("render_html", args), {"type": "tool_result", "name": "render_html", "result": "BROWSER CONSOLE: no messages"},
        {"type": "content", "text": "Zum Schluss."},
    )
    previews = [a for a in result.artifacts if a.kind == KIND_OUTPUT_HTML]
    assert len(previews) == 1 and previews[0].data["url"] == page
    assert len([a for a in result.artifacts if a.kind == KIND_TOOL_NOTE]) == 2   # both calls keep their line
    html = _html(result)
    assert html.count(f'<iframe src="{page}"') == 1
    assert html.index("Dann geändert.") < html.index("<iframe") < html.index("Zum Schluss.")


def test_two_pages_have_a_preview_each_and_an_address_in_another_form_is_the_same_page(page: str) -> None:
    other = f"{page[:-5]}_2.html"
    Path(DOCUMENTS_DIR, other.rsplit("/", 1)[1]).write_text("y", encoding="utf-8")
    bare = "documents/" + page.rsplit("/", 1)[1]
    _, result = _run(
        *_call("render_html", f'{{"html_url": "{page}"}}'), {"type": "tool_result", "name": "render_html", "result": "ok"},
        *_call("render_html", f'{{"html_url": "{other}"}}'), {"type": "tool_result", "name": "render_html", "result": "ok"},
        *_call("render_html", f'{{"html_url": "{bare}"}}'), {"type": "tool_result", "name": "render_html", "result": "ok"},
    )
    assert [a.data["url"] for a in result.artifacts if a.kind == KIND_OUTPUT_HTML] == [other, page]


def test_a_page_that_is_not_there_gets_no_preview() -> None:
    _, result = _run(
        *_call("render_html", f'{{"html_url": "{DOCUMENTS_URL}/gibt-es-nicht.html"}}'),
        {"type": "tool_result", "name": "render_html", "result": "ERROR: net::ERR"},
    )
    assert KIND_OUTPUT_HTML not in [a.kind for a in result.artifacts]


# ---- Part 3: the screenshot gallery ------------------------------------------------------------


def _shot(number: int, tool: str = "render_html") -> list[dict[str, Any]]:
    return [*_call(tool), {"type": "tool_result", "name": tool, "result": f"console\n\n{OUTPUT_IMAGE_URL_MARKER}{SHOT.format(number)}"}]


def test_all_screenshots_of_a_bubble_are_one_collapsed_gallery_with_their_number() -> None:
    _, result = _run(
        {"type": "content", "text": "Prüfe."}, *_shot(1), {"type": "content", "text": "Nochmal."}, *_shot(2), *_shot(3),
        {"type": "content", "text": "Fertig."},
    )
    galleries = [a for a in result.artifacts if a.kind == KIND_SCREENSHOTS]
    assert len(galleries) == 1 and galleries[0].data["urls"] == [SHOT.format(n) for n in (1, 2, 3)]
    assert KIND_OUTPUT_IMAGE not in [a.kind for a in result.artifacts]
    html = _html(result)
    assert html.count("<details data-gallery>") == 1 and "(3)" in html
    assert "<details data-gallery open" not in html
    assert all(html.count(f'src="{SHOT.format(n)}"') == 1 for n in (1, 2, 3))
    assert html.index("Prüfe.") < html.index("data-gallery") < html.index("Nochmal.")   # at the first screenshot


def test_a_plot_of_another_tool_is_not_a_screenshot() -> None:
    _, result = _run(*_shot(1, "execute_code"), *_shot(2))
    assert [a.kind for a in result.artifacts if a.kind in (KIND_OUTPUT_IMAGE, KIND_SCREENSHOTS)] == [KIND_OUTPUT_IMAGE, KIND_SCREENSHOTS]


def test_a_screenshot_a_sub_agent_handed_over_is_not_shown_a_second_time_from_its_report() -> None:
    _, result = _run(
        *_call("delegate_task"),
        {"type": "tool_artifacts", "name": "delegate_task", "artifacts": [{"kind": KIND_SCREENSHOTS, "data": {"urls": [SHOT.format(1)]}}]},
        {"type": "tool_result", "name": "delegate_task", "result": f"{OUTPUT_IMAGE_URL_MARKER}{SHOT.format(1)}\nBericht"},
    )
    assert [a.kind for a in result.artifacts if a.kind in (KIND_OUTPUT_IMAGE, KIND_SCREENSHOTS)] == [KIND_SCREENSHOTS]


def test_each_bubble_part_has_its_own_gallery() -> None:
    events, result = _run(*_shot(1), {"type": "interjection_split"}, *_shot(2))
    part = next(event for event in events if event["type"] == "bubble_part")
    assert [a.data["urls"] for a in part["artifacts"] if a.kind == KIND_SCREENSHOTS] == [[SHOT.format(1)]]
    assert [a.data["urls"] for a in result.artifacts if a.kind == KIND_SCREENSHOTS] == [[SHOT.format(2)]]
