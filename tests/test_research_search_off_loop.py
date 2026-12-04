"""The web search of the research plugin waits for all its queries (``as_completed``): it runs in a worker thread,
not on the event loop (04.12.2026: it stopped the loop for 5.9 s, every page and stream of the server with it)."""

import asyncio
import threading
from typing import Any

import pytest

from aifred.plugins.tools.research import query_processor


def test_the_multi_query_search_runs_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[threading.Thread] = []

    def search(queries: list[str]) -> dict[str, Any]:
        threads.append(threading.current_thread())
        return {"success": True, "source": "test", "related_urls": []}

    monkeypatch.setattr(query_processor, "search_web_multi", search)

    async def run() -> threading.Thread:
        async for _ in query_processor.process_query_and_search(
            "Frage", [], "m", None, pre_generated_queries=["eins", "zwei"],
        ):
            pass
        return threading.current_thread()

    loop_thread = asyncio.run(run())
    assert threads and threads[0] is not loop_thread
