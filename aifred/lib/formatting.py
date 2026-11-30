"""
Formatting Utilities - UI text formatting functions

This module provides formatting functions for displaying AI responses
and thinking processes in the chat.
"""

import re
import secrets
import threading
from typing import Any, Literal
from .logging_utils import log_message
from .config import get_xml_tag_config, DATA_DIR, PROJECT_ROOT, HTML_PREVIEW_MAX_FILES
from .perf_metrics import InferenceWork
from .html_tags import HTML_TAG_BLACKLIST  # HTML tags to exclude from XML processing
from datetime import datetime

# HTML Preview: Path to data/html_preview directory
# Located in data/ which is excluded from hot-reload
# Served via /_upload/ endpoint
_HTML_PREVIEW_DIR = DATA_DIR / "html_preview"

# Serialises the pruning of the folder (preview and export threads write concurrently)
_html_prune_lock = threading.Lock()

# Global UI locale for number formatting (set via the settings API when the UI language changes)
_ui_locale: str = "de"


def set_ui_locale(locale: str):
    """Set the global UI locale for number formatting (called when the UI language changes)"""
    global _ui_locale
    if locale in ["de", "en"]:
        _ui_locale = locale


def get_ui_locale() -> str:
    """Get the current UI locale"""
    return _ui_locale


def format_number(n: float, decimals: int = 0, locale: str | None = None) -> str:
    """
    Format number with locale-aware separators.

    Args:
        n: Number to format (int or float)
        decimals: Number of decimal places (default: 0 for integer formatting)
        locale: Locale for formatting - "de" (German) or "en" (English)
                If None, uses the global UI locale set by set_ui_locale()
                German: dot for thousands, comma for decimals (1.234,56)
                English: comma for thousands, dot for decimals (1,234.56)

    Returns:
        Formatted string with locale-aware number formatting

    Examples:
        >>> format_number(40960)
        '40.960'
        >>> format_number(40960, locale="en")
        '40,960'
        >>> format_number(10.84, 2)
        '10,84'
        >>> format_number(10.84, 2, locale="en")
        '10.84'
    """
    # Use global UI locale if not specified
    if locale is None:
        locale = _ui_locale

    if locale == "en":
        # English: comma for thousands, dot for decimals (Python default)
        if decimals == 0:
            return f"{int(n):,}"
        else:
            return f"{n:,.{decimals}f}"
    else:
        # German (default): dot for thousands, comma for decimals
        if decimals == 0:
            return f"{int(n):,}".replace(",", ".")
        else:
            formatted = f"{n:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
            return formatted


def format_clock(seconds: float, pad_hours: bool = False) -> str:
    """
    SSOT for the clock-style duration string: "M:SS" or "H:MM:SS".

    All duration formatters (footer, audit log, playback position) build
    on this one bucket split — no duplicated divmod math elsewhere.

    Args:
        seconds: Duration in seconds (rounded to whole seconds)
        pad_hours: Zero-pad hours to two digits ("01:02:03" — playback style)

    Examples:
        >>> format_clock(222)
        '3:42'
        >>> format_clock(5025)
        '1:23:45'
        >>> format_clock(3725, pad_hours=True)
        '01:02:05'
    """
    total = round(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        hours_str = f"{hours:02d}" if pad_hours else f"{hours}"
        return f"{hours_str}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_duration_ms(ms: float) -> str:
    """
    Format a duration given in milliseconds as a compact human-readable string.

    Scale-aware so the audit log doesn't show "222158ms" — it shows "3:42":

        < 1s   → "750ms"   (sub-second precision matters for fast tools)
        < 1min → "3.3s"    (one decimal)
        < 1h   → "3:42"    (M:SS)
        ≥ 1h   → "1:23:45" (H:MM:SS)

    Examples:
        >>> format_duration_ms(0)
        '0ms'
        >>> format_duration_ms(750)
        '750ms'
        >>> format_duration_ms(3337)
        '3.3s'
        >>> format_duration_ms(147568)
        '2:27'
        >>> format_duration_ms(222158)
        '3:42'
        >>> format_duration_ms(7384000)
        '2:03:04'
    """
    if ms is None or ms < 0:
        return ""
    if ms < 1000:
        return f"{int(ms)}ms"

    total_seconds = ms / 1000.0
    # Use rounded seconds to pick the bucket — otherwise 59.999s would
    # render as "60.0s" instead of rolling over to "1:00".
    if round(total_seconds) < 60:
        return f"{total_seconds:.1f}s"
    return format_clock(total_seconds)


def format_duration_s(seconds: float, decimals: int = 1) -> str:
    """
    Format a duration in seconds for user-facing output (locale-aware).

    < 1min → "36,1s"     (format_number, `decimals` Nachkommastellen)
    < 1h   → "57:12 min" (M:SS)
    ≥ 1h   → "1:23:45 h" (H:MM:SS)

    Examples:
        >>> format_duration_s(36.13, decimals=2)  # de locale
        '36,13s'
        >>> format_duration_s(1790.7)
        '29:51 min'
        >>> format_duration_s(5025)
        '1:23:45 h'
    """
    # Rounded seconds pick the bucket — otherwise 59.99s would render
    # as "60,0s" instead of rolling over to "1:00 min".
    total = round(seconds)
    if total < 60:
        return f"{format_number(seconds, decimals)}s"
    unit = "h" if total >= 3600 else "min"
    return f"{format_clock(total)} {unit}"


def format_age(seconds: float) -> str:
    """
    Format age in seconds to human-readable format.

    Examples:
        >>> format_age(30)
        '30s'
        >>> format_age(90)
        '1min 30s'
        >>> format_age(3600)
        '1h'
        >>> format_age(7200)
        '2h'
        >>> format_age(86400)
        '1d'
        >>> format_age(90061)
        '1d 1h 1min'
    """
    if seconds < 60:
        return f"{seconds:.0f}s"

    days = int(seconds // 86400)
    hours = int((seconds % 86400) // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)

    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0:
        parts.append(f"{minutes}min")
    if secs > 0 and days == 0:  # Only show seconds if less than a day
        parts.append(f"{secs}s")

    return " ".join(parts)


def format_stamp(epoch: float) -> str:
    """SSOT for the date-and-time stamp in the lists of the UI.

    Used by the document browser, the storage tab and the chat picker, so a
    point in time reads the same everywhere ("04.11.2026 14:32", local time).
    """
    return datetime.fromtimestamp(epoch).strftime("%d.%m.%Y %H:%M")


def convert_latex_delimiters(text: str) -> str:
    """
    Convert various LaTeX delimiter formats to $...$ syntax for the chat's Markdown renderer.

    Handles common LLM output formats:
    - \\text{...} → plain text (the renderer doesn't handle \\text well)
    - \\[...\\] → $$...$$ (block math)
    - \\(...\\) → $...$ (inline math)

    Args:
        text: Text with LaTeX formulas in various formats

    Returns:
        Text with LaTeX converted to $...$ syntax

    Example:
        >>> convert_latex_delimiters("\\text{ATP} + \\text{H}_2\\text{O}")
        'ATP + H_2O'
    """
    if not text:
        return text

    original_text = text

    # 1. Add space before \text{} if missing (after non-space, non-backslash char)
    # Fixes LLM output like "wobei\text{F}" → "wobei \text{F}" → "wobei F"
    text = re.sub(r'([^\s\\])\\text\{', r'\1 \\text{', text)

    # 2. Convert \text{...} to plain text (the renderer's KaTeX doesn't render it)
    text = re.sub(r'\\text\{([^}]*)\}', r'\1', text)

    # 3. Convert \[...\] to $$...$$ (LaTeX display mode)
    text = re.sub(r'\\\[(.*?)\\\]', r'$$\1$$', text, flags=re.DOTALL)

    # 4. Convert \(...\) to $...$ (LaTeX inline mode)
    text = re.sub(r'\\\((.*?)\\\)', r'$\1$', text, flags=re.DOTALL)

    # Debug: Log if any conversion happened
    if text != original_text:
        log_message(f"📐 LaTeX: Converted delimiters ({len(original_text)} → {len(text)} chars)")

    return text


# Gap between two values of a metadata line: wide (non-breaking spaces do not
# collapse) but breakable (the trailing normal space).
METADATA_SEPARATOR = "\u00A0\u00A0\u00A0 "


def format_metadata(metadata_text: str) -> str:
    """
    Format metadata (inference times, sources, etc.) as italic text in parentheses.

    Args:
        metadata_text: Metadata text, e.g., "Inference: 1.3s    Source: Web Research"
                       (4 spaces as separator between values)

    Returns:
        Markdown-formatted text (italic, in parentheses) with non-breaking spaces

    Example:
        >>> format_metadata("Inference: 1.3s    61.1 tok/s    Source: LLM")
        '*( Inference: 1.3s    61.1 tok/s    Source: LLM )*'  # with non-breaking spaces

    Note:
        Uses Markdown instead of HTML.
        Italic formatting (*...*) signals meta-information.
        The 4-space separators between values become three non-breaking
        spaces plus one normal space: the gap keeps its width, and a narrow
        (mobile) bubble can wrap between two values. With four non-breaking
        spaces a whole group was one unbreakable word, and the bubble's
        word-break cut it anywhere ("48,5 tok/" | "s").
        Spaces inside a value (e.g. "TTFT: 0.25s") are non-breaking from the
        callers, so a value itself never splits.
        The spaces inside the parentheses are non-breaking too: with normal
        spaces a nearly full line wrapped only the closing ")" onto its own
        line (or left "(" alone at the end of the previous one).
    """
    if not metadata_text:
        return metadata_text

    text = metadata_text.strip()
    text = text.replace("    ", METADATA_SEPARATOR)
    return f'*( {text} )*'


def _format_prefill(prompt_per_sec: float | None, tokens: int = 0) -> str:
    """Prefill-Rate fuer die Fussnote. Leer, wenn es nichts zu zeigen gibt.

    ``None`` heisst NICHT MESSBAR (Cache-Treffer unbekannt) — das wird als
    "n/a" sichtbar gemacht, statt die Zahl stillschweigend wegzulassen.

    Die Bezugsmenge steht in Klammern dahinter, weil die Rate ohne sie
    nicht einzuordnen ist: bei warmem Praefix-Cache bleiben von einer
    Folgefrage oft nur ein Dutzend gerechnete Token, und dann misst die
    Rate nur noch den Grundaufwand (2026-09-01: 18,3 tok/s bei 12 Token
    gegen 1.187 tok/s im Kaltstart).
    """
    if prompt_per_sec is None:
        return "PP:\u00A0n/a"
    if not prompt_per_sec:
        return ""
    text = f"PP:\u00A0{format_number(prompt_per_sec, 1)}\u00A0tok/s"
    if tokens > 0:
        text += f"\u00A0({format_number(tokens)}\u00A0tok)"
    return text


def format_performance_footer(metadata: dict) -> str:
    """The performance footer as Markdown (italic, in parentheses) for a chat
    bubble; see ``performance_footer_text`` for the plain line."""
    text = performance_footer_text(metadata)
    return format_metadata(text) if text else ""


def performance_footer_text(metadata: dict) -> str:
    """Build the performance metadata line from a metrics dict, as plain text
    (the sub-agent transcript shows it inside a preformatted block).

    Used by the bubble footer (format_performance_footer) and the sub-agent transcript.

    Args:
        metadata: Dict with keys: ttft, prompt_per_sec, tokens_per_sec,
                  inference_time, source, backend_type (all optional)

    Returns:
        Line like "TTFT: 0,41s    PP: 466,0 tok/s    ..." or empty string if
        no metrics.
    """
    if not metadata:
        return ""

    perf_parts: list[str] = []
    info_parts: list[str] = []

    if metadata.get("ttft"):
        perf_parts.append(f"TTFT:\u00A0{format_duration_s(metadata['ttft'], 2).replace(' ', chr(0xA0))}")

    prefill_part = _format_prefill(
        metadata.get("prompt_per_sec"), metadata.get("prompt_tokens_computed") or 0
    )
    if prefill_part:
        perf_parts.append(prefill_part)

    if metadata.get("tokens_per_sec"):
        perf_parts.append(f"{format_number(metadata['tokens_per_sec'], 1)}\u00A0tok/s")

    # Denkzeit: Zeit in allen <think>-Bloecken des Turns samt Sub-Agenten —
    # erklaert lange Inference-Zeiten (2026-09-06: 4:40 min, davon 54k Zeichen Denken).
    if metadata.get("thinking_time"):
        perf_parts.append(f"Thinking:\u00A0{format_duration_s(metadata['thinking_time'], 1).replace(' ', chr(0xA0))}")

    if metadata.get("inference_time"):
        perf_parts.append(f"Inference:\u00A0{format_duration_s(metadata['inference_time'], 1).replace(' ', chr(0xA0))}")

    # Ladezeit nur beim Cold Start (Modell musste erst in den VRAM); Warmstarts
    # tragen das Feld nicht.
    if metadata.get("load_time"):
        perf_parts.append(f"Load:\u00A0{format_duration_s(metadata['load_time'], 1).replace(' ', chr(0xA0))}")

    if metadata.get("source"):
        source = metadata["source"]
        backend = metadata.get("backend_type", "")
        source_display = f"{source}\u00A0[{backend}]" if backend else source
        info_parts.append(f"Source:\u00A0{source_display.replace(' ', chr(0xA0))}")

    if not perf_parts and not info_parts:
        return ""

    # Timestamp
    from datetime import datetime as _dt
    time_parts = [_dt.now().strftime("%d.%m.\u00A0\u2014\u00A0%H:%M")]

    groups: list[str] = []
    if perf_parts:
        groups.append("    ".join(perf_parts))
    if info_parts:
        groups.append("    ".join(info_parts))
    if time_parts:
        groups.append("    ".join(time_parts))
    return METADATA_SEPARATOR.join(groups)


def build_user_chat_entry(content: str, images: list[dict[str, str]] | None = None) -> dict:
    """Build a chat_history dict for the user's own message (bubble on the right).

    ``content`` is the text as typed, shown as plain text; ``images`` are the attached images as
    ``{name, url}``, shown above it and put into the export.
    """
    return {
        "role": "user",
        "content": content,
        "agent": "",
        "metadata": {"images": images or []},
        "timestamp": datetime.now().isoformat(),
        "time_display": datetime.now().strftime("%d.%m. \u2014 %H:%M"),
        "has_audio": False,
        "audio_urls_json": "[]",
        "browser_speech_json": "[]",
        "tts_note": "",
    }


def foreign_sender(entry: dict) -> str | None:
    """Who sent a request to the model that is not the user's own (a job, a peer, someone's mail): the
    "Channel · Sender" of its bubble. None for the user's own words and for everything that is no request."""
    if entry.get("role") != "user" or not entry.get("agent"):
        return None
    return str(entry.get("agent_display_name") or entry["agent"])


def build_assistant_chat_entry(
    content: str,
    agent: str = "aifred",
    metadata: dict | None = None,
) -> dict:
    """Build a chat_history dict for an assistant message.

    Single source of truth for the dict shape that the UI renderer expects.
    Used by every agent reply (build_agent_panel_entry) and the turn's confirmation
    of a mode switch (turn_service).

    Args:
        content: Display content (already formatted, with footer if needed).
        agent: Agent identifier ("aifred", "sokrates", "salomo", etc.)
        metadata: Optional raw metadata dict (stored for export/replay).

    Returns:
        Dict ready to append to chat_history.
    """
    from .agent_config import get_agent_config

    agent_cfg = get_agent_config(agent)
    agent_display_name = agent_cfg.display_name if agent_cfg else agent.capitalize()
    agent_emoji = agent_cfg.emoji if agent_cfg else "\U0001f916"

    return {
        "role": "assistant",
        "content": content,
        "agent": agent,
        "agent_display_name": agent_display_name,
        "agent_emoji": agent_emoji,
        # Whose voice reads the bubble again (reply_speech.bubble_voice): an agent's reply speaks with its own.
        "voice": agent,
        "metadata": metadata or {},
        "timestamp": datetime.now().isoformat(),
        "time_display": datetime.now().strftime("%d.%m. \u2014 %H:%M"),
        "has_audio": False,
        "audio_urls_json": "[]",
        "browser_speech_json": "[]",
        "tts_note": "",
    }


def build_agent_panel_entry(
    agent: str,
    content: str,
    *,
    mode: str = "standard",
    round_num: int | None = None,
    metadata: dict | None = None,
    marker: str = "",
    lang: str = "de",
) -> dict:
    """chat_history entry of an agent's reply (browser and server build it here).

    ``content`` is the formatted reply (thinking as collapsible, artifacts in turn order) without
    marker and metrics; ``marker`` labels a multi-agent step (empty in standard mode). The
    consensus tags become readable words, the metrics footer comes from ``metadata``.
    """
    import json

    from .context_manager import strip_thinking_blocks
    from .i18n import t

    content = re.sub(r"\[LGTM\]", t("consensus_agreed", lang=lang), content, flags=re.IGNORECASE)
    content = re.sub(r"\[WEITER\]", t("consensus_continue", lang=lang), content, flags=re.IGNORECASE)
    clean = strip_thinking_blocks(content)
    msg_metadata = dict(metadata or {})
    footer = format_performance_footer(msg_metadata) if msg_metadata else ""
    if marker:
        final = f"{marker}{clean}\n\n{footer}"
    else:
        final = f"{clean}\n\n{footer}" if footer else clean
    audio_urls = msg_metadata.get("audio_urls", [])
    if audio_urls:
        msg_metadata["playback_rate"] = "1.0x"  # speed is baked into the audio
    entry = build_assistant_chat_entry(final, agent, msg_metadata)
    entry["mode"] = mode
    entry["round_num"] = round_num
    entry["has_audio"] = bool(audio_urls)
    entry["audio_urls_json"] = json.dumps(audio_urls) if audio_urls else "[]"
    return entry


def assistant_history_entry(agent: str, content: str) -> dict | None:
    """llm_history entry of an agent's reply: speaker label, text without thinking, a note per HTML
    preview. None when nothing is left (a reply of thinking only)."""
    from .context_manager import strip_thinking_blocks
    from .message_builder import labelled, with_history_notes

    clean = with_history_notes(strip_thinking_blocks(content))
    return {"role": "assistant", "content": labelled(agent, clean)} if clean else None


def build_channel_chat_entry(content: str, channel: str, sender: str, role: Literal["user", "assistant"]) -> dict:
    """Build a chat_history dict for a message from someone who is not the user
    (peer, scheduler job, alert, ...): on the left, channel emoji, then "Channel · Sender".
    ``agent`` carries the channel id — it is no agent, get_agent_config() yields None.
    ``role`` is the one the model sees: "user" for a request it answers (a job's task, a peer's
    or a stranger's message), "assistant" for an event it is only told of (an announcement, an alert).
    An assistant bubble also names whose voice reads it (``voice``, see message_processor._append_assistant_bubble).
    """
    from .message_processor import channel_display_label, channel_emoji

    return {
        "role": role,
        "content": content,
        "agent": channel,
        "agent_display_name": f"{channel_display_label(channel)} \u00b7 {sender}",
        "agent_emoji": channel_emoji(channel),
        "metadata": {},
        "timestamp": datetime.now().isoformat(),
        "time_display": datetime.now().strftime("%d.%m. \u2014 %H:%M"),
        "has_audio": False,
        "audio_urls_json": "[]",
        "browser_speech_json": "[]",
        "tts_note": "",
    }


def build_inference_metadata(
    ttft: float | None,
    inference_time: float,
    work: InferenceWork,
    source: str,
    *,
    tokens_prompt: int = 0,
    history_tokens: int = 0,
    backend_type: str = "",
    agent_label: str = "AIfred-LLM",
    response_chars: int = 0,
    truncated: bool = False,
    load_time: float = 0.0,
) -> tuple[dict, str, str]:
    """
    Central function for inference metadata (chat bubble, debug log, console)
    of every model call — chat agents, sub-agents and vision models alike.

    Token counts, prefill and decode rates and the thinking time all come
    from ``work`` (perf_metrics.InferenceWork), the one measurement the
    backends and the vision analyzer produce; nothing here computes a rate.

    Args:
        ttft: Time To First Token (seconds), None if not measured
        inference_time: Total inference time, wall clock (seconds)
        work: Measured work of the call (for a turn: summed over all requests)
        source: Source label (e.g. "Own Knowledge (qwen3:4b)")
        tokens_prompt: Number of prompt tokens (cloud debug line)
        history_tokens: LLM history token count (for debug output)
        backend_type: Backend type ("ollama", "llamacpp", "cloud_api", etc.)
        agent_label: Agent name for debug line (e.g. "AIfred-LLM", "Sokrates")
        response_chars: Response text length in chars (for debug output)
        truncated: Answer hit the token/context limit (finish_reason=length)
            — the done line gets a ⚠️ + TRUNCATED marker instead of a clean ✅
        load_time: Model load time on a cold start (0 = warm start, not shown)

    Returns:
        (metadata_dict, metadata_display, debug_msg):
        - metadata_dict: For chat_history / _add_agent_panel persistence
        - metadata_display: format_metadata() string for chat bubble embedding
        - debug_msg: Debug "done" line (the caller logs it)
    """
    # A rate that could not be measured stays unknown (None): the footer
    # shows n/a instead of a wrong number.
    prompt_per_sec = work.prefill_rate()
    prompt_tokens_computed = work.prefill_tokens
    tokens_generated = work.decode_tokens
    tokens_per_sec = work.decode_rate()
    thinking_time = work.thinking_s

    # --- Metadata dict (for persistence) ---
    metadata_dict: dict = {
        "ttft": ttft,
        "prompt_per_sec": prompt_per_sec,
        "prompt_tokens_computed": prompt_tokens_computed,
        "inference_time": inference_time,
        "tokens_per_sec": tokens_per_sec,
        "source": source,
        "backend_type": backend_type,
        "truncated": truncated,
        "thinking_time": thinking_time,
        "load_time": load_time,
    }

    # --- Metadata display string (for chat bubble) ---
    # SSOT: dieselbe Zeile, die der Browser-Pfad aus dem persistierten Dict
    # rendert (_add_agent_panel) — jedes neue Feld gibt es nur einmal.
    metadata_display = format_performance_footer(metadata_dict)

    # --- Debug "done" message ---
    # A truncated answer must not look like a clean finish — the green ✅
    # suggested success while the model was cut off mid-answer.
    status_icon = "⚠️" if truncated else "✅"
    if backend_type == "cloud_api" and tokens_prompt > 0:
        total = tokens_prompt + tokens_generated
        debug_base = (
            f"{status_icon} {agent_label} done ({format_duration_s(inference_time)}, "
            f"{format_number(tokens_generated)} out / {format_number(total)} total, "
            f"{format_number(tokens_per_sec, 1)} tok/s)"
        )
    else:
        debug_base = (
            f"{status_icon} {agent_label} done ({format_duration_s(inference_time)}, "
            f"{format_number(tokens_generated)} tok, "
            f"{format_number(tokens_per_sec, 1)} tok/s)"
        )
    if truncated:
        debug_base += " — TRUNCATED, answer incomplete"

    suffixes: list[str] = []
    if prompt_per_sec is None:
        suffixes.append("PP: n/a")
    elif prompt_per_sec:
        basis = f" ({format_number(prompt_tokens_computed)} tok)" if prompt_tokens_computed else ""
        suffixes.append(f"PP: {format_number(prompt_per_sec, 1)} tok/s{basis}")
    if response_chars > 0:
        suffixes.append(f"{format_number(response_chars)} chars")
    if history_tokens > 0:
        suffixes.append(f"History: {format_number(history_tokens)} tok")
    if thinking_time > 0:
        suffixes.append(f"thinking {format_duration_s(thinking_time)}")
    if load_time > 0:
        suffixes.append(f"cold start load {format_duration_s(load_time)}")

    # Debug message: base line + suffixes on second line (debug console has white-space: pre)
    debug_msg = debug_base
    if suffixes:
        debug_msg += "\n   (" + " | ".join(suffixes) + ")"

    # NOTE: Caller logs via add_debug() which calls log_message() — no double-logging
    return metadata_dict, metadata_display, debug_msg


HTML_CODE_BLOCK_PATTERN = r'```html\s*([\s\S]*?)```'


def html_preview_filename(html_code: str) -> str:
    """File name of a code block's HTML preview, from its content hash: the
    same code always gets the same file, so the URL is known from the answer
    text alone — before the bubble is rendered and the file is written."""
    from .sandbox import output_filename
    return output_filename("preview", html_code.strip().encode("utf-8"), ".html")


def html_preview_urls(text: str) -> list[str]:
    """Relative URLs of the HTML previews the bubble builds for ``text``'s
    ```html code blocks (see _save_html_to_assets)."""
    return [
        f"/_upload/html_preview/{html_preview_filename(match.group(1))}"
        for match in re.finditer(HTML_CODE_BLOCK_PATTERN, text)
    ]


_EXPORT_TOKEN_BYTES = 16
_EXPORT_NAME = re.compile(rf"^chat-(?P<slug>.+)-[A-Za-z0-9_-]{{{len(secrets.token_urlsafe(_EXPORT_TOKEN_BYTES))}}}$")


def _export_filename(title: str) -> str:
    """``chat-<title slug>-<random token>.html``: the token (128 bit) makes the link unguessable and keeps equal
    titles apart; the slug is plain ASCII so the name is safe as URL and file name."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", title).strip("-_")[:40] or "page"
    return f"chat-{slug}-{secrets.token_urlsafe(_EXPORT_TOKEN_BYTES)}.html"


def export_display_name(stem: str) -> str:
    """The readable part of an export's file stem (its title slug); any other stem as it is."""
    match = _EXPORT_NAME.match(stem)
    return match["slug"] if match else stem


def _save_html_to_assets(html_code: str, title: str = "") -> str:
    """
    Save HTML code as file in data/html_preview/ and return its URL.

    Files live under data/ and are served at /_upload/html_preview/ (without login, so exports can be shared).
    With a ``title`` (chat export) every call writes a new file under a random name; without one (code-block preview)
    the name comes from the content hash, so the URL is known from the answer text.
    At most ``HTML_PREVIEW_MAX_FILES`` (config.py) files are kept: the oldest by modification time are deleted.

    Returns:
        URL from the server root (e.g., "/_upload/html_preview/chat-plot-abc123.html")
    """
    _HTML_PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    filename = _export_filename(title) if title else html_preview_filename(html_code)
    filepath = _HTML_PREVIEW_DIR / filename
    filepath.write_text(html_code, encoding="utf-8")
    _prune_html_previews()
    log_message(f"🌐 HTML Preview: File saved → {filepath}")
    # The page and its folders share one origin (aifred.server), so the path from the root is the whole URL.
    return f"/_upload/html_preview/{filename}"


def _prune_html_previews() -> None:
    """Delete the oldest .html files above ``HTML_PREVIEW_MAX_FILES``. Counted on disk, not in memory, so the limit
    holds across restarts; only this function writes .html files here, other files stay untouched."""
    with _html_prune_lock:
        files = sorted(_HTML_PREVIEW_DIR.glob("*.html"), key=lambda path: path.stat().st_mtime)
        for path in files[:max(0, len(files) - HTML_PREVIEW_MAX_FILES)]:
            try:
                path.unlink()
                log_message(f"🗑️ HTML Preview: evicted {path.name} (limit: {HTML_PREVIEW_MAX_FILES})")
            except OSError as e:
                log_message(f"⚠️ HTML Preview: Could not delete {path.name}: {e}")


def cleanup_session_html(session_data: dict) -> int:
    """Delete HTML preview files referenced by a session's chat history.

    Scans all messages for html_preview/ URLs and deletes the corresponding files.

    Args:
        session_data: Full session dict (with 'data' → 'chat_history')

    Returns:
        Number of files deleted
    """
    chat_history = session_data.get("data", {}).get("chat_history", [])
    if not chat_history:
        return 0

    # Collect all referenced HTML filenames from message content
    html_pattern = re.compile(r'html_preview/([^"\'<>\s]+\.html)')
    filenames: set[str] = set()
    for msg in chat_history:
        content = msg.get("content", "")
        filenames.update(html_pattern.findall(content))

    deleted = 0
    for filename in filenames:
        filepath = _HTML_PREVIEW_DIR / filename
        if filepath.exists():
            try:
                filepath.unlink()
                deleted += 1
            except OSError:
                pass

    if deleted:
        log_message(f"🗑️ HTML Preview: Deleted {deleted} file(s) for session cleanup")
    return deleted


# KaTeX inline embedding cache (loaded once, reused for all exports)
_katex_inline_cache: dict[str, str] = {}


def get_katex_inline_assets() -> dict[str, str]:
    """
    Load KaTeX assets and convert them to inline format for portable HTML export.

    Returns dict with:
        - 'css': KaTeX CSS with fonts embedded as Base64 data URLs
        - 'js': KaTeX main JS
        - 'mhchem_js': mhchem extension JS
        - 'autorender_js': auto-render extension JS

    Results are cached after first call.
    """
    import base64

    if _katex_inline_cache:
        return _katex_inline_cache

    katex_dir = PROJECT_ROOT / "assets" / "katex"
    fonts_dir = katex_dir / "fonts"

    # Load CSS and embed fonts as Base64
    css_path = katex_dir / "katex.min.css"
    if css_path.exists():
        css_content = css_path.read_text(encoding='utf-8')

        # Replace font URLs with Base64 data URLs (only woff2 for smaller size)
        for font_file in fonts_dir.glob("*.woff2"):
            font_name = font_file.name
            font_data = base64.b64encode(font_file.read_bytes()).decode('ascii')
            data_url = f"data:font/woff2;base64,{font_data}"
            # Replace all URL patterns for this font
            css_content = css_content.replace(f"url(/katex/fonts/{font_name})", f"url({data_url})")

        # Remove woff and ttf references (browser will use woff2)
        css_content = re.sub(r',url\([^)]+\.woff\)[^,}]*', '', css_content)
        css_content = re.sub(r',url\([^)]+\.ttf\)[^,}]*', '', css_content)

        _katex_inline_cache['css'] = css_content
    else:
        _katex_inline_cache['css'] = ""

    # Load JS files
    js_path = katex_dir / "katex.min.js"
    _katex_inline_cache['js'] = js_path.read_text(encoding='utf-8') if js_path.exists() else ""

    mhchem_path = katex_dir / "mhchem.min.js"
    _katex_inline_cache['mhchem_js'] = mhchem_path.read_text(encoding='utf-8') if mhchem_path.exists() else ""

    autorender_path = katex_dir / "auto-render.min.js"
    _katex_inline_cache['autorender_js'] = autorender_path.read_text(encoding='utf-8') if autorender_path.exists() else ""

    log_message(f"📐 KaTeX: Loaded assets for inline embedding (CSS: {format_number(len(_katex_inline_cache['css'])/1024, 1)}KB)")

    return _katex_inline_cache


def extract_html_previews(text: str, lang: str | None = None) -> tuple[list[str], str]:
    """
    Extract ```html code blocks, save as files, return collapsibles + cleaned text.

    HTML files are saved in data/html_preview/ and can be opened
    via link in a new browser tab. The collapsibles are returned separately
    so the caller can place them at the top of the chat bubble.

    Args:
        text: Text with optional ```html code blocks
        lang: Language for collapsible labels (de/en). If None, uses get_ui_locale()

    Returns:
        Tuple of (collapsibles, cleaned_text):
        - collapsibles: List of HTML preview collapsible strings
        - cleaned_text: Text with ```html blocks removed
    """
    if lang is None:
        lang = get_ui_locale()

    html_block_pattern = HTML_CODE_BLOCK_PATTERN

    collapsibles: list[str] = []

    for match in re.finditer(html_block_pattern, text):
        html_code = match.group(1).strip()
        preview_url = _save_html_to_assets(html_code)

        collapsible = f"""<details style="font-size: 0.9em; margin-bottom: 1em; margin-top: 0.2em;">
<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary); position: sticky; top: 0; z-index: 2; background: var(--aifred-input-bg); padding: 4px 0;">🌐 HTML Preview — <a href="{preview_url}" target="_blank" rel="noopener noreferrer" style="color: var(--aifred-accent-blue); text-decoration: none;">Open in Browser</a></summary>
<div style="max-height: 60vh; overflow-y: auto; padding: 0.5em;">

```html
{html_code}
```

</div>
</details>"""
        collapsibles.append(collapsible)

    # Remove ```html blocks from text
    cleaned = re.sub(html_block_pattern, '', text).strip()

    if collapsibles:
        log_message(f"🌐 HTML Code: {len(collapsibles)} preview(s) extracted")

    return collapsibles, cleaned


def fix_orphan_closing_think_tag(text: str) -> str:
    """
    Repair orphaned closing </think> tags (without opening tag).

    Some models (e.g., Qwen3 with enable_thinking=false) output the thinking process
    without opening <think> tag, but with closing </think> tag.

    LOGIC:
    - If <think> AND </think> present → Do nothing (correct tags)
    - If ONLY </think> present (without <think>) → Insert <think> at beginning

    Args:
        text: Text with potentially missing opening tag

    Returns:
        Text with repaired tag (if needed)

    Example:
        Input:  "Okay, let me think...\\n</think>\\nAnswer here"
        Output: "<think>Okay, let me think...\\n</think>\\nAnswer here"

        Input:  "<think>normal</think> text"  # Remains unchanged
        Output: "<think>normal</think> text"
    """
    has_opening = '<think>' in text
    has_closing = '</think>' in text

    # Only repair if closing tag exists but no opening tag
    if has_closing and not has_opening:
        text = '<think>' + text
        log_message("🔧 Missing <think> tag repaired (opening tag added)")

    return text


def extract_xml_tags(text: str) -> list[tuple[str, str]]:
    """
    Extract ALL XML tags from text (generic, not hardcoded).

    Supports two formats:
    1. XML-style: <tag>content</tag> (DeepSeek/Qwen3)
    2. Harmony-style: <|channel|>name<|message|>content<|end|> (GPT-OSS)

    IMPORTANT:
    1. HTML tags are IGNORED (blacklist in html_tags.py)
    2. Tags inside Markdown code blocks are IGNORED!
       (``` ... ``` blocks often contain HTML/XML code examples)
    3. Orphaned closing </think> tags are automatically repaired!

    Args:
        text: Text with optional XML tags

    Returns:
        List of (tag_name, content) tuples (without HTML tags, without code-block tags!)

    Example:
        >>> extract_xml_tags("<think>foo</think> bar <python>code</python>")
        [("think", "foo"), ("python", "code")]

        >>> extract_xml_tags("<span style='...'>text</span>")  # HTML ignored!
        []

        >>> extract_xml_tags("```html\\n<head>...</head>\\n```")  # Code block ignored!
        []

        >>> extract_xml_tags("Thinking...\\n</think>\\nAnswer")  # Orphaned tag repaired!
        [("think", "Thinking...")]

        >>> extract_xml_tags("<|channel|>analysis<|message|>think<|end|>Answer")  # Harmony!
        [("analysis", "think")]

    Note:
        Repair of orphaned </think> tags happens in the calling function
        (format_thinking_process), BEFORE extract_xml_tags is called.
        This is necessary for clean_response to work correctly.
    """
    # STEP 1: Mask Markdown code blocks BEFORE searching for XML tags.
    # Code blocks can contain HTML/XML code examples that must not be taken
    # as tags. They are masked, not deleted: a code block INSIDE a tag (a
    # code draft in a <think> block) belongs to the tag's content and is put
    # back below — deleting it made the draft vanish from the thinking panel.
    code_blocks: list[str] = []

    def _mask(match: re.Match[str]) -> str:
        code_blocks.append(match.group(0))
        return f"\x00codeblock-{len(code_blocks) - 1}\x00"

    def _unmask(content: str) -> str:
        return re.sub(r"\x00codeblock-(\d+)\x00", lambda m: code_blocks[int(m.group(1))], content)

    text_without_codeblocks = re.sub(r'```[\s\S]*?```', _mask, text)

    # STEP 2: Generic XML pattern: <tagname>content</tagname>
    pattern = r'<(\w+)>(.*?)</\1>'
    matches = re.findall(pattern, text_without_codeblocks, re.DOTALL)

    # STEP 3: Filter: Only return non-HTML tags (blacklist from html_tags.py)
    xml_tags = [
        (tag_name, _unmask(content).strip())
        for tag_name, content in matches
        if tag_name.lower() not in HTML_TAG_BLACKLIST
    ]

    # STEP 4: Also extract GPT-OSS Harmony-style tags: <|channel|>NAME<|message|>CONTENT<|end|>
    # Pattern: <|channel|>(analysis|commentary|final)<|message|>(.*?)<|end|>
    harmony_pattern = r'<\|channel\|>(\w+)<\|message\|>(.*?)<\|end\|>'
    harmony_matches = re.findall(harmony_pattern, text_without_codeblocks, re.DOTALL)
    for channel_name, content in harmony_matches:
        xml_tags.append((channel_name, _unmask(content).strip()))

    return xml_tags


def neutralize_markdown_fences(text: str) -> str:
    """Markdown-Codeblock-Fences in Denk-/Debug-Text entschärfen.

    Thinking-Inhalte werden roh in <details>-HTML eingebettet und laufen
    danach durch den Markdown-Renderer der Bubble. Ein UNGEPAARTER
    ```-Fence im Denktext (DeepSeek skizziert beim Denken gern Pseudocode)
    öffnet dann einen nie geschlossenen Codeblock und verschluckt den
    kompletten Rest der Bubble — beobachtet 2026-08-04 (Aquarium-Session:
    nur das Denk-Collapsible sichtbar, Antwort + iframe weg). Ein
    Zero-Width-Space nach dem ersten Zeichen zerstört die Fence-Erkennung,
    bleibt aber optisch unsichtbar. Gilt für ``` und ~~~ an Zeilenanfängen.
    """
    text = re.sub(r"(?m)^(\s*)```", "\\1`\u200b``", text)
    text = re.sub(r"(?m)^(\s*)~~~", "\\1~\u200b~~", text)
    return text


def _tag_details(summary_text: str, css_class: str, content: str, content_style: str = "") -> str:
    """The ``<details>`` markup of a tag block (thinking, code, …); ``content`` already HTML-escaped. One place for the
    main agent's blocks and the thinking blocks inside a tool collapsible (``build_tool_collapsible``), which pass a
    ``content_style`` because their line breaks are entities in an HTML block, not Markdown paragraphs."""
    style = f' style="{content_style}"' if content_style else ""
    # Under pre-wrap the markup's own line breaks around the content would show as an empty first and last line.
    edge = "" if content_style else "\n"
    return f"""<details style="font-size: 0.9em; margin-bottom: 1em; margin-top: 0.2em;">
<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary); position: sticky; top: 0; z-index: 2; background: var(--aifred-input-bg); padding: 4px 0;">{summary_text}</summary>
<div class="{css_class}"{style}>{edge}{content}{edge}</div>
</details>"""


def format_thinking_process(
    ai_response: str,
    model_name: str | None = None,
    inference_time: float | None = None,
    tokens_per_sec: float | None = None,
    lang: str | None = None,
) -> str:
    """
    Format XML tags as collapsible accordions (GENERIC).

    Supports ALL tags defined in get_xml_tag_config() dynamically.
    No more hardcoding - new tags can be added via config!


    Args:
        ai_response: The AI response with optional XML tags
        model_name: Name of the model used (e.g., "qwen3:1.7b")
        inference_time: Inference time in seconds
        tokens_per_sec: Tokens per second (optional)
        lang: Language for collapsible labels (de/en). If None, uses get_ui_locale()

    Returns:
        Formatted string with collapsibles for all detected XML tags

    Supported Tags (via get_xml_tag_config):
        <think>: Thinking process (DeepSeek Reasoning)
        <data>: Structured data (Vision-LLM JSON)
        <python>: Python Code
        <code>: Generic Code
        <sql>: SQL Query
        <json>: JSON Data

    Example:
        Input: "<think>reasoning</think> Answer <python>code</python>"
        Output: 2 collapsibles (Thinking Process + Python Code) + "Answer"
    """
    # Use current UI locale if no lang specified
    if lang is None:
        lang = get_ui_locale()

    # Get XML tag config with i18n labels
    xml_tag_config = get_xml_tag_config(lang)

    # STEP 0: Repair orphaned </think> tags BEFORE extraction
    # (Important: Must be applied to ai_response so clean_response works later)
    ai_response = fix_orphan_closing_think_tag(ai_response)

    # Extract ALL XML tags generically
    xml_tags = extract_xml_tags(ai_response)

    # Build collapsibles for each detected tag (if any)
    collapsibles = []
    for tag_name, content in xml_tags:
        config = xml_tag_config.get(tag_name)

        if config:
            # Known tag → Use config (nice icon + label)
            icon = config['icon']
            label = config['label']
            css_class = config['class']
        else:
            # Unknown tag → SKIP (don't format as collapsible!)
            # Smaller models often output tags like <result>, <function>,
            # which are not intended to be collapsibles
            log_message(f"ℹ️ Skipping unknown XML tag: <{tag_name}> (not in xml_tag_config)")
            continue

        # Build summary with icon + label
        summary_parts = [f"{icon} {label}"]
        if model_name:
            summary_parts.append(f"({model_name})")
        # NOTE: Inference time is already shown in final metrics (in parentheses)
        # so we don't add it to the collapsible header anymore
        summary_text = " ".join(summary_parts)

        # Collapse multiple consecutive blank lines (pre-wrap preserves them literally)
        content = re.sub(r'\n{3,}', '\n\n', content.strip())
        content = neutralize_markdown_fences(content)

        # Strip residual same-type tag delimiters that leaked into the content
        # via malformed nesting. A thinking model (Qwen3) re-emits a bare
        # <think> in a tool-continuation roundtrip; the pipeline wraps it again
        # (<think><think></think>), so the non-greedy match leaves the outer
        # block's content as the literal "<think>". Remove those so the block
        # is recognised as empty and skipped below.
        content = re.sub(rf'</?{re.escape(tag_name)}\b[^>]*>', '', content).strip()

        # Empty tag (e.g. the model opened <think></think> in a multi-step
        # tool turn but produced no reasoning) → no collapsible. The tag is
        # still stripped from the response below, so nothing leaks as raw
        # text — this just avoids the empty "Denkprozess" accordion.
        if not content:
            log_message(f"ℹ️ Skipping empty <{tag_name}> tag (no content)")
            continue

        # Escape raw HTML in the content — it is embedded verbatim into the
        # <details>-Collapsible and runs through rehype-raw in the bubble.
        # An unclosed element in thinking text (DeepSeek sketches app HTML
        # while reasoning, e.g. a lone "<select>") becomes a real DOM element
        # there and swallows EVERYTHING after it — observed 2026-08-12
        # (Symposion/Canyon3D: only think bubbles visible, answer + iframes
        # gone). Same failure class as the ```-fence bug handled by
        # neutralize_markdown_fences above.
        content = content.replace('&', '&amp;').replace('<', '&lt;')

        collapsibles.append(_tag_details(summary_text, css_class, content))

    # Remove only KNOWN tags (that became collapsibles) from response
    # Unknown tags stay in the text!
    clean_response = ai_response
    for tag_name, _ in xml_tags:
        # Only remove if tag is in config (i.e., a collapsible was created)
        if tag_name in xml_tag_config:
            # Harmony tags use <|channel|>NAME<|message|>CONTENT<|end|> format
            if tag_name == "analysis":  # GPT-OSS Harmony
                pattern = r'<\|channel\|>analysis<\|message\|>.*?<\|end\|>'
            else:  # XML-style tags like <think>, <python>, etc.
                pattern = rf'<{tag_name}>.*?</{tag_name}>'
            clean_response = re.sub(pattern, '', clean_response, count=1, flags=re.DOTALL)
    clean_response = clean_response.strip()

    # Escape Markdown reference-link definitions: [LABEL]: text
    # Markdown (markdown-it) interprets these as invisible reference
    # definitions, swallowing the content entirely.
    # Pattern: line starts with [word]: followed by non-URL text
    # Real reference links like [1]: https://... are preserved.
    # Real inline links [text](url) are not affected (different syntax).
    # To restore reference-link support, remove the next line:
    clean_response = re.sub(
        r'^\[([^\]]+)\]:\s+(?!https?://)',
        r'\\[\1]: ',
        clean_response,
        flags=re.MULTILINE,
    )

    # Extract HTML previews from clean response → collapsibles at top
    html_previews, clean_response = extract_html_previews(clean_response, lang=lang)
    collapsibles.extend(html_previews)

    # Return: Collapsibles + Clean Response
    if collapsibles:
        result = "\n\n".join(collapsibles) + "\n\n" + clean_response
    else:
        result = clean_response

    # STEP: Convert LaTeX delimiters for the Markdown renderer
    result = convert_latex_delimiters(result)

    return result


def build_sandbox_iframe(url: str) -> str:
    """Build a collapsible with embedded iframe for sandbox HTML output."""
    from .config import SANDBOX_IFRAME_HEIGHT
    from .i18n import t

    lang = get_ui_locale()
    return (
        f'<details data-sandbox style="font-size: 0.9em; margin-bottom: 0.5em;">'
        f'<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary); '
        f'position: sticky; top: 0; z-index: 2; background: var(--aifred-input-bg); padding: 4px 0;">'
        f'{t("collapsible_sandbox_visualization", lang=lang)} — '
        f'<a href="{url}" target="_blank" rel="noopener noreferrer" '
        f'style="color: var(--aifred-accent-blue); text-decoration: none;" '
        f'>{t("collapsible_sandbox_open", lang=lang)}</a></summary>'
        f'<iframe src="{url}" '
        f'style="width: 100%; height: {SANDBOX_IFRAME_HEIGHT}; '
        f'border: 1px solid var(--aifred-border-light); border-radius: 8px; '
        f'background: var(--aifred-media-bg); margin-top: 0.4em;" '
        f'sandbox="allow-scripts" '
        f'scrolling="no" '
        f'loading="lazy"></iframe>'
        f'</details>'
    )


def build_thumbnail_row(urls: list[str]) -> str:
    """Clickable 50px thumbnails side by side ("" without URLs) — uploaded
    images in the user bubble, rendered document pages in an agent bubble.

    No <a> wrapper: the /_upload/ URL is picked up by the global lightbox
    handler (aifred.py lightbox_js) on click — a target="_blank" link would
    additionally open a redundant browser tab. Class + inline style: the class
    rule (aifred.py stylesheet) also pins the 50px cover-crop look in case the
    markdown path drops inline styles on the way to the DOM.
    """
    if not urls:
        return ""
    images = "".join(
        f'<img src="{url}" style="width:50px;height:50px;object-fit:cover;'
        f'border-radius:4px;cursor:zoom-in;">'
        for url in urls
    )
    return (
        '<div class="aifred-thumbrow" style="display:flex;flex-wrap:wrap;gap:6px;">'
        + images + "</div>"
    )


def build_film_player(url: str, label: str) -> str:
    """A film (MP4 under /_upload/…) as an embedded player: the bubble renders raw HTML, the film plays in it."""
    return (
        f"\n\n🎬 {label}\n\n"
        f'<video controls preload="metadata" playsinline '
        f'style="max-width:100%;border-radius:8px" src="{url}"></video>'
    )


def build_sandbox_image(url: str) -> str:
    """Build a collapsible with embedded image for sandbox plot output."""
    from .i18n import t

    return (
        f'<details data-sandbox style="font-size: 0.9em; margin-bottom: 0.5em;">'
        f'<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary);">'
        f'📊 Plot — '
        f'<a href="{url}" target="_blank" rel="noopener noreferrer" '
        f'style="color: var(--aifred-accent-blue); text-decoration: none;" '
        f'>{t("collapsible_sandbox_fullscreen", lang=get_ui_locale())}</a></summary>'
        f'<img src="{url}" style="max-width: 100%; max-height: 480px; '
        f'border-radius: 8px; border: 1px solid var(--aifred-border-light); margin-top: 0.4em;" '
        f'alt="Plot" />'
        f'</details>'
    )


def build_sources_collapsible(fetches: list[dict[str, Any]], lang: str | None = None) -> str:
    """HTML ``<details>`` block listing the pages the turn read (fetched, or read by a tool itself), in the order they
    were read, each with the tool it was read through.

    ``fetches``: dicts with ``url``, ``success`` and ``tool`` (lib/bubble.py, KIND_SOURCES). Empty string when there
    are none.
    Same styling as the thinking collapsible.
    """
    if not fetches:
        return ""
    if lang is None:
        lang = get_ui_locale()

    from .i18n import t

    failed_count = sum(1 for fetch in fetches if not fetch["success"])
    if failed_count > 0:
        summary_text = t("web_sources_summary_failed", lang=lang, total=len(fetches), failed=failed_count)
    else:
        summary_text = t("web_sources_summary", lang=lang, total=len(fetches))
    order_label = t("web_sources_order", lang=lang)
    failed_label = t("web_sources_fetch_failed", lang=lang)

    # Number + status icon + URL (truncated); the tool it was read through and, for a failed fetch, that it failed
    # after the URL.
    source_lines = []
    for i, fetch in enumerate(fetches, 1):
        url = fetch["url"]
        notes = [t("web_sources_via", lang=lang, tool=fetch["tool"])]
        if fetch["success"]:
            mark = '<span style="color: var(--aifred-accent-success); flex-shrink: 0;">✓</span>'
        else:
            mark = '<span style="color: var(--aifred-primary-active); flex-shrink: 0;">✗</span>'
            notes.append(failed_label)
        note = (f'<span style="color: var(--aifred-text-muted); font-style: italic; flex-shrink: 0; '
                f'white-space: nowrap;">{" ".join(f"({text})" for text in notes)}</span>')
        source_lines.append(
            f'<div style="display: flex; align-items: baseline; gap: 0.8em;">'
            f'<span style="color: var(--aifred-text-muted); flex-shrink: 0; min-width: 1.5em;">{i}.</span>'
            f'{mark}'
            f'<a href="{url}" target="_blank" rel="noopener" '
            f'style="flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">{url}</a>'
            f'{note}'
            f'</div>'
        )

    sources_html = "\n".join(source_lines)

    return f"""<details style="font-size: 0.9em; margin-bottom: 0.5em; margin-top: 0.5em;">
<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary); position: sticky; top: 0; z-index: 2; background: var(--aifred-input-bg); padding: 4px 0;">{summary_text}</summary>
<div style="max-height: 60vh; overflow-y: auto; padding-left: 1em; padding-top: 0.3em; line-height: 1.6;">

{sources_html}

<div style="font-size: 0.9em; font-style: italic; color: var(--aifred-text-muted); margin-top: 0.3em;">{order_label}</div>
</div>
</details>"""


def _escape_lines(text: str) -> str:
    """Text for an HTML block without blank lines: escaped, line breaks as the entity &#10;. A blank line would end the
    HTML block, and Markdown would switch on inside it (tables, **bold**), with pre-wrap spreading them as big gaps."""
    import html as _html
    return _html.escape(text.rstrip()).replace("\n", "&#10;")


_PRESERVED_LINES_STYLE = "white-space: pre-wrap; word-break: break-word;"


def _thinking_section_html(text: str) -> str:
    """A thinking section of a tool collapsible: the main agent's thinking block (same icon, label, class, markup),
    nested. pre-wrap keeps the line breaks that the main agent's block gets from Markdown paragraphs."""
    think = get_xml_tag_config(get_ui_locale())["think"]
    return _tag_details(f"{think['icon']} {think['label']}", think["class"], _escape_lines(text), _PRESERVED_LINES_STYLE)


def build_tool_collapsible(block: dict[str, Any]) -> str:
    """HTML ``<details>`` block for UI-only content delivered by a tool.

    ``block`` is the data of a collapsible bubble artifact,
    ``{"title": ..., "sections": [{"kind", "text"}, ...], "icon": ..., "footer": ...}`` (see lib/bubble.py;
    ``icon`` and ``footer`` optional). Text sections are shown as preformatted text in the body font, thinking
    sections as the main agent's thinking block nested inside, code sections in the typewriter face. All text is
    HTML-escaped, so a sub-agent transcript with angle brackets or Markdown fences cannot break the bubble. Same
    styling as the thinking and sources collapsibles; ignored by the token estimate like every ``<details>`` block.
    """
    import html as _html

    from ..theme import COLORS
    from .bubble import SECTION_CODE, SECTION_TEXT, SECTION_THINKING
    title = _html.escape(str(block.get("title", "")).strip()) or "…"
    # Optional text-glyph icon (e.g. ⇄) in the accent colour, so it stands out
    # from the grey title the way the coloured emoji of other blocks do.
    icon_text = str(block.get("icon", "")).strip()
    if icon_text:
        title = f'<span style="color: {COLORS["primary"]};">{_html.escape(icon_text)}</span> {title}'
    # Not <pre>: the Reflex UI rendered <pre> with its code-block component, which
    # expected a <code> child and crashed the page (until 08.11.2026). No own
    # max-height: the <details> rule of /api/app/theme.css already scrolls.
    # The body font, not the typewriter face: a protocol is prose to read; only a page's source (code section) is code.
    text_style = f"padding: 0.3em 0 0 1em; line-height: 1.5; {_PRESERVED_LINES_STYLE}"
    section_html = {
        SECTION_TEXT: lambda text: f'<div style="{text_style}">{_escape_lines(text)}</div>',
        SECTION_CODE: lambda text: (
            f'<div style="{text_style} font-family: monospace; font-size: 0.95em;">{_escape_lines(text)}</div>'
        ),
        SECTION_THINKING: _thinking_section_html,
    }
    sections = []
    for section in block["sections"]:
        if section["kind"] not in section_html:
            raise ValueError(f"unknown collapsible section kind: {section['kind']}")
        sections.append(section_html[section["kind"]](section["text"]))
    # Optional performance line, italic in parentheses like the footer below an
    # answer (format_metadata); HTML here, because Markdown is off in the block.
    footer_text = str(block.get("footer", "")).strip()
    footer = (
        f'<div style="padding: 0.6em 0 0 1em; font-style: italic;">( {_html.escape(footer_text)} )</div>\n'
        if footer_text else ""
    )
    return (
        f'<details style="font-size: 0.9em; margin-bottom: 0.5em; margin-top: 0.5em;">\n'
        f'<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary); position: sticky; '
        f'top: 0; z-index: 2; background: var(--aifred-input-bg); padding: 4px 0;">{title}</summary>\n'
        + "".join(f"{section}\n" for section in sections)
        + f'{footer}</details>'
    )
