# Research Pipeline & Pre-Processing

> **Deutsche Version:** [research-pipeline.md](../../de/architecture/research-pipeline.md)

How a message is pre-processed, how an agent goes to the web, and what the
research pipeline does. For the full path of a
single LLM call see [LLM Call Architecture](llm-call.md).

---

## When research happens

Every agent gets its full toolkit in every channel (browser, Message Hub,
scheduler) and decides itself whether to go to the web with `web_search` /
`web_fetch`. Anyone who does not want research says so in the question. Until
October 2026 there were four research modes for this (Automatik, Knowledge,
Web Quick, Web Deep); they were removed (archive: tag
`archive-research-modes-2026-10-09`).

Every research runs fresh — there is deliberately no result cache: how similar
two questions are says nothing about whether an earlier answer still holds
(weather, prices, news). Within a conversation the results stay in the history
anyway.

---

## Pre-processing

```
Intent + addressee detection
├─ One combined call to the Automatik-LLM
├─ Prompt: automatik/intent_detection
├─ Response: JSON object {language, addressee, mode_switch, pure_command},
│  │  read field by field (one garbled field does not cost the others)
│  └─ e.g. {"language": "DE", "addressee": "sokrates", "mode_switch": "", "pure_command": false}
├─ Language: DE or EN (prompts and the spoken reply follow it)
├─ Addressee: direct agent addressing (sokrates/aifred/salomo/…)
└─ Mode switch: spoken/typed config changes ("start a tribunal")
```

A directly addressed agent is activated immediately, regardless of the
temperature setting. The message itself is never rewritten by the
detector (see [mode switches](multi-agent.md#mode-switches-by-voice-or-text)).

Before every LLM call the history-compression check runs (85 % of the smallest
context window, see [Configuration → History compression](../guides/configuration.md#history-compression)).

---

## The pipeline

The `web_search` tool of the research plugin runs the pipeline (`run_web_search()` in
`aifred/plugins/tools/research/pipeline.py`, one way for browser and Message Hub); the
agent writes the 1-3 search queries itself in its tool call. The whole pipeline lives in the plugin (since Paket 6a,
2026-12-01): with the plugin off or missing, nothing of it is left in the core.

```
1. Multi-API web search
   ├─ Round-robin: query 1 → SearXNG (self-hosted), 2 → Tavily, 3 → Brave
   │  (API keys optional), automatic fallback if an API fails;
   │  a single query goes to all APIs in parallel
   ├─ URL deduplication across APIs
   └─ Non-scrapable domains filtered (aifred/plugins/tools/research/non_scrapable_domains.txt:
      video platforms, social media)

2. URL ranking
   ├─ Automatik-LLM, prompt: the plugin's ranking/url_ranking (numeric output)
   ├─ Sees the conversation history (follow-up questions rank correctly)
   └─ Top 7 (RESEARCH_SCRAPE_URLS, the plugin's config.py)

3. Parallel scraping
   ├─ trafilatura first; Playwright (headless Chromium) if it returns
   │  fewer than 800 words (PLAYWRIGHT_FALLBACK_THRESHOLD, the plugin's config.py)
   ├─ PDFs (guidelines, papers) extracted via PyMuPDF
   ├─ No Playwright retry for failed downloads (404, timeout, bot protection)
   ├─ Failed sources are listed with their error reason
   └─ Main model loads in parallel (preload_model, the same load path as its request)

4. Context building
   ├─ build_context(): scraped text, token-aware
   └─ Sources collapsible for the UI (used + failed sources)
```

SearXNG is the primary search backend and runs as the plugin's own container
(`aifred/plugins/tools/research/searxng/docker-compose.yml`); Tavily and Brave are
optional extras with keys from the plugin's form (kept in the `.env`).

**How the results reach the agent:**
- **Browser:** the `web_search` result, fenced as untrusted data
  (prompt-injection guard), goes back into the tool loop; the agent may search
  again or read a single page with `web_fetch`. The sources box goes above the
  answer.
- **Message Hub** (Discord, e-mail, …): the same turn (`turn_service`) with
  the same tool.

---

## Decision flow

```
USER INPUT
    │
    ▼
┌──────────────────────────────────┐
│ Intent + addressee detection     │
│ (Automatik-LLM)                  │
└──────────────────────────────────┘
    │
    ▼
Agent answers with its full toolkit
    │
    └─ web_search call? ──► Research pipeline
         (queries from the agent, top 7)
         └─ result back into the tool loop
```

---

## Automatik-LLM prompts

The Automatik-LLM runs these decisions with thinking disabled (fast, structured
output):

| Prompt | Language | When | Purpose |
|--------|----------|------|---------|
| `prompts/en/automatik/intent_detection.txt` | EN only | Pre-processing | Intent, addressee, language, mode switch |
| `prompts/en/ranking/url_ranking.txt` in the research plugin | EN only | Step 2 | Rank URLs by relevance (numeric indices) |

The ranking prompt belongs to the plugin; the Automatik's prompt editor shows only the core's prompts.

*EN only* because the output is structured or numeric and the language does
not affect it.

**Model choice:** a medium instruct model works best for the Automatik role —
small 4B models struggle with nuanced addressee detection ("What does Alfred
think about Salomo's answer?"). The option **"(same as AIfred-LLM)"** reuses the
main model without extra VRAM.

---

## Code map

**Entry points**
- `aifred/lib/turn_service.py` — `run_turn()`: one turn for browser and Message Hub (toolkit, messages)
- `aifred/backends/tool_loop.py` — the one tool loop of all backends

**Web research** (all in the plugin `aifred/plugins/tools/research/`)
- `__init__.py` — `web_search` / `web_fetch` tools
- `pipeline.py` — `run_web_search()`
- `query_processor.py` — multi-API search
- `url_ranker.py` — LLM-based URL ranking
- `scraper_orchestrator.py` — parallel scraping
- `search_tools.py`, `scraper_tool.py`, `registry.py`, `base.py` — search APIs, scraper
- `url_dedup.py` — deduplication and non-scrapable domains; `context_builder.py` — `build_context()`
- `config.py` — the pipeline's constants; `prompts/<de|en>/notes/` — the result notes in the history
- Core: `aifred/lib/url_utils.py` (`normalize_url`, for a turn's sources) and `aifred/lib/context_window.py`
  (context window per agent and model)

**Document RAG**
- `aifred/lib/document_store.py` — ChromaDB documents collection:
  token-accurate chunking, `delete + upsert` for clean re-indexing, dual
  embedding functions (index/query mode), folder filter + chunk-neighbour
  retrieval in `search()`
- `aifred/lib/file_manager.py` — single source of truth for file-system +
  ChromaDB operations (Document UI and the core's document tools, `lib/document_tools.py`)

**Supporting modules**
- `aifred/lib/embeddings.py` — bge-m3 embedding function (llama-swap embed
  profile first, Ollama second; index mode → GPU, query mode → CPU)
- `aifred/lib/agent_memory.py` — per-agent memory collections and the memory
  tools (`read_memory`, `store_memory`, `update_memory`, `delete_memory`)
- `aifred/lib/tool_output_cap.py` — token budget for tool results (75 % input
  ratio, JSON-aware truncation)
- `aifred/lib/intent_detector.py` — language, addressee, mode switch
