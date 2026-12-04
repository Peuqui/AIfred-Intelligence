"""
Context Manager - Token and Context Window Management

Handles token estimation and history compression for LLMs:
- Token estimation for messages (using HuggingFace tokenizers)
- History compression before a message (summarize_history_if_needed) and inside
  a turn's tool loop (compress_tool_loop: first clearing old tool results, then summarizing with
  summarize_messages like the history before a message)
"""

import json
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .bubble import strip_tool_notes
from .config import (
    HISTORY_CHARS_PER_TOKEN,
    HISTORY_COMPRESSION_TARGET,
    HISTORY_COMPRESSION_TRIGGER,
    HISTORY_SUMMARY_MAX_RATIO,
    HISTORY_SUMMARY_MIN_TOKENS,
    HISTORY_SUMMARY_RATIO,
    HISTORY_SUMMARY_TEMPERATURE,
    HISTORY_SUMMARY_TOLERANCE,
    TOOL_LOOP_KEPT_ROUNDS,
)
from .formatting import format_number
from .history_entries import history_units
from .logging_utils import log_message, log_raw_messages
from .prompt_loader import load_prompt
from .timer import Timer

if TYPE_CHECKING:
    from tokenizers import Tokenizer

# Global tokenizer cache (model_name -> tokenizer)
_tokenizer_cache: dict[str, "Tokenizer"] = {}

# Marks a summary entry in the llm_history (role "system"); the history builder hands it to the
# model as a context message (message_builder.context_message).
SUMMARY_PREFIX = "[Summary]"
# A summary shorter than this counts as failed: the messages stay as they are.
_MIN_SUMMARY_CHARS = 10


def count_tokens_with_tokenizer(text: str) -> int:
    """
    Count tokens using local Qwen3 tokenizer (lightweight, fully offline)

    Uses the tokenizers library with a locally cached tokenizer.json file.
    No network calls - reads only from the HuggingFace hub cache (config.HF_HUB_CACHE_DIR)

    Args:
        text: Text to tokenize

    Returns:
        int: Exact token count

    Raises:
        FileNotFoundError: If tokenizer.json not found in cache
        Exception: If tokenization fails
    """
    cache_key = "qwen3"  # Single tokenizer for all Qwen models

    if cache_key not in _tokenizer_cache:
        import glob

        from tokenizers import Tokenizer

        from .config import HF_HUB_CACHE_DIR

        # Find cached tokenizer.json from local HuggingFace cache
        cache_pattern = str(HF_HUB_CACHE_DIR / "models--Qwen--Qwen3-4B" / "snapshots" / "*" / "tokenizer.json")
        matches = glob.glob(cache_pattern)

        if not matches:
            # Auto-download tokenizer (one-time, ~2 MB)
            log_message("Qwen3 tokenizer not cached — downloading...")
            from transformers import AutoTokenizer
            AutoTokenizer.from_pretrained("Qwen/Qwen3-4B")
            matches = glob.glob(cache_pattern)

        if not matches:
            raise FileNotFoundError("Qwen3 tokenizer download failed")

        tokenizer_path = matches[0]
        _tokenizer_cache[cache_key] = Tokenizer.from_file(tokenizer_path)
        log_message("✅ Loaded Qwen3 tokenizer from local cache")

    tokenizer = _tokenizer_cache[cache_key]
    encoded = tokenizer.encode(text)
    return len(encoded.ids)


def strip_thinking_blocks(text: str) -> str:
    """Entfernt ALLE Collapsible-Blöcke und liefert die sichtbare Antwort.

    Alles, was im UI hinter einem Collapsible versteckt ist, gehört nicht zur
    sichtbaren Antwort — also strippen wir es für History-Compression, Titel-
    Generierung, Intent-Klassifikation und Klartext-Extraktion.

    SSoT: Die Tag-Liste kommt aus ``get_xml_tag_config`` (think, analysis, data,
    python, code, sql, json, vlm_output, image_descriptions, …) — derselbe
    Single Source of Truth wie der Renderer (format_thinking_process) und das
    TTS-Strippen (_collapsible_tags). Ein neuer Collapsible-Typ wird dort EINMAL
    eingetragen und überall mitbehandelt. Plus die GPT-OSS-Harmony-``analysis``-
    Variante (anderer Syntax).

    WICHTIG — NICHT die gerenderte ``<details>``-Form strippen: Diese Funktion
    wird teils auf bereits gerenderte Nachrichten angewandt (z.B. vision_utils). Würde sie ``<details>`` entfernen, killte sie die fertigen
    Collapsibles (Denkprozess etc.) in der Bubble. Wir strippen nur die ROHEN
    Tags vor dem Rendern.
    """
    import re

    from .config import get_xml_tag_config
    from .formatting import fix_orphan_closing_think_tag
    # Repair orphaned </think> (without <think>) before stripping
    text = fix_orphan_closing_think_tag(text)
    # GPT-OSS Harmony analysis channel: <|channel|>analysis<|message|>...<|end|>
    text = re.sub(r'<\|channel\|>analysis<\|message\|>.*?<\|end\|>', '', text, flags=re.DOTALL)
    # Alle konfigurierten Collapsible-Tags (ROH, vor dem Rendern) — NICHT details.
    for tag in get_xml_tag_config():
        text = re.sub(rf'<{tag}\b[^>]*>.*?</{tag}>', '', text, flags=re.DOTALL)
    return text.strip()


def message_text(msg: dict[str, Any]) -> str:
    """The text of one message as the model reads it: its content (text, or the text parts of a
    multimodal list; images count no text tokens), the tool calls it makes as name(arguments), and
    the reasoning a backend sends back. content None or missing is empty."""
    content = msg.get("content")
    if isinstance(content, list):
        parts = [part.get("text", "") for part in content if part.get("type") == "text"]
    else:
        parts = [content] if content else []
    parts.extend(f"{call['function']['name']}({call['function']['arguments']})" for call in msg.get("tool_calls", []))
    if msg.get("reasoning_content"):
        parts.append(msg["reasoning_content"])
    return "\n".join(parts)


def estimate_tokens(messages: list[dict[str, Any]], model_name: str | None = None) -> int:
    """
    Count tokens in messages using the local Qwen3 tokenizer (the one count for every message list:
    request messages, llm_history, tool-loop messages).

    No fallback — tokenizer errors must surface.

    Args:
        messages: List of message dicts; counted are content, tool_calls and reasoning_content (see message_text)
        model_name: Optional model name for accurate tokenization

    Returns:
        int: Exact token count
    """
    # Use local Qwen3 tokenizer - no fallback, errors must surface
    return count_tokens_with_tokenizer("\n".join(message_text(m) for m in messages))


def strip_non_llm_content(text: str) -> str:
    """
    Remove content that doesn't go to the LLM (thinking blocks, metadata).

    These are stored in history for UI/export but should not count towards
    token estimation since they are stripped before LLM calls.
    """
    if not text:
        return ""
    # <details>...</details> (Thinking blocks in UI - collapsible)
    text = re.sub(r'<details[^>]*>.*?</details>', '', text, flags=re.DOTALL)
    # <span>...</span> (Metadata spans)
    text = re.sub(r'<span[^>]*>.*?</span>', '', text, flags=re.DOTALL)
    # <think>...</think> (Raw thinking blocks)
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL)
    # The status line of each tool call (bubble.tool_note_markup)
    text = strip_tool_notes(text)
    return text.strip()


def estimate_toolkit_tokens(toolkit: Any, model_name: str | None = None) -> int:
    """Tokens the tool schemas add to the prompt.

    The chat template renders every tool definition as JSON into the system
    turn (Qwen3: "# Tools" block) — ~100 tools are ~20k tokens that the
    message list alone never shows. Counted from the same definitions the
    backend puts on the wire (toolkit.definitions).
    """
    if not toolkit or not toolkit.definitions:
        return 0
    rendered = json.dumps(toolkit.definitions, ensure_ascii=False)
    return estimate_tokens([{"content": rendered}], model_name=model_name)


def estimate_tokens_from_history(history: list[dict[str, Any]]) -> int:
    """
    Estimate token count from chat history (dict-based format).

    Strips non-LLM content (thinking blocks, metadata) before estimation
    since these don't actually go to the LLM.

    Args:
        history: List of ChatMessage dicts with "role" and "content" fields

    Returns:
        int: Estimated token count (rule of thumb: 1 token ≈ 3.5 chars for German/mixed text)
    """
    return count_tokens_with_tokenizer(
        "\n".join(strip_non_llm_content(msg.get("content", "")) for msg in history)
    )


def get_summary_target_tokens(tokens_to_compress: int) -> int:
    """
    Calculate dynamic summary size based on content being compressed.

    Summary = 25% of content being compressed (4:1 compression ratio).
    Minimum 500 tokens for meaningful summaries.

    Args:
        tokens_to_compress: Estimated tokens in content to be compressed

    Returns:
        int: Target token count for summary
    """
    target = int(tokens_to_compress * HISTORY_SUMMARY_RATIO)
    return max(HISTORY_SUMMARY_MIN_TOKENS, target)


def truncate_to_tokens(text: str, target_tokens: int) -> str:
    """
    Truncate text to approximately target token count.

    Uses char-based estimation (3.5 chars/token for German).

    Args:
        text: Text to truncate
        target_tokens: Target token count

    Returns:
        str: Truncated text (with ... indicator if truncated)
    """
    target_chars = int(target_tokens * HISTORY_CHARS_PER_TOKEN)
    if len(text) <= target_chars:
        return text
    # Find last sentence boundary before limit
    truncated = text[:target_chars]
    last_period = truncated.rfind('. ')
    if last_period > target_chars * 0.7:  # At least 70% of content
        return truncated[:last_period + 1] + " [...]"
    return truncated + " [...]"


def calculate_max_summaries(context_limit: int, avg_summary_tokens: int = 500) -> int:
    """
    Calculate how many summaries fit based on context limit.

    Rule: Summaries should use max HISTORY_SUMMARY_MAX_RATIO (20%) of context.
    This ensures small models (4K) don't get overwhelmed by summaries.

    Examples:
        4K Context:  4096 * 0.2 / 500 = 1-2 Summaries
        8K Context:  8192 * 0.2 / 500 = 3 Summaries
        32K Context: 32768 * 0.2 / 500 = 13 Summaries

    Args:
        context_limit: The model's context window size in tokens
        avg_summary_tokens: Average expected tokens per summary (default: 500)

    Returns:
        int: Maximum number of summaries allowed (at least 1)
    """
    max_summary_budget = int(context_limit * HISTORY_SUMMARY_MAX_RATIO)
    return max(1, max_summary_budget // avg_summary_tokens)


def is_summary_message(msg: dict[str, Any]) -> bool:
    """
    Check if a chat history message is a summary.

    Supports:
    - New role-based: msg["role"] == "system" with summary marker
    - Content-based: [📊 Summary #N|X Messages|Timestamp]
    - Legacy format: [📊 Compressed: N Messages] / [📊 Komprimiert: N Messages]

    Args:
        msg: ChatMessage dict with "role" and "content" fields

    Returns:
        bool: True if this is a summary entry
    """
    role = msg.get("role", "")
    content = msg.get("content", "")

    # System role is always a summary
    if role == "system":
        return True

    # Assistant with no user context and summary marker
    if role == "assistant":
        return bool(
            content.startswith(("[📊 Compressed", "[📊 Komprimiert", "[📊 Summary #"))
        )

    return False


def count_summaries(history: list[dict[str, Any]]) -> int:
    """Count the number of summary entries in chat history."""
    return sum(1 for msg in history if is_summary_message(msg))


def llm_summary_entry(summary_text: str) -> dict[str, str]:
    """A summary as llm_history entry (clean text, no UI markers)."""
    return {"role": "system", "content": f"{SUMMARY_PREFIX}\n{summary_text.strip()}"}


def _is_llm_summary(msg: dict[str, Any]) -> bool:
    return msg.get("role") == "system" and str(msg.get("content", "")).startswith(SUMMARY_PREFIX)


async def summarize_messages(
    messages: list[dict[str, Any]],
    llm_client: Any,
    model_name: str,
    context_limit: int,
    detected_language: str,
) -> AsyncIterator[dict]:
    """Summarize ``messages`` (``role`` and text ``content``) with the compression model.

    The one place that turns messages into a summary, before a message (summarize_history_if_needed)
    and inside a turn's tool loop (compress_tool_loop): prompt utility/history_summarization, summary
    size HISTORY_SUMMARY_RATIO of the compressed content (at least HISTORY_SUMMARY_MIN_TOKENS), cut beyond HISTORY_SUMMARY_TOLERANCE. The answer is streamed. ``num_ctx``
    of the request comes from the compression model's calibration, ``context_limit`` only when it has none.

    Yields debug events, last ``{"type": "summary", "text": str, "thinking": str}``; ``text`` is
    empty when the summary failed or came back too short (the caller keeps its messages then).
    """
    import datetime

    from .formatting import fix_orphan_closing_think_tag
    from .logging_utils import log_exception

    tokens_to_compress = estimate_tokens(messages)
    summary_target_tokens = get_summary_target_tokens(tokens_to_compress)
    summary_target_words = int(summary_target_tokens * 0.75)  # ~0.75 words per token for German

    log_message(f"   └─ LLM messages to compress: {len(messages)}")
    log_message(f"   └─ Tokens to compress: {format_number(tokens_to_compress)}")
    log_message(f"   └─ Summary target: {format_number(summary_target_tokens)} tok (~{format_number(summary_target_words)} words)")

    # Format conversation for summary LLM
    conversation_text = ""
    for i, msg in enumerate(messages, 1):
        role = msg.get("role", "unknown")
        content = message_text(msg)
        # Strip thinking blocks from content
        clean_content = strip_thinking_blocks(content) if content else ""
        log_message(f"   └─ Msg {i}: {role}={len(content)}→{len(clean_content)} chars")
        conversation_text += f"{role.title()}: {clean_content}\n\n"

    # Load summarization prompt with dynamic target
    summary_prompt = load_prompt(
        'utility/history_summarization',
        lang=detected_language,
        conversation=conversation_text.strip(),
        max_tokens=summary_target_tokens,
        max_words=summary_target_words
    )

    start_timestamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]

    # Get num_ctx from VRAM cache (calibrated value for compression model)
    # IMPORTANT: Always use VRAM cache value, NOT manual settings!
    # Manual num_ctx is for testing agents, not for compression.
    from .model_vram_cache import (
        get_llamacpp_calibration,
        get_ollama_calibrated_max_context,
        get_rope_factor_for_model,
    )
    # Try llama.cpp calibration first, then Ollama
    compression_num_ctx = get_llamacpp_calibration(model_name)
    if not compression_num_ctx:
        rope_factor = get_rope_factor_for_model(model_name)
        compression_num_ctx = get_ollama_calibrated_max_context(model_name, rope_factor)
    if not compression_num_ctx:
        # Not calibrated: the context the caller measured with
        compression_num_ctx = context_limit
        log_message(f"⚠️ Compression model {model_name} not calibrated, using context_limit={context_limit}")

    log_message(f"🗜️ [START {start_timestamp}] Compressing {len(messages)} messages with {model_name}...")
    log_message(f"   └─ Compression LLM: {model_name} (Context={format_number(compression_num_ctx)}, from VRAM cache)")
    yield {"type": "debug", "message": f"🗜️ Compression LLM: {model_name} (Context: {format_number(compression_num_ctx)})"}
    summary_timer = Timer()

    summary_text = ""
    thinking_content = ""
    tokens_generated = 0

    try:
        log_message("   Calling LLM (streaming)...")
        from ..backends.base import LLMMessage, LLMOptions
        from .perf_metrics import InferenceWork

        # Rolle "user", nicht "system": Der Prompt ist ein Arbeitsauftrag samt
        # Konversationstext, keine Rollendefinition. Chat-Templates (Qwen4Exp)
        # brechen ab, wenn die Nachrichtenliste keine Nutzerfrage enthaelt —
        # der Jinja-`raise_exception` kommt als HTTP 400 zurueck.
        request = [LLMMessage(role="user", content=summary_prompt)]
        options = LLMOptions(
            temperature=HISTORY_SUMMARY_TEMPERATURE,
            num_ctx=compression_num_ctx,
            enable_thinking=False
        )

        # DEBUG: Log RAW messages sent to Compression LLM (controlled by DEBUG_LOG_RAW_MESSAGES)
        log_raw_messages("Compression LLM", request)

        # Streamed, so the client's timeout counts between two chunks, not for the whole answer
        # (a summary of a large context takes minutes to decode).
        pieces: list[str] = []
        work = InferenceWork()
        async for chunk in llm_client.chat_stream(model=model_name, messages=request, options=options):
            if chunk["type"] == "content":
                pieces.append(chunk["text"])
            elif chunk["type"] == "done":
                work = InferenceWork.from_dict(chunk["metrics"]["work"])

        summary_time = summary_timer.elapsed()
        end_timestamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]

        summary_text = "".join(pieces)
        # Repair orphaned </think> tags before any processing
        if summary_text:
            summary_text = fix_orphan_closing_think_tag(summary_text)

        # Extract thinking content BEFORE stripping (for nested collapsible)
        think_match = re.search(r'<think>(.*?)</think>', summary_text, flags=re.DOTALL) if summary_text else None
        thinking_content = think_match.group(1).strip() if think_match else ""

        # Strip thinking blocks — models like GPT-OSS always reason regardless of enable_thinking
        summary_text = strip_thinking_blocks(summary_text).strip() if summary_text else ""

        tokens_generated = work.decode_tokens or int(len(summary_text) / HISTORY_CHARS_PER_TOKEN)
        tokens_per_second = work.decode_rate() or (tokens_generated / summary_time if summary_time > 0 else 0)

        log_message(f"✅ [END {end_timestamp}] Summary generated:")
        log_message(f"   └─ Chars: {len(summary_text)}, Tokens: ~{format_number(tokens_generated)}")
        log_message(f"   └─ Time: {format_number(summary_time, 2)}s, Speed: {format_number(tokens_per_second, 1)} tok/s")

        # TOLERANCE CHECK: Is summary too large?
        summary_tokens = int(len(summary_text) / HISTORY_CHARS_PER_TOKEN)
        max_allowed = int(summary_target_tokens * (1 + HISTORY_SUMMARY_TOLERANCE))

        if summary_tokens > max_allowed:
            log_message(f"⚠️ Summary too large: {format_number(summary_tokens)} > {format_number(max_allowed)} (target + 50%) → truncating")
            summary_text = truncate_to_tokens(summary_text, max_allowed)
            yield {"type": "debug", "message": f"✂️ Summary truncated: {format_number(summary_tokens)} → ~{format_number(max_allowed)} tok"}

        if tokens_to_compress > 0 and tokens_generated > 0:
            log_message(f"   └─ Compression: {format_number(tokens_to_compress)} → {format_number(tokens_generated)} tok ({format_number(tokens_to_compress/tokens_generated, 1)}:1)")

    except TimeoutError:
        log_message("⚠️ Async timeout during summary generation")
        yield {"type": "debug", "message": "⚠️ Summary generation timeout"}
        summary_text = ""
    except Exception as e:  # noqa: BLE001 — a failed summary must not end the answer
        log_exception("❌ Error during summary generation", e)
        yield {"type": "debug", "message": f"❌ Summary error: {e}"}
        summary_text = ""

    if len(summary_text.strip()) <= _MIN_SUMMARY_CHARS:
        summary_text = ""
    yield {"type": "summary", "text": summary_text, "thinking": thinking_content}


async def summarize_history_if_needed(
    history: list[dict[str, Any]],
    llm_client,
    model_name: str,
    context_limit: int,
    max_summaries: int | None = None,
    llm_history: list[dict[str, str]] | None = None,
    system_prompt_tokens: int = 0,
    detected_language: str = "de",
    toolkit_tokens: int = 0,
) -> AsyncIterator[dict]:
    """
    Compress chat history when context utilization reaches trigger threshold.

    DUAL-UPDATE (v2.13.0+):
    - chat_history (UI): Original-Messages bleiben, Summary wird NACH komprimierten Messages eingefügt
    - llm_history (LLM): Alte Messages werden durch Summary ersetzt (ready-to-use für LLM)

    NEW ALGORITHM (dynamic, percentage-based):
    1. Trigger: >= 85% context utilization (HISTORY_COMPRESSION_TRIGGER, also inside the tool loop)
    2. Target: Compress down to 30% (HISTORY_COMPRESSION_TARGET) - leaves room for ~2 roundtrips
    3. Summary size: 25% of compressed content (4:1 ratio, min 500 tokens)
    4. Tolerance: Allow up to 50% over target, then truncate

    No more fixed message count - compresses as much as needed to reach target!

    IMPORTANT (v2.14.0+): system_prompt_tokens is INCLUDED in utilization calculation!
    This prevents context overflow when system prompts are large (e.g., 2000+ tokens).

    Args:
        history: Chat history as list of ChatMessage dicts (UI - vollständig)
        llm_client: LLM Client for summarization
        model_name: Main LLM model
        context_limit: Context window limit of the model
        max_summaries: Maximum number of summaries before FIFO (default: from config)
        llm_history: LLM history as list of {"role": ..., "content": ...} dicts (LLM - komprimiert)
        system_prompt_tokens: Estimated tokens for system prompt(s) - included in utilization!
        toolkit_tokens: Tokens of the tool schemas the template renders into the
            prompt (estimate_toolkit_tokens) - included in utilization!

    Yields:
        Dict: Progress, debug messages, and history updates
        - {"type": "history_update", "chat_history": [...], "llm_history": [...]}

    Returns:
        None - Function does not modify history in-place, state update via yield
    """
    # Calculate dynamic max_summaries based on context limit
    # Small models (4K) get fewer summaries, large models (32K+) get more
    if max_summaries is None:
        max_summaries = calculate_max_summaries(context_limit)

    # Calculate thresholds from config
    trigger_threshold = int(context_limit * HISTORY_COMPRESSION_TRIGGER)
    target_threshold = int(context_limit * HISTORY_COMPRESSION_TARGET)

    # Token estimation - use llm_history if available (already cleaned, accurate)
    if llm_history:
        history_tokens = estimate_tokens(llm_history)
    else:
        history_tokens = estimate_tokens_from_history(history)

    # CRITICAL (v2.14.0+): Include system prompt tokens in total!
    # This prevents overflow when system prompts are large (2000+ tokens).
    # Total = System Prompt + History (what actually goes to the LLM)
    total_tokens = system_prompt_tokens + toolkit_tokens + history_tokens
    utilization = (total_tokens / context_limit) * 100

    # Debug: Show breakdown (System vs Tools vs History)
    if system_prompt_tokens > 0:
        parts = [f"System {format_number(system_prompt_tokens)}"]
        if toolkit_tokens:
            parts.append(f"Tools {format_number(toolkit_tokens)}")
        parts.append(f"History {format_number(history_tokens)}")
        yield {"type": "debug", "message": f"📊 Context: {' + '.join(parts)} = {format_number(total_tokens)} / {format_number(context_limit)} tok ({int(utilization)}%)"}
    else:
        yield {"type": "debug", "message": f"📊 History: {format_number(history_tokens)} / {format_number(context_limit)} tok ({int(utilization)}%)"}

    # Check trigger: Only compress when the trigger share is reached
    if total_tokens < trigger_threshold:
        return

    # Safety: Need at least 2 messages (1 to compress, 1 to keep)
    if len(history) < 2:
        yield {"type": "debug", "message": f"📊 History: {format_number(total_tokens)} / {format_number(context_limit)} tok ({int(utilization)}%) - too few messages"}
        log_message(f"⚠️ Compression aborted: Only {len(history)} message(s) in history")
        return

    log_message(f"⚠️ History compression triggered: {int(utilization)}% utilization ({format_number(total_tokens)} tok) >= {int(HISTORY_COMPRESSION_TRIGGER*100)}% threshold")
    if system_prompt_tokens > 0:
        log_message(f"   └─ Breakdown: System {format_number(system_prompt_tokens)} + History {format_number(history_tokens)}")
    log_message(f"   └─ Target: {int(HISTORY_COMPRESSION_TARGET*100)}% = {format_number(target_threshold)} tok")

    # Progress indicator
    yield {"type": "progress", "phase": "compress"}
    yield {"type": "debug", "message": f"🗜️ Compressing: {int(utilization)}% → {int(HISTORY_COMPRESSION_TARGET*100)}% target ({format_number(total_tokens)} → {format_number(target_threshold)} tok)"}

    # Count existing summaries using helper function (supports old and new formats)
    summary_count = count_summaries(history)

    # ============================================================
    # FIFO: Only apply to llm_history, NOT chat_history! (v2.14.2+)
    # ============================================================
    # - chat_history (UI): Keep ALL summaries for user to see history
    # - llm_history (LLM): Apply FIFO, only newest summary stays (context limit)
    #
    # Count summaries in llm_history for FIFO decision
    llm_summary_count = 0
    if llm_history is not None:
        llm_summary_count = sum(1 for msg in llm_history if _is_llm_summary(msg))

    # FIFO only on llm_history - remove oldest summaries until below max
    while llm_summary_count >= max_summaries and llm_history is not None:
        log_message(f"⚠️ Max {max_summaries} summaries in LLM-History (have {llm_summary_count}) → removing oldest (FIFO)")
        for j, msg in enumerate(llm_history):
            if _is_llm_summary(msg):
                llm_history.pop(j)
                llm_summary_count -= 1
                yield {"type": "debug", "message": f"🗑️ Oldest LLM-Summary removed (FIFO, max={max_summaries})"}
                # NOTE: chat_history keeps ALL summaries - no removal there!
                break
        else:
            # No summary found to remove - shouldn't happen but safety
            break

    # Log how many summaries UI keeps (informational)
    if summary_count > 0:
        log_message(f"📌 Chat-History keeps {summary_count} summaries (UI display)")

    # COMPRESSION LOGIC (v2.16.0+):
    # All compression decisions are based on llm_history only.
    # chat_history is append-only: summary bubble gets appended at the end.
    if llm_history is None:
        raise ValueError("llm_history is None - this should never happen in Dual-History mode!")

    # Split llm_history into preserved summaries and compressible messages
    llm_preserved_summaries = []
    llm_remaining = []
    for msg in llm_history:
        if _is_llm_summary(msg):
            llm_preserved_summaries.append(msg)
        else:
            llm_remaining.append(msg)

    # Whole units only: a tool round is never cut from its results (history_entries)
    llm_units = history_units(llm_remaining)
    llm_to_compress = []
    # Derselbe Massstab wie beim Ausloeser: System-Prompt und Tool-Schemata
    # sind Teil der Kontextfuellung und werden bei jedem Turn neu vorangestellt.
    # Rechnete die Schleife nur mit der History, konnte sie bei grossem
    # System-Prompt gar nicht erst anlaufen — die Kompression lief dann leer
    # und legte eine Zusammenfassung ohne Inhalt ab (07.09.2026).
    fixed_tokens = system_prompt_tokens + toolkit_tokens
    current_tokens = fixed_tokens + estimate_tokens(
        llm_preserved_summaries + llm_remaining
    )

    # Compress oldest llm messages until below target
    while current_tokens > target_threshold and len(llm_units) > 1:
        llm_to_compress.extend(llm_units.pop(0))
        llm_remaining = [msg for unit in llm_units for msg in unit]
        current_tokens = fixed_tokens + estimate_tokens(
            llm_preserved_summaries + llm_remaining
        )

    log_message("📝 Compression plan:")
    log_message(f"   └─ LLM remaining after: {len(llm_remaining)} messages, ~{format_number(current_tokens)} tok")

    summary: dict[str, Any] = {}
    async for event in summarize_messages(llm_to_compress, llm_client, model_name, context_limit, detected_language):
        if event["type"] == "summary":
            summary = event
        else:
            yield event
    summary_text, thinking_content = summary["text"], summary["thinking"]

    # Build new histories only if summary successful
    if summary_text:
        # New format: [📊 Summary #N|X Messages|Timestamp]
        # - N = sequential number (count of ALL existing summaries in entire history + 1)
        # - X Messages = how many NON-SUMMARY messages were compressed
        # - Timestamp = when compression happened
        import datetime

        # Summary number = existing summaries in chat_history + 1
        summary_number = count_summaries(history) + 1

        # Count of LLM messages compressed
        non_summary_compressed = len(llm_to_compress)

        timestamp = datetime.datetime.now().strftime("%d.%m.%Y %H:%M")

        # Build collapsible HTML for chat_history (UI display)
        # i18n labels
        from .i18n import t
        thinking_label = t("compression_thinking_label", lang=detected_language, model=model_name)
        messages_label = t("compression_messages_label", lang=detected_language)
        summary_label = t("compression_summary_label", lang=detected_language)

        inner_html = ""
        if thinking_content:
            # Collapse multiple consecutive blank lines
            from .formatting import neutralize_markdown_fences
            clean_thinking = re.sub(r'\n{3,}', '\n\n', thinking_content.strip())
            clean_thinking = neutralize_markdown_fences(clean_thinking)
            inner_html += (
                '<details style="font-size: 0.9em; margin-bottom: 0.5em;">\n'
                '<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary);">'
                f'{thinking_label}</summary>\n'
                '<div class="thinking-compact" style="max-height: 60vh; overflow-y: auto;">\n'
                f'{clean_thinking}\n'
                '</div>\n</details>\n\n'
            )
        inner_html += summary_text.strip()

        summary_header = f"\U0001f4ca {summary_label} #{summary_number} | {non_summary_compressed} {messages_label} | {timestamp}"
        summary_collapsible = (
            '<details style="font-size: 0.9em; margin-bottom: 1em;">\n'
            '<summary style="cursor: pointer; font-weight: bold; color: var(--aifred-text-secondary); '
            'position: sticky; top: 0; z-index: 1; background: inherit; padding: 2px 0;">'
            f'{summary_header}</summary>\n'
            '<div style="max-height: 60vh; overflow-y: auto; padding: 0.5em;">\n'
            f'{inner_html}\n'
            '</div>\n</details>'
        )

        summary_entry: dict[str, Any] = {
            "role": "system",
            "content": summary_collapsible,
            "agent": "",
            "mode": "summary",
            "round_num": 0,
            "metadata": {
                "summary_number": summary_number,
                "message_count": non_summary_compressed,
            },
            "timestamp": datetime.datetime.now().isoformat(),
            "has_audio": False,
            "audio_urls_json": "[]",
            "browser_speech_json": "[]",
            "tts_note": "",
        }

        # ============================================================
        # DUAL-HISTORY UPDATE (v2.16.0+)
        # ============================================================
        # chat_history (UI): Insert summary before the last user message.
        # The last user message triggered the compression, so the summary
        # (which covers messages BEFORE that request) belongs before it.
        # If the last message isn't a user message, append at end.
        if history and history[-1].get("role") == "user":
            new_chat_history = history[:-1] + [summary_entry] + [history[-1]]
        else:
            new_chat_history = history + [summary_entry]

        # llm_history (LLM): Replace compressed messages with summary
        # Structure: [existing summaries after FIFO] + [new summary] + [remaining messages]
        # NOTE: llm_to_compress messages are DELETED (replaced by summary), not kept!
        new_llm_history = None
        if llm_history is not None:
            summary_system_msg = llm_summary_entry(summary_text)

            # Use llm_remaining (already filtered and popped during compression loop)
            # llm_preserved_summaries = existing summaries after FIFO cleanup
            # llm_to_compress = messages that were compressed (will be DELETED)
            # llm_remaining = messages that stay (after compression loop)
            new_llm_history = llm_preserved_summaries + [summary_system_msg] + llm_remaining
    else:
        log_message("⚠️ Summary too short or empty - history remains unchanged")
        yield {"type": "debug", "message": "⚠️ Compression failed - history unchanged"}
        return

    # Calculate results (based on llm_history for accurate LLM token count)
    if new_llm_history is not None:
        # Use llm_history estimation (already dict format)
        new_history_tokens = estimate_tokens(new_llm_history)
    else:
        new_history_tokens = estimate_tokens_from_history(new_chat_history)

    # Include system prompt in new utilization (same as trigger calculation)
    new_total_tokens = system_prompt_tokens + new_history_tokens
    new_utilization = (new_total_tokens / context_limit) * 100
    compression_ratio = history_tokens / new_history_tokens if new_history_tokens > 0 else 0
    summaries_count = count_summaries(new_chat_history)

    log_message("✅ History successfully compressed:")
    log_message(f"   └─ Chat-History: {len(history)} → {len(new_chat_history)} entries (UI complete)")
    if new_llm_history is not None:
        log_message(f"   └─ LLM-History: {len(new_llm_history)} messages (compressed)")
    log_message(f"   └─ History Tokens: {format_number(history_tokens)} → {format_number(new_history_tokens)} ({format_number(compression_ratio, 1)}:1)")
    log_message(f"   └─ Total (incl. System): {format_number(total_tokens)} → {format_number(new_total_tokens)} tok")
    log_message(f"   └─ Utilization: {int(utilization)}% → {int(new_utilization)}%")
    log_message(f"   └─ Space freed: {format_number(history_tokens - new_history_tokens)} tok")

    # Yield update to state (DUAL-HISTORY format)
    yield {
        "type": "history_update",
        "chat_history": new_chat_history,
        "llm_history": new_llm_history  # None if not provided
    }
    # Calculate message count change: Compressed NON-summary messages → 1 new summary
    yield {"type": "debug", "message": f"📦 Compressed: {int(utilization)}% → {int(new_utilization)}% ({format_number(total_tokens)} → {format_number(new_total_tokens)} tok, {non_summary_compressed}→1 msg, {summaries_count} summaries)"}


@dataclass(frozen=True)
class LoopCompression:
    """Who summarizes inside a tool loop. The caller of the stream knows the turn (its agents, its
    language); the backend's loop does not, so the caller hands this in with the request."""

    llm_client: Any
    model: str
    language: str


def _split_tool_loop(
    messages: list[dict[str, Any]],
    rounds_start: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], list[list[dict[str, Any]]]]:
    """The tool loop's messages in their parts: the leading system message(s), the earlier
    conversation (which may hold tool rounds of earlier turns, native in the history), the current
    question, and this turn's tool rounds (an assistant message with its tool_calls, then the tool
    results that answer them, then what the user sent meanwhile). ``rounds_start`` is the index of the
    loop's first message: the one before it is the question."""
    head = 0
    while messages[head]["role"] == "system":
        head += 1
    rounds: list[list[dict[str, Any]]] = []
    for msg in messages[rounds_start:]:
        if msg["role"] == "assistant" and msg.get("tool_calls"):
            rounds.append([msg])
        else:
            rounds[-1].append(msg)
    return messages[:head], messages[head:rounds_start - 1], messages[rounds_start - 1], rounds


def _clear_old_results(
    rounds: list[list[dict[str, Any]]],
    kept_results: Mapping[str, str],
    keep_last: int,
) -> tuple[list[list[dict[str, Any]]], int]:
    """The rounds with the result of every call in the older rounds (all but the last ``keep_last``)
    replaced by what a later turn sees of it (``kept_results``: tool_call_id -> text), where that is shorter.
    The calls themselves stay. Returns the new rounds and the tokens this saved; the messages handed in stay."""
    cleared: list[list[dict[str, Any]]] = []
    saved = 0
    for index, round_messages in enumerate(rounds):
        if index >= len(rounds) - keep_last:
            cleared.append(round_messages)
            continue
        new_round: list[dict[str, Any]] = []
        for msg in round_messages:
            kept = kept_results.get(msg.get("tool_call_id", "")) if msg["role"] == "tool" else None
            if kept is not None and isinstance(msg["content"], str) and len(kept) < len(msg["content"]):
                saved += estimate_tokens([msg]) - estimate_tokens([{"content": kept}])
                msg = {**msg, "content": kept}
            new_round.append(msg)
        cleared.append(new_round)
    return cleared, saved


async def compress_tool_loop(
    messages: list[dict[str, Any]],
    rounds_start: int,
    used_tokens: int,
    num_ctx: int,
    compression: LoopCompression,
    kept_results: Mapping[str, str],
) -> AsyncIterator[dict]:
    """Make room inside a tool loop that reached HISTORY_COMPRESSION_TRIGGER, so the turn can go on.

    Two stages, like Claude Code. Stage 1 needs no model: in every tool round except the last
    TOOL_LOOP_KEPT_ROUNDS the result of each call is replaced by what a later turn sees of it
    (``kept_results``, tool_call_id -> text; only where that is shorter); the calls with their arguments
    stay. When that reaches HISTORY_COMPRESSION_TARGET, the compression ends there. Otherwise stage 2: the
    earlier conversation (everything between the system message(s) and the question) is summarized, and
    when that does not reach the target either, also the oldest finished tool rounds of this turn (already
    cleared by stage 1). Never touched: the system message(s), the question as written and the last
    TOOL_LOOP_KEPT_ROUNDS rounds; a round is never torn apart (its results answer its calls). The summary
    takes the place of what it covers, as the context message a summary of the llm_history becomes, right
    before the question: system…, summary, user, assistant(tool_calls), tool…

    ``rounds_start`` is the index of the loop's first message (the length of the messages the turn began
    with; the question is the message before it).

    ``used_tokens`` is the context the loop measured (the server's count of the last request plus
    the new results); it shrinks by what is removed and grows by the summary. The messages are this
    request's only: the session's histories stay as they are.

    Yields debug and progress events and, when it compressed, last ``{"type": "loop_compressed",
    "messages": [...], "rounds_start": int, "used_tokens": int}`` (``rounds_start`` of the new messages).
    Nothing to compress: no such event. When stage 1 cleared results but the summary of stage 2 failed,
    the event carries the cleared messages.
    """
    from .message_builder import context_message

    target = int(num_ctx * HISTORY_COMPRESSION_TARGET)
    system, earlier, question, rounds = _split_tool_loop(messages, rounds_start)
    cleared_rounds, cleared_tokens = _clear_old_results(rounds, kept_results, TOOL_LOOP_KEPT_ROUNDS)
    used_tokens -= cleared_tokens
    if cleared_tokens:
        log_message(
            f"🧹 Tool loop: old tool results cleared (no model): -{format_number(cleared_tokens)} tok, "
            f"~{format_number(used_tokens)} tok left (target {format_number(target)})"
        )
        yield {
            "type": "debug",
            "message": (
                f"🧹 Tool loop: only old tool results cleared, no summary: -{format_number(cleared_tokens)} tok "
                f"(~{format_number(used_tokens)} of {format_number(num_ctx)} tok, target {format_number(target)})"
            ),
        }
        cleared_messages = [*system, *earlier, question, *[msg for round_messages in cleared_rounds for msg in round_messages]]
        if used_tokens <= target:
            yield {
                "type": "loop_compressed",
                "messages": cleared_messages,
                "rounds_start": rounds_start,
                "used_tokens": used_tokens,
            }
            return
    rounds = cleared_rounds
    to_compress = list(earlier)
    removed = estimate_tokens(to_compress)
    taken = 0
    while used_tokens - removed > target and len(rounds) - taken > TOOL_LOOP_KEPT_ROUNDS:
        to_compress.extend(rounds[taken])
        removed += estimate_tokens(rounds[taken])
        taken += 1
    if not to_compress:
        log_message("⚠️ Tool loop compression: nothing left to compress")
        yield {"type": "debug", "message": "⚠️ Tool loop: nothing left to compress"}
        if cleared_tokens:
            yield {"type": "loop_compressed", "messages": cleared_messages, "rounds_start": rounds_start, "used_tokens": used_tokens}
        return

    log_message(
        f"⚠️ Tool loop compression triggered: ~{format_number(used_tokens)}/{format_number(num_ctx)} tok "
        f">= {int(HISTORY_COMPRESSION_TRIGGER * 100)}% threshold"
    )
    log_message(f"📝 Compression plan: {len(earlier)} earlier messages, {taken} of {len(rounds)} tool rounds")
    yield {"type": "progress", "phase": "compress"}
    yield {
        "type": "debug",
        "message": (
            f"🗜️ Tool loop compressing: {len(earlier)} earlier messages + {taken} tool rounds "
            f"(~{format_number(used_tokens)} → {int(HISTORY_COMPRESSION_TARGET * 100)}% target "
            f"{format_number(target)} tok)"
        ),
    }
    summary: dict[str, Any] = {}
    texts = [{"role": msg["role"], "content": message_text(msg)} for msg in to_compress]
    async for event in summarize_messages(texts, compression.llm_client, compression.model, num_ctx, compression.language):
        if event["type"] == "summary":
            summary = event
        else:
            yield event
    yield {"type": "progress", "phase": ""}
    if not summary["text"]:
        log_message("⚠️ Tool loop summary empty - messages unchanged")
        yield {"type": "debug", "message": "⚠️ Tool loop compression failed - messages unchanged"}
        if cleared_tokens:
            yield {"type": "loop_compressed", "messages": cleared_messages, "rounds_start": rounds_start, "used_tokens": used_tokens}
        return

    summary_message = context_message(llm_summary_entry(summary["text"])["content"], compression.language)
    compressed_tokens = used_tokens - removed + estimate_tokens([summary_message])
    kept = [msg for round_messages in rounds[taken:] for msg in round_messages]
    log_message(
        f"✅ Tool loop compressed: ~{format_number(used_tokens)} → ~{format_number(compressed_tokens)} tok, "
        f"{len(to_compress)}→1 msg"
    )
    yield {
        "type": "debug",
        "message": (
            f"📦 Tool loop compressed: ~{format_number(used_tokens)} → ~{format_number(compressed_tokens)} tok "
            f"({len(to_compress)}→1 msg, {len(rounds) - taken} tool rounds kept)"
        ),
    }
    yield {
        "type": "loop_compressed",
        "messages": [*system, summary_message, question, *kept],
        "rounds_start": len(system) + 2,
        "used_tokens": compressed_tokens,
    }


async def prepare_automatik_llm(
    backend,
    model_name: str,
    backend_type: str = "ollama",
    num_ctx: int | None = None
):
    """
    Preload Automatik-LLM to hide cold-start latency.

    For Ollama: Also sets num_ctx to avoid huge default KV-Cache allocation.
    IMPORTANT: If Automatik = Haupt-LLM, caller should pass the calibrated
    num_ctx to avoid a costly model reload when the main response starts.

    Args:
        backend: LLM Backend instance
        model_name: Model name (pure ID)
        backend_type: "ollama", "vllm", etc.
        num_ctx: Context size for Ollama preload. None = use AUTOMATIK_LLM_NUM_CTX (4K).
                 Caller should pass calibrated context if Automatik = Haupt-LLM.

    Yields:
        dict: {"type": "debug", "message": "..."} for UI console
        dict: {"type": "result", "data": (success, load_time)} as last
    """
    from .config import AUTOMATIK_LLM_NUM_CTX
    from .formatting import format_number

    preload_ctx = num_ctx or AUTOMATIK_LLM_NUM_CTX

    try:
        # Preload benefits every llama-swap-managed backend:
        # - Ollama: Set num_ctx to avoid 262K default allocation
        # - llama.cpp: Trigger llama-swap cold-start before user's first question
        # - vLLM: Eintraege booten ueber llama-swap on demand (Minuten!) —
        #   der Preload-Trigger lohnt dort erst recht
        if backend_type not in ("ollama", "llamacpp", "vllm"):
            yield {"type": "result", "data": (True, 0.0)}
            return

        if backend_type == "ollama":
            formatted_ctx = format_number(preload_ctx)
            yield {"type": "debug", "message": f"🤖 Automatik-LLM ({model_name}) is being preloaded (Context: {formatted_ctx})..."}
            log_message(f"🔄 prepare_automatik_llm: Preloading {model_name} with Context={preload_ctx}")
        else:
            # Extract model details from llama-swap config
            details = ""
            try:
                from .calibration import parse_llamaswap_config
                from .config import LLAMASWAP_CONFIG_PATH
                model_info = parse_llamaswap_config(LLAMASWAP_CONFIG_PATH).get(model_name, {})
                parts = []
                if model_info.get("current_context"):
                    parts.append(f"Context: {format_number(model_info['current_context'])}")
                if model_info.get("kv_cache_quant"):
                    parts.append(f"KV-Cache: {model_info['kv_cache_quant']}")
                if parts:
                    details = f" ({', '.join(parts)})"
            except Exception as e:  # noqa: BLE001 — details of a debug line only
                log_message(f"Automatik-LLM details unavailable: {e}")
            yield {"type": "debug", "message": f"🤖 Automatik-LLM ({model_name}) is being preloaded{details}..."}
            log_message(f"🔄 prepare_automatik_llm: Preloading {model_name}{details} (llama-swap cold-start)")

        import asyncio
        await asyncio.sleep(0)  # Flush UI update

        # Ollama: pass num_ctx to control KV-cache allocation
        # llama.cpp: num_ctx ignored (fixed in llama-swap YAML)
        success, load_time = await backend.preload_model(model_name, num_ctx=preload_ctx)

        if success:
            yield {"type": "debug", "message": f"✅ Automatik-LLM preloaded ({load_time:.1f}s)"}
        else:
            yield {"type": "debug", "message": f"⚠️ Automatik-LLM preload failed ({load_time:.1f}s)"}

        log_message(f"✅ prepare_automatik_llm: Done (success={success}, time={load_time:.1f}s)")
        yield {"type": "result", "data": (success, load_time)}

    except Exception as e:
        import traceback
        log_message(f"❌ prepare_automatik_llm EXCEPTION: {e}")
        log_message(f"   Traceback: {traceback.format_exc()}")
        raise

