"""A session's output folder (data/chat_output/<session>/): the names and URLs of its files, the line markers a
tool writes into its result for the files it made, the description of its screenshots for a model without eyes, and
which file a URL of it or of the documents folder means. The core's part; the tools that write into it (running code,
rendering pages) belong to whoever brings them (Paket 6a and 6b, 01.12.2026)."""

import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path

from .logging_utils import log_exception, log_message
from .session_storage import SESSION_ID_RE
from .upload_files import CHAT_OUTPUT_URL


def _safe_session_subdir(session_id: str) -> Path | None:
    """Return the per-session CHAT_OUTPUT_DIR subpath if the id is safe.

    Returns None when ``session_id`` is not a 32-hex string or, after
    resolve(), would escape CHAT_OUTPUT_DIR. The id format matches
    ``session_storage._sanitize_session_id`` so cookie-supplied values
    that fail elsewhere also fail here.
    """
    from .config import CHAT_OUTPUT_DIR
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        return None
    root = CHAT_OUTPUT_DIR.resolve()
    candidate = (CHAT_OUTPUT_DIR / session_id).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def session_output_dir(session_id: str) -> Path:
    """Get or create the session's output directory."""
    session_dir = _safe_session_subdir(session_id)
    if session_dir is None:
        raise ValueError(f"Unsafe session_id for the chat output: {session_id!r}")
    session_dir.mkdir(parents=True, exist_ok=True)
    return session_dir


# Output files are named "<name>-<hash>.<ext>": the name keeps them
# readable (the model's own file name, "plot" for plots, "shot" for
# screenshots), the hash (start of the content's SHA-256) keeps different
# contents under a common name such as "index" apart. A corrected file gets a
# new hash, so an earlier answer keeps showing the version it was about. The
# hash also identifies the content: the same page saved under two names is one
# page in the bubble. 6 hex digits are plenty within one session's directory.
OUTPUT_HASH_LEN = 6
CHAT_OUTPUT_NAME_RE = re.compile(
    rf"^[A-Za-z0-9][A-Za-z0-9_-]*-([0-9a-f]{{{OUTPUT_HASH_LEN}}})\.(?:html|png)$"
)


def content_hash(data: bytes) -> str:
    """The hash part of an output file name."""
    import hashlib
    return hashlib.sha256(data).hexdigest()[:OUTPUT_HASH_LEN]


def output_filename(stem: str, data: bytes, suffix: str) -> str:
    """``<stem>-<content hash><suffix>``; the stem is reduced to letters,
    digits, ``_`` and ``-``."""
    clean = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-_")[:40] or "page"
    return f"{clean}-{content_hash(data)}{suffix}"


def chat_output_hash(url: str) -> str | None:
    """The content hash in an output URL's file name, or None when the
    URL is no output file."""
    match = CHAT_OUTPUT_NAME_RE.match(url.rsplit("/", 1)[-1])
    return match.group(1) if match and f"{CHAT_OUTPUT_URL}/" in url else None


def chat_output_path(url: str) -> Path | None:
    """The file behind an output URL
    (``/_upload/chat_output/<session>/<name>``, with or without scheme and host), or None when
    the URL is not one, the session id is unsafe or the file is gone."""
    marker = f"{CHAT_OUTPUT_URL}/"
    if marker not in url:
        return None
    session_id, _, filename = url.split(marker, 1)[1].partition("/")
    session_dir = _safe_session_subdir(session_id)
    if session_dir is None or not CHAT_OUTPUT_NAME_RE.match(filename):
        return None
    candidate = session_dir / filename
    return candidate if candidate.is_file() else None


def documents_html_path(url: str) -> Path | None:
    """The HTML file behind a documents URL (``/_upload/documents/<path>.html``
    or bare ``documents/<path>.html``, with or without scheme and host), or
    None when the URL is none, escapes the documents root or the file is gone.
    The documents folder is shared by all agents and sessions."""
    from urllib.parse import unquote

    from .config import DOCUMENTS_DIR

    path_part = url.split("://", 1)[-1]
    if "://" in url and "/" in path_part:
        path_part = "/" + path_part.split("/", 1)[1]
    if path_part.startswith("documents/"):
        path_part = f"/_upload/{path_part}"
    prefix = "/_upload/documents/"
    if not path_part.startswith(prefix):
        return None
    rel = unquote(path_part[len(prefix):])
    if not rel.lower().endswith((".html", ".htm")):
        return None
    docs_root = Path(DOCUMENTS_DIR).resolve()
    candidate = (docs_root / rel).resolve()
    # resolve() follows symlinks, so a link escaping documents/ fails here
    if not candidate.is_relative_to(docs_root):
        return None
    return candidate if candidate.is_file() else None


def shown_page_url(url: str) -> str | None:
    """The address of a page a tool shows, as the bubble embeds it (``/_upload/…`` from the root, one form per page),
    when the page is a file of the chat output or an HTML file of the documents; None otherwise (or when it is gone)."""
    from urllib.parse import quote

    from .config import DOCUMENTS_DIR
    from .upload_files import DOCUMENTS_URL

    if chat_output_path(url) is not None:
        return f"{CHAT_OUTPUT_URL}/{url.split(CHAT_OUTPUT_URL + '/', 1)[1]}"
    page = documents_html_path(url)
    if page is None:
        return None
    return f"{DOCUMENTS_URL}/{quote(page.relative_to(Path(DOCUMENTS_DIR).resolve()).as_posix())}"


def session_output_url(session_id: str) -> str:
    """The URL of the session's output folder, with its closing slash: every file's URL in it starts with this."""
    return f"{CHAT_OUTPUT_URL}/{session_id}/"


def chat_output_url(session_id: str, filename: str) -> str:
    """The URL of an output file: its path from the root (the page and its folders share one origin)."""
    return f"{session_output_url(session_id)}{filename}"


# Browser screenshots are a by-product of rendering a page — proof that it
# loaded, worthless once the chat is gone. Plots and HTML are the model's
# actual deliverables and outlive their session. This prefix is the only
# thing that tells the two apart on disk, so it is the SSOT for both the
# tool that writes them and the deletion path below.
SCREENSHOT_STEM = "shot"
SCREENSHOT_PREFIX = f"{SCREENSHOT_STEM}-"
# The source a described image carries in its Frame: this, then its file name.
SCREENSHOT_SOURCE = "screenshot/"

# Line markers a tool emits in its result text for the files it made, so downstream
# consumers (llm_pipeline UI-embed, screenshot description below) can find
# the produced artifacts. SSOT — every tool that writes them and every parser use these.
OUTPUT_HTML_URL_MARKER = "OUTPUT_HTML_URL: "
OUTPUT_IMAGE_URL_MARKER = "OUTPUT_IMAGE_URL: "
# Transport line from a rendering tool to describe_screenshots: carries
# the caller's verification question for the screenshot description. Parsed
# and stripped there — never reaches the main model.
VISION_FOCUS_MARKER = "VISION_FOCUS: "


async def describe_screenshots(
    result_text: str, session_id: str, main_model: str
) -> AsyncIterator[dict[str, str]]:
    """Append a VLM text description for the images a tool made to its result.

    A text-only model cannot see the screenshots/plots that a rendering or
    code-running tool produces — the tool result only carries their URLs for the
    UI embed. This feeds the model a text description instead. Describer
    choice: rule A (``vision_routing.image_describer``) —
    the describer list first, then the running model when it can see, then
    the vision LLM. None available →
    an explicit note in the tool result so the model tells the user that
    visual verification is not possible right now.

    All screenshots of one call go to the VLM as ONE ``analyze_sequence``
    request (chronological order) — so a vision_focus question may compare
    shots ("does the ship pitch up between shot 1 and 2?") instead of each
    image being described blind to the others.

    Async generator (local yield idiom): emits ``{"type": "debug",
    "message": ...}`` events live as they happen — the caller mirrors them
    into the debug bus — and finally exactly one ``{"type": "result",
    "text": ...}`` with the amended tool result. Debug messages are English
    (dev-facing); model-facing text comes from prompt files in the active
    conversation language.
    """
    from datetime import datetime

    from .prompt_loader import load_prompt
    from .security import UNTRUSTED_DATA_END, wrap_untrusted_data
    from .vision_utils import url_to_file_path

    # Extract the caller's verification question (transport line of the
    # rendering tool) and strip it — it steers the describer prompt, the main
    # model gets the answer, not the marker.
    focus = ""
    if VISION_FOCUS_MARKER in result_text:
        kept_lines: list[str] = []
        for line in result_text.split("\n"):
            if line.startswith(VISION_FOCUS_MARKER):
                focus = line[len(VISION_FOCUS_MARKER):].strip()
            else:
                kept_lines.append(line)
        result_text = "\n".join(kept_lines)

    urls = [
        line[len(OUTPUT_IMAGE_URL_MARKER):].strip()
        for line in result_text.split("\n")
        if line.startswith(OUTPUT_IMAGE_URL_MARKER)
    ]
    if not urls:
        yield {"type": "result", "text": result_text}
        return

    # Wer beschreibt: Regel A (SSOT vision_routing.image_describer) —
    # die Beschreiber-Liste, dann das laufende Modell, wenn es sieht, dann das Vision-LLM.
    from .vision_routing import (
        Describer,
        NoVisionModelError,
        describe_with_second_attempt,
        eviction_notice,
        image_describer,
    )
    try:
        chosen = await asyncio.to_thread(image_describer, main_model)
    except NoVisionModelError as e:
        yield {"type": "debug", "message": (
            f"⚠️ Screenshot description unavailable: {e}"
        )}
        note = load_prompt("vision/screenshot_unavailable")
        yield {"type": "result", "text": f"{result_text}\n\n{note}"}
        return
    describer = chosen.model
    if chosen.evicts_chat_model:
        yield {"type": "debug", "message": eviction_notice(describer)}
    yield {"type": "debug", "message": (
        f"🖼️ Describing {len(urls)} output image(s) via {describer}"
    )}

    from .frame import Frame
    frames: list[Frame] = []
    for url in urls:
        path = url_to_file_path(url, session_id)
        if path is None or not path.exists():
            yield {"type": "debug",
                   "message": f"⚠️ Output image path resolution failed: {url}"}
            continue
        frames.append(Frame(
            source_id=f"{SCREENSHOT_SOURCE}{path.name}",
            timestamp=datetime.now(),
            image_bytes=path.read_bytes(),
            format=path.suffix.lstrip(".").lower() or "png",
        ))
    if not frames:
        yield {"type": "result", "text": result_text}
        return

    filenames = [f.source_id.removeprefix(SCREENSHOT_SOURCE) for f in frames]
    if len(frames) == 1:
        vlm_prompt = load_prompt("vision/screenshot")
    else:
        vlm_prompt = load_prompt(
            "vision/screenshot_sequence",
            count=len(frames),
            filenames="\n".join(
                f"Screenshot {i + 1}: {name}"
                for i, name in enumerate(filenames)
            ),
        )
    if focus:
        focus_prompt = load_prompt("vision/screenshot_focus", question=focus)
        vlm_prompt = f"{vlm_prompt}\n\n{focus_prompt}"
        yield {"type": "debug", "message": f"🎯 Vision focus question: {focus[:100]}"}

    # Failures surface loudly in BOTH channels (tool result + debug) —
    # agreed error path, no silent skip. Raising instead would kill the
    # whole chat stream over a missing description.
    try:
        from .vision_analyzer import analyze_sequence
        # max_pixels=0: no downscale — rendered UI text/layout detail
        # matters and the render viewport bounds the size anyway.
        def choose_again() -> Describer:
            again = image_describer(main_model)
            if again.evicts_chat_model:
                log_message(eviction_notice(again.model))
            return again

        analysis = await describe_with_second_attempt(
            chosen, choose_again,
            lambda d: analyze_sequence(frames, vlm_prompt, while_held="wait", model=d.model, max_pixels=0),
        )
        if len(frames) == 1:
            described = load_prompt(
                "vision/screenshot_result",
                filename=filenames[0],
                description=analysis.text.strip(),
            )
        else:
            described = load_prompt(
                "vision/screenshot_sequence_result",
                filenames=", ".join(filenames),
                description=analysis.text.strip(),
            )
        yield {"type": "debug", "message": (
            f"🖼️ Output image(s) described: {', '.join(filenames)} "
            f"({len(analysis.text)} chars, {analysis.duration_ms:.0f} ms)"
        )}
        # Text read off a foreign document (a scan in a mail) stays marked as foreign
        if UNTRUSTED_DATA_END in result_text:
            described = wrap_untrusted_data(described, "image")
        yield {"type": "result", "text": f"{result_text}\n\n{described}"}
    except Exception as e:  # noqa: BLE001 — a failed description must not end the chat stream; the model gets the error note, logged
        log_exception(f"Output image description failed for {', '.join(filenames)}", e)
        error_note = load_prompt(
            "vision/screenshot_error",
            filename=", ".join(filenames),
            error=str(e),
        )
        yield {"type": "debug", "message": (
            f"⚠️ Output image description failed for "
            f"{', '.join(filenames)}: {e}"
        )}
        yield {"type": "result", "text": f"{result_text}\n\n{error_note}"}


def cleanup_session_screenshots(session_id: str) -> int:
    """Delete a session's browser screenshots, keep its deliverables.

    Used when a session is deleted: plots and generated HTML stay (the user
    curates those in the storage tab), the browser screenshots go. The
    session directory is removed once it holds nothing else.

    Returns count of deleted files.
    """
    session_dir = _safe_session_subdir(session_id)
    if session_dir is None or not session_dir.exists():
        return 0
    count = 0
    for shot in session_dir.glob(f"{SCREENSHOT_PREFIX}*.png"):
        shot.unlink()
        count += 1
    if not any(session_dir.iterdir()):
        session_dir.rmdir()
    return count
