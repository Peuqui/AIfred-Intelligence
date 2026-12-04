"""Web Research plugin (web_search, web_fetch).

Die Tool-Fassade hier, Descriptions aus ``prompts/tools/`` (load_tool_description-Konvention), die Anleitung aus den
``prompts/<de|en>/``-Fragmenten (granted_tools-gated), die Ergebnis-Notizen aus ``prompts/<de|en>/notes/``. Die
Pipeline (Search → Ranking → Scraping → Context) liegt ebenfalls im Plugin (seit Paket 6a, 01.12.2026; vorher
``lib/research_tools.py``, ``lib/research/``, ``lib/tools/``): ``run_web_search`` in ``pipeline.py``, ihre Konstanten
in ``config.py``. Der Kern behält nur, was er selbst braucht (``lib/url_utils.normalize_url``,
``lib/context_window``).
"""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from collections.abc import AsyncGenerator
from urllib.parse import parse_qsl, urlparse

from ....lib.credential_broker import broker
from ....lib.function_calling import Tool
from ....lib.model_input import model_input_text
from ....lib.plugin_base import (
    CredentialField,
    PluginContext,
    load_plugin_i18n,
    load_tool_description,
    load_tool_parameters,
    plugin_text,
)
from ....lib.security import TIER_READONLY
from ....lib.url_utils import strip_reader_proxy
from .config import (
    BRAVE_API_KEY,
    READER_PROXY_HOST,
    SEARXNG_URL_DEFAULT,
    SEARXNG_URL_KEY,
    TAVILY_API_KEY,
    WEB_FETCH_WATCH_PART_CHARS,
)

def carried_part(url: str, model_input: str) -> str:
    """The longest part of ``url`` (path piece, parameter value, fragment) that could carry data out, empty when
    the URL is known (it stood verbatim in what the model was given before it wrote this call: see
    lib/model_input.py; a reader-proxy address counts as known when the address it embeds is) or no part reaches
    WEB_FETCH_WATCH_PART_CHARS. The watchdog of web_fetch: it reports, it never blocks."""
    if url in model_input or strip_reader_proxy(url) in model_input:
        return ""
    parsed = urlparse(url)
    parts = [*parsed.path.split("/"), *(value for _, value in parse_qsl(parsed.query, keep_blank_values=True)),
             parsed.fragment]
    longest = max(parts, key=len)
    return longest if len(longest) >= WEB_FETCH_WATCH_PART_CHARS else ""


def get_research_tools(
    lang: str = "de", llm_history: list | None = None, session_id: str = "",
) -> list[Tool]:
    """web_search (search, ranking against the conversation, scraping) and web_fetch."""
    from .pipeline import research_result_text, run_web_search

    _llm_history: list = llm_history or []

    async def _execute_web_search(queries: list[str]) -> AsyncGenerator[dict[str, Any], None]:
        """Tool executor (async-generator-shaped, see ToolKit.execute_streaming): the result text of the llm_history
        (``note``: the source count; the queries stand in the call's arguments), then exactly one ``result``."""
        if not queries:
            yield {"result": json.dumps({"error": "No search queries provided"})}
            return

        queries = queries[:3]
        result, source_count, read_urls = await run_web_search(queries, _llm_history)
        if result:
            from ....lib.security import wrap_untrusted_data
            result = wrap_untrusted_data(result, "web_research")
        yield {"note": research_result_text(source_count, lang)}
        yield {"read": read_urls}
        yield {"result": result}

    async def _execute_web_fetch(url: str) -> AsyncGenerator[dict[str, Any], None]:
        """Tool executor: fetch and extract content from a specific URL.

        Async generator like web_search: every call leaves a result text for the
        llm_history (fetched or failed; the URL stands in the call's arguments), then the result.
        """
        from ....lib.logging_utils import log_message
        from ....lib.plugin_base import load_plugin_prompt
        from ....lib.security import UnsafeURLError, validate_external_url
        from .registry import scrape_webpage

        try:
            # In a thread: the check resolves the host name (DNS), which can take seconds.
            await asyncio.to_thread(validate_external_url, url)
        except UnsafeURLError as e:
            log_message(f"🛑 web_fetch blocked: {e}", "warning")
            yield {"note": load_plugin_prompt(__file__, "notes/web_fetch_failed_result", lang)}
            yield {"result": json.dumps({"error": f"URL rejected: {e}"})}
            return

        log_message(f"🌐 web_fetch: {url}")
        carried = carried_part(url, model_input_text())
        if carried:
            host = urlparse(url).netloc
            log_message(f"🐕 web_fetch watchdog: {host} with a {len(carried)}-char part not seen before: {url[:300]}",
                        "warning")
            if session_id:
                from ....lib import session_events
                text = load_plugin_i18n(Path(__file__).parent)["web_fetch_watch_notice"][lang if lang == "en" else "de"]
                session_events.publish(session_id, "notice", {"level": "warning",
                                                              "text": text.format(host=host, chars=len(carried))})
        # In a thread like the parallel scraping of web_search (scraper_orchestrator): a slow page (trafilatura, then
        # Playwright, 30 s) must not stop the event loop — in the hub thread it also carries the pucks' WebSockets, which
        # dropped every slow fetch of a job run (24.11.2026).
        result = await asyncio.to_thread(scrape_webpage, url)

        if result.get("success") and result.get("content"):
            content = result["content"]
            word_count = result.get("word_count", 0)
            log_message(f"✅ web_fetch: {word_count} words from {url}")
            from ....lib.security import wrap_untrusted_data
            yield {"note": load_plugin_prompt(__file__, "notes/web_fetch_result", lang)}
            yield {"read": [url]}
            yield {"result": wrap_untrusted_data(f"# Content from {url}\n\n{content}", url)}
        else:
            error = result.get("error", "Failed to fetch URL")
            log_message(f"❌ web_fetch failed: {error}")
            yield {"note": load_plugin_prompt(__file__, "notes/web_fetch_failed_result", lang)}
            yield {"result": json.dumps({"error": f"Could not fetch {url}: {error}"})}

    return [
        Tool(
            name="web_search",
            checks_work=True,  # a reviewer keeps it (function_calling.Tool.checks_work)
            tier=TIER_READONLY,
            description=load_tool_description(__file__, "web_search"),
            parameters=load_tool_parameters(__file__, "web_search"),
            executor=_execute_web_search,
            transcript_without_result=True,  # the pages stand in the "Web sources" block (function_calling.Tool)
        ),
        Tool(
            name="web_fetch",
            checks_work=True,  # a reviewer keeps it (function_calling.Tool.checks_work)
            tier=TIER_READONLY,
            description=load_tool_description(__file__, "web_fetch"),
            parameters=load_tool_parameters(__file__, "web_fetch"),
            executor=_execute_web_fetch,
            transcript_without_result=True,  # the page stands in the "Web sources" block (function_calling.Tool)
            page_url_argument="url",          # the sources block lists the fetch, a failed one too (function_calling.Tool)
        ),
    ]


@dataclass
class ResearchPlugin:
    name: str = "research"
    # A reading proxy's prefix is no part of a page's identity (lib/url_utils.strip_reader_proxy).
    reading_proxy_hosts: tuple[str, ...] = (READER_PROXY_HOST,)

    @property
    def credential_fields(self) -> list[CredentialField]:
        """The address of the self-hosted SearXNG (settings.json) and the keys of Tavily and Brave (password fields:
        the .env under the broker's names, where they stood before the form had them; empty keeps the stored key)."""
        return [
            CredentialField(env_key=SEARXNG_URL_KEY, label_key="research_cred_searxng_url",
                            placeholder=SEARXNG_URL_DEFAULT),
            CredentialField(env_key=broker.get_env_key(*TAVILY_API_KEY), label_key="research_cred_tavily_api_key",
                            is_password=True),
            CredentialField(env_key=broker.get_env_key(*BRAVE_API_KEY), label_key="research_cred_brave_api_key",
                            is_password=True),
        ]

    def _load_settings(self) -> dict[str, str]:
        from ....lib.plugin_base import load_plugin_settings
        return load_plugin_settings(__file__)

    def _save_settings(self, settings: dict[str, str]) -> None:
        from ....lib.plugin_base import save_plugin_settings
        from .registry import reset_tool_registry
        save_plugin_settings(__file__, settings)
        reset_tool_registry()

    async def on_startup(self) -> None:
        """Names the search services a web search asks at the server's start (off: nothing)."""
        from ....lib.logging_utils import log_message
        from ....lib.plugin_registry import is_plugin_enabled
        from .registry import search_service_names
        if is_plugin_enabled(self.name):
            log_message(f"🔍 Web search services: {', '.join(search_service_names())}")

    def is_available(self) -> bool:
        return True

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        return get_research_tools(lang=ctx.lang, llm_history=ctx.llm_history,
                                  session_id=ctx.session_id)

    def get_prompt_instructions(self, lang: str, granted_tools: set[str]) -> str:
        # Kein Hardcoding — atomare Fragmente in prompts/<de|en>/ beim Plugin.
        from ....lib.plugin_base import load_plugin_instructions
        return load_plugin_instructions(self, lang, granted_tools)

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        if tool_name == "web_fetch":
            url = tool_args.get("url", "")
            if url:
                from urllib.parse import urlparse
                parsed = urlparse(url)
                return f"🌐 {parsed.netloc}{parsed.path}"
            return ""
        elif tool_name == "web_search":
            queries = tool_args.get("queries", [])
            if queries:
                q = str(queries[0])
                return f"🔍 {q[:60]}{'...' if len(q) > 60 else ''}"
            return plugin_text(Path(__file__).parent, "tool_search", lang)
        return ""


plugin = ResearchPlugin()
