"""
LLM Pipeline — Unified chunk-processing core for all LLM calls.

Provides a single AsyncGenerator that wraps llm_client.chat_stream() with:
- 500-error retry (1 attempt, 2s delay)
- TTFT measurement
- URL tracking (the calls of a page-fetching tool and the pages tools report as read)
- Extraction of the pages and plots tools made (chat output)
- Tool-call JSON stripping
- Thinking block processing
- Inference metadata building

Consumers (Chat UI, Message Hub) process the yielded events
and add their own concerns (streaming to UI, TTS, debug routing).
"""

import json
import re
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .bubble import (
    KIND_OUTPUT_HTML,
    KIND_OUTPUT_IMAGE,
    KIND_RESULT_FILES,
    KIND_SCREENSHOTS,
    KIND_SOURCES,
    KIND_TOOL_NOTE,
    KIND_VISION_IMAGES,
    BubbleArtifact,
    ToolBubble,
    image_markdown,
    note_source_call,
    note_source_read,
)
from .config import DEBUG_LOG_RAW_OUTPUT
from .context_manager import LoopCompression, estimate_tokens, strip_thinking_blocks
from .formatting import build_inference_metadata
from .function_calling import SILENT_REPLY
from .logging_utils import log_message, log_raw_messages, log_system_prompt
from .model_discovery import running_profile_label
from .perf_metrics import InferenceWork
from .timer import Timer
from .tool_status import parse_tool_arguments, tool_call_status
from .turn_files import TurnFiles

if TYPE_CHECKING:
    from ..backends.base import Interjections, LLMOptions
    from .llm_client import LLMClient


@dataclass
class PipelineResult:
    """Final result from run_llm_stream() — everything a consumer needs."""

    text: str = ""                                      # Full response (incl. <think> blocks)
    answer_text: str = ""                               # What the model wrote after its last tool call (incl. <think> blocks)
    text_clean: str = ""                                # The answer without thinking — history and delivery channels
    metadata_dict: dict[str, Any] = field(default_factory=dict)
    metadata_display: str = ""                          # Metadata string for UI
    debug_msg: str = ""                                 # Metadata debug line
    metrics: dict[str, Any] = field(default_factory=dict)
    ttft: float = 0.0
    inference_time: float = 0.0
    load_time: float = 0.0                              # model load before the answer (0 = warm)
    # The turn's measured work (tokens, prefill/decode/thinking time), the
    # one source of every token count and rate — see perf_metrics.
    work: InferenceWork = field(default_factory=InferenceWork.unmeasured)
    # Everything the turn's tools produced for the bubble, each with its
    # offset in ``text`` (see lib/bubble.py, rendered by render_bubble).
    artifacts: list[BubbleArtifact] = field(default_factory=list)
    silent_reply: bool = False                          # any tool requested TTS-skip
    truncated: bool = False                             # hit token/context limit — answer incomplete


# Anchor of a bubble artifact inside full_response while the turn streams.
# Post-processing prepends and strips text, so a character offset taken at
# event time would drift; the anchor moves with the text and becomes the final
# offset right before the result is built (and is removed from the text).
_ARTIFACT_ANCHOR = "\x00bubble-artifact-{}\x00"
_ARTIFACT_ANCHOR_RE = re.compile(r"\x00bubble-artifact-(\d+)\x00")


def resolve_artifact_anchors(text: str) -> tuple[str, dict[int, int]]:
    """Remove the artifact anchors from ``text``; return the clean text and
    the offset in it for every anchor index."""
    offsets: dict[int, int] = {}
    parts: list[str] = []
    last = 0
    for match in _ARTIFACT_ANCHOR_RE.finditer(text):
        parts.append(text[last:match.start()])
        offsets[int(match.group(1))] = sum(len(p) for p in parts)
        last = match.end()
    parts.append(text[last:])
    return "".join(parts), offsets


def strip_tool_json(text: str) -> str:
    """Remove store_memory JSON from response text (fallback tool-call artifact)."""
    return re.sub(
        r'\{\s*"content"\s*:\s*"[^"]+"\s*,\s*"memory_type"\s*:\s*"[^"]+"\s*,\s*"summary"\s*:\s*"[^"]+"[^}]*\}',
        "", text,
    ).strip()


def _dedup_injected_images(text: str, urls: list[str]) -> str:
    """Die Pipeline stellt jedem Bild, das ein Werkzeug im Turn gezeigt hat, eine Referenz
    ``![alias](url)`` voran — die einzige Stelle, an der die URL im Verlauf
    bleibt (ein Werkzeug kann sie in späteren Turns erneut ansehen). Hat das
    LLM dieselbe image_url ein zweites Mal gerendert, bleibt pro URL nur das
    ERSTE ``![...](url)`` stehen. Angezeigt werden die Bilder über ihre
    Artefakte (render_bubble), nicht über diese Referenzen."""
    for url in urls:
        pattern = re.compile(r"!\[[^\]]*\]\(" + re.escape(url) + r"\)")
        matches = list(pattern.finditer(text))
        if len(matches) > 1:
            # Alle außer dem ersten entfernen — rückwärts, damit die vorigen
            # Match-Indizes gültig bleiben.
            for m in reversed(matches[1:]):
                text = text[: m.start()] + text[m.end():]
    return text


def _normalize_image_urls(text: str) -> str:
    """Erzwingt den absoluten Serving-Pfad für eingebettete Bilder. Das LLM
    lässt beim Abtippen einer Bild-URL gelegentlich den führenden Slash weg
    (``_upload/…`` statt ``/_upload/…``). Eine relative URL löst der Browser
    gegen den aktuellen Seitenpfad auf und bricht nach einem Reload (→ 404,
    z.B. ``/aifred/_upload/…``). Wir setzen den Slash für den bekannten
    Serving-Prefix ``_upload/`` in Markdown-Bildern deterministisch zurück,
    damit die Anzeige nicht von fehlerfreiem LLM-Kopieren abhängt.

    Außerdem werden Platzhalter-Bilder entfernt, die das LLM gelegentlich
    wörtlich aus der Anleitung übernimmt (z.B. ``![Bild HH:MM](image_url)``):
    eine echte Serving-URL enthält immer einen Slash; eine ohne ist bogus und
    rendert als kaputtes Bild."""
    text = re.sub(r"(!\[[^\]]*\]\()_upload/", r"\1/_upload/", text)
    # Markdown-Bilder mit slash-loser (= unechter) URL streichen.
    text = re.sub(r"!\[[^\]]*\]\([^)/\n]*\)", "", text)
    return text




def _tool_bubbles(tool_name: str, result_text: str) -> list[ToolBubble]:
    """What a tool's result adds to the bubble: the core's own describer reads its result itself
    (``image_describe.tool_bubble``), the plugins that are on read theirs (``tool_bubble``; each answers for its own
    tools only, None otherwise)."""
    from . import image_describe
    from .plugin_registry import discover_tools

    if tool_name == image_describe.TOOL_NAME:
        return [image_describe.tool_bubble(result_text)]
    bubbles: list[ToolBubble] = []
    for plugin in discover_tools():
        hook = getattr(plugin, "tool_bubble", None)
        if hook is not None and (bubble := hook(tool_name, result_text)) is not None:
            bubbles.append(bubble)
    return bubbles


def _without_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """``text`` without the given ascending, non-overlapping spans, in one pass."""
    kept: list[str] = []
    position = 0
    for start, end in spans:
        kept.append(text[position:start])
        position = end
    kept.append(text[position:])
    return "".join(kept)


def _image_descriptions_block(text: str, image_descriptions: dict[str, tuple[str, str]]) -> str:
    """The ``<image_descriptions>`` collapsible for the pictures and films ``text`` actually shows (``![alt](url)``
    and ``[text](url)`` alike), each entry headed by its label; "" when none of them has a description."""
    shown_urls = [u for _alt, u in re.findall(r"!?\[([^\]]*)\]\(([^)]+)\)", text)]
    # Akzent-Orange aus dem Theme (SSoT, CSS-Variable aus theme.css_variables()).
    orange = "var(--aifred-primary)"
    # Trennlinie zwischen den Einträgen im Lieblingsorange.
    sep = f'<hr style="border:none;border-top:1px solid {orange};opacity:0.6;margin:0.7em 0">'
    seen_entries: set[tuple[str, str]] = set()
    entries: list[str] = []
    for u in shown_urls:
        # Both films (wide, zoom) of a burst carry the same description: show it once.
        if u in image_descriptions and image_descriptions[u] not in seen_entries:
            seen_entries.add(image_descriptions[u])
            label, desc = image_descriptions[u]
            head = f'<b style="color:{orange}">{label}</b><br>\n' if label else ""
            entries.append(f"{head}{desc}")
    if not entries:
        return ""
    return "<image_descriptions>\n" + ("\n" + sep + "\n").join(entries) + "\n</image_descriptions>"


async def run_llm_stream(
    llm_client: 'LLMClient',
    model: str,
    messages: list,
    options: 'LLMOptions',
    agent_label: str,
    *,
    source: str,
    toolkit: Any = None,
    on_debug: Callable[[str], None] | None = None,
    compression: LoopCompression | None = None,
    interjections: "Interjections | None" = None,
    note_language: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Unified LLM chunk-processing pipeline.

    Wraps llm_client.chat_stream() with tracking and metadata. A failed request is retried in the
    backend, at one place for all of them (``worth_retrying`` in backends/base.py).
    Yields the same chunk types as chat_stream() (passthrough), plus:
    - {"type": "ttft", "value": float} — after first content token
    - ``"status"`` on every ``tool_call_start`` and ``tool_call`` chunk: the status line of the call in
      ``note_language`` ("" when the tool has none or no language is given)

    A model load before the request (backend "model_load" chunk) is its own
    number: TTFT and inference time are measured without it, and it lands
    in the metadata as ``load_time``.
    - {"type": "pipeline_result", "result": PipelineResult} — after stream ends

    Args:
        llm_client: LLM client instance
        model: Model ID
        messages: Message list (system + history + user)
        options: LLM options (temperature, num_ctx, etc.)
        agent_label: Display label for logs (e.g. "AIfred", "Sokrates")
        source: Channel of the request ("browser", "scheduler", "hub", ...)
        toolkit: Optional toolkit with tools
        on_debug: Optional debug callback (e.g. state.add_debug)
        compression: The loop hands over (the model writes its handover, tool_loop._Turn._compress) when its
            context reaches the trigger; None ends the tool phase there
        interjections: Asked after every tool round for the texts the user sent meanwhile (turn_service)
        note_language: The language of the status lines (``tool_status``). With it every call of the turn leaves its
            status line in the bubble, where the call happened (``KIND_TOOL_NOTE``); a sub-agent runs without it, its
            calls are in its transcript.
    """
    # Raw debug logging
    log_raw_messages(f"{agent_label} (stream)", messages, estimate_tokens, toolkit=toolkit)
    log_system_prompt(agent_label, source, messages)

    # Denkstufe sichtbar machen — sie ist KEIN Modell-Schalter, sondern eine
    # Jinja-Variable der Chat-Vorlage. Fehlt sie, setzt die Vorlage ihren
    # eigenen Standard ein (Qwen3.8: xhigh, also die teuerste Stufe) — die
    # Zeile nennt dann diesen Standard.
    # Dieselbe Zeile steht im Backend als Logdatei-Eintrag; hier geht sie
    # zusaetzlich in die Debug-Konsole, weil Peuqui sie dort sehen will.
    if on_debug and options.enable_thinking is not False:
        from .gguf_utils import reasoning_effort_label
        level = reasoning_effort_label(model, options.reasoning_effort)
        on_debug(f"🧠 {agent_label} reasoning_effort: {level}")

    timer = Timer()
    full_response = ""
    first_token = False
    ttft = 0.0
    load_time = 0.0
    metrics: dict[str, Any] = {}
    silent_reply = False  # set True if any tool_result has SILENT_REPLY
    # Bubble artifacts in turn order (lib/bubble.py). Each gets an anchor in
    # full_response where its tool ran; post-processing turns anchors into
    # offsets.
    artifacts: list[BubbleArtifact] = []
    artifact_keys: dict[str, int] = {}  # key of a once-per-turn artifact → its index in ``artifacts``
    # Previews a later call for the same page replaced: they stay in ``artifacts`` (the anchors are numbered by index)
    # and leave the bubble (``shown_artifacts``).
    superseded: set[int] = set()
    gallery: BubbleArtifact | None = None  # the turn's screenshots, one artifact (``Tool.screenshots``)
    pending_preview = ""                   # the page of the running call that shows one (``Tool.preview_url_argument``)
    result_files = TurnFiles()             # what the turn wrote into the documents (the bubble's last line)
    shown_image_urls: set[str] = set()
    # The pages the turn read (calls of a page-fetching tool, pages a tool reported as read) share one sources block; the entry of
    # the fetch in flight gets its success flag from the next tool result.
    own_sources: BubbleArtifact | None = None
    pending_fetch: dict[str, Any] | None = None
    # Text a model writes before a tool call is narration of the turn, not its
    # answer: after the tools it delivers the answer whole (2026-10-20: daily
    # prayer mail, every message twice). The spans of the running round move
    # to interim_spans at its tool call; the answer is the text without them.
    round_spans: list[tuple[int, int]] = []
    interim_spans: list[tuple[int, int]] = []

    def add_artifact(artifact: BubbleArtifact) -> None:
        nonlocal full_response, gallery
        key = artifact.key()
        if key is not None:
            if key in artifact_keys:
                return
            artifact_keys[key] = len(artifacts)
        if artifact.kind == KIND_SCREENSHOTS:
            # One gallery for the whole bubble, at the place of the first screenshot; each picture once.
            shown = gallery.data["urls"] if gallery is not None else []
            urls = [u for u in artifact.data["urls"] if u not in shown]
            if gallery is not None:
                shown.extend(urls)
                return
            if not urls:
                return
            artifact = gallery = BubbleArtifact(KIND_SCREENSHOTS, {"urls": urls})
        if artifact.kind == KIND_VISION_IMAGES:
            # Each image once per turn (a tool that shows the same picture
            # twice, e.g. a snapshot and then its analysis).
            urls = [u for u in artifact.data["urls"] if u not in shown_image_urls]
            if not urls:
                return
            shown_image_urls.update(urls)
            artifact = BubbleArtifact(KIND_VISION_IMAGES, {**artifact.data, "urls": urls})
        full_response += _ARTIFACT_ANCHOR.format(len(artifacts))
        artifacts.append(artifact)

    def show_preview(url: str) -> None:
        """The page a tool rendered as a preview where its call was; an earlier preview of the same page gives way."""
        from .chat_output import shown_page_url

        shown = shown_page_url(url)
        if shown is None:
            return
        preview = BubbleArtifact(KIND_OUTPUT_HTML, {"url": shown})
        earlier = artifact_keys.pop(str(preview.key()), None)
        if earlier is not None:
            superseded.add(earlier)
        add_artifact(preview)

    def shown_artifacts() -> list[BubbleArtifact]:
        return [artifact for index, artifact in enumerate(artifacts) if index not in superseded]

    def close_bubble() -> None:
        """The last line of the bubble: the files its turn wrote."""
        files = result_files.files()
        if files:
            add_artifact(BubbleArtifact(KIND_RESULT_FILES, {"files": [file.to_dict() for file in files]}))

    def sources_entries() -> list[dict[str, Any]]:
        """The entries of the turn's sources block; the block comes into the bubble with its first one."""
        nonlocal own_sources
        if own_sources is None:
            own_sources = BubbleArtifact(KIND_SOURCES, {"urls": []})
            add_artifact(own_sources)
        entries: list[dict[str, Any]] = own_sources.data["urls"]
        return entries

    # URL (picture or film) → (label, description), as plugins read them from their tools' results (ToolBubble).
    # Post-processing hangs them as one <image_descriptions> collapsible over the pictures and films the text shows.
    image_descriptions: dict[str, tuple[str, str]] = {}

    def status_of_call(tool_name: str, arguments: dict[str, Any]) -> str:
        return tool_call_status(tool_name, arguments, note_language) if note_language else ""

    def finalize_text(full_response: str) -> tuple[str, dict[int, int]]:
        """The turn's text as the consumers get it, and the offset of every artifact anchor in it."""

        # Strip fallback tool-call JSON from response text
        full_response = strip_tool_json(full_response)
        # Bild-URLs absolut machen (LLM lässt den führenden Slash mal weg) — sonst
        # bricht das Bild nach einem Tab-Reload (relative URL → 404).
        full_response = _normalize_image_urls(full_response)

        # Die Bilder, die Werkzeuge im Turn gezeigt haben, als Referenz an den Textanfang: Der Text geht in
        # den Verlauf, und nur dort bleibt die URL für spätere Turns erhalten
        # (Tool-Ergebnisse werden nicht gespeichert). Je Bild-Artefakt die letzte
        # Aufnahme (bei einer Serie das repräsentative Bild). Angezeigt werden die
        # Bilder über ihre Artefakte an der Stelle des Turns (render_bubble).
        turn_images = [a for a in artifacts if a.kind == KIND_VISION_IMAGES]
        if turn_images:
            refs = [image_markdown(a.data["alt"], a.data["urls"][-1]) for a in turn_images]
            full_response = "\n\n".join(refs) + "\n\n" + full_response
            full_response = _dedup_injected_images(
                full_response, [a.data["urls"][-1] for a in turn_images],
            )

        # Die Beschreibungen der TATSÄCHLICH gezeigten Bilder und Filme (von den Plugins gemeldet) als
        # Collapsible oben in die Bubble hängen, je mit Bildname davor. Als
        # <image_descriptions>-Tag — wird wie think/vlm_output generisch zum
        # Collapsible gerendert (SSoT get_xml_tag_config), aus dem Klartext gestript
        # und vom TTS nicht vorgelesen.
        if image_descriptions:
            full_response = _image_descriptions_block(full_response, image_descriptions) + full_response

        # Artifact anchors → offsets in the final text
        return resolve_artifact_anchors(full_response)

    async for chunk in llm_client.chat_stream(
        model, messages, options, toolkit=toolkit, compression=compression, interjections=interjections,
    ):
        chunk_type = chunk["type"]

        if chunk_type == "model_load":
            load_time += chunk["seconds"]

        elif chunk_type == "content":
            if not first_token:
                ttft = timer.elapsed() - load_time
                first_token = True
                log_message(f"⚡ {agent_label} TTFT: {ttft:.2f}s")
                yield {"type": "ttft", "value": ttft}

            span_start = len(full_response)
            full_response += chunk["text"]
            # One span per stretch of text: a chunk right after the last one lengthens it (05.12.2026: a span per
            # chunk, tens of thousands of them in a long turn, and cutting them one by one held the event loop 3.3 s).
            if round_spans and round_spans[-1][1] == span_start:
                round_spans[-1] = (round_spans[-1][0], len(full_response))
            else:
                round_spans.append((span_start, len(full_response)))
            yield chunk  # passthrough

        elif chunk_type == "tool_call_start":
            yield {**chunk, "status": status_of_call(chunk.get("name", ""), {})}

        elif chunk_type == "tool_call":
            tool_name = chunk.get("name", "")
            full_args = chunk.get("arguments", "")
            shown_args = full_args if DEBUG_LOG_RAW_OUTPUT else full_args[:200]
            log_message(f"🔧 Tool call: {tool_name}({shown_args})")
            interim_spans.extend(round_spans)
            round_spans.clear()

            # The call's status line stays in the bubble where the call happened (the live line gives way to it)
            status = status_of_call(tool_name, parse_tool_arguments(full_args))
            if status:
                add_artifact(BubbleArtifact(KIND_TOOL_NOTE, {"text": status}))

            # The page a fetching tool is about to read goes into the turn's sources block (Tool.page_url_argument)
            called = toolkit.tool(tool_name) if toolkit is not None else None
            if called is not None and called.page_url_argument:
                try:
                    tool_args = json.loads(full_args) if full_args else {}
                except (ValueError, json.JSONDecodeError):
                    tool_args = {}
                pending_fetch = note_source_call(sources_entries(), tool_args.get(called.page_url_argument, ""), tool_name)

            pending_preview = ""
            if called is not None and called.preview_url_argument:
                pending_preview = str(parse_tool_arguments(full_args).get(called.preview_url_argument, ""))

            yield {**chunk, "status": status}

        elif chunk_type == "tool_files":
            if result_files.note(chunk["changes"], chunk["mtimes"]):
                yield {"type": "turn_files", "files": result_files.files(), "deleted": result_files.deleted()}

        elif chunk_type == "tool_read":
            # Pages a tool read itself (a web search reads its best hits): listed like the fetched ones.
            for read_url in chunk["urls"]:
                note_source_read(sources_entries(), read_url, chunk["name"])

        elif chunk_type == "tool_progress":
            # Streaming tools (a web search, the document search, …) emit progress
            # lines while they run. Forward them so consumers can update the
            # UI immediately instead of seeing a debug-block at tool end.
            yield chunk

        elif chunk_type == "tool_artifacts":
            # Bubble artifacts delivered by a tool (a sub-agent's transcript
            # and everything its own tools produced), placed where the tool
            # ran in this turn.
            for raw in chunk.get("artifacts", []):
                add_artifact(BubbleArtifact.from_dict(raw))
            yield chunk

        elif chunk_type in ("tool_round", "tool_call_done"):
            # A round whose calls ran (and each of its calls as it finishes), for the consumer to write into the
            # session's llm_history.
            yield chunk

        elif chunk_type == "tool_result":
            result_text = chunk.get("result", "")
            if DEBUG_LOG_RAW_OUTPUT:
                log_message(f"🔧 Tool result: {result_text}")

            # What the core or the plugin owning the tool reads from its result: pictures, films, a VLM's
            # description (artifacts where the tool ran), descriptions of pictures the answer may show, debug lines.
            for bubble in _tool_bubbles(chunk["name"], result_text):
                for artifact in bubble.artifacts:
                    add_artifact(artifact)
                image_descriptions.update(bubble.image_descriptions)
                for line in bubble.debug_lines:
                    yield {"type": "debug", "message": line}

            # Update last URL success status. Tool errors are always
            # ``json.dumps({"error": ...})`` (the fetching tool + function_calling
            # wrappers) — check that structured format instead of
            # substring-matching the content: a success page whose URL
            # contains "error" must not count as a failure. Tool execution
            # is sequential (backends/base.py loops tool_calls), so [-1]
            # is always the fetch this result belongs to.
            if pending_fetch is not None:
                _fetch_err = False
                if result_text.lstrip().startswith("{"):
                    try:
                        _fetch_err = "error" in json.loads(result_text)
                    except (ValueError, json.JSONDecodeError):
                        _fetch_err = False
                pending_fetch["success"] = not _fetch_err
                pending_fetch = None

            # Output URLs of the tools (marker SSOT: lib/chat_output.py). A page a
            # sub-agent built arrives as an artifact first; its marker line in
            # the report is then the same key and not shown twice.
            from .chat_output import OUTPUT_HTML_URL_MARKER, OUTPUT_IMAGE_URL_MARKER
            if pending_preview:
                show_preview(pending_preview)
                pending_preview = ""
            result_tool = toolkit.tool(chunk["name"]) if toolkit is not None else None
            screenshot_tool = result_tool is not None and result_tool.screenshots
            for line in result_text.split("\n"):
                if line.startswith(OUTPUT_HTML_URL_MARKER):
                    add_artifact(BubbleArtifact(
                        KIND_OUTPUT_HTML, {"url": line[len(OUTPUT_HTML_URL_MARKER):].strip()},
                    ))
                elif line.startswith(OUTPUT_IMAGE_URL_MARKER):
                    image_url = line[len(OUTPUT_IMAGE_URL_MARKER):].strip()
                    if screenshot_tool:
                        add_artifact(BubbleArtifact(KIND_SCREENSHOTS, {"urls": [image_url]}))
                    elif gallery is None or image_url not in gallery.data["urls"]:  # a sub-agent's screenshot is in it already
                        add_artifact(BubbleArtifact(KIND_OUTPUT_IMAGE, {"url": image_url}))

            # SILENT_REPLY (function_calling): a tool that already answered by acting (playback started) says so in
            # its result, and the channel skips its spoken confirmation — no talking into the music.
            if not silent_reply and result_text and SILENT_REPLY in result_text:
                try:
                    parsed = json.loads(result_text)
                    if isinstance(parsed, dict) and parsed.get(SILENT_REPLY) is True:
                        silent_reply = True
                except (ValueError, json.JSONDecodeError):
                    pass

            yield chunk

        elif chunk_type == "thinking":
            thinking_content = chunk.get("text", "")
            if thinking_content:
                full_response += f"<think>{thinking_content}</think>"
            yield chunk

        elif chunk_type == "interjection_split":
            # A message of the user comes in between two tool rounds: what the turn wrote so far becomes a bubble of
            # its own above it (Peuqui 04.12.2026), the turn goes on in a new one. Its rounds are in the history already.
            if full_response.strip() or artifacts:
                close_bubble()
                part_text, part_offsets = finalize_text(full_response)
                for index, artifact in enumerate(artifacts):
                    artifact.offset = part_offsets[index]
                yield {"type": "bubble_part", "text": part_text, "artifacts": shown_artifacts()}
            full_response = ""
            artifacts.clear()
            artifact_keys.clear()
            superseded.clear()
            gallery = None
            pending_preview = ""
            result_files = TurnFiles()
            image_descriptions.clear()
            round_spans.clear()
            interim_spans.clear()
            own_sources = None
            pending_fetch = None

        elif chunk_type == "progress":
            # A phase of the backend's own work between the model's rounds
            # (the compression inside the tool loop); "" ends it.
            yield chunk

        elif chunk_type == "debug":
            # Backend debug items (truncation warning, context guard,
            # discarded partial tool calls, text-extraction notices) —
            # forward so consumers can mirror them into the browser debug
            # console. Previously these fell through the dispatch silently
            # and only ever reached the server logfile.
            yield chunk

        elif chunk_type == "done":
            metrics = chunk.get("metrics", {})

    # --- Post-processing ---

    # The bubble shows the whole turn, the answer (history, delivery) only what the model wrote after
    # its last tool call.
    close_bubble()
    answer_response = _without_spans(full_response, interim_spans)
    full_response, anchor_offsets = finalize_text(full_response)
    answer_text, _ = finalize_text(answer_response)
    for index, artifact in enumerate(artifacts):
        artifact.offset = anchor_offsets[index]

    # One place for the complete raw output of a turn (every agent turn runs
    # through here; the bubble formatter no longer logs it a second time).
    if DEBUG_LOG_RAW_OUTPUT:
        log_message("=" * 80)
        log_message(f"🔍 RAW AI RESPONSE (COMPLETE) — {agent_label}:")
        log_message(full_response)
        log_message("=" * 80)

    # Thinking blocks
    text_clean = strip_thinking_blocks(answer_text) if answer_text else ""
    inference_time = timer.elapsed() - load_time
    # Measured by the backend over every request of the turn and the
    # sub-agents it ran; a stream that ended without its done chunk has no
    # measurement (the footer shows n/a rather than zeros).
    work = InferenceWork.from_dict(metrics["work"]) if metrics else InferenceWork.unmeasured()

    truncated = bool(metrics.get("truncated"))

    # Metadata
    metadata_dict, metadata_display, debug_msg = build_inference_metadata(
        ttft=ttft,
        inference_time=inference_time,
        work=work,
        source=f"{agent_label} ({running_profile_label(model)})",
        tokens_prompt=metrics.get("tokens_prompt", 0),
        backend_type=llm_client.backend_type,
        agent_label=agent_label,
        response_chars=len(full_response),
        truncated=truncated,
        load_time=load_time,
    )

    yield {
        "type": "pipeline_result",
        "result": PipelineResult(
            text=full_response,
            answer_text=answer_text,
            text_clean=text_clean,
            metadata_dict=metadata_dict,
            metadata_display=metadata_display,
            debug_msg=debug_msg,
            metrics=metrics,
            ttft=ttft,
            inference_time=inference_time,
            load_time=load_time,
            work=work,
            artifacts=shown_artifacts(),
            silent_reply=silent_reply,
            truncated=truncated,
        ),
    }
