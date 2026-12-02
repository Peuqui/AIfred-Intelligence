# Web Research Plugin

> **Deutsche Version:** [research.md](../../../de/guides/plugins/research.md)

**File:** `aifred/plugins/tools/research/`

Multi-API web search with automatic URL ranking and content scraping. Every
research runs fresh — there is no result cache. Every agent has the tools in
every channel and decides itself when to research; it writes the search
queries in the tool call.

## Tools

| Tool | Description | Tier |
|------|------------|------|
| `web_search` | Full research pipeline: search → ranking → scraping → context. Takes 1–3 queries. | READONLY |
| `web_fetch` | Fetch a single URL and extract its content (no search/ranking pipeline). | READONLY |

### `web_search` parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `queries` | array of string (1–3) | yes | Search queries; each is sent to a different search engine. More than 3 are truncated. |

### `web_fetch` parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `url` | string | yes | Full URL to fetch (must start with `http://` or `https://`). Validated against an SSRF guard before fetching. |

**Watchdog** (since 2026-11-22, reworded 2026-11-26; reports only, never blocks): an address counts as known when it
stood verbatim in what the model was given before it wrote the call: all messages with role `system` (system prompt,
job text, notes), `user` and `tool` (also `read_file` and other tools) of the running request that come before the last
assistant message. The model's own output (text, call arguments) and tool results of the same round that only existed
after the call was generated do not count. A reader-proxy address (`https://r.jina.ai/<address>`) is known when the
address it embeds is. When the address is unknown and one part of it (path piece, parameter value) is at least
`WEB_FETCH_WATCH_PART_CHARS` (64) characters long, it could carry data out, for instance on an injected instruction.
Then a `🐕 web_fetch watchdog` warning goes to the debug log and a yellow notice to the session's chat; the page is
fetched all the same (`carried_part` in the plugin). The tool loop hands the input over per call through
`lib/model_input.py`; a sub-agent sees its own input.

## Pipeline (`web_search`)

`web_search` runs the full research pipeline (`run_web_search` in the plugin's `pipeline.py`, 7 scraped URLs):

1. **Search** — the queries are distributed round-robin across the configured
   search APIs (query 1 → SearXNG, 2 → Tavily, 3 → Brave), with automatic
   fallback if an API fails; a single query goes to all of them in parallel.
2. **URL ranking** — an LLM ranks the collected URLs by relevance (with
   conversation history) and keeps the top 7.
3. **Scraping** — the ranked URLs are scraped in parallel, with a Playwright
   fallback for JS-heavy pages.
4. **Context building** — scraped content is assembled into a context block plus
   a collapsible source list for the UI.

Browser and Message Hub (Discord, e-mail) go the same way: the same turn (`turn_service`), the same tool, backend
and models from the settings.

## Configuration

- Search APIs: the keys of Tavily and Brave in the plugin's form (gear, password fields); they are kept in the
  `.env` as `TAVILY_API_KEY` and `BRAVE_API_KEY` (whoever had them there already has nothing to do).
- SearXNG as a self-hosted search without an API key: its address is a setting of the plugin (gear,
  `SEARXNG_URL` in its `settings.json`; empty = `http://127.0.0.1:8888`, the container's port from
  `searxng/docker-compose.yml` in the plugin's folder).
- Installation: the plugin brings it (`requirements.txt`, `install.sh`, step 2g of `install-all.sh`): Playwright's
  Chromium and its SearXNG as a compose project of its own, `aifred-searxng`, in `searxng/` (secret and contact
  address in `searxng/.env`).
- At the server's start the plugin logs which search services a web search asks
  (`🔍 Web search services: …`).
- Scraped-URL count: `RESEARCH_SCRAPE_URLS = 7`; it and the pipeline's other constants
  (`WEB_FETCH_WATCH_PART_CHARS`, `PLAYWRIGHT_FALLBACK_THRESHOLD`, `MAX_RAG_CONTEXT_TOKENS`, `MAX_WORDS_*`) live in
  `aifred/plugins/tools/research/config.py`. The pipeline itself lives in the plugin too (`pipeline.py` and the
  modules beside it, since Paket 6a), see [research pipeline](../../architecture/research-pipeline.md).
