"""The Vue app shell: built frontend, colours and UI texts under /api/app/.

The shell loads before the login (the login form is part of it), so the cookie middleware
lets /app/ through; it holds no user data. Everything the app does afterwards goes through
the cookie-protected endpoints.
"""

from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.staticfiles import StaticFiles

from ...theme import COLORS, css_variables
from ..i18n import TranslationManager
from ..user_error import Missing
from .app import api_app

FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
# Written by the build (frontend/vite.config.ts); its content goes with every answer, so an open page notices a newer
# build and loads it (frontend/src/api/client.ts reads the header).
BUILD_ID_FILE = FRONTEND_DIST / "build-id.txt"
BUILD_ID_HEADER = "X-Build-Id"
APP_NAME = "AIfred Intelligence"
APP_SHORT_NAME = "AIfred"


@api_app.middleware("http")
async def _send_build_id(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response = await call_next(request)
    # Read every time: a build replaces the file while the server runs. Before the first build there is none to name.
    if BUILD_ID_FILE.is_file():
        response.headers[BUILD_ID_HEADER] = BUILD_ID_FILE.read_text(encoding="utf-8")
    return response


@api_app.get("/app/theme.css", include_in_schema=False)
async def app_theme() -> Response:
    """The colours of theme.py, the text sizes, the heights of the collapsibles in answers and of the chat history
    (config.py) as CSS variables."""
    from ..config import (
        UI_CHAT_HEIGHT_DESKTOP,
        UI_CHAT_HEIGHT_MOBILE,
        UI_FONT_SIZE,
        UI_FONT_SIZE_SMALL,
        UI_PAGE_MAX_WIDTH,
        UI_PAGE_MAX_WIDTH_WITH_SESSIONS,
        UI_PINNED_QUESTION_LINES,
        UI_REQUEST_PREVIEW_LINES,
        UI_SANDBOX_MAX_HEIGHT,
        UI_SESSIONS_COLUMN_WIDTH,
        UI_THINKING_MAX_HEIGHT_DESKTOP,
        UI_THINKING_MAX_HEIGHT_MOBILE,
    )

    heights = (
        f":root {{\n    --thinking-max-height-desktop: {UI_THINKING_MAX_HEIGHT_DESKTOP};\n"
        f"    --thinking-max-height-mobile: {UI_THINKING_MAX_HEIGHT_MOBILE};\n"
        f"    --sandbox-max-height: {UI_SANDBOX_MAX_HEIGHT};\n"
        f"    --pinned-question-lines: {UI_PINNED_QUESTION_LINES};\n"
        f"    --request-preview-lines: {UI_REQUEST_PREVIEW_LINES};\n"
        f"    --chat-height-desktop: {UI_CHAT_HEIGHT_DESKTOP};\n    --chat-height-mobile: {UI_CHAT_HEIGHT_MOBILE};\n"
        f"    --page-max-width: {UI_PAGE_MAX_WIDTH};\n    --page-max-width-with-sessions: {UI_PAGE_MAX_WIDTH_WITH_SESSIONS};\n"
        f"    --sessions-column-width: {UI_SESSIONS_COLUMN_WIDTH};\n"
        f"    --text-base: {UI_FONT_SIZE};\n    --text-small: {UI_FONT_SIZE_SMALL};\n}}"
    )
    return Response(f"{css_variables()}\n{heights}", media_type="text/css")


@api_app.get("/app/manifest.webmanifest", include_in_schema=False)
async def app_manifest() -> JSONResponse:
    """What makes the shell installable as an app (home screen icon, own window), without a service worker. The
    colours come from theme.py; the icons are the hat (frontend/public). Paths are relative to this file."""
    return JSONResponse(
        {
            "name": APP_NAME,
            "short_name": APP_SHORT_NAME,
            "start_url": "./",
            "scope": "./",
            "display": "standalone",
            "background_color": COLORS["page_bg"],
            "theme_color": COLORS["page_bg"],
            "icons": [
                {"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "icon-512.png", "sizes": "512x512", "type": "image/png"},
            ],
        },
        media_type="application/manifest+json",
    )


@api_app.get("/app/ui-settings", tags=["App"])
async def app_ui_settings() -> dict[str, str]:
    """What the shell needs before the login: the UI language of the settings."""
    from ..settings import get_default_settings, load_settings

    return {"ui_language": (load_settings() or get_default_settings())["ui_language"]}


@api_app.get("/app/i18n/{lang}", tags=["App"])
async def app_texts(lang: str) -> JSONResponse:
    """The UI texts in ``lang``: the core's and every tool plugin's own as ``<plugin>.<key>`` (its frontend parts use
    them, frontend/src/lib/pluginFrontends.ts). A plugin text under a key the core has too is an error, never one text
    silently hiding the other."""
    from ..plugin_registry import plugin_ui_texts

    texts = TranslationManager._translations.get(lang)
    if texts is None:
        raise Missing("no_ui_texts", language=lang)
    plugin_texts = plugin_ui_texts(lang)
    clashing = sorted(texts.keys() & plugin_texts.keys())
    if clashing:
        raise RuntimeError(f"plugin texts under keys of the core's: {', '.join(clashing)}")
    return JSONResponse({**texts, **plugin_texts})


def mount_app_shell(app: FastAPI) -> None:
    """Mount the built frontend under /app. Called by ``build_api`` after every route, the plugins' too, so they win
    over the mount. check_dir=False: before the first `npm run build` the folder does not exist and /app/ answers 404."""
    app.mount("/app", StaticFiles(directory=FRONTEND_DIST, html=True, check_dir=False), name="app_shell")
