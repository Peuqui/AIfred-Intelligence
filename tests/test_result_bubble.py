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
from pathlib import Path
from types import SimpleNamespace
from collections.abc import AsyncIterator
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


def test_toolkit_passes_on_the_files_a_sub_agent_writes_while_it_still_runs(monkeypatch: pytest.MonkeyPatch,
                                                                            tmp_path: Path) -> None:
    """A delegated build runs for hours inside one call: its files reach the bar at once, not after the call."""
    monkeypatch.setattr(document_changes, "DOCUMENTS_DIR", tmp_path)

    async def delegate(task: str = "") -> AsyncIterator[dict[str, Any]]:
        (tmp_path / "seite.html").write_text("x", encoding="utf-8")
        yield {"files": {"changes": {"seite.html": "new"}, "mtimes": {"seite.html": 7}}}
        yield {"progress": "Codine: execute_code_write"}
        yield {"result": "Bericht"}

    kit = ToolKit(tools=[Tool(name="delegate_task", description="x", parameters={}, executor=delegate, tier=1)],
                  _source="browser", _max_tier=4)

    async def go() -> list[dict[str, Any]]:
        return [item async for item in kit.execute_streaming("delegate_task", {})]

    items = asyncio.run(go())
    assert [item["type"] for item in items] == ["tool_files", "tool_progress", "tool_result", "tool_files"]
    assert items[0]["changes"] == {"seite.html": "new"} and items[0]["mtimes"] == {"seite.html": 7}


def test_a_bubble_keeps_the_files_of_its_turn_each_once_in_the_order_of_first_change_none_deleted() -> None:
    """The bubble keeps them as data and shows no list: the bar of the session's files does (Peuqui 04.12.2026)."""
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
    assert [file["url"] for file in last.data["files"]] == [f"{DOCUMENTS_URL}/b.html", f"{DOCUMENTS_URL}/a.html"]
    html = _html(result)
    assert "b.html" not in html and "a.html" not in html
    assert html.rstrip().endswith("Fertig.")


def test_a_turn_that_wrote_nothing_has_no_result_line() -> None:
    _, result = _run({"type": "content", "text": "Hallo."})
    assert KIND_RESULT_FILES not in [a.kind for a in result.artifacts]


def test_file_addresses_are_quoted() -> None:
    _, result = _run(*_call("execute_code_write"), _files({'x"<b>/ä y.html': "new"}),
                     {"type": "tool_result", "name": "execute_code_write", "result": "ok"})
    assert result.artifacts[-1].data["files"][0]["url"].endswith("%C3%A4%20y.html")


@pytest.mark.parametrize(("path", "opens"), [
    ("a/viewer.html", True), ("bild.png", True), ("plan.pdf", True), ("notiz.txt", True), ("k.json", True),
    ("teil.step", False), ("glb/lauf.glb", False), ("cad/build_all.py", False), ("x.stl", False),
])
def test_the_bar_knows_which_files_a_tab_shows(path: str, opens: bool) -> None:
    """A link to a STEP or GLB file opened a tab that only downloaded it (Peuqui 04.12.2026): the bar saves those (⬇)."""
    assert turn_files.turn_file(path, 1.0).opens is opens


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
    files = [turn_files.turn_file("a.html", 5.0)]
    turn_files.publish(session, files, [])
    turn_files.publish(session, files + [turn_files.turn_file("b.html", 6.0)], ["alt.css"])
    events = [e for e in session_events.replay_after(session, 0) if e.kind == turn_files.EVENT_KIND]
    assert len(events) == 1                                   # the newest replaces the earlier ones
    assert [f["path"] for f in events[0].data["files"]] == ["a.html", "b.html"]
    assert events[0].data["files"][0] == {
        "path": "a.html", "url": f"{DOCUMENTS_URL}/a.html", "changed_at": 5.0, "page": True, "opens": True,
    }
    assert events[0].data["deleted"] == ["alt.css"]
    assert [f.path for f in turn_files.files_of(session)] == ["a.html", "b.html"]
    turn_files.forget(session)
    assert turn_files.files_of(session) == []


def test_a_page_that_opens_mid_turn_gets_the_files_so_far() -> None:
    from aifred.lib.turn_service import running_turn_events

    session = "result-bubble-late"
    session_events.publish(session, "agent_started", {"agent": "codine"})
    turn_files.publish(session, [turn_files.turn_file("a.html", 5.0)], [])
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


# ---- Part 4: the files of the whole session -------------------------------------------------------


def test_a_bubble_remembers_the_deleted_files_and_which_of_its_files_are_pages() -> None:
    files = turn_files.TurnFiles()
    assert files.note({"a.html": "new", "b.css": "new", "c.htm": "new"}, {"a.html": 5, "b.css": 5, "c.htm": 5})
    assert files.note({"b.css": "deleted"}, {})
    assert [(f.path, f.page) for f in files.files()] == [("a.html", True), ("c.htm", True)]
    assert files.deleted() == ["b.css"]
    assert not files.note({"b.css": "deleted"}, {})                      # nothing new to tell
    assert files.note({"b.css": "new"}, {"b.css": 6})                      # written again: no longer deleted
    assert files.deleted() == []


def test_the_pipeline_tells_what_the_bubble_deleted() -> None:
    events, _ = _run(
        *_call("execute_code_write"), _files({"a.html": "new", "b.css": "new"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
        *_call("execute_code_write"), _files({"b.css": "deleted"}),
        {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
    )
    told = [(len(event["files"]), event["deleted"]) for event in events if event["type"] == "turn_files"]
    assert told == [(2, []), (1, ["b.css"])]


class _Result:
    text = "Fertig."
    answer_text = "Fertig."
    text_clean = "Fertig."
    silent_reply = False
    metadata_dict: dict[str, Any] = {}

    def __init__(self, artifacts: list[Any]) -> None:
        self.artifacts = artifacts


def _ctx_and_call() -> tuple[Any, Any]:
    ctx = SimpleNamespace(
        session_id="entry-files", mode="standard", replies=[],
        view=SimpleNamespace(ui_language="de"), intent=SimpleNamespace(language="de"),
    )
    return ctx, SimpleNamespace(agent="aifred", label="AIfred", model="m", emoji="")


def test_a_saved_bubble_keeps_its_files_on_its_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import turn_service

    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(turn_service, "_append", lambda _session, *, chat, llm: saved.extend(chat))
    ctx, call = _ctx_and_call()
    _, piped = _run(*_call("execute_code_write"), _files({"a.html": "new", "b.css": "new"}),
                    {"type": "tool_result", "name": "execute_code_write", "result": "ok"})
    entry = asyncio.run(turn_service.finish_call(ctx, call, _Result(piped.artifacts), mode=""))  # type: ignore[arg-type]
    assert [(f["path"], f["page"]) for f in entry["files"]] == [("a.html", True), ("b.css", False)]
    assert saved == [entry]
    plain = asyncio.run(turn_service.finish_call(ctx, call, _Result([]), mode=""))  # type: ignore[arg-type]
    assert "files" not in plain


def test_a_bubble_part_keeps_its_files_on_its_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import turn_service

    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(turn_service, "_append", lambda _session, *, chat, llm: saved.extend(chat))
    ctx, call = _ctx_and_call()
    events, _ = _run(*_call("execute_code_write"), _files({"eins.html": "new"}),
                     {"type": "tool_result", "name": "execute_code_write", "result": "ok"},
                     {"type": "interjection_split"})
    part = next(event for event in events if event["type"] == "bubble_part")
    turn_service._post_bubble_part(ctx, call, part)
    assert [f["path"] for f in saved[0]["files"]] == ["eins.html"]


@pytest.fixture
def documents(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(document_changes, "DOCUMENTS_DIR", tmp_path)
    return tmp_path


def test_the_files_of_a_session_are_the_bubbles_and_the_running_ones_each_once_as_they_are_on_disk(documents: Path) -> None:
    import os

    (documents / "a.html").write_text("x", encoding="utf-8")
    (documents / "b.css").write_text("x", encoding="utf-8")
    (documents / "laufend.html").write_text("x", encoding="utf-8")
    os.utime(documents / "a.html", (100, 100))
    history: list[dict[str, Any]] = [
        {"role": "user", "content": "los"},
        {"role": "assistant", "files": [{"path": "a.html", "changed_at": 1.0}, {"path": "b.css", "changed_at": 1.0}]},
        {"role": "assistant", "files": [{"path": "a.html", "changed_at": 2.0}, {"path": "weg.html", "changed_at": 2.0}]},
    ]
    session = "session-files"
    turn_files.publish(session, [turn_files.turn_file("laufend.html", 9.0)], [])
    try:
        found = {f.path: f for f in turn_files.session_files(history, session, None)}
    finally:
        turn_files.forget(session)
    assert sorted(found) == ["a.html", "b.css", "laufend.html"]          # weg.html is gone from the disk
    assert found["a.html"].changed_at == 100.0                           # the disk's time, not the bubble's
    assert (found["a.html"].page, found["b.css"].page) == (True, False)
    assert found["a.html"].url == f"{DOCUMENTS_URL}/a.html"


def test_opening_a_session_hands_over_its_files(documents: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.testclient import TestClient

    from aifred.lib import session_storage
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    monkeypatch.setattr(session_storage, "SESSION_DIR", documents / "sessions")
    session_storage._session_meta_cache.clear()
    (documents / "s.html").write_text("x", encoding="utf-8")
    session_id = "d" * 32
    session_storage.create_empty_session(session_id, owner="ki")
    session_storage.update_chat_data(
        session_id=session_id, llm_history=[], debug_messages=[],
        chat_history=[{"role": "assistant", "content": "x", "files": [{"path": "s.html", "url": "u", "changed_at": 1.0, "page": True, "opens": True}]}],
    )
    client = TestClient(api_app)
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    body = client.get(f"/sessions/{session_id}").json()
    session_storage._session_meta_cache.clear()
    assert [(f["path"], f["page"], f["url"]) for f in body["files"]] == [("s.html", True, f"{DOCUMENTS_URL}/s.html")]
    assert body["chat_history"][0]["files"][0]["path"] == "s.html"
