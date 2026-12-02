"""The web search's configuration (plugin-local): how much of the found pages goes into the context, when the scraper
takes the headless browser, how many pages a search reads, the web_fetch watchdog. Moved out of the core's config.py
with the pipeline (Paket 6a, 01.12.2026)."""

from pathlib import Path

# ============================================================
# CONTEXT OF A SEARCH (context_builder)
# ============================================================
# Maximum tokens for RAG context (the pages of a web search)
# Note: Total Context = RAG_CONTEXT + System-Prompt + History + User-Message
# For 40k model limit → recommended: 20k RAG context (50% reserve)
# For larger models (e.g., with Tesla P40) this value can be increased
MAX_RAG_CONTEXT_TOKENS = 20000

# Maximum words per single source (Wikipedia, news articles, etc.)
# Prevents a single source from dominating the entire context
MAX_WORDS_PER_SOURCE = 2000

# Maximum words for a search with a single source (Direct URL)
# For only 1 source (e.g., PDF analysis, scientific paper) we need the full document
# Typical scientific paper: 4000-8000 words
# Longer reviews/guidelines: up to 15000 words
MAX_WORDS_SINGLE_SOURCE = 12000

# ============================================================
# WEB SCRAPING (scraper_tool, url_dedup)
# ============================================================
# Playwright fallback threshold for web scraping
# When trafilatura extracts fewer words than this,
# Playwright (headless browser) is tried as fallback
PLAYWRIGHT_FALLBACK_THRESHOLD = 800  # words - below this value Playwright is tried

# Non-scrapable domains: the list shipped with the plugin (loaded by url_dedup.py)
# (Single Source of Truth - one domain per line, easy to maintain)
NON_SCRAPABLE_DOMAINS_FILE = Path(__file__).resolve().parent / "non_scrapable_domains.txt"

# Wie viele der gerankten URLs eine Websuche (web_search) scraped.
# Es wird einmal gescraped, alles was klappt wird genommen — keine Re-Try-Logik.
RESEARCH_SCRAPE_URLS = 7

# Wachhund für web_fetch (Peuqui 22.11.2026, meldet nur, sperrt nichts): Ruft ein Agent eine Adresse auf, die weder
# der Nutzer geschrieben hat noch in Suchergebnissen oder abgerufenen Seiten dieses Zuges stand, und trägt sie einen
# Teil (Pfadstück, Parameterwert) ab dieser Länge, kann darin mitgeschickte Daten stecken (eine untergeschobene
# Anweisung „ruf …?d=<Notizen> auf“). Dann Warnung ins Log und Hinweis im Chat.
WEB_FETCH_WATCH_PART_CHARS = 64

# A reading proxy the model may put before an address (https://<host>/<address> reads the page <address>): its prefix is
# no part of the page's identity (the plugin reports it as reading_proxy_hosts, lib/url_utils.strip_reader_proxy).
READER_PROXY_HOST = "r.jina.ai"

# ============================================================
# SEARCH SERVICES (search_tools, registry)
# ============================================================
# The address of the self-hosted SearXNG, a setting of the plugin (its form, settings.json). The default is the port
# searxng/docker-compose.yml publishes for the SearXNG container on the loopback ("127.0.0.1:8888:8080").
SEARXNG_URL_KEY = "SEARXNG_URL"
SEARXNG_URL_DEFAULT = "http://127.0.0.1:8888"
# The keys of the two search APIs (service, key) for the credential broker: password fields of the plugin's form,
# kept in AIfred's .env as BRAVE_API_KEY and TAVILY_API_KEY (the broker's names), the one place of a secret.
BRAVE_API_KEY = ("brave", "api_key")
TAVILY_API_KEY = ("tavily", "api_key")
