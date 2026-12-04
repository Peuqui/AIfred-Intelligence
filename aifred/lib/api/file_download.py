"""A file as a download. An HTML page comes with everything it loads from /vendor/ written into it (lib/standalone_page):
saved and opened somewhere else, it is one file that works. Every other file is sent as it is."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi.responses import FileResponse, Response, StreamingResponse

from ..config import PAGE_CSP
from ..document_sources import SourceDownload
from ..page_files import PAGE_SUFFIXES
from ..standalone_page import standalone_page


def is_page(name: str) -> bool:
    return name.lower().endswith(PAGE_SUFFIXES)




def attachment(name: str, inline: bool = False) -> dict[str, str]:
    """Content-Disposition with the name in RFC 5987 form: umlauts arrive intact. ``inline``: the browser shows the
    file (PDF, audio, video) instead of saving it."""
    return {"Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name)}"}


def page_response(page: bytes, name: str) -> Response:
    """A page to look at: inline, isolated (``PAGE_CSP``). The ONE place that sets how a page opens in a tab."""
    headers = {**attachment(name, inline=True), "Content-Security-Policy": PAGE_CSP}
    return Response(page, media_type="text/html", headers=headers)


def page_download(page: bytes, name: str, folder: Path | None = None) -> Response:
    """The page as a standalone file (``folder``: where the page lies, so the files named next to it are written in as
    well). A page that is not UTF-8 is sent as it is: the libraries can only be written into text we can read."""
    try:
        body = standalone_page(page.decode("utf-8"), folder).encode("utf-8")
    except UnicodeDecodeError:
        body = page
    return Response(body, media_type="text/html; charset=utf-8", headers=attachment(name))


def download_response(file: Path) -> Response:
    if is_page(file.name):
        return page_download(file.read_bytes(), file.name, file.parent)
    return FileResponse(file, filename=file.name)


def view_response(file: Path) -> Response:
    """The file as the browser shows it (``?inline=true`` of the download endpoints, the requester's preview): a page
    isolated, anything else inline with its type."""
    if is_page(file.name):
        return page_response(file.read_bytes(), file.name)
    return FileResponse(file, filename=file.name, content_disposition_type="inline")


async def source_response(download: SourceDownload, *, inline: bool) -> Response:
    """A document source's file as download or view: a page is read whole (it is isolated or made standalone), anything
    else streams through as it comes. ONE place for the documents page's link and the requester's source areas."""
    if is_page(download.name):
        page = b"".join([chunk async for chunk in download.chunks])
        return page_response(page, download.name) if inline else page_download(page, download.name)
    return StreamingResponse(download.chunks, media_type=download.mime, headers=attachment(download.name, inline))
