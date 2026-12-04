"""What a document tool answers the model, for the tests of lib/document_tools.py."""

import asyncio
import json
from typing import Any

from aifred.lib.function_calling import Tool


def tool_answer(tool: Tool, **arguments: Any) -> dict[str, Any]:
    """The JSON a tool gives the model (read_file streams it as its ``result``)."""
    outcome = tool.executor(**arguments)
    text: str
    if hasattr(outcome, "__aiter__"):
        async def last_result() -> str:
            return str([item["result"] async for item in outcome if "result" in item][-1])
        text = asyncio.run(last_result())
    else:
        text = str(asyncio.run(outcome))
    answer: dict[str, Any] = json.loads(text)
    return answer
