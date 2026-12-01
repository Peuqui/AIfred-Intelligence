"""AIfred as a server: the API (with the Vue app under /api/app/), the folders under /_upload/ and the JS libraries of
the pages the agents generate under /vendor/ from one process, with every task of the process
(``lib/server_startup.SERVER_LIFESPANS``). The systemd unit starts it:

    venv/bin/python -m aifred.server

One process; when it dies, systemd starts it again (``Restart=always``).
"""

from __future__ import annotations

import contextlib
import faulthandler
from collections.abc import AsyncIterator, Callable, Sequence

from fastapi import FastAPI
from starlette.responses import RedirectResponse

Lifespan = Callable[[], contextlib.AbstractAsyncContextManager[None]]


def create_app(lifespans: Sequence[Lifespan]) -> FastAPI:
    """The app with ``lifespans`` entered in order at the start and left in reverse at the end."""
    from .lib.api import build_api
    from .lib.config import VENDOR_DIR, VENDOR_URL
    from .lib.document_store import separate_document_folders
    from .lib.upload_files import mount_upload_folders
    from .lib.vendor_files import VendorFiles

    # A documents folder two plugins claim as their own corpus fails here, at the start, as a doubled upload folder
    # does (mount_upload_folders), not at the first document search.
    separate_document_folders()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as stack:
            for part in lifespans:
                await stack.enter_async_context(part())
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/api", build_api())
    mount_upload_folders(app)
    app.mount(VENDOR_URL, VendorFiles(directory=VENDOR_DIR), name="vendor")

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        # Relative, so it holds behind any prefix (nginx /aifred/ → the server's /).
        return RedirectResponse("api/app/")

    return app


def main() -> None:
    # A crash in C code (SIGSEGV in lxml, 26.11.2026) left only C frames in the core dump; with this the Python stack
    # of every thread lands on stderr, that is in the journal, before the process dies.
    faulthandler.enable(all_threads=True)

    from .lib.config import AIFRED_SERVER_HOST, AIFRED_SERVER_PORT
    from .lib.server_shutdown import serve
    from .lib.server_startup import SERVER_LIFESPANS

    serve(create_app(SERVER_LIFESPANS), AIFRED_SERVER_HOST, AIFRED_SERVER_PORT)


if __name__ == "__main__":
    main()
