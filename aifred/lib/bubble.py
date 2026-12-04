"""Chat bubble artifacts: what a turn's tools produce for the bubble.

The model's text is one part of a bubble. The other parts come from tools:
task-run transcripts, fetched web pages, the pages and plots tools made, and what a
plugin reads from its own tools' results (``ToolBubble``: pictures, films, a
VLM's description of them). The LLM pipeline collects them as
``BubbleArtifact`` objects, each at the point of the turn where its tool ran,
and ``render_bubble`` is the one place that turns text plus artifacts into
bubble markup, in turn order.

A sub-agent hands its artifacts to the caller as they are (see
``to_dict``/``from_dict``), so a page the sub-agent built or a photo it took
shows up in the caller's bubble exactly like one of the caller's own.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

# Kinds and their ``data``
KIND_COLLAPSIBLE = "collapsible"      # {"title": str, "sections": [{"kind", "text"}], "icon", "footer": str (optional)}
KIND_SOURCES = "sources"              # {"urls": [{"url": str, "success": bool | None, "tool": str}]} (see note_*_source)
KIND_OUTPUT_HTML = "output_html"      # {"url": str}
KIND_OUTPUT_IMAGE = "output_image"    # {"url": str}
KIND_VISION_IMAGES = "vision_images"  # {"urls": [str], "alt": str}
KIND_VISION_FILM = "vision_film"      # {"url": str, "label": str} — a recorded film
KIND_VLM_OUTPUT = "vlm_output"        # {"body": str}
KIND_DOCUMENT_PAGES = "document_pages"  # {"urls": [str]} — images a file tool prepared for viewing
KIND_TOOL_NOTE = "tool_note"          # {"text": str} — the status line of a tool call, kept where the call happened
KIND_SCREENSHOTS = "screenshots"      # {"urls": [str]} — every screenshot of the bubble, one collapsed gallery
KIND_RESULT_FILES = "result_files"    # {"files": [{"path": str, "url": str, ...}]} — the files the bubble's turn wrote, at its end

# The note's markup: a block of its own whose look the page sets by this class (assets/markdown.css, chat_export.html).
RESULT_FILES_CLASS = "result-files"
TOOL_NOTE_CLASS = "tool-note"
TOOL_NOTE_OPEN = f'<div class="{TOOL_NOTE_CLASS}">'
_TOOL_NOTE_RE = re.compile(rf'{re.escape(TOOL_NOTE_OPEN)}[^<]*</div>\n*')

# Kinds of a collapsible's sections (``sections`` of KIND_COLLAPSIBLE): prose in the body font; thinking as its own
# nested block, like the main agent's; code in the typewriter face (a page's source).
SECTION_TEXT = "text"
SECTION_THINKING = "thinking"
SECTION_CODE = "code"


def text_section(text: str) -> dict[str, str]:
    return {"kind": SECTION_TEXT, "text": text}


def thinking_section(text: str) -> dict[str, str]:
    return {"kind": SECTION_THINKING, "text": text}


def code_section(text: str) -> dict[str, str]:
    return {"kind": SECTION_CODE, "text": text}


def page_identity(url: str) -> str:
    """What makes two addresses the same page: the content hash of a chat output, otherwise the address."""
    from .chat_output import chat_output_hash
    return chat_output_hash(url) or url


@dataclass
class BubbleArtifact:
    kind: str
    data: dict[str, Any]
    offset: int = 0  # position in the turn's text where the tool ran

    def key(self) -> str | None:
        """Identity of an artifact that must appear only once per turn: for
        a chat output the content hash in its file name (the same page saved
        under two names is one page), otherwise the URL."""
        if self.kind in (KIND_OUTPUT_HTML, KIND_OUTPUT_IMAGE):
            return f"{self.kind}:{page_identity(self.data['url'])}"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "data": self.data}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BubbleArtifact:
        return cls(kind=str(raw["kind"]), data=dict(raw["data"]))


@dataclass
class ToolBubble:
    """What one tool result adds to the turn's bubble, as the plugin that owns the tool reads it (its optional
    ``tool_bubble(tool_name, result)``; of a result the core reads only its own protocol, ``function_calling.SILENT_REPLY``
    and the error form). ``artifacts`` come into the
    bubble where the tool ran (a gallery once per URL and turn); ``image_descriptions`` (URL → label, text) are
    shown as one ``<image_descriptions>`` collapsible over the pictures and films the answer actually shows;
    ``debug_lines`` go to the debug console."""

    artifacts: list[BubbleArtifact] = field(default_factory=list)
    image_descriptions: dict[str, tuple[str, str]] = field(default_factory=dict)
    debug_lines: list[str] = field(default_factory=list)


def tool_note_markup(text: str) -> str:
    """The bubble markup of a tool call's status line: the one form of the stored bubble (``render_artifact``) and
    of the streaming one (turn_service), so the bubble looks the same before and after its reload."""
    return f"{TOOL_NOTE_OPEN}{html.escape(text)}</div>"


def result_files_markup(files: Iterable[Mapping[str, Any]]) -> str:
    """The result line of a bubble: the files its turn wrote, each a link that opens it ("" without files). One form
    for the finished bubble (``render_artifact``) and for the running one (turn_files.publish)."""
    from .formatting import get_ui_locale
    from .i18n import t

    links = " ".join(
        f'<a href="{html.escape(file["url"], quote=True)}" target="_blank" rel="noopener noreferrer">'
        f'{html.escape(file["path"])}</a>'
        for file in files
    )
    if not links:
        return ""
    return f'<div class="{RESULT_FILES_CLASS}"><b>{t("result_files_label", lang=get_ui_locale())}</b> {links}</div>'


def screenshots_markup(urls: list[str]) -> str:
    """The screenshots of a bubble as a collapsed gallery: the title line with their number, thumbnails inside (a tap
    enlarges one, as with the pages of a document)."""
    from .formatting import build_thumbnail_row, get_ui_locale
    from .i18n import t

    title = t("screenshots_gallery_title", lang=get_ui_locale())
    return f"<details data-gallery><summary>🖼️ {title} ({len(urls)})</summary>{build_thumbnail_row(urls)}</details>"


def strip_tool_notes(text: str) -> str:
    """``text`` without the tool notes of a bubble: for what reads a bubble's markup as the conversation (the model's
    history, a text a channel delivers), where a status line is no part of what was said."""
    return _TOOL_NOTE_RE.sub("", text)


def _find_source(entries: list[dict[str, Any]], url: str) -> dict[str, Any] | None:
    """The entry of a sources block for the same page (``normalize_url``: www, scheme, fragment, trailing slash)."""
    from .url_utils import normalize_url

    def key(address: str) -> str:
        try:
            return normalize_url(address)
        except ValueError:  # an address a model wrote that cannot be split: only itself is the same page
            return address

    wanted = key(url)
    return next((entry for entry in entries if key(entry["url"]) == wanted), None)


def note_source_call(entries: list[dict[str, Any]], url: str, tool: str) -> dict[str, Any] | None:
    """A tool is about to fetch ``url``: the entry whose ``success`` the result sets, ``None`` when the page is
    already listed as read (one entry per page, where it was first read; a failed earlier fetch is tried again)."""
    existing = _find_source(entries, url)
    if existing is None:
        entry: dict[str, Any] = {"url": url, "success": None, "tool": tool}
        entries.append(entry)
        return entry
    return existing if existing["success"] is False else None


def note_source_read(entries: list[dict[str, Any]], url: str, tool: str) -> None:
    """A tool reported ``url`` as read (``{"read": [...]}``): listed as read unless the page is already there; a page
    whose fetch failed counts as read after all."""
    existing = _find_source(entries, url)
    if existing is None:
        entries.append({"url": url, "success": True, "tool": tool})
    elif existing["success"] is False:
        existing["success"] = True


def vision_image_urls(artifacts: list[BubbleArtifact]) -> list[str]:
    """All image URLs the picture artifacts of the turn show (a plugin's tool), in turn order."""
    return [
        url
        for artifact in artifacts
        if artifact.kind == KIND_VISION_IMAGES
        for url in artifact.data["urls"]
    ]


def image_markdown(alt: str, url: str) -> str:
    return f"![{alt}]({url})"


def strip_image_markdown(text: str, urls: list[str]) -> str:
    """Remove every ``![…](url)`` of the given URLs from ``text``."""
    for url in urls:
        text = re.sub(r"!\[[^\]]*\]\(" + re.escape(url) + r"\)", "", text)
    return text


def _source_block(url: str) -> str:
    """The page's source code, collapsed below the embedded page, so the
    program can be read without the model copying it into its answer.
    Chat output and documents pages alike; "" when the file is gone."""
    from .chat_output import chat_output_path, documents_html_path
    from .formatting import build_tool_collapsible, get_ui_locale
    from .i18n import t

    path = chat_output_path(url) or documents_html_path(url)
    if path is None:
        return ""
    label = t("collapsible_source_code", lang=get_ui_locale())
    return build_tool_collapsible({
        "title": f"📄 {label} — {path.name}",
        "sections": [code_section(path.read_text(encoding="utf-8"))],
    })


def render_artifact(artifact: BubbleArtifact, model_name: str | None) -> str:
    """Bubble markup of one artifact."""
    from .formatting import (
        build_film_player,
        build_output_iframe,
        build_output_image,
        build_sources_collapsible,
        build_thumbnail_row,
        build_tool_collapsible,
        format_thinking_process,
    )

    kind, data = artifact.kind, artifact.data
    if kind == KIND_COLLAPSIBLE:
        return build_tool_collapsible(data)
    if kind == KIND_SOURCES:
        return build_sources_collapsible(data["urls"])
    if kind == KIND_OUTPUT_HTML:
        return "\n\n".join(filter(None, [build_output_iframe(data["url"]), _source_block(data["url"])]))
    if kind == KIND_OUTPUT_IMAGE:
        return build_output_image(data["url"])
    if kind == KIND_VISION_IMAGES:
        return " ".join(image_markdown(data["alt"], url) for url in data["urls"])
    if kind == KIND_VISION_FILM:
        return build_film_player(data["url"], data["label"])
    if kind == KIND_DOCUMENT_PAGES:
        return build_thumbnail_row(data["urls"])
    if kind == KIND_TOOL_NOTE:
        return tool_note_markup(data["text"])
    if kind == KIND_SCREENSHOTS:
        return screenshots_markup(data["urls"])
    if kind == KIND_RESULT_FILES:
        return result_files_markup(data["files"])
    if kind == KIND_VLM_OUTPUT:
        # The VLM's own text is a tag collapsible like <think>.
        return format_thinking_process(f"<vlm_output>{data['body']}</vlm_output>", model_name=model_name)
    raise ValueError(f"unknown bubble artifact kind: {kind}")


def render_bubble(
    text: str,
    artifacts: list[BubbleArtifact],
    model_name: str | None = None,
) -> str:
    """Bubble markup for a turn: the text in segments between the artifacts'
    offsets, each artifact where its tool ran.

    Thinking and other tag blocks are rendered as collapsibles. One view for
    every channel: a session shows the same bubble whether the browser or the
    Message Hub (scheduler, a channel, ...) produced the turn. A tool's images are
    shown by their artifacts; the text keeps its own image references for the
    conversation history, so they are hidden here.
    """
    from .formatting import format_thinking_process

    hidden_urls = vision_image_urls(artifacts)

    def segment(part: str) -> str:
        return format_thinking_process(strip_image_markdown(part, hidden_urls), model_name=model_name)

    parts: list[str] = []
    position = 0
    for artifact in sorted(artifacts, key=lambda a: a.offset):
        parts.append(segment(text[position:artifact.offset]))
        parts.append(render_artifact(artifact, model_name))
        position = artifact.offset
    parts.append(segment(text[position:]))
    return "\n\n".join(part.strip() for part in parts if part.strip())
