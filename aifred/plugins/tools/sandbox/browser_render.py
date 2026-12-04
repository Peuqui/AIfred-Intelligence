"""Headless-browser rendering for sandbox-generated HTML (the plugin's render_html tool), with which file a URL to
render means and which folder the page may load from (the session's output folder and the documents folder of the core,
lib/chat_output.py).

Backs the generic ``render_html`` tool: loads an HTML file previously
produced by ``execute_code`` (OUTPUT_HTML_URL) in headless Chrome via
Playwright, optionally performs interactions (clicks, fills, mouse drags),
reads values out of the running page (evaluate), captures console messages
(incl. uncaught JS errors) and screenshots.
This closes the build→verify loop for HTML/JS output that the Python
sandbox itself cannot execute (no browser inside bubblewrap).

Playwright drives the SYSTEM Chrome (``channel``-launch) — no bundled
browser downloads involved.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ....lib.logging_utils import log_message
from ....lib.vendor_files import vendor_file
from .config import BROWSER_CONSOLE_IGNORE_PATTERNS


@dataclass
class RenderResult:
    console_messages: list[str] = field(default_factory=list)
    action_errors: list[str] = field(default_factory=list)
    evaluations: list[str] = field(default_factory=list)   # "action N: <JSON value>", in the order run
    screenshot_urls: list[str] = field(default_factory=list)
    error: str = ""
    timed_out: bool = False


_IGNORED_CONSOLE = tuple(re.compile(pattern) for pattern in BROWSER_CONSOLE_IGNORE_PATTERNS)


def console_message_ignored(text: str) -> bool:
    """Is this console message one the model does not get to see (``BROWSER_CONSOLE_IGNORE_PATTERNS``)?"""
    return any(pattern.search(text) for pattern in _IGNORED_CONSOLE)


def resolve_sandbox_html_path(html_url: str, session_id: str) -> Path | None:
    """Map a render_html URL to its file on disk.

    Two accepted sources (path-traversal guarded each):
      - OUTPUT_HTML_URL: /_upload/chat_output/<THIS session>/<hash>.html —
        other sessions' outputs stay unreachable (session isolation).
      - Documents: /_upload/documents/<path>.html (or bare documents/<path>.html)
        — the shared documents folder; deliverables saved there can be rendered
        and verified DIRECTLY, without copying them into the sandbox first.
        No session check: documents/ is readable by every agent anyway.

    Accepts URLs with or without the scheme+host prefix.
    """
    from ....lib.chat_output import (
        CHAT_OUTPUT_NAME_RE,
        _safe_session_subdir,
        documents_html_path,
        session_output_url,
    )

    documents_file = documents_html_path(html_url)
    if documents_file is not None:
        return documents_file

    # Strip scheme+host if present, keep the path part
    path_part = html_url.split("://", 1)[-1]
    if "/" in path_part and "://" in html_url:
        path_part = "/" + path_part.split("/", 1)[1]

    # The session's output folder (core: lib/chat_output.py)
    session_dir = _safe_session_subdir(session_id)
    if session_dir is None:
        return None

    prefix = session_output_url(session_id)
    if not path_part.startswith(prefix):
        return None
    filename = path_part[len(prefix):]
    if not filename.endswith(".html") or not CHAT_OUTPUT_NAME_RE.match(filename):
        return None

    candidate = session_dir / filename
    return candidate if candidate.is_file() else None


def page_area(html_path: Path, session_id: str) -> Path:
    """The folder a rendered page may load files from: the documents folder for a document, the session's
    output folder for a page the sandbox made."""
    from ....lib.chat_output import session_output_dir
    from ....lib.config import DOCUMENTS_DIR

    documents = Path(DOCUMENTS_DIR).resolve()
    return documents if html_path.resolve().is_relative_to(documents) else session_output_dir(session_id).resolve()


def area_file(url_path: str, area: Path) -> Path | None:
    """The file a file: URL names when it lies in ``area`` (symlinks and ``..`` resolved), None for anything else."""
    from urllib.request import url2pathname

    file = Path(url2pathname(url_path)).resolve()
    return file if file.is_relative_to(area) and file.is_file() else None


async def _apply_action(page: Any, action: dict, index: int, result: RenderResult,
                        take_screenshot) -> None:
    """Execute one interaction step; failures are reported, not swallowed."""
    try:
        if "click" in action:
            # force skips Playwright's actionability wait: on animation-heavy pages the headless browser
            # renders too few frames for its "stable" check to ever pass.
            await page.click(str(action["click"]), force=bool(action.get("force", False)))
        elif "fill" in action:
            spec = action["fill"]
            await page.fill(str(spec["selector"]), str(spec["text"]))
        elif "press" in action:
            await page.keyboard.press(str(action["press"]))
        elif "mouse_drag" in action:
            spec = action["mouse_drag"]
            x1, y1 = spec["from"]
            x2, y2 = spec["to"]
            await page.mouse.move(float(x1), float(y1))
            await page.mouse.down()
            await page.mouse.move(float(x2), float(y2), steps=10)
            await page.mouse.up()
        elif "wait_ms" in action:
            await page.wait_for_timeout(min(int(action["wait_ms"]), 30_000))
        elif "screenshot" in action:
            await take_screenshot()
        elif "evaluate" in action:
            # The page is the model's own (or the user's document it is checking): reading its state adds no reach.
            value = await page.evaluate(str(action["evaluate"]))
            result.evaluations.append(f"action {index + 1}: {json.dumps(value, ensure_ascii=False)}")
        else:
            result.action_errors.append(f"action {index + 1}: unknown action {action!r}")
    except Exception as exc:  # noqa: BLE001 — report per-action failure to the model
        hint = (
            " — on animation-heavy pages a click can time out because the page renders too few frames for"
            " Playwright's stability check: retry with {\"click\": \"<css>\", \"force\": true} and check with an"
            " evaluate action whether the page state changed"
            if "click" in action and not action.get("force") else ""
        )
        result.action_errors.append(f"action {index + 1} {action!r} failed: {exc}{hint}")


def _publish_screenshots(shots: list[Path], output_dir: Path) -> list[str]:
    """Moves the screenshots that hold something into ``output_dir`` under the sandbox naming scheme (stable URLs);
    the file names, in order."""
    from ....lib.chat_output import SCREENSHOT_STEM, output_filename

    filenames: list[str] = []
    for shot in shots:
        if shot.is_file() and shot.stat().st_size > 0:
            filename = output_filename(SCREENSHOT_STEM, shot.read_bytes(), ".png")
            shutil.move(str(shot), output_dir / filename)
            filenames.append(filename)
    return filenames


async def render_html_in_browser(
    html_url: str,
    session_id: str,
    wait_ms: int | None = None,
    actions: list[dict] | None = None,
) -> RenderResult:
    """Render a sandbox HTML file in headless Chrome via Playwright.

    Loads the page, waits ``wait_ms`` (animations run in real time), applies
    the optional ``actions`` sequence (click/fill/press/mouse_drag/wait_ms/
    screenshot/evaluate), and always takes a final screenshot. Console messages and
    uncaught page errors are collected throughout.
    """
    from ....lib.chat_output import chat_output_url, session_output_dir
    from .config import (
        BROWSER_RENDER_ACTION_TIMEOUT_MS,
        BROWSER_RENDER_CHANNEL,
        BROWSER_RENDER_DEFAULT_WAIT_MS,
        BROWSER_RENDER_TIMEOUT_SECONDS,
        BROWSER_RENDER_WINDOW_SIZE,
    )

    html_path = resolve_sandbox_html_path(html_url, session_id)
    if html_path is None and not html_url.split("?", 1)[0].split("#", 1)[0].lower().endswith((".html", ".htm")):
        return RenderResult(
            error=(
                "Invalid html_url: render_html renders HTML pages only. To look at an image, get its image_url "
                "with read_file and pass that to describe_image."
            )
        )
    if html_path is None:
        return RenderResult(
            error=(
                "Invalid html_url: must be an OUTPUT_HTML_URL from a previous "
                "execute_code call in this session, or an existing document "
                "(/_upload/documents/<path>.html)."
            )
        )

    area = page_area(html_path, session_id)
    width, height = (int(v) for v in BROWSER_RENDER_WINDOW_SIZE.split(","))
    settle_ms = wait_ms if wait_ms and wait_ms > 0 else BROWSER_RENDER_DEFAULT_WAIT_MS
    result = RenderResult()
    output_dir = session_output_dir(session_id)
    tmp_shots: list[Path] = []

    async def _run() -> None:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(channel=BROWSER_RENDER_CHANNEL, headless=True)
            try:
                page = await browser.new_page(viewport={"width": width, "height": height})
                page.set_default_timeout(BROWSER_RENDER_ACTION_TIMEOUT_MS)
                page.on("console", lambda m: None if console_message_ignored(m.text) else result.console_messages.append(f"{m.type}: {m.text}"))
                page.on("pageerror", lambda e: result.console_messages.append(f"pageerror: {e}"))

                async def take_screenshot() -> None:
                    shot = output_dir / f"__render_{uuid.uuid4().hex[:8]}.png"
                    await page.screenshot(path=str(shot))
                    tmp_shots.append(shot)

                # SECURITY: the render browser reaches nothing but the page's own area.
                # render_html verifies the model's OWN, self-contained/local HTML
                # — it must never become an egress channel (see the
                # sandbox-escape study), nor a reader: page script (an evaluate
                # action) could navigate to any file: URL or a local service and
                # hand back what it shows (.env, the session secret, GPU-Orc …).
                # Allow data:/blob:, the vendor libraries and file: URLs inside
                # page_area; abort everything else (fail-closed).
                #
                # Generated HTML references the mirrored JS libs root-relative
                # (VENDOR_URL) so the same artifact works in the user's browser
                # regardless of host (an absolute localhost URL broke every
                # artifact opened from another machine). Under the file:// base
                # those resolve to file:///vendor/... — fulfilled here directly
                # from VENDOR_DIR (basename only, no traversal).
                from urllib.parse import urlparse as _urlparse

                from ....lib.config import VENDOR_URL

                _vendor_types = {".js": "text/javascript", ".css": "text/css"}

                async def _block_external(route: Any) -> None:
                    parsed = _urlparse(route.request.url)
                    if parsed.path.startswith(f"{VENDOR_URL}/"):
                        lib = vendor_file(parsed.path)
                        if lib is not None:
                            # A module script is fetched with CORS: the page (file:) is another origin.
                            await route.fulfill(
                                body=await asyncio.to_thread(lib.read_bytes),
                                content_type=_vendor_types.get(lib.suffix, "application/octet-stream"),
                                headers={"access-control-allow-origin": "*"},
                            )
                        else:
                            await route.abort()
                        return
                    if parsed.scheme in ("data", "blob"):
                        await route.continue_()
                        return
                    # A file: page may not fetch() a file: URL (CORS), so a file of the area is fulfilled with the
                    # header the real server's /_page/ sends: the page finds its neighbours here as there.
                    neighbour = await asyncio.to_thread(area_file, parsed.path, area) if parsed.scheme == "file" else None
                    if neighbour is None:
                        await route.abort()
                    else:
                        await route.fulfill(
                            body=await asyncio.to_thread(neighbour.read_bytes),
                            content_type=mimetypes.guess_type(neighbour.name)[0] or "application/octet-stream",
                            headers={"access-control-allow-origin": "*"},
                        )

                await page.route("**/*", _block_external)

                await page.goto(f"file://{html_path}")
                await page.wait_for_timeout(settle_ms)

                for i, action in enumerate(actions or []):
                    if not isinstance(action, dict):
                        result.action_errors.append(f"action {i + 1}: not an object: {action!r}")
                        continue
                    await _apply_action(page, action, i, result, take_screenshot)

                await take_screenshot()
            finally:
                await browser.close()

    log_message(
        f"render_html: rendering {html_path.name} "
        f"(wait {settle_ms} ms, {len(actions or [])} action(s))"
    )
    try:
        await asyncio.wait_for(_run(), timeout=BROWSER_RENDER_TIMEOUT_SECONDS)
    except TimeoutError:
        result.timed_out = True
        result.error = "Browser render timed out"
    except Exception as exc:  # noqa: BLE001 — surface launch/render failure to the model
        result.error = f"Browser render failed: {exc}"

    # Publish screenshots under the sandbox naming scheme (stable URLs)
    # (in a thread: a screenshot is read, hashed and moved)
    for filename in await asyncio.to_thread(_publish_screenshots, tmp_shots, output_dir):
        url = chat_output_url(session_id, filename)
        if url not in result.screenshot_urls:
            result.screenshot_urls.append(url)
    if not result.screenshot_urls and not result.error:
        result.error = "Browser produced no screenshot"
    return result
