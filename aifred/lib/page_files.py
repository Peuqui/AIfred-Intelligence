"""``/_page/<token>/<area>/<path>``: the files next to a page an agent wrote, readable by the page itself.

A page under ``/_upload/`` is served with ``PAGE_CSP`` (``sandbox allow-scripts``): an opaque origin, so its own requests
carry no login cookie and the folders refuse them. The isolation stays (a page must not use AIfred's API with the cookie,
18.11.2026). Instead, opening a page with a valid cookie redirects to this path: the token in its URL says WHO may read
WHAT (user, area, the page's folder, expiry), so ``fetch("glb/part.glb")`` or ``GLTFLoader.load`` finds the files next to
the page without any cookie. The token allows reading files of that folder and below, nothing else, and no writing.

The areas are the upload folders that name one (``UploadFolder.page_area``).
"""

from __future__ import annotations

import base64
import json
import mimetypes
import posixpath
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from starlette.responses import FileResponse, PlainTextResponse, RedirectResponse
from starlette.types import Receive, Scope, Send

from .auth import sign_scoped, verify_scoped
from .config import PAGE_CSP

PAGE_URL = "/_page"
PAGE_SUFFIXES = (".html", ".htm")
_TOKEN_PURPOSE = "page-files"


def page_areas() -> dict[str, Path]:
    """The areas a page may read next to itself: name → folder on disk (resolved)."""
    from .upload_files import UPLOAD_FOLDERS

    return {entry.page_area: entry.directory.resolve() for entry in UPLOAD_FOLDERS if entry.page_area}


def area_of(file: Path) -> tuple[str, Path] | None:
    """The area (name, folder) a file lies in, None for a file in none."""
    resolved = file.resolve()
    return next(((name, root) for name, root in page_areas().items() if resolved.is_relative_to(root)), None)


def _folder_inside(root: Path, folder: str) -> Path | None:
    """``root/folder`` resolved, None when it leads out of ``root`` (``..``, a symlink)."""
    target = (root / folder).resolve()
    return target if target.is_relative_to(root) else None


def make_token(username: str, area: str, folder: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps([username, area, folder]).encode()).decode().rstrip("=")
    return sign_scoped(_TOKEN_PURPOSE, payload)


def _read_token(token: str) -> tuple[str, str, str] | None:
    """(user, area, folder) of a valid token, None for a forged, expired or foreign one."""
    payload = verify_scoped(_TOKEN_PURPOSE, token)
    if payload is None:
        return None
    # The MAC is valid, so the payload is what make_token wrote.
    username, area, folder = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return username, area, folder


def redirect_location(username: str, area: str, rel: str, request_raw_path: bytes) -> str | None:
    """Where a page at ``rel`` of ``area`` opens instead: a URL relative to the request (it holds behind any proxy
    prefix), None when ``rel`` leads out of the area."""
    normal = posixpath.normpath(rel)
    if normal.startswith(("..", "/")):
        return None
    token = make_token(username, area, posixpath.dirname(normal))
    up = "../" * (request_raw_path.count(b"/") - 1)
    return f"{up}{PAGE_URL.lstrip('/')}/{token}/{area}/{quote(normal)}"


class PageOpener(NamedTuple):
    """Who opens a page, and the raw path of the request that opens it (the redirect is relative to it)."""

    username: str
    raw_path: bytes


def page_redirect(opener: PageOpener, file: Path) -> RedirectResponse | None:
    """A page of an area opens at its ``/_page/`` address, wherever it is asked for (a link to ``/_upload/…``, the
    file viewer's preview); None for a file that is no page or lies in no area (it is served as before)."""
    if not file.name.lower().endswith(PAGE_SUFFIXES):
        return None
    area = area_of(file)
    if area is None:
        return None
    name, root = area
    location = redirect_location(opener.username, name, file.resolve().relative_to(root).as_posix(), opener.raw_path)
    return None if location is None else RedirectResponse(location, status_code=307)


def _route_path(scope: Scope) -> str:
    """The path below the mount point (as ``StaticFiles`` takes it)."""
    path: str = scope["path"]
    return path.removeprefix(scope.get("root_path", ""))


class PageFiles:
    """The ASGI app under ``/_page``: files of the folder a token names, read-only, open to any origin."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            raise RuntimeError("PageFiles serves HTTP only")
        if scope["method"] not in ("GET", "HEAD"):
            response: PlainTextResponse | FileResponse = PlainTextResponse("Method Not Allowed", status_code=405)
        else:
            response = self._respond(_route_path(scope))
        response.headers["Access-Control-Allow-Origin"] = "*"
        await response(scope, receive, send)

    @staticmethod
    def _respond(path: str) -> PlainTextResponse | FileResponse:
        token, _, rest = path.lstrip("/").partition("/")
        area, _, rel = rest.partition("/")
        granted = _read_token(token)
        if granted is None or granted[1] != area or area not in page_areas() or not rel:
            return PlainTextResponse("Forbidden", status_code=403)
        root = page_areas()[area]
        allowed = _folder_inside(root, granted[2])
        file = (root / rel).resolve()
        if allowed is None or not file.is_relative_to(allowed):
            return PlainTextResponse("Forbidden", status_code=403)
        if not file.is_file():
            return PlainTextResponse("Not Found", status_code=404)
        response = FileResponse(file, media_type=mimetypes.guess_type(file.name)[0])
        if file.name.lower().endswith(PAGE_SUFFIXES):
            response.headers["Content-Security-Policy"] = PAGE_CSP
        return response
