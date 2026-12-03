"""The status line of a tool call stays in the bubble where the call happened (bubble.KIND_TOOL_NOTE), small and in
its own class: made by the pipeline (``note_language``), rendered by render_bubble, never part of the answer that goes
to the history, the channels and the reading."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any


from aifred.lib import tool_status
from aifred.lib.bubble import (
    KIND_COLLAPSIBLE,
    KIND_TOOL_NOTE,
    BubbleArtifact,
    render_bubble,
    strip_tool_notes,
    text_section,
    tool_note_markup,
)
from aifred.lib.i18n import t
from aifred.lib.llm_pipeline import PipelineResult, run_llm_stream

MEMORY_NOTE_DE = t("tool_memory", lang="de")
MEMORY_NOTE_EN = t("tool_memory", lang="en")


class _Turn:
    """Text, a call, text, two calls (the second without a status line), the answer."""

    backend_type = "vllm"

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        yield {"type": "content", "text": "Vorher."}
        yield {"type": "tool_call_start", "name": "store_memory"}
        yield {"type": "tool_call", "name": "store_memory", "arguments": "{}"}
        yield {"type": "tool_result", "name": "store_memory", "result": "ok"}
        yield {"type": "content", "text": "Dazwischen."}
        yield {"type": "tool_call", "name": "no_status_tool", "arguments": "{}"}
        yield {"type": "tool_result", "name": "no_status_tool", "result": "ok"}
        yield {"type": "tool_call_start", "name": "delete_memory"}
        yield {"type": "tool_call", "name": "delete_memory", "arguments": "not json"}
        yield {"type": "tool_result", "name": "delete_memory", "result": "ok"}
        yield {"type": "content", "text": "Danach."}
        yield {"type": "done", "metrics": {}}


def _run(client: Any, **kwargs: Any) -> tuple[PipelineResult, list[dict[str, Any]]]:
    async def run() -> tuple[PipelineResult | None, list[dict[str, Any]]]:
        chunks: list[dict[str, Any]] = []
        result = None
        async for event in run_llm_stream(
            client, "m", [], SimpleNamespace(enable_thinking=False), "AIfred", source="browser", **kwargs,  # type: ignore[arg-type]
        ):
            if event["type"] == "pipeline_result":
                result = event["result"]
            else:
                chunks.append(event)
        return result, chunks

    result, chunks = asyncio.run(run())
    assert result is not None
    return result, chunks


def test_every_call_leaves_its_note_where_it_happened() -> None:
    result, _ = _run(_Turn(), note_language="de")
    assert [(a.kind, a.data["text"]) for a in result.artifacts if a.kind == KIND_TOOL_NOTE] == [
        (KIND_TOOL_NOTE, MEMORY_NOTE_DE), (KIND_TOOL_NOTE, t("tool_memory_delete", lang="de")),
    ]
    first, second = result.artifacts
    assert result.text[:first.offset] == "Vorher." and result.text[first.offset:second.offset] == "Dazwischen."
    assert result.text[second.offset:] == "Danach."
    assert "\x00" not in result.text


def test_the_bubble_has_the_notes_between_the_text_pieces_and_in_their_class() -> None:
    result, _ = _run(_Turn(), note_language="de")
    html = render_bubble(result.text, result.artifacts, model_name="AIfred (m)")
    first, second = tool_note_markup(MEMORY_NOTE_DE), tool_note_markup(t("tool_memory_delete", lang="de"))
    assert 'class="tool-note"' in first and "style=" not in first    # the colour is the page's, by class
    assert [html.index(part) for part in ("Vorher.", first, "Dazwischen.", second, "Danach.")] == sorted(
        html.index(part) for part in ("Vorher.", first, "Dazwischen.", second, "Danach.")
    )
    assert html.count('class="tool-note"') == 2


def test_the_note_is_no_part_of_the_answer() -> None:
    result, _ = _run(_Turn(), note_language="de")
    for text in (result.text, result.answer_text, result.text_clean):
        assert "tool-note" not in text and MEMORY_NOTE_DE not in text
    assert result.answer_text == "Danach."


def test_the_language_is_the_one_given() -> None:
    result, _ = _run(_Turn(), note_language="en")
    assert result.artifacts[0].data["text"] == MEMORY_NOTE_EN != MEMORY_NOTE_DE


def test_a_run_without_a_language_leaves_no_notes_and_no_status() -> None:
    """A sub-agent's calls are in its transcript (task_run does not give a language): its artifacts carry no notes."""
    result, chunks = _run(_Turn())
    assert result.artifacts == []
    assert [chunk["status"] for chunk in chunks if chunk["type"] in ("tool_call_start", "tool_call")] == [""] * 5


def test_the_pipeline_tells_the_status_of_the_call_with_the_call() -> None:
    _, chunks = _run(_Turn(), note_language="de")
    calls = [(chunk["type"], chunk["name"], chunk["status"]) for chunk in chunks if chunk["type"].startswith("tool_call")]
    delete = t("tool_memory_delete", lang="de")
    assert calls == [
        ("tool_call_start", "store_memory", MEMORY_NOTE_DE), ("tool_call", "store_memory", MEMORY_NOTE_DE),
        ("tool_call", "no_status_tool", ""),
        ("tool_call_start", "delete_memory", delete), ("tool_call", "delete_memory", delete),
    ]


def test_a_note_a_sub_agent_handed_on_is_kept_as_it_comes_and_survives_the_dict_form() -> None:
    note = BubbleArtifact(KIND_TOOL_NOTE, {"text": "📐 teil.step"})
    assert BubbleArtifact.from_dict(note.to_dict()) == note

    class _Delegating:
        backend_type = "vllm"

        async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
            yield {"type": "content", "text": "Ich delegiere."}
            yield {"type": "tool_call", "name": "no_status_tool", "arguments": "{}"}
            yield {"type": "tool_artifacts", "name": "no_status_tool", "artifacts": [
                {"kind": KIND_COLLAPSIBLE, "data": {"title": "Sub-Agent", "sections": [text_section("lief")]}},
                note.to_dict(),
            ]}
            yield {"type": "tool_result", "name": "no_status_tool", "result": "Bericht"}
            yield {"type": "content", "text": "Fertig."}
            yield {"type": "done", "metrics": {}}

    result, _ = _run(_Delegating(), note_language="de")
    assert [a.kind for a in result.artifacts] == [KIND_COLLAPSIBLE, KIND_TOOL_NOTE]
    html = render_bubble(result.text, result.artifacts)
    assert html.count("teil.step") == 1 and html.index("Ich delegiere.") < html.index("teil.step") < html.index("Fertig.")


def test_the_markup_is_escaped_and_strip_takes_it_out_again() -> None:
    markup = tool_note_markup('📄 <b>a&b</b>.step')
    assert "<b>" not in markup and "&lt;b&gt;a&amp;b" in markup
    assert strip_tool_notes(f"Vorher\n\n{markup}\n\nDanach") == "Vorher\n\nDanach"


def test_the_status_line_is_one_function_for_the_live_line_and_the_note() -> None:
    assert tool_status.tool_call_status("store_memory", {}, "de") == MEMORY_NOTE_DE
    assert tool_status.parse_tool_arguments('{"a": 1}') == {"a": 1}
    assert tool_status.parse_tool_arguments("[1]") == {} and tool_status.parse_tool_arguments("") == {}


# ── Who reads a bubble's content: the note is no part of what was said ──

NOTE = tool_note_markup("📐 teil.step")
CONTENT = f"Ich messe.\n\n{NOTE}\n\nDas Teil ist 40 mm breit."


def test_the_reading_of_a_bubble_and_the_summary_of_a_chat_leave_the_note_out() -> None:
    from aifred.lib.reply_speech import bubble_reading_text
    from aifred.lib.session_memory import _conversation
    from aifred.lib.tts_text_filter import UiOnlyContentStream, strip_ui_only_content

    assert "teil.step" not in strip_ui_only_content(CONTENT) and "Das Teil ist 40 mm breit." in strip_ui_only_content(CONTENT)
    assert "teil.step" not in bubble_reading_text({"content": CONTENT})
    entry = {"role": "assistant", "agent_display_name": "AIfred", "content": CONTENT}
    assert "teil.step" not in _conversation([entry], 10_000, "Ich")
    stream = UiOnlyContentStream()
    spoken = "".join(stream.feed(CONTENT[i:i + 7]) for i in range(0, len(CONTENT), 7)) + stream.finish()
    assert "teil.step" not in spoken and "40 mm" in spoken


def test_the_history_of_the_model_and_the_token_estimate_leave_the_note_out() -> None:
    from aifred.lib.context_manager import estimate_tokens_from_history, strip_non_llm_content
    from aifred.lib.formatting import assistant_history_entry

    assert "teil.step" not in strip_non_llm_content(CONTENT)
    assert estimate_tokens_from_history([{"content": CONTENT}]) == estimate_tokens_from_history(
        [{"content": "Ich messe.\n\nDas Teil ist 40 mm breit."}],
    )
    # A rescued partial answer reaches the history as its bubble was saved
    entry = assistant_history_entry("aifred", CONTENT)
    assert entry is not None and "teil.step" not in entry["content"] and "tool-note" not in entry["content"]
    assert assistant_history_entry("aifred", NOTE) is None


def test_the_export_keeps_the_note_as_markup_and_styles_its_class() -> None:
    from aifred.lib.chat_export import TEMPLATE_FILE, _markdown_keeping_html, _markdown_renderer

    html = _markdown_keeping_html(CONTENT, _markdown_renderer())
    assert NOTE in html and "&lt;div" not in html
    assert ".tool-note" in TEMPLATE_FILE.read_text(encoding="utf-8")


def test_the_bubble_keeps_the_note_when_it_is_built() -> None:
    from aifred.lib.formatting import build_agent_panel_entry

    assert NOTE in build_agent_panel_entry("aifred", CONTENT)["content"]
