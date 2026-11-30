"""
Configuration Module - Central location for all constants and paths

This module contains all global configuration variables used across
the AIfred Intelligence application.
"""

import os
import platform
from pathlib import Path

from .speech_splitting.vocabulary import Unit


def env_int(name: str, default: int) -> int:
    """A setting that ``.env`` can change without touching the code."""
    return int(os.environ.get(name, default))


# ============================================================
# PROJECT PATHS
# ============================================================
PROJECT_ROOT = Path(__file__).parent.parent.parent.absolute()  # Go up to repo root
# The Auctor page (api/about.py): the licence text it quotes from, and the public repository it links to.
LICENSE_FILE = PROJECT_ROOT / "LICENSE"
REPO_URL = "https://github.com/Peuqui/AIfred-Intelligence"

# Centralized data directory (all persistent user data)
# Structure:
#   data/
#   ├── sessions/           # Chat session files (.json)
#   ├── images/             # Uploaded/cropped images
#   ├── tts_audio/          # Generated TTS audio files
#   ├── html_preview/       # Exported HTML chat previews
#   ├── logs/               # Debug log files
#   ├── settings.json       # User settings
#   ├── accounts.json       # User accounts (username → password hash)
#   ├── allowed_users.json  # Whitelist of allowed usernames
#   └── model_vram_cache.json  # VRAM calibration cache
#
# Benefits:
# - All data in one place (easy backup, portable)
# - Excluded from git (.gitignore)
# AIFRED_DATA_DIR relocates it; the test suite sets it so a test run never touches the checkout's data/.
DATA_DIR = Path(os.environ.get("AIFRED_DATA_DIR", str(PROJECT_ROOT / "data")))

# The JS libraries mirrored for sandbox artifacts (three.js, d3, plotly, chart.js): the server serves them under
# VENDOR_URL, the render browser fulfils the same URLs from the folder. Generated HTML names them root-relative,
# so one artifact works in the user's browser on any host and in the render browser.
# three.min.js is three.js r160 (the last release with a classic script) without the line at its start that warned of
# the deprecation: the render browser handed that warning to the model with every render.
VENDOR_DIR = PROJECT_ROOT / "assets" / "vendor"
VENDOR_URL = "/vendor"

# ============================================================
# MODEL PATHS (installation-agnostic, overridable via environment)
# ============================================================
# MODELS_DIR: local model directory (GGUFs, vLLM checkpoint dirs).
# SSOT is the env var AIFRED_MODELS_DIR — scripts/llama-swap-autoscan.py
# reads the same var independently (it must not import aifred.lib, that
# would import the whole package).
MODELS_DIR = Path(os.environ.get("AIFRED_MODELS_DIR", str(Path.home() / "models")))

# HuggingFace hub cache, resolved like huggingface_hub does (HF_HUB_CACHE
# beats HF_HOME beats the default) — never hardcode ~/.cache paths.
HF_HUB_CACHE_DIR = Path(
    os.environ.get("HF_HUB_CACHE")
    or (
        str(Path(os.environ["HF_HOME"]) / "hub")
        if os.environ.get("HF_HOME")
        else str(Path.home() / ".cache" / "huggingface" / "hub")
    )
)

# Static operating points: fully measured llama-swap model entries that
# the calibration adopts 1:1 instead of calibrating (see
# aifred/lib/operating_points.py). Hardware-specific → lives in data/.
OPERATING_POINTS_DIR = DATA_DIR / "operating_points"

# ============================================================
# LOGGING CONFIGURATION
# ============================================================
# File Debug: Write messages to log file
FILE_DEBUG_ENABLED = True

# Whisper STT: Docker container from its own repo (github.com/Peuqui/STT-Suite)
# Config constants in its docker-compose.yml, not here.
# See WHISPER_SERVICE_URL and STT_SUITE_DIR below.

# ============================================================
# LANGUAGE CONFIGURATION (i18n)
# ============================================================
# Language for prompts and UI (synced with ui_language in state.py)
# Language detection is done via LLM-based Intent Detection
# "de" = German (Deutsch)
# "en" = English
DEFAULT_LANGUAGE = "de"

# ============================================================
# DEFAULT SETTINGS
# ============================================================
# List of the spoken output on a fresh install, top to bottom: the first entry that can
# speak speaks (the browser, the client's own voice, last). "host": None = this machine or
# cloud. AIfred keeps its list itself (settings.json); the TTS service only offers the catalog.
DEFAULT_TTS_ESCALATION: list[dict[str, object]] = [
    {"engine": engine, "host": None, "enabled": True}
    for engine in ("qwen3local", "xtts", "dashscope_audio3", "piper", "edge", "browser")
]

# Auto-Play (global, ein Schalter) ist standardmäßig aus. Die Standard-Einheit der Sprachausgabe
# (satzweise / absatzweise / am Stück) trägt die Engine selbst (Katalog der TTS-Suite: ``unit_default``).
TTS_AUTOPLAY_DEFAULT = False

# A list in the spoken reply is cut from this many entries on: the speech reads a hint instead (the chat keeps it whole).
TTS_LIST_MAX_DEFAULT = 5

DICTATION_ENGINES = ("stt_suite", "browser")

# Provider of the backend "cloud_api" on a fresh install: a key of CLOUD_API_PROVIDERS.
DEFAULT_CLOUD_API_PROVIDER = "qwen"

DEFAULT_SETTINGS = {
    # NOTE: Model names are defined in BACKEND_DEFAULT_MODELS below (backend-specific)
    # They will be merged in settings.py get_default_settings()
    "user_name": "",  # User's name (leave empty - set via UI, saved in settings.json)
    "user_gender": "male",  # Salutation of the user: "male" / "female"
    "user_emoji": "🙋",  # The user's sign beside their bubble (one of USER_EMOJI_CHOICES)
    "ui_language": DEFAULT_LANGUAGE,  # UI + prompt language: "de" / "en"
    "backend_type": "ollama",  # Default backend: "ollama", "vllm", "llamacpp"
    "cloud_api_provider": DEFAULT_CLOUD_API_PROVIDER,
    # Calibration mode: "legacy" (deterministic algorithm) or "ai-<model>"
    # (LLM-driven via DashScope/Qwen). UI auto-selects "legacy" when no
    # DashScope API key is configured.
    "calibration_mode": "legacy",
    # Allow hybrid mode (CPU-offload of layers when the model doesn't fit
    # on GPUs alone). Default off — hybrid is slow at inference and the
    # calibration itself takes much longer. Enable explicitly when you
    # need to run a model that exceeds total GPU VRAM.
    "calibration_allow_hybrid": False,
    "enable_tts": False,
    "tts_autoplay": TTS_AUTOPLAY_DEFAULT,
    "tts_list_max": TTS_LIST_MAX_DEFAULT,
    # Per agent: its voice on/off ("enabled", default on) and the language it speaks ("language",
    # empty or "auto" = the language of the question).
    "tts_agents": {},
    # Startliste der Sprachausgabe (Reihenfolge, an/aus, Rechner je Eintrag), von AIfred geführt:
    # bestimmt nur Reihenfolge und Anfangs-"an" der genannten Zeilen; jede weitere Katalogzeile
    # des Dienstes kommt beim Abgleich ausgeschaltet dahinter.
    "tts_escalation": DEFAULT_TTS_ESCALATION,
    "show_transcription": False,
    # Who recognizes a dictation: the STT-Suite on this machine, or the browser's own recognition
    # (Chrome and Edge send the speech to Google or Microsoft; Firefox has none). No switching by itself.
    "dictation_engine": "stt_suite",
    # NOTE: temperature is per-agent (agent_tuning bucket), no flat key
    "enable_thinking": False,  # Qwen3 Thinking Mode (Chain-of-Thought Reasoning)
    # Multi-agent modes: rounds of a debate/tribunal/symposion, votes that end an auto-consensus
    # ("majority" = 2 of 3, "unanimous" = 3 of 3).
    "max_debate_rounds": 3,
    "consensus_type": "majority",
    # The last line-up chosen per discussion mode (mode → place → agent, lib/mode_lineups.py): a session that
    # enters a mode it has no line-up for takes it. No defaults: a place never chosen is empty.
    "last_lineups": {},
}

# ============================================================
# OLLAMA SYSTEMD CONFIGURATION
# ============================================================
# Ollama runs as a systemd service and reads environment variables from:
# /etc/systemd/system/ollama.service.d/override.conf
#
# Current configuration (2x Tesla P40, 48GB total VRAM):
#   CUDA_VISIBLE_DEVICES=0,1          # Both GPUs visible
#   OLLAMA_MAX_LOADED_MODELS=2        # Max 2 models in VRAM (Automatik + Main)
#   OLLAMA_NUM_PARALLEL=2             # Parallel inference on both GPUs
#   OLLAMA_GPU_OVERHEAD=536870912     # 512 MB GPU overhead (default ~1GB)
#
# Note: For Dual-LLM Debate System (future feature), OLLAMA_MAX_LOADED_MODELS=2
# is perfect since we only need 2 models debating each other (no Automatik needed).
#
# To modify: Edit override.conf and reload systemd
#   sudo systemctl daemon-reload
#   sudo systemctl restart ollama
# ============================================================

# ============================================================
# BACKEND-SPECIFIC DEFAULT MODELS
# ============================================================
# For performance comparisons: All backends use the same model sizes
# - Main LLM: Qwen3-30B-A3B-Instruct-2507 (~18GB, MoE with 3B active)
# - Automatik: Qwen3-4B-Instruct-2507 (~2.6GB)
# - Multi-Agent (Sokrates, Salomo, AIfred): Qwen3-4B-Instruct-2507 (~2.6GB)
BACKEND_DEFAULT_MODELS = {
    # Ollama: one small model for everything (chat, tools, images) — the installer offers it as the
    # starter download (install-all.sh reads the name from here)
    "ollama": {
        "aifred": "qwen3.5:4b",
        "automatik": "qwen3.5:4b",
        "sokrates": "qwen3.5:4b",
        "salomo": "qwen3.5:4b",
        "vision": "qwen3.5:4b",
    },
    "vllm": {
        # vLLM-Eintraege ("-vllm") sind installationsspezifisch (kalibrierte
        # Betriebspunkte) — kein sinnvoller Default, User waehlt im Dropdown.
        "aifred": "",
        "automatik": "",
        "sokrates": "",
        "salomo": "",
        "vision": "",                                                # Vision: Auto-detect
    },
    "llamacpp": {
        "aifred": "qwen3-30b-a3b-instruct-2507-q8_0",               # AIfred Main-LLM: Q8_0, ~32GB (2x P40)
        "automatik": "qwen3-4b-instruct-2507-q4_k_m",               # Automatik: Q4_K_M, ~2.6GB
        "sokrates": "qwen3-8b-q4_k_m",                              # Sokrates: Q4_K_M, ~4.7GB
        "salomo": "qwen3-8b-q4_k_m",                                # Salomo: Q4_K_M, ~4.7GB
        "vision": "",                                                # Vision: Auto-detect
    },
    "cloud_api": {
        "aifred": "qwen-plus",                                          # Default: Qwen Plus (free tier)
        "automatik": "qwen-turbo",                                      # Automatik: Qwen Turbo (faster, free)
        "sokrates": "qwen-turbo",                                       # Sokrates: Qwen Turbo
        "salomo": "qwen-turbo",                                         # Salomo: Qwen Turbo
        "vision": "",                                                   # Vision: Not yet supported
    },
}

# ============================================================
# CLOUD API PROVIDERS
# ============================================================
# Configuration for cloud-based LLM APIs (OpenAI-compatible)
# API keys are read from environment variables (not stored in settings!)
CLOUD_API_PROVIDERS = {
    "claude": {
        "name": "Claude (Anthropic)",
        "base_url": "https://api.anthropic.com/v1",
        "env_key": "ANTHROPIC_API_KEY",
        # Models are fetched dynamically from API - no hardcoded list!
    },
    "qwen": {
        "name": "Qwen (DashScope)",
        "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "env_key": "DASHSCOPE_API_KEY",
        # Models are fetched dynamically from API - no hardcoded list!
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "env_key": "DEEPSEEK_API_KEY",
        # Models are fetched dynamically from API - no hardcoded list!
    },
    "kimi": {
        "name": "Kimi (Moonshot)",
        "base_url": "https://api.moonshot.cn/v1",
        "env_key": "MOONSHOT_API_KEY",
        # Models are fetched dynamically from API - no hardcoded list!
    },
}

# Cloud API: No context calculation needed
# Cloud providers manage context themselves - we don't need to track limits
# History compression uses LOCAL models only (where we know actual limits)

# ============================================================
# BACKEND URLs
# ============================================================
# Default URLs for each backend type (localhost development)
# Use these constants instead of hardcoding URLs!
DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_LLAMACPP_URL = os.environ.get("LLAMACPP_URL", "http://localhost:11435/v1")
# vLLM-Checkpoints laufen als "-vllm"-Eintraege UNTER llama-swap — gleiche
# URL wie llamacpp; das Backend ist nur eine andere Sicht auf den Katalog.
DEFAULT_VLLM_URL = DEFAULT_LLAMACPP_URL

# llama-swap / llama-server calibration
LLAMASWAP_CONFIG_PATH = Path(os.environ.get(
    "LLAMASWAP_CONFIG", str(Path.home() / ".config" / "llama-swap" / "config.yaml")
))
# Health timeout: upper bound for llama-server to become ready after spawn.
# Polling-based — small models get ready in seconds and don't burn the budget.
# 360 s (6 min) fits a Q8 80B+ model loading from NVMe across multiple GPUs
# over PCIe/OCuLink/USB4 (measured: 86.7 GB takes ~3 min).
LLAMACPP_HEALTH_TIMEOUT = 360          # Seconds (6 minutes) — floor for small models
LLAMACPP_HYBRID_HEALTH_TIMEOUT = 900   # Hybrid mode: CPU offload + mlock — extra slack
# Health-Timeout skaliert mit der Modell-Dateigröße: der 360-s-Floor reichte
# beim 122B (125 GB) nur hauchknapp (Basis-Load 317 s), Varianten mit mehr
# Layern auf der langsamen P40 rissen ihn → falscher "server not ready"-Timeout,
# der als Fit-Fehler fehlgedeutet wurde (2026-07-05). 125 GB von der USB-NVMe
# (~750 MB/s) sind allein ~170 s reines Lesen + mlock-Double-Touch + Layer-Init.
# 6 s/GB = ~2.4× der gemessenen Basis-Ladezeit, komfortabler Puffer.
LLAMACPP_HEALTH_TIMEOUT_PER_GB = 6     # Seconds per GB model size (added to floor logic)
# Port of the calibration's test server. Not 9999: that is AI-Connect's bridge (and the default of AIfred's
# AI-Connect channel); a test instance without this .env key took it on 08.11.2026.
LLAMACPP_CALIBRATION_PORT = int(os.environ.get("LLAMACPP_CALIBRATION_PORT", "19999"))
# HTTP timeout (seconds) for llama-swap's /running query; normal answer < 100 ms,
# the value only guards against hung connections.
LLAMASWAP_RUNNING_TIMEOUT_S = 5
# Unloading one model on a click in the status line (POST /api/models/unload/<model>); a vLLM server
# spread over several cards takes a while to stop.
LLAMASWAP_UNLOAD_TIMEOUT_S = 120
# Switching or restarting a backend (lib/backend_switch.py). llama-swap's start returns once systemctl is done (the
# autoscan included); its listener needs a moment more before the catalog answers.
LLAMASWAP_START_SETTLE_S = 2.0
# After a restart the backend is polled this often until it answers, for at most this long.
BACKEND_READY_POLL_S = 0.5
OLLAMA_READY_TIMEOUT_S = 5.0
LLAMASWAP_READY_TIMEOUT_S = 20.0
# The server (aifred/server.py): the API, the Vue app under /api/app/ and the folders under /_upload/ on one port.
# Machine-specific values go to .env (AIFRED_SERVER_HOST, AIFRED_SERVER_PORT).
AIFRED_SERVER_HOST = os.environ.get("AIFRED_SERVER_HOST", "0.0.0.0")
AIFRED_SERVER_PORT = int(os.environ.get("AIFRED_SERVER_PORT", "8002"))
# The watchdog of the server's event loop (lib/loop_watchdog): it asks the loop every LOOP_WATCHDOG_INTERVAL_S
# whether it still answers; when it does not within LOOP_WATCHDOG_STALL_S, the debug log gets the stack of the loop's
# thread (15.11.2026: the whole page stood for almost a minute, twice, while the server's CPU was idle).
LOOP_WATCHDOG_INTERVAL_S = 0.5
LOOP_WATCHDOG_STALL_S = 2.0
# AIfred's own systemd unit, and how long a restart waits: the answer to the click reaches the browser first.
AIFRED_SERVICE_NAME = "aifred-intelligence"
AIFRED_RESTART_DELAY_S = 1.0

# Service status (lib/service_status.py): STT-Suite and TTS-Suite report the time until they
# end themselves for being idle, but push nothing — so AIfred looks again shortly before.
SERVICE_STATUS_RECHECK_MARGIN_S = 120    # look again this long before the reported expiry
SERVICE_STATUS_MIN_DELAY_S = 5           # never look more often than this
SERVICE_STATUS_OVERDUE_POLL_S = 30       # expiry passed but the service still runs: containers check their idle time only every 30-120 s
SERVICE_STATUS_NO_COUNTDOWN_POLL_S = 300  # a service runs but reports no time left (old version, no idle shutdown): look now and then
SERVICE_STATUS_SSE_CONNECT_TIMEOUT_S = 5
SERVICE_STATUS_SSE_RECONNECT_S = 5       # pause before reconnecting to llama-swap's event stream

# llama-swap-Familie (SSOT): Backends, deren Modelle als llama-swap-
# Eintraege laufen — gemeinsamer Dienst, gemeinsamer Katalog, gemeinsame
# Kontext-/Cold-Start-/Unload-Semantik. Familien-Gates pruefen NUR gegen
# diese Konstante (nie gegen Literale) — die vLLM-Einfuehrung 2026-08-29
# musste sieben verstreute "llamacpp"-Literale einzeln jagen.
LLAMASWAP_BACKENDS = ("llamacpp", "vllm")

BACKEND_URLS = {
    "ollama": DEFAULT_OLLAMA_URL,
    "vllm": DEFAULT_VLLM_URL,      # = llama-swap (vLLM-Eintraege im selben Katalog)
    "llamacpp": DEFAULT_LLAMACPP_URL,  # llama-swap proxy (see docs/en/guides/llamacpp-setup.md)
    "cloud_api": "",  # Dynamic - set based on provider selection
}

# Backend display labels (for UI dropdowns)
BACKEND_LABELS = {
    "ollama": "Ollama",
    "llamacpp": "llama.cpp",
    "vllm": "vLLM",
    "cloud_api": "Cloud APIs",
}

# ============================================================
# TTS ENGINES
# ============================================================
# Which TTS engines exist, where they run and how they are started is the
# TTS-Suite service's business (``aifred/lib/tts_service.py``); AIfred only
# keeps its own list of engines to use and the per-engine toggles.
# narrate_file (narrator plugin): characters per TTS synthesis call.
# Qwen3-TTS is LLM-based — page-length inputs risk omissions, prosody
# drift and KV growth toward the VRAM reserve, so text is chunked at
# paragraph boundaries and the audio is ffmpeg-concatenated afterwards.
# Raise cautiously after empirical testing with long inputs.
NARRATE_CHUNK_LIMIT_CHARS = 800

# narrate_file: fallback voice when the caller does not pass one.
# Must match a reference voice of the TTS service (its shared voices folder).
NARRATE_DEFAULT_VOICE = "AIfred"

# Per-agent TTS language override — the user can pin an agent to a
# specific synthesis language (so e.g. "Sokrates always speaks English
# with a German accent" works as a stylistic choice). "auto" = detected
# LLM language → UI language. The listed languages are the ones the TTS
# service has its own texts in (``supported_languages`` of the suite) and
# Qwen3-TTS speaks; a language the service lacks is refused and the
# browser voice takes over.
TTS_LANGUAGE_OPTIONS: list[tuple[str, str]] = [
    ("auto", "Auto"),
    # Europäische Sprachen zuerst (Auswahl-Komfort)
    ("de", "Deutsch"),
    ("en", "English"),
    ("fr", "Français"),
    ("it", "Italiano"),
    ("es", "Español"),
    ("pt", "Português"),
    ("ru", "Русский"),
    # Asiatische Sprachen am Schluss
    ("zh", "Chinese"),
    ("ja", "Japanese"),
    ("ko", "Korean"),
]
TTS_LANGUAGE_CODE_TO_LABEL = {code: label for code, label in TTS_LANGUAGE_OPTIONS}

# Tempo and pitch of an agent's voice, as the voice settings offer them. 0.05 steps in the
# speech-natural range, so there is a value between 0.8 and 0.9; coarser at the fast end.
TTS_SPEED_CHOICES = [
    "0.5x", "0.55x", "0.6x", "0.65x", "0.7x", "0.75x", "0.8x", "0.85x", "0.9x", "0.95x",
    "1.0x", "1.05x", "1.1x", "1.15x", "1.2x", "1.25x", "1.3x", "1.35x", "1.4x", "1.45x",
    "1.5x", "1.75x", "2.0x",
]
TTS_PITCH_CHOICES = ["0.8", "0.85", "0.9", "0.95", "1.0", "1.05", "1.1", "1.15", "1.2"]


# Per-agent TTS voice defaults moved to data/agents.json under each
# agent's ``tts_voices`` block. Access them via
# ``aifred.lib.agent_config.get_tts_voice_default(agent_id, engine)`` or
# ``get_tts_voice_defaults_for_engine(engine)``.

# ============================================================
# CONTEXT MANAGEMENT
# ============================================================
# Maximum tokens for RAG context (research results)
# Note: Total Context = RAG_CONTEXT + System-Prompt + History + User-Message
# For 40k model limit → recommended: 20k RAG context (50% reserve)
# For larger models (e.g., with Tesla P40) this value can be increased
MAX_RAG_CONTEXT_TOKENS = 20000

# Maximum words per single source (Wikipedia, news articles, etc.)
# Prevents a single source from dominating the entire context
MAX_WORDS_PER_SOURCE = 2000

# Maximum words for single-source research (Direct URL)
# For only 1 source (e.g., PDF analysis, scientific paper) we need the full document
# Typical scientific paper: 4000-8000 words
# Longer reviews/guidelines: up to 15000 words
MAX_WORDS_SINGLE_SOURCE = 12000

# Token-to-character ratio for context calculation
# German/English mix: ~3 characters per token
CHARS_PER_TOKEN = 3

# Token-to-character ratio for history/prompt token estimation.
# Deliberately less conservative than CHARS_PER_TOKEN: RAG budgeting
# over-estimates tokens for safety, history compression triggers are
# calibrated against 3.5 chars/token for German text.
HISTORY_CHARS_PER_TOKEN = 3.5

# ============================================================
# AUTOMATIK-LLM CONTEXT CONSTANTS
# ============================================================
# Context window for Automatik-LLM tasks (Decision, Query-Opt, Intent, RAG-Check, URL-Ranking)
# CRITICAL: Models like Qwen3:4B have 262K default context!
# Without explicit num_ctx, Ollama allocates HUGE KV-Cache across all GPUs.
# 12K is sufficient for all Automatik tasks including URL ranking with 30+ URLs.
# Note: num_ctx only affects max context size, NOT processing speed!
AUTOMATIK_LLM_NUM_CTX = 12288  # 12K context for all Automatik tasks

# The multi-agent modes a session can be in (UI choice, mode switch by voice or text, API).
MULTI_AGENT_MODES = ("standard", "critical_review", "recensio", "auto_consensus", "tribunal", "symposion")
# Recensio (code review): the censor reads and tests, it changes nothing (the author fixes). Of its agent's
# tools it keeps only these; the instructions of the others leave its prompt with them.
RECENSIO_CENSOR_TOOLS = (
    "read_file", "search_in_file", "list_files", "execute_code", "render_html",
    "web_search", "web_fetch", "calculate", "vision_analyze", "read_memory",
)
# How many rounds a debate may have at most (settings.json "max_debate_rounds", both UIs and the API).
# What the user may pick as the sign of their chat bubble (settings page). No pince-nez exists as an emoji: 🧐 is
# the monocle.
USER_EMOJI_CHOICES = (
    "🙋", "🙋‍♂️", "🙋‍♀️", "🧐", "🤓", "👓", "🕶️", "🧑‍⚕️", "👨‍⚕️", "👩‍⚕️", "🧑‍💼", "🧑‍💻", "🧑‍🔬", "🧑‍🎓",
    "🧔", "👴", "👵", "🤴", "👸", "🧙", "🕵️", "🦸", "👤", "🦉", "🦊", "🐻", "🐧", "🐱", "🐶",
)
DEBATE_ROUNDS_MIN = 1
DEBATE_ROUNDS_MAX = 10

# Text pieces of a streaming answer go to the clients as one ``token`` event at most this often
# (lib/turn_service.py): fewer events, still live.
TURN_TOKEN_EVENT_INTERVAL_S = 0.05

# A streamed request to the OpenAI-compatible backends that fails before its first piece reached
# the caller is sent again after STREAM_RETRY_DELAY_S, within STREAM_RETRY_WINDOW_S from the first
# try — but only for errors a new try can get past (connection, timeout, server 5xx; see
# worth_retrying in backends/base.py, the rule of every backend). The window must be at least the client timeout of the
# backends (900 s), or a first timeout leaves no room for a second try.
STREAM_RETRY_WINDOW_S = 900.0
STREAM_RETRY_DELAY_S = 5.0

# Maximum tokens for the session title generation call. Hoch genug, damit auch
# Thinking-Modelle (z.B. Step-3.5-Flash) genug Budget haben um nach langem
# Reasoning den eigentlichen Titel auszugeben. Bei Instruct-Modellen schadet
# das Limit nicht — der EOS-Token greift bei der erwarteten 5-10-Wort-Antwort
# laengst vor diesem Cap.
SESSION_TITLE_NUM_PREDICT = 2000

# Hard timeout fuer den Session-Title-Call. Muss zur SESSION_TITLE_NUM_PREDICT
# passen: bei 30 tok/s und 2000 Tokens braucht das ~70 s, bei 100 tok/s nur 20 s.
# Obergrenze fuer die Titel-Generierung. Sehr grosse MoE-Modelle (z.B. das
# 397B mit ~127 s TTFT allein) brauchen deutlich laenger, bis der Titel-Call
# durchlaeuft — 120 s reichten da nicht. 300 s gibt auch den langsamsten
# Modellen Raum. Nur eine Notbremse: ist der Titel frueher fertig, schliesst
# der "processing"-Toast frueher.
SESSION_TITLE_TIMEOUT_SECONDS = 300.0

# „Merken“ (lib/session_memory.py): the summary of a chat for the agents' long-term memory. Room for the answer of a
# thinking model as for the title; the conversation fills the rest of the model's context.
SESSION_MEMORY_NUM_PREDICT = 2000
SESSION_MEMORY_TEMPERATURE = 0.3

# Heartbeat-Intervall (s) fuer lang laufende Tool-Calls: solange ein Tool
# awaited wird (z. B. VLM-Analyse > 60 s), sendet die Pipeline alle N s einen
# tool_progress-Tick Richtung Browser. Ohne den Tick ist die Antwort-
# Verbindung byte-still und Proxies mit Read-Timeout (nginx-Default 60 s)
# kappen die Leitung — der ganze Turn stirbt dann per Task-Cancel.
TOOL_HEARTBEAT_INTERVAL_SEC = 20.0

# ============================================================
# LOOKUP-CACHE GARBAGE COLLECTION
# ============================================================
# llama.cpp's Speculative-Decoding-Lookup-Cache (--lookup-cache-dynamic) waechst
# monoton mit jedem indexierten n-gram. Ohne Eviction-Logik wuerde die Datei
# pro Modell nach Wochen-Monaten in den Multi-GB-Bereich kommen. Da aktuelle
# Patterns wertvoller sind als historische und der Cache nach Loeschung in
# 1-2 Tagen Normal-Use wieder voll aufgebaut ist, ist Loeschen bei Schwellwert-
# Ueberschreitung pragmatischer als Truncation des Binaerformats.
LOOKUP_CACHE_MAX_BYTES = env_int("LOOKUP_CACHE_MAX_BYTES", 300 * 1024 * 1024)  # 300 MB pro Lookup-Cache-Datei
LOOKUP_CACHE_GLOB = str(Path.home() / ".cache" / "llama_lookup_*.bin")

# Gemeinsamer Wartungsslot fuer alle Background-GC-Tasks (Lookup-Cache,
# Vector-Cache, Audio-State). 03:00 lokale Zeit — vorhersagbar, ausserhalb
# der typischen Arbeitszeit, kein Cleanup waehrend der Nutzung.
GARBAGE_COLLECTION_HOUR = 3

# Fallback context for Main LLM (AIfred, Sokrates, Salomo) when not VRAM-calibrated
# Used when a model has no calibration data in the VRAM cache.
# 32K is a safe default that works on most GPUs without triggering CPU offload.
# For optimal performance, models should be calibrated via the Model Manager.
MAIN_LLM_FALLBACK_CONTEXT = 32768  # 32K context for uncalibrated local models
CLOUD_API_FALLBACK_CONTEXT = 131072  # 128K context for cloud API models (most support 128k+)

# Minimum context for Ollama calibration binary search
# This is the lower bound - models with context < this are unusable for conversation
# 8K ensures models can handle multi-turn conversations and summaries
# If GPU-only calibration yields < 8K, Hybrid calibration is triggered
CALIBRATION_MIN_CONTEXT = 8192  # 8K minimum for usable context

# ============================================================
# HYBRID MODE THRESHOLD CONFIGURATION
# ============================================================
# When VRAM-only calibration yields less than this, switch to Hybrid mode.
# Also used as minimum context target for the Speed variant in dual calibration.
# 32K is sufficient for multi-turn chat with RAG, system prompts, and reasoning.
MIN_USEFUL_CONTEXT_TOKENS = 32768  # 32K - below this, VRAM-only is not useful

# Minimum free RAM to maintain during Hybrid mode calibration.
# This is a FIXED reserve (not dynamic) to ensure system stability.
# 3 GB leaves enough headroom for OS, browser, and other processes.
MIN_FREE_RAM_MB = 3072  # 3 GB fixed RAM reserve for Hybrid mode

# Maximum allowed swap increase during a single calibration test.
# If swap increases by more than this during model load, the context is too large.
# This prevents the "infinite swap" problem where Linux keeps swapping to make
# RAM "available", hiding the fact that the system is overloaded.
# 512 MB allows for minor swap activity but catches excessive swapping.
MAX_SWAP_INCREASE_MB = 512  # Max swap increase per test iteration

# ============================================================
# VISION/OCR CONTEXT CONSTANTS
# ============================================================
# NOTE: Vision models now use the CALIBRATED num_ctx from model_vram_cache.json
# This is more accurate than any hardcoded calculation because:
# - The calibration is done on THIS hardware with THIS model
# - Thinking models need full context for <think> blocks (can be 40K+ tokens)
# - No more guessing with arbitrary "response reserves"
#
# The old constants (VISION_MINIMUM_CONTEXT, VISION_RESPONSE_RESERVE) were removed
# because they led to incorrect 15K context limits for models that support 160K+.

# ============================================================
# WEB SCRAPING CONSTANTS
# ============================================================
# Playwright fallback threshold for web scraping
# When trafilatura extracts fewer words than this,
# Playwright (headless browser) is tried as fallback
PLAYWRIGHT_FALLBACK_THRESHOLD = 800  # words - below this value Playwright is tried

# Non-scrapable domains are loaded from data/non_scrapable_domains.txt
# (Single Source of Truth - one domain per line, easy to maintain)

# ============================================================
# HISTORY SUMMARIZATION CONFIGURATION
# ============================================================
# One pair of thresholds for both places that compress: before a message
# (the session's llm_history) and inside a turn (the tool loop's messages,
# context_manager.compress_tool_loop).
# Trigger: At what share of the context window compression occurs. 0.85 keeps
# ~15% of the window for thinking and answer (~34K tok at 225K ctx): the tool
# loop's old stop at 0.85 was set from a 1h research loop that died at 92%
# mid-answer (2026-08-15).
HISTORY_COMPRESSION_TRIGGER = 0.85  # 85% - when to compress

# Target: Compress down to this percentage (aggressive, leaves room for ~2 roundtrips)
HISTORY_COMPRESSION_TARGET = 0.3  # 30% - where to compress to

# Tool rounds of the running turn that the compression inside the tool loop
# never touches (a round: the assistant message with its tool calls and their
# results): the model keeps the exact results it is working with right now.
TOOL_LOOP_KEPT_ROUNDS = 2

# Summary size: Percentage of content being compressed (4:1 compression ratio)
HISTORY_SUMMARY_RATIO = 0.25  # 25% of compressed content = 4:1 ratio

# Minimum summary size in tokens (for very small compressions)
HISTORY_SUMMARY_MIN_TOKENS = 500

# Tolerance: How much larger than target is acceptable before truncation
HISTORY_SUMMARY_TOLERANCE = 0.5  # 50% over target allowed, above that: truncate


# Maximum percentage of context that can be used by summaries
# Used for dynamic max_summaries calculation based on context size
HISTORY_SUMMARY_MAX_RATIO = 0.2  # 20% of context for summaries

# Temperature for summary generation (lower = more factual)
HISTORY_SUMMARY_TEMPERATURE = 0.3

# ============================================================
# DEFAULT SAMPLING PARAMETERS (Per-Agent Configurable)
# ============================================================
DEFAULT_TEMPERATURE = 0.5   # Pre-model default; model selection resets from llama-swap YAML
DEFAULT_TOP_K = 40          # Top-K sampling (0 = disabled)
DEFAULT_TOP_P = 0.9         # Top-P (nucleus) sampling
DEFAULT_MIN_P = 0.05        # Min-P sampling (0 = disabled)
DEFAULT_REPEAT_PENALTY = 1.0  # Repetition penalty (1.0 = disabled; llama.cpp default, Qwen3 recommends none)

# llama-server built-in defaults (used for reset when no YAML overrides exist)
LLAMASERVER_DEFAULT_TEMPERATURE = 0.8
LLAMASERVER_DEFAULT_TOP_K = 40
LLAMASERVER_DEFAULT_TOP_P = 0.95
LLAMASERVER_DEFAULT_MIN_P = 0.1
LLAMASERVER_DEFAULT_REPEAT_PENALTY = 1.0

# What an agent's sampling may be set to, (lowest, highest, step of the input); outside it the change is refused.
SAMPLING_RANGES: dict[str, tuple[float, float, float]] = {
    "temperature": (0.0, 2.0, 0.05),
    "top_k": (0, 200, 1),
    "top_p": (0.0, 1.0, 0.01),
    "min_p": (0.0, 1.0, 0.01),
    "repeat_penalty": (1.0, 2.0, 0.01),
}

# Thinking-mode detection probe temperature (used in calibration/testing)
THINKING_PROBE_TEMPERATURE = 0.6

# ============================================================
# VISION SAMPLING DEFAULTS (Qwen3-VL recommended values)
# ============================================================
VISION_DEFAULT_TEMPERATURE = 0.7
VISION_DEFAULT_TOP_K = 20
VISION_DEFAULT_TOP_P = 0.8
VISION_DEFAULT_MIN_P = 0.0
VISION_DEFAULT_REPEAT_PENALTY = 1.0

# ============================================================
# FACE-DETECTION PROVIDER (InsightFace / onnxruntime)
# ============================================================
# InsightFace buffalo_l läuft bei 640×480 auf CPU schnell genug
# (~30–80 ms je Detection) und belegt keine GPU dauerhaft. Erst bei
# höherer Auflösung oder vielen parallelen Cams lohnt sich CUDA.
#
# - False (Default): nur CPUExecutionProvider — GPU bleibt frei für
#   andere Modelle (VLM, TTS, LLMs)
# - True: bevorzugt CUDAExecutionProvider, fällt nur auf CPU zurück
#   wenn cuDNN/CUDA nicht vorgeladen werden konnten
FACE_DETECT_USE_GPU = False
# Wenn ``FACE_DETECT_USE_GPU=True`` (und die Vision-Einstellungen keine
# Provider nennen): die Karte als nvidia-smi-Index. Der Arbeitsprozess der
# Gesichtserkennung sieht nur diese Karte (CUDA_VISIBLE_DEVICES = ihre UUID).
FACE_DETECT_GPU_ID = 4
# Wie lange der Arbeitsprozess der Gesichtserkennung nach SIGKILL Zeit hat,
# zu enden, und nvidia-smi, ihn nicht mehr auf der Karte zu führen. Danach
# gilt die Freigabe als nicht nachgewiesen (``failed`` an GPU-Orc).
FACE_WORKER_END_TIMEOUT_S = 10.0
# Abstand der nvidia-smi-Abfragen beim Nachweis der Freigabe.
FACE_WORKER_PROOF_POLL_S = 0.5
# Qualitäts-Filter gegen Phantom-Gesichter: InsightFace' interner
# RetinaFace-Cutoff liegt bei 0.5 — knapp darüber (0.5–0.6) halluziniert
# er Gesichter in Texturen (Blattwerk, Astgabeln). Echte Gesichter
# scoren 0.8–0.95. Detections unter MIN_SCORE werden verworfen.
FACE_DETECT_MIN_SCORE = 0.65
# Mindest-Kantenlänge der Gesichts-Box in Pixeln. Unterhalb ~40 px kann
# ArcFace kein verlässliches Embedding extrahieren — das Match wäre
# Rauschen, der Alert wertlos.
FACE_DETECT_MIN_SIZE_PX = 40
# Zweiter Detektions-Durchgang auf den Personenboxen: Überlappen zwei
# Boxen (zwei Leute nebeneinander), findet der Durchgang dasselbe Gesicht
# in beiden. Ab dieser Überdeckung gilt der zweite Fund als derselbe und
# wird verworfen — sonst bekäme eine Person zwei Events und zwei Crops.
FACE_DETECT_ROI_DEDUPE_IOU = 0.3

# ============================================================
# PERSON DETECTION (YOLO body detection)
# ============================================================
# Vision-Modell-Gewichte (YOLO etc.) liegen im Vigilantia-Datenbaum,
# Seite an Seite mit Motion-Frames und der Vision-DB. data/* ist
# gitignored — binäre Gewichte gehören nicht in die Versionierung.
# A context window set by hand (quick choices, Ollama only): from this many tokens (Vision, which describes images,
# from NUM_CTX_MANUAL_MIN_VISION), up to 2M (Gemini 2M and larger models to come).
NUM_CTX_MANUAL_MIN = 1
NUM_CTX_MANUAL_MIN_VISION = 1024
NUM_CTX_MANUAL_MAX = 2097152

VISION_MODELS_DIR = DATA_DIR / "vigilantia" / "models"
# YOLO-Person-Detektor: erkennt GANZE Personen (Körper), ergänzend zur
# InsightFace-Gesichtserkennung. Läuft motion-gated über onnxruntime.
PERSON_DETECT_MODEL = "yolo11n.onnx"
# COCO-Klassen-Index für "person". Standard-COCO: 0.
PERSON_DETECT_CLASS_ID = 0
# Eingangsgröße (quadratisch, letterbox). 320 = schnell (~10-25 ms CPU,
# reicht für "Person ja/nein"), 640 = genauer bei kleinen/fernen Objekten.
# 640 (statt früher 480): der Detektor bestätigt jetzt auch das Edge-AI-Gate
# (Person/Fahrzeug/Tier), da zählt Trefferquote bei kleinen/fernen Objekten.
# Läuft weiter auf CPU, nur motion-/trigger-gated → der Mehraufwand
# (~480²→640² ≈ 1,8×, grob 20-45 ms statt 10-25 ms) fällt nicht ins Gewicht.
PERSON_DETECT_INPUT_SIZE = 640
# Mindest-Konfidenz, damit eine Box als Person zählt.
# 0,45 statt 0,35: Die IR-beleuchtete Wandlampe am Hauseingang kam nachts
# mit 0,38 als "Person" durch (22.08.2026, "2 Personen erkannt"); echte
# Personen liegen auch nachts >0,8. Nicht höher drehen — ferne/kleine
# Personen im Burst-Zoom-Fallback brauchen die Luft nach unten.
PERSON_DETECT_CONFIDENCE = 0.45
# IoU-Schwelle für Non-Maximum-Suppression überlappender Boxen.
PERSON_DETECT_NMS_IOU = 0.45
# GPU analog zu FACE_DETECT — Default CPU, GPU bleibt frei für LLM/VLM/TTS.
PERSON_DETECT_USE_GPU = False

# ── Edge-AI-Reaktion ──────────────────────────────────────────────────
# Pro Kamera-Klasse: reagiert AIfred überhaupt auf die Meldung der Kamera?
#   True  = ja    — Snap, YOLO-Prüfung (siehe EDGE_AI_CONFIRM), Ereignis, Alarm.
#   False = nein  — die Meldung wird verworfen, ohne Snap, YOLO, Ereignis oder Alarm.
# vehicle=False: YOLO bestätigt Fahrzeuge der Kamera-Meldung kaum noch (ferne/kleine Autos);
# der Beschreiber beschreibt Fahrzeuge weiterhin, wenn er welche auf einem Bild findet.
EDGE_AI_REACT = {
    "person": True,
    "vehicle": False,
    "animal": True,
}

# ── Edge-AI-Confirmation-Policy ───────────────────────────────────────
# Pro Edge-AI-Klasse: prüft UNSER YOLO den Kamera-Trigger? Eine Kamera-Meldung wird nie
# verworfen: Die On-Device-KI der Reolink feuert im IR-Nachtbild falsch-positive Personen,
# YOLO übersieht dunkle/verwackelte/ferne. Der Befund geht mit der Meldung zur Auswertung
# (Event ``detector: edge_ai_unconfirmed``, Hinweis im Alarmtext).
#   True  = prüfen    — YOLO zählt die Klasse (Weitwinkel + Zoom, das bessere Ergebnis);
#                       ohne Treffer läuft die Meldung als "unbestätigt" weiter.
#   False = vertrauen — keine Prüfung, kein Zusatz.
# animal=False, weil das Nano-Modell kleine/ferne Tiere oft übersieht.
# Umschaltbar: bei größerem YOLO-Modell kann animal auf True gesetzt werden.
EDGE_AI_CONFIRM = {
    "person": True,
    "vehicle": True,
    "animal": False,
}
# Welche COCO-Klassen-Indizes zählen als unsere Kategorie (volles COCO-80
# Modell liefert alle aus derselben Inferenz). vehicle: car/motorcycle/bus/
# truck; animal: bird/cat/dog/horse/sheep/cow/elephant/bear/zebra/giraffe.
EDGE_AI_COCO_MAP = {
    "person": [0],
    "vehicle": [2, 3, 5, 7],
    "animal": [14, 15, 16, 17, 18, 19, 20, 21, 22, 23],
}

# Die VLM-Auswahl für den Kalibrier-Picker wird NICHT mehr hier gepflegt:
# ``vision_routing.vlm_calibration_choices()`` entdeckt sie zur Laufzeit
# aus den ``-visiond``-Profilen der llama-swap-Config (SSOT). Ein neues
# VLM = GGUF + mmproj + visiond-Profil — keine Code-Änderung.


# Obergrenze für die Pixelzahl, mit der ein Frame ans VLM geht. Frames
# werden vor dem VLM-Call auf höchstens so viele Gesamtpixel herunter-
# skaliert (Seitenverhältnis erhalten); kleinere Bilder bleiben unberührt.
#
# WARUM 2,1 MP (seit 2026-08-23, vorher 0,8 MP): Die Beschreibungen sollen
# Personen-Details liefern (Kleidungsart, Aufschriften, Bandagen) — bei
# 0,8 MP gingen die verloren. 2,1 MP lässt den 1080p-Tele-Snap (2,07 MP,
# die Subjekt-Ansicht) UNANGETASTET durch und halbiert nur das 4K-Weitwinkel
# auf ~1080p — mehr Pixel bringen bei Qwen-VL für die Beschreibung kaum
# noch Detail, kosten aber linear Tokens. Die Gesichtserkennung läuft
# komplett SEPARAT auf dem Vollbild (eigener Pfad im Watcher, eigener
# Crop-Store) und ist von diesem Downscale NICHT betroffen.
#
# Gemessen qwen3-vl-4b/Ollama: ~985 Vision-Tokens je MP (linear). 2,07 MP
# ≈ 2.045 tk/Frame; bei VISION_DESCRIBE_MAX_FRAMES=10 also ~20.500 Token
# für Bilder + Prompt/Antwort → braucht VLM_NUM_CTX=24576 (siehe dort).
VISION_VLM_MAX_PIXELS = 2_100_000

# Fixer ``num_ctx`` für ALLE VLM-Anfragen (Chat-Pfad + Vigilantia-
# Pfad). Keine Calibration, kein Manual-Override — einfach ein
# vernünftiger Wert, der für die typischen Vision-Use-Cases reicht.
#
# Token-Bedarf je Bild — gemessen für qwen3-vl-4b über Ollama, ~985 tk/MP
# (dynamische Auflösung, ~linear mit den Pixeln; modell-/serving-spezifisch,
# bei anderem VLM neu messen):
#   0,6 MP   ~ 585 Tokens
#   0,8 MP   ~ 786 Tokens  (VLM-Downscale-Ziel, siehe VISION_VLM_MAX_PIXELS)
#   1,0 MP   ~ 975 Tokens
#   1080p (2,07 MP, UN-skaliert)  ~ 2.045 Tokens
#
# Worst Case = VISION_DESCRIBE_MAX_FRAMES Keyframes (NICHT die Cluster-Größe;
# der Cluster-Pfad sampelt immer max. so viele Keyframes, egal ob 8 oder 51
# Frames im Cluster). 10 Frames @ 2,07 MP = ~20.500 Token Bilder + Prompt +
# Antwort → 24576 mit Puffer (seit 2026-08-23, vorher 9216 @ 0,8 MP).
# KV-Cache-Zuwachs beim 4B-VLM: grob +2 GB gegenüber 9216. Wer mehr Frames
# oder höheres max_pixels fährt, schraubt hier hoch (SSOT) — und zieht das
# ``-c`` der ``-visiond``-Profile in der llama-swap config.yaml mit.
# Bei Änderung VLM neu kalibrieren.
VLM_NUM_CTX = 24576

# KV-Cache-Typ der ``-visiond``-Describer-Profile (llama.cpp -ctk/-ctv; der
# Autoscan zieht alle Profile darauf). q8_0 statt f16 spart beim 4B-VLM bei
# 24576 Token 1.598 MiB (gemessen 09.10.2026 auf einer RTX 8000: Spitze
# 8.724 → 7.126 MiB) — damit passt der Describer neben ein Hauptmodell, das
# alle Karten belegt, ohne die 10-Bild-Bursts zu kürzen. Bei Änderung VLM
# neu kalibrieren (der Burn-in-Cache kennt nur Modell × Kontext).
VLM_KV_CACHE_TYPE = "q8_0"

# Hard wall-clock ceiling for a single VLM call, Ollama and llama.cpp/vLLM path alike (seconds). A request
# that lands on a GPU finishes in seconds; one evicted to CPU offload, or a large model (GLM) with many
# full-resolution images, runs for many minutes. Without any bound a hung call would block its caller (the
# agent, the bulk worker) for good; this one turns the hang into a clean error. Generous on purpose
# (Peuqui 11.11.2026: 30 minutes): a slow answer is no reason to cut an analysis off.
VLM_CALL_TIMEOUT_S = 30 * 60

# Log RAW messages sent to LLMs (debug.log only)
# Useful for debugging prompt injection issues
# Shows full message list with role and content preview for each LLM call
DEBUG_LOG_RAW_MESSAGES = False

# Log the complete system prompt of every LLM call together with its channel
# (browser, scheduler, hub, ...) to aifred_debug.log — compares the persona
# across channels without the full history that DEBUG_LOG_RAW_MESSAGES writes.
DEBUG_LOG_SYSTEM_PROMPT = True

# Log the complete raw model output of every agent turn (thinking, text, tool
# round text) and the full text of every tool result to aifred_debug.log.
# Off: the log keeps the one-line tool-result preview and the turn metrics.
DEBUG_LOG_RAW_OUTPUT = False

# Log the raw VLM response text to aifred_debug.log on every vision_analyze
# call. Metriken (TTFT, tok/s, inference) werden IMMER geloggt — diese
# Konstante steuert nur ob der vollständige beschreibende VLM-Text auch
# nochmal komplett ins Log geschrieben wird. Nützlich um genau zu sehen
# ob eine falsche Bildbeschreibung schon vom VLM kommt oder erst von
# AIfreds nachfolgender Verarbeitung.
DEBUG_LOG_VLM_RAW = False

# ============================================================
# VIGILANTIA BULK-DESCRIBE CLUSTERING
# ============================================================
# Clustering gruppiert Motion-/Face-/Person-Events zu Vorkommnissen —
# ein Vorkommnis = ein Cluster = ein VLM-Call + ein Alert. LÜCKENBASIERT:
# solange Bewegung mit höchstens GAP_SECONDS Abstand weiterläuft, bleibt
# es dasselbe Vorkommnis; eine größere Lücke (Szene leer) öffnet ein neues.
#
# * GAP_SECONDS — Maximale Bewegungs-Lücke innerhalb EINES Vorkommnisses.
#   Eine Person an der Türkamera steht mal kurz still — unter dieser Lücke
#   gilt das noch als derselbe Besuch. Geht jemand weg und kommt wieder
#   (Lücke größer), ist es ein neues Vorkommnis = neuer Alert. 10 s trennt
#   getrennte Besucher zuverlässig, ohne einen Besuch zu zerstückeln.
# * MAX_SECONDS — Harte Obergrenze für die Cluster-Dauer als Sicherheitsnetz
#   gegen Dauerbewegung (wehender Baum, belebte Straße): auch bei
#   lückenloser Bewegung wird spätestens danach ein neuer Cluster
#   aufgemacht, sonst entstünde ein ewiger Cluster. 300 = 5 Min.
VISION_CLUSTER_GAP_SECONDS = 10
VISION_CLUSTER_MAX_SECONDS = 300

# Watch-Standardwerte (Vigilantia) — SSOT für ``WatchConfig`` und alle Stellen,
# die eine Watch-Konfiguration bauen (Autostart, Live-Vorschau, Tool-Pfad).
# Pro Installation in ``plugins/tools/vision/settings.json`` (``watch``) bzw.
# pro Kamera überschreibbar.
# * MOTION_* — MOG2-Bewegungsdetektor (nur Kameras ohne Edge-AI).
# * MIN_EVENT_INTERVAL_SEC — Mindestabstand zwischen Detektions-Events.
# * WATCH_FPS — Abtastrate eines ad-hoc gestarteten Watchers (Tool-Pfad);
#   BACKGROUND_WATCH_FPS — Hintergrund-Watcher (niedrig, GPU-schonend).
# * EDGE_AI_POLL_INTERVAL_SEC — Abstand der ``GetAiState``-Abfragen (HTTP-GET
#   auf persistenter Session; der frühere Session-Storm kam vom Re-Login).
# * EDGE_AI_SETTLE_SEC — Wartezeit nach der steigenden Flanke, bevor das Frame
#   gezogen wird: gibt dem schwenkenden PTZ-Kopf Zeit, das Subjekt zu zentrieren.
VISION_MOTION_MIN_AREA_RATIO = 0.02
VISION_MOTION_MIN_AREA_RANGE = (0.001, 0.5)   # what a camera's trigger threshold may be (share of the picture)
VISION_MOTION_HISTORY_FRAMES = 500
VISION_MOTION_VAR_THRESHOLD = 16.0
VISION_MOTION_WARMUP_FRAMES = 10
VISION_MOTION_EGO_SHIFT_PX = 3.0
VISION_MIN_EVENT_INTERVAL_SEC = 1.0
VISION_MIN_EVENT_INTERVAL_RANGE = (0.1, 60.0)   # what a camera's "min. event interval" may be (seconds)
VISION_EVENT_INTERVAL_CHOICES = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
# The event types a camera can alert on (all of them unless the camera's alert_types says otherwise).
VISION_ALERT_TYPES = ("person", "vehicle", "animal", "face")
# How many events (or occurrences) one page of the Casus lists.
VISION_CASUS_PAGE_SIZE = 50
# Vorschaubilder der Casus-Liste: Breite (px; die Liste zeigt 40 px, also doppelt für hochauflösende Bildschirme)
# und JPEG-Qualität. Burst-Ereignisse behalten nur diese Vorschau, wenn ihre Einzelbilder gelöscht werden;
# dieselbe Qualität nutzt der Endpunkt /vision/frame beim Verkleinern.
VISION_THUMB_WIDTH = 160
VISION_THUMB_JPEG_QUALITY = 80
# The vision's badge in the chat: events of the last minutes it counts, and how many of the newest it lists.
VISION_BADGE_WINDOW_MIN = 10
VISION_BADGE_EVENTS = 10
VISION_BADGE_REFRESH_SEC = 60    # the count asked again so older events leave the window
# Learning a person from several poses: how long the live picture waits after one arrived before asking again (ms).
VISION_ENROLL_PREVIEW_MS = 800
# A camera's quiet hours (no alerts) and its active window (watched only then), both "HH:MM", while none was set.
VISION_QUIET_HOURS_DEFAULT = ("22:00", "06:00")
VISION_SCHEDULE_DEFAULT = ("18:00", "08:00")
VISION_WATCH_FPS = 1.0
VISION_BACKGROUND_WATCH_FPS = 2.0
VISION_EDGE_AI_POLL_INTERVAL_SEC = 0.5
VISION_EDGE_AI_SETTLE_SEC = 1.0
# Wiederholte Abfrage-Fehler: Wartezeit = Intervall · 2^Fehler (Exponent gedeckelt),
# höchstens aber ``VISION_EDGE_AI_BACKOFF_MAX_SEC`` — die Kamera wird nicht zugehämmert.
VISION_EDGE_AI_BACKOFF_MAX_DOUBLINGS = 5
VISION_EDGE_AI_BACKOFF_MAX_SEC = 60.0

# PTZ-Steuerung der Live-Ansicht (ONVIF ContinuousMove): Mindestdauer einer Bewegung (ein Tipp auf dem Touchscreen ist nur ein
# Sekundenbruchteil lang) und Sicherheitsabschaltung, falls das Loslassen den
# Server nie erreicht (Verbindungsabbruch, Fenster zu): spätestens nach
# ``VISION_PTZ_DEADMAN_SEC`` fährt der Kopf von selbst nicht mehr weiter. Eine
# Sekunde, weil der Kopf in drei Sekunden eine Komplettdrehung schaffen kann;
# für mehr Weg die Taste erneut drücken. Solange die Taste gehalten wird,
# meldet die Seite im Abstand ``VISION_PTZ_HEARTBEAT_MS`` „noch gedrückt" und
# verlängert die Frist; bricht die Verbindung ab, bleibt der Herzschlag aus und
# die Abschaltung greift nach ``VISION_PTZ_DEADMAN_SEC``.
# Geschwindigkeitsstufen (Anteil der Höchstgeschwindigkeit) und Mindestdauer: ein
# Tipp muss ein kleines Stück fahren, nicht drei grobe Sprünge.
VISION_PTZ_SPEEDS = {"fine": 0.05, "medium": 0.3, "fast": 0.6}
VISION_PTZ_DEFAULT_SPEED = "fast"
# How long Ollama keeps the image model loaded after a call in on-demand mode (the plugin's vlm.keep_alive overrides it).
VISION_VLM_KEEP_ALIVE_DEFAULT = "30m"
# A held key of the live view sends a sign of life this often; it must stay well below VISION_PTZ_DEADMAN_SEC.
VISION_PTZ_HEARTBEAT_SEC = 0.4

# The live view (vision page): what its settings may be (data/vision_preview.json) and the choices it offers.
VISION_PREVIEW_FPS_RANGE = (0.0, 30.0)              # 0 = a still image, renewed by hand
VISION_LIVE_ANALYSIS_MIN_FPS = 2.0                  # a live analysis needs frames even while the view shows a still image
VISION_PREVIEW_VLM_COOLDOWN_RANGE = (0.5, 300.0)    # seconds between two image analyses
VISION_PREVIEW_FACE_THROTTLE_RANGE = (0.1, 60.0)    # seconds between two face events of a camera
VISION_PREVIEW_FPS_CHOICES = [0.0, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0]
VISION_PREVIEW_VLM_COOLDOWN_CHOICES = [1.0, 2.0, 3.0, 5.0, 10.0, 30.0, 60.0]   # live analysis: seconds between two descriptions
VISION_PREVIEW_FACE_THROTTLE_CHOICES = [0.1, 0.2, 0.5, 1.0, 2.0, 3.0]          # live analysis: seconds between two face events
VISION_PREVIEW_VLM_COOLDOWN_CHOICES = [1.0, 2.0, 3.0, 5.0, 10.0, 30.0, 60.0]
VISION_PREVIEW_FACE_THROTTLE_CHOICES = [0.1, 0.2, 0.5, 1.0, 2.0, 3.0]
VISION_PTZ_MIN_MOVE_SEC = 0.15
VISION_PTZ_DEADMAN_SEC = 1.0
VISION_PTZ_HEARTBEAT_MS = 400

# Ereignisquelle des Edge-AI-Triggers: ``onvif`` (Abonnement, keine Dauerlast auf
# der Kamera) oder ``poll`` (``GetAiState``-Abfrage im Takt). Pro Installation in
# ``plugins/tools/vision/settings.json`` (``watch.edge_ai_event_source``).
VISION_EDGE_AI_EVENT_SOURCE = "onvif"
VISION_EDGE_AI_EVENT_SOURCES = ("onvif", "poll")
VISION_ONVIF_DEFAULT_PORT = 8000
# ONVIF-PullPoint-Abonnement der Kamera-Erkennungen: Laufzeit des Abonnements,
# Erneuerung nach der Hälfte, Wartezeit eines einzelnen Pull-Aufrufs.
VISION_ONVIF_LEASE_SEC = 300
VISION_ONVIF_RENEW_SEC = 120
VISION_ONVIF_PULL_TIMEOUT_SEC = 5

# Edge-AI-Burst und Vorlauf (Vigilantia): Standardwerte, pro Installation in
# ``plugins/tools/vision/settings.json`` unter ``watch`` überschreibbar.
# * BURST_INTERVAL_SEC — Abstand der Dual-Snaps im Burst.
# * BURST_LINGER_SEC — Nachlauf nach der letzten Personenmeldung. Die Kamera
#   beendet die Meldung, wenn jemand ~10 s stillsteht, und meldet bei der
#   nächsten Bewegung neu; 20 s halten so einen Vorbeigang in EINEM Burst.
# * PREROLL_SEC — Länge des Vorlauf-Ringpuffers (RTSP-Substream-Frames).
VISION_BURST_INTERVAL_SEC = 0.5
VISION_BURST_LINGER_SEC = 20.0
VISION_PREROLL_SEC = 4.0
VISION_BURST_REPORT_DEADLINE_SEC = 15.0
# Untergrenzen: Burst-Takt (schneller belastet die Kamera-API) und Bilanz-Intervall.
# Zwei Bilder gelten als dieselbe Szene, wenn ihr pHash-Abstand höchstens so groß
# ist. Gemessen an 1386 Weitwinkel/Tele-Paaren: gleiche Sicht 0–8, echtes Tele
# 22–42, dazwischen fast nichts. Genutzt für das Tele-Duplikat des Weitwinkels und
# für unbestätigte Kamera-Alarme mit unverändertem Bild.
VISION_SAME_SCENE_MAX_HAMMING = 8
VISION_BURST_MIN_INTERVAL_SEC = 0.2
VISION_BURST_MIN_DEADLINE_SEC = 1.0
# Ein Hinweis bei Neuigkeiten (neuer Name, Band-Upgrade, mehr Personen) wartet so lange, bis
# sich der Stand beruhigt hat — Erkennungen kommen oft im Sekundentakt nacheinander
# („Unbekannte Person", gleich darauf „Lord Helmchen") und sollen EINE Nachricht ergeben.
VISION_BURST_NEWS_SETTLE_SEC = 5.0

# Burst-Film: am Burst-Ende entsteht je Linse (Weitwinkel, Zoom) ein kurzes Video aus allen
# gespeicherten Burst-Bildern in Zeitfolge — der Verlauf des Vorkommnisses von der ersten
# bis zur letzten Detektion. Wenige Bilder, deshalb langsam (FPS) und ohne Längenlimit.
# * FILM_FPS — Bilder pro Sekunde im Film (2 = jedes Bild eine halbe Sekunde).
# * Auflösung — keine Konstante: jede Linse behält ihre Auflösung 1:1, die Leinwand eines Films ist das
#   größte seiner Bilder; kleinere (der Vorlauf aus dem Substream) werden mit Rändern hochskaliert.
# * FILM_CRF — x264-Qualität (kleiner = besser/größer; 23 ist der x264-Standard). Gemessen an einem
#   4K-Nachtbild-Burst: 31 Bilder ≈ 15 MB, rund ein Drittel der JPEG-Einzelbilder.
# * FILM_KEYFRAME_SEC — festes Schlüsselbild-Intervall: damit sich ein Film ohne Neukodieren an
#   Schlüsselbildern teilen lässt, z. B. für die 50-MB-Grenze von Telegram. Gemessen kostet 10 s gegenüber
#   dem x264-Standard keine messbare Größe.
VISION_FILM_FPS = 2
VISION_FILM_CRF = 23
VISION_FILM_KEYFRAME_SEC = 10

# Kennung (``classification.analyzed_by``) für Beschreibungen, die der Alarmweg erzeugt und an die Ereignisse
# schreibt (Burst-Abschluss, Kapitel, Cluster); sie unterscheidet sie von Casus-Beschreibungen und vom Nachbeschreiben.
VISION_ALERT_ANALYZED_BY = "alert-vlm"

# Aufnahme auf Zuruf (Werkzeug ``vision_capture`` mit ``duration_s``): ein Agent nimmt eine Bilderfolge auf, die in Echtzeit
# (Bildabstand = Abstand der Aufnahme) zu einem Film wird, ohne Beschleunigung (Peuqui 12.11.2026).
# * RECORD_MAX_DURATION_S — Obergrenze der Aufnahmedauer; damit höchstens MAX_DURATION / MIN_INTERVAL Bilder
#   (120 s / 0,2 s = 600), die zwischengespeichert auf der Platte liegen, nicht im Arbeitsspeicher.
# * RECORD_MIN_INTERVAL_S — kleinster Bildabstand; schneller schafft die Kamera-Snap-API ohnehin nicht, und
#   ein kleinerer Abstand erzeugt nur Dubletten.
VISION_RECORD_MAX_DURATION_S = 120.0
VISION_RECORD_MIN_INTERVAL_S = 0.2

# Schwellen der Gesichtserkennung (Cosine-Similarity): ab ``known`` ein
# sicheres Match, zwischen ``unsure`` und ``known`` das unsichere Band.
# In ``plugins/tools/vision/settings.json`` (``face_recognition``) überschreibbar.
VISION_FACE_THRESHOLD_KNOWN = 0.6
VISION_FACE_THRESHOLD_UNSURE = 0.5

# Overlay-Zusätze hinter dem Quell-Label im gestempelten Bild (unterscheiden die beiden Linsen einer Dual-Lens-
# Kamera und den Vorlauf vor dem Trigger) stehen in den i18n-Dateien (vision_overlay_zoom, vision_overlay_preroll):
# das Bild trägt die Sprache, die beim Aufnehmen eingestellt war.

# Beschreibung (VLM) pro Cluster: maximale Anzahl Keyframes, die als
# zeitliche Bildfolge ans VLM gehen. Statt gleichmäßigem Sampling wird die
# Cluster-Zeitspanne in so viele Zeit-Fächer geteilt und je Fach das Frame
# mit der größten pHash-Differenz zum zuletzt gewählten genommen — regelmäßig
# über die Zeit verteilt UND an den Änderungspunkten (Tür auf, Person tritt
# ein). So sieht das VLM den Ablauf statt eines statischen Einzelbilds.
#
# 10 ist der Sweet Spot für das 4B-VLM: genug zeitliche Auflösung (bei einem
# durchgehenden ~1-min-Cluster ein Bild alle ~6 s), ohne dass die Qualität
# über zu viele fast gleiche Bilder kippt (das kleine Modell verliert dann
# den Faden / halluziniert Bewegung). 10 @ 2,07 MP passt in VLM_NUM_CTX=24576;
# höher gehen heißt num_ctx mitziehen (siehe dort) und ggf. 8B-VLM.
VISION_DESCRIBE_MAX_FRAMES = 10

# Eine Bildbeschreibung hat keine Längengrenze: Ihre Grenze ist der Kontext des
# Modells (Peuqui 13.11.2026; der frühere Deckel von 768 Token schnitt echte
# Beschreibungen von Sandbox-Screenshots mitten im Satz ab und hätte einen
# denkenden Beschreiber vor der Antwort aufgebraucht). Gegen die Satzschleife
# eines kleinen VLM (24.08.2026: ~10.000 Zeichen aus 10 fast gleichen Frames)
# liest der Aufruf die Antwort als Strom und bricht ab, sobald ein Satz
# REPETITION_GUARD_REPEATS-mal kommt (lib/repetition_guard.py).
REPETITION_GUARD_REPEATS = 3
# Kürzere Sätze zählen nicht ("Ja.", Aufzählungsteile), sie wiederholen sich legitim.
REPETITION_GUARD_MIN_SENTENCE_CHARS = 20
# Wiederholungsstrafe fuer den Describer: das 4B-VLM kippte 2026-09-05 bei
# fast gleichen Burst-Bildern in eine Satzschleife bis zum max_tokens-
# Schnitt (24x derselbe Satz). Der llama-swap-Eintrag faehrt repeat-penalty
# 1.0, also keine Strafe. Fenster 128 Token (~2-3 Saetze), Faktor mild, damit
# legitime Wiederholungen ("die Person", "Pflanze") nicht verdraengt werden.
VISION_DESCRIBE_REPEAT_PENALTY = 1.1
VISION_DESCRIBE_REPEAT_LAST_N = 128

# Cosine-Schwelle, ab der zwei Embeddings unbenannter Gesichter als
# DIESELBE unbekannte Person gelten (Cluster im Face-Crop-Store). Zu hoch
# angesetzt reißt der Cluster bei jeder Kopfdrehung und dieselbe Person
# belegt die halbe Galerie mit Duplikaten (live gesehen 25.08.2026: 5 von
# 6 Crops einer Meldung zeigten eine einzige Frau).
#
# An genau diesen Crops nachgemessen: dieselbe Frau über mehrere Ticks
# 0,456–0,536; sie gegen eine andere Person 0,00 (−0,053 bis 0,061). Die
# beiden Wolken liegen also weit auseinander, die Schwelle darf mittig
# dazwischen — 0,35 hat nach unten wie oben rund 0,1 Reserve. Bewusst
# unterhalb von ``threshold_unsure`` (0,5) des Recognizers: dort wird ein
# Live-Gesicht gegen ein sauberes Enrollment-Portrait geprüft, hier zwei
# gleich unsaubere Live-Ansichten gegeneinander.
VISION_UNKNOWN_CLUSTER_SIM = 0.35
# Beim Lernen aus dem Personarium: ist ein Embedding der Person dem neuen so ähnlich
# (Cosinus), gilt die Aufnahme als „schon gelernt" — kein weiteres Embedding. Gemessen:
# aufeinanderfolgende Aufnahmen einer Sichtung 0,5–0,8 (Spitze 0,87), bereits gelernte
# Embeddings untereinander höchstens 0,6.
VISION_EMBEDDING_DUPLICATE_SIM = 0.8

# Kopf-/Schulterausschnitt aus einer YOLO-Personenbox: Anteil der Boxhöhe
# ab Oberkante. Personen ohne erkanntes Gesicht (abgewandt, Rollstuhl, zu
# weit weg) bekommen darüber trotzdem einen Galerie-Ausschnitt, der neben
# den Gesichts-Crops nicht aus dem Rahmen fällt.
VISION_PERSON_CROP_TOP_RATIO = 0.35

# ============================================================
# PROAKTIVE ALERTS
# ============================================================
# Wie der Alert-Text erzeugt wird, wenn eine Regel nichts anderes vorgibt:
#   "template" — fester Formatstring, deterministisch, kein LLM (Default)
#   "llm"      — AIfred formuliert via process_inbound (ein LLM-Call pro
#                Alert; sinnvoll z.B. für gesprochene Puck-Ausgabe), sieht
#                aber NUR Titel+Body, nicht das Bild
#   "vlm"      — das aktive VLM beschreibt den Alert-Frame (ein VLM-Call,
#                Einzelbild über VISION_VLM_MAX_PIXELS), die Beschreibung
#                geht in den Alert-Body. So weiß die Telegram-Meldung was
#                tatsächlich auf dem Foto ist.
#   "vlm+llm"  — VLM beschreibt das Bild UND AIfred formuliert daraus den
#                finalen Text (ein VLM- + ein LLM-Call). Bildverständnis +
#                natürliche Sprache. Beim VLM-Call wird das Kamera-Briefing
#                (prompt_context) als Kontext vorangestellt.
# Pro Regel über das Feld "compose" in alert_rules.json überschreibbar.
# Identitäts-Kontext für den Live-Teleprompter: so viele Sekunden nach
# einer sicheren face_known-Erkennung wird der Name dem Continuous-VLM
# als Fakt mitgegeben. Kurz halten — ist die Person aus dem Bild, soll
# der Name nicht mehr suggeriert werden (Halluzinationsgefahr).
VISION_IDENTITY_CONTEXT_WINDOW_SEC = 15.0

ALERT_COMPOSE_DEFAULT = "template"

# Wie lange ein bereits ausgelöster dedup_key (Vision: cluster_id) in
# Erinnerung bleibt, sodass Wiederholungen DESSELBEN Vorkommnisses
# unterdrückt werden ("ein Alert pro Cluster"). Cluster-IDs sind
# deterministisch + zeit-gebucketed, wiederholen sich also nicht — der
# Wert begrenzt nur den Speicher. Großzügig über die Cluster-Lebensdauer.
ALERT_DEDUP_RETENTION_SEC = 1800.0

# ============================================================
# VLM Ollama hosts (orchestrated by AIfred per call)
# ============================================================
# We run two Ollama daemons:
#  * default  :11434 — visible to all GPUs, used when chat backend = ollama
#                       (so a large chat model isn't restricted to the V100)
#  * vlm-pin  :11436 — pinned to the V100 via CUDA_VISIBLE_DEVICES in its
#                       systemd unit, used when chat backend != ollama
#                       (keeps the VLM out of the llama-swap GPU pool)
#
# resolve_vlm_host() picks the right endpoint based on the live
# backend_type. If the pinned daemon isn't installed yet, callers
# fall back to the default — degrades gracefully.
# llama-swap-Profil des Embedding-Servers (llama-server --embedding,
# embed-Gruppe). Existiert das Profil in der YAML, laufen ChromaDB-
# Embeddings darüber statt über Ollama (SSOT-Dispatch in embeddings.py) —
# der Ollama-Pfad bleibt für Setups ohne dieses Profil erhalten.
LLAMASWAP_EMBEDDING_PROFILE = "bge-m3-567M-Q8_0-embed"

VISION_VLM_HOST_DEFAULT = "http://localhost:11434"
VISION_VLM_HOST_PINNED = "http://localhost:11436"


def resolve_vlm_host(chat_backend_type: str | None = None) -> str:
    """Pick the Ollama host for VLM calls based on the active chat backend.

    * ``chat_backend_type == "ollama"`` → default daemon on :11434 (the
      chat model already lives here, no point spinning up a second one).
    * Anything else (``llamacpp``, ``vllm``, ``cloud_api``,
      or ``None``) → pinned daemon on :11436, which is restricted to
      the V100 by its systemd unit.

    If ``chat_backend_type`` is None we read it from the persisted user
    settings — useful for boot-time callers (prewarm) that don't have
    a state reference handy.
    """
    if chat_backend_type is None:
        from .settings import load_settings
        s = load_settings() or {}
        chat_backend_type = str(s.get("backend_type", "ollama"))
    return (
        VISION_VLM_HOST_DEFAULT
        if chat_backend_type == "ollama"
        else VISION_VLM_HOST_PINNED
    )

# ============================================================
# LOUDNESS NORMALIZATION (Music-Wiedergabe via FreeEcho.2)
# ============================================================
# Pro File einmal gemessen + in data/loudness.sqlite gecacht. Bei
# Wiedergabe wird (Target − gemessener LUFS) als volume-dB-Filter an
# mpv uebergeben, plus Fade-In/Out. Aenderungen hier wirken beim
# naechsten Play — kein Re-Scan noetig.
#
# Target-Lautheit fuer normalisierte Music. Streaming-Konvention:
# Spotify/YouTube ~-14 LUFS, Apple Music -16 LUFS. Wohnzimmer-tauglich
# meist -16 bis -18. Negativ = leiser.
LOUDNESS_TARGET_LUFS = -16.0

# True-Peak-Ceiling (Brick-Wall) — der Gain wird so geclamped, dass
# der True-Peak nach Anwendung nicht ueber diesem Wert liegt.
# -1 dBFS = Streaming-Standard (Headroom fuer DA-Conversion).
LOUDNESS_CEILING_DBFS = -1.0

# Fade-In am Track-Start (Sekunden). Verhindert harten Anschlag —
# 300-500 ms ist unauffaellig, darueber wirkt es zoegerlich.
LOUDNESS_FADE_IN_SEC = 1.0

# Fade-Out am natuerlichen Track-Ende (Sekunden). Bei 0 deaktiviert
# (Track endet abrupt — fuer manche Mastering-Endings korrekt). Wird
# bei sehr kurzen Tracks (< 2x Fade-Out-Laenge) automatisch
# uebersprungen, damit Fade-In und Fade-Out nicht ueberlappen.
LOUDNESS_FADE_OUT_SEC = 1.0

# ============================================================
# VRAM MANAGEMENT (Dynamic Context Calculation)
# ============================================================
# Enable VRAM-based context calculation to prevent CPU offloading
# When disabled, uses model's architectural limit only
ENABLE_VRAM_CONTEXT_CALCULATION = True

# VRAM-Begriffe, in allen Suiten gleich (alles in MiB, freier Speicher kommt nur von nvidia-smi):
#   budget   = was etwas auf der Karte belegt (gemessen oder Vorgabe)
#   headroom = Aufschlag obendrauf, je Backend bzw. Suite genau einer
#   needed   = budget + headroom: was eine Karte frei haben muss
#   reserve  = was auf einer Karte für etwas anderes frei bleibt
# Die Aufschläge von TTS und STT stehen in deren Config, die Bedarfe nennen ihre Kataloge.

# Ollama: bleibt für OS und andere GPU-Prozesse frei
OLLAMA_HEADROOM_MIB = 512

# vLLM: je Karte frei für CUDA-Kernels und Fragmentierung. vLLM kennt nur einen Anteil an der Karte
# (--gpu-memory-utilization); die Kalibrierung rechnet diesen Wert dorthin um (_gmu_for).
VLLM_HEADROOM_MIB = 1024

# llama.cpp VRAM headroom — platform-dependent.
# On WSL2/Windows: WDDM silently swaps VRAM to system RAM instead of OOM → 7x slowdown.
# On native Linux: cudaMalloc returns OOM, no silent swapping — small margin sufficient.
# 64 MB covers runtime allocations (scratch buffers, cuBLAS workspace) that fit-params
# and server startup don't account for.
# Measured on WSL2: 512 → 70 tok/s (VMM), 1024 → marginal, 1536 → 137 tok/s (full speed)
_is_wddm = "microsoft" in platform.release().lower() or os.name == "nt"
LLAMACPP_HEADROOM_MIB = 1536 if _is_wddm else 192

# Extra margin for draft-sidecar profiles (--model-draft, e.g. DSpark):
# production OOM'd 2026-08-03 ~15 min into real chat on a profile that had
# passed verification. Root cause was the too-soft verify probe (fixed:
# probe now fills ≥2 microbatches and cycles draft/verify buffers), so the
# extra margin only covers long-run fragmentation on top. Kept small on
# purpose: on MLA models (cheap KV) every 100 MB of margin costs a six-
# figure token count of calibrated context — the opposite trade-off of
# dense-KV models. Only --model-draft profiles pay this; plain/MTP
# profiles keep the base margin.
LLAMACPP_DRAFT_HEADROOM_EXTRA_MIB = 64
LLAMACPP_CALIBRATION_PRECISION = 256  # Token step size for context binary search

# MAX_TOOL_ROUNDS ist als SSOT vom Call-Budget abgeleitet und lebt
# direkt bei seiner Quelle SECURITY_MAX_TOOL_CHAIN_DEPTH im
# SECURITY-CONFIGURATION-Block weiter unten.

# Wie viele der gerankten URLs eine Websuche (web_search) scraped.
# Es wird einmal gescraped, alles was klappt wird genommen — keine Re-Try-Logik.
RESEARCH_SCRAPE_URLS = 7

# Wachhund für web_fetch (Peuqui 22.11.2026, meldet nur, sperrt nichts): Ruft ein Agent eine Adresse auf, die weder
# der Nutzer geschrieben hat noch in Suchergebnissen oder abgerufenen Seiten dieses Zuges stand, und trägt sie einen
# Teil (Pfadstück, Parameterwert) ab dieser Länge, kann darin mitgeschickte Daten stecken (eine untergeschobene
# Anweisung „ruf …?d=<Notizen> auf“). Dann Warnung ins Log und Hinweis im Chat.
WEB_FETCH_WATCH_PART_CHARS = 64

# Referenz-Auflösung für die Vision-Probe der Kalibrierung (Breite, Höhe).
# Vision-Modelle (--mmproj) allozieren ihren CLIP-Compute-Buffer erst bei
# der ersten Bildanalyse, skalierend mit der Bild-Token-Anzahl. Statt
# eines pauschalen VRAM-Zuschlags (früher LLAMACPP_VISION_VRAM_RESERVE)
# schickt die Verify-Probe ein synthetisches Testbild in dieser Auflösung
# — der Vision-Bedarf ist damit real gemessen (Probe-first, 2026-07-07).
# 4K = Worst Case der Kamera-Frames (Vigilantia/Reolink).
LLAMACPP_VISION_PROBE_RESOLUTION = (3840, 2160)

# Extra headroom added on top of the stress-prewarm-measured VLM peak
# before subtracting from the LLM's VRAM budget. Covers Ollama
# compute-graph reallocation spikes and small drift between
# calibration-time measurement and production-time peak.
# Bewusst knapp (2026-06-12 geprüft): Der größte Varianz-Treiber —
# abweichendes num_ctx des auslösenden Calls — ist seit dem Clamp in
# analyze_sequence eliminiert; die gemessene Rest-Streuung der Ollama-
# Allokation liegt bei ~100 MB (4B: 6,8 vs. 6,9 GB). Ein zu knapper
# Puffer ist außerdem detektierbar statt fatal (VLM lädt degradiert →
# langsam, sichtbar via /api/ps und calibration.log) — jedes MB mehr
# wäre dauerhaft verlorenes Kontextfenster. Nach einem Ollama-Upgrade
# den Stress-Prewarm neu messen lassen (vlm_vram_cache.json löschen),
# die Peaks können sich versionsbedingt verschieben.
VLM_HEADROOM_MIB = 500

# Number of stress syntheses per TTS-engine burn-in. Real-world data
# (Qwen3-TTS, XTTS) shows the VRAM peak is reached by
# synthesis 1 with at most +10 MiB drift on synthesis 2 — fully covered
# by the budget's headroom. Default 2 = DE + EN; one warm-up, one
# steady-state. Raise this if a new engine shows late-arriving peaks.
LLAMACPP_TTS_BURNIN_ITERATIONS = 2

# The agent whose voice the burn-in reads with (the service has no default voice for xtts/qwen3local).
TTS_BURNIN_AGENT = "aifred"

# How often the burn-in asks the TTS service's catalog for the engine's VRAM
# while the service is reading (the peak is the maximum of these samples).
TTS_BURNIN_VRAM_POLL_S = 0.3

# Pre-calibration GPU-cleanliness guard. After Step 0 (stop TTS/VLM
# containers, unload Ollama models, stop llama-swap) the calibration must
# run with NO compute process left on the GPUs — every probe measures real
# free VRAM, so a leftover model makes the planner subtract phantom MB and
# discard valid configs (397B: a residual model triggered 64 min of OOM
# oscillation). Readiness is checked process-based (nvidia-smi
# compute-apps), NOT via memory.used — the driver keeps reserved
# page-table memory allocated after a model unloads with no process
# holding it, so a used==0 check would never pass.
#
# How long to keep polling for the GPUs to drain after cleanup before
# giving up and warning (seconds). The container/service stops return
# before the CUDA context teardown finishes, which lags a few seconds.
LLAMACPP_CALIBRATION_DRAIN_TIMEOUT_S = 30.0

def get_effective_model_from_settings(agent: str = "aifred") -> str:
    """Effective model id from settings.json (paths that read settings.json directly).

    An agent without an own model, like the Automatik without one, runs on AIfred's
    (rules: lib/runtime_settings).
    """
    from .runtime_settings import (
        effective_automatik_id,
        effective_model_id,
        load_runtime_settings,
    )
    view = load_runtime_settings()
    if agent == "automatik":
        return effective_automatik_id(view)
    return effective_model_id(view, agent) or effective_model_id(view, "aifred")

# Docker-Compose paths for services AIfred starts itself (STT). The TTS containers belong to the TTS-Suite.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# STT-Suite (Whisper STT) is its own repo (github.com/Peuqui/STT-Suite), cloned next to
# AIfred by scripts/install-all.sh — keep that default in sync with the script.
STT_SUITE_DIR = os.environ.get(
    "STT_SUITE_DIR", os.path.join(os.path.dirname(_PROJECT_ROOT), "STT-Suite"),
)
STT_SUITE_COMPOSE_PATH = os.path.join(STT_SUITE_DIR, "docker-compose.yml")
# Merged over the base file on a machine without an NVIDIA GPU: the base file reserves a GPU, which
# Docker refuses there (the container would not start, not even for the CPU model).
STT_SUITE_CPU_COMPOSE_PATH = os.path.join(STT_SUITE_DIR, "docker-compose.cpu.yml")

# TTS-Suite service (own repo, runs as a system service on this machine).
# AIfred only reads and speaks, so it needs no token: speaking and the read-only endpoints
# ask for none while the service listens on localhost.
TTS_SUITE_URL = os.environ.get("TTS_SUITE_URL", "http://127.0.0.1:5090")
TTS_SUITE_CONNECT_TIMEOUT_S = 5       # service not reachable -> fail fast
# Longest silence tolerated on a reading: a cold start of an engine container takes up
# to 240 s before the first frame; afterwards keep-alive markers arrive every few seconds.
TTS_SUITE_STREAM_READ_TIMEOUT_S = 240
TTS_SUITE_CONTROL_TIMEOUT_S = 60      # config, engines, voices (read calls)
# A release request (POST /gpu/release) waits while the service takes the containers down.
TTS_SUITE_RELEASE_TIMEOUT_S = 120
# On-demand start of the service (system unit template, ``{user}`` = the user AIfred runs as; Polkit lets
# that user start it): name of the unit, how long to wait for /health
# afterwards, how often to ask meanwhile, and the limit for the ``systemctl`` call itself.
TTS_SUITE_SERVICE_UNIT = "tts-suite@{user}.service"
TTS_SUITE_START_TIMEOUT_S = 60
TTS_SUITE_START_POLL_S = 1
TTS_SUITE_SYSTEMCTL_TIMEOUT_S = 30
# How long the adapter (tts_service.py) reuses the service's answer for ``GET /engines``.
# Computed UI variables and planning calls ask many times within one render or one model
# resolution; 2 s collapses such bursts into one request, yet a change made by hand
# (container stopped by the service's idle shutdown) shows within the next refresh. Status-critical
# callers (running engine, VRAM footprint) bypass the cache.
TTS_SUITE_CACHE_TTL_S = 2.0
# File ending of the audio the service delivers, by media type (the audio of a spoken
# reply is kept as files: bubble replay, narrator). An unknown type is an error.
TTS_MEDIA_TYPE_EXTENSIONS = {"audio/wav": "wav", "audio/ogg": "ogg", "audio/mpeg": "mp3"}

# GPU-Orc (own repo github.com/Peuqui/GPU-Orc, one service per machine): clears the cards before a
# model or describer loads and says who holds what (STT and TTS workers, the model server's persistent
# models). AIfred releases no GPU worker of another service itself, it asks GPU-Orc; when GPU-Orc does
# not answer, the load goes on and the log says so loudly. An EMPTY GPU_ORC_URL (set explicitly in .env)
# switches GPU-Orc off for this machine: nothing is asked, nothing is logged.
GPU_ORC_URL = os.environ.get("GPU_ORC_URL", "http://127.0.0.1:5070")
# While somebody holds the cards (GPU-Orc /hold), no request goes to a model on them; the turn asks again every
# this many seconds whether the hold has ended (lib/gpu_hold.py).
GPU_ORC_HOLD_POLL_S = env_int("GPU_ORC_HOLD_POLL_S", 10)
# Name of the llama-swap consumer in GPU-Orc's config: the model server AIfred's models load on.
GPU_ORC_MODEL_SERVER = os.environ.get("GPU_ORC_MODEL_SERVER", "llama-swap")
# The model server of another machine (remote describers): its /v1/models; an unload waits six times as long.
REMOTE_LLAMASWAP_TIMEOUT_S = 15
# While a turn runs (every channel, the chat, the scheduler), AIfred reports work to GPU-Orc (lib/gpu_orc_work.py)
# so that nothing restarts the machine under it. The report is a lease: GPU-Orc ends it by itself after
# ``GPU_ORC_WORK_TTL_S`` without renewal (AIfred crashed), AIfred renews it every ``GPU_ORC_WORK_POLL_S``.
GPU_ORC_WORK_OWNER = "aifred"
# Owner of the holds the "hold free" button of the status bar sets (lib/remote_describers.set_hold). It must differ from
# ``GPU_ORC_WORK_OWNER``: GPU-Orc does not count the work of the owner itself as a blocker of its hold.
GPU_ORC_STATUSBAR_HOLD_OWNER = "aifred-statusleiste"
GPU_ORC_WORK_POLL_S = 15
GPU_ORC_WORK_TTL_S = 60

# Describers on other machines (lib/remote_describers.py): each machine runs its own llama-swap and its
# own GPU-Orc. A JSON list, one object per machine with ``name``, ``llamaswap_url``, ``gpu_orc_url`` and
# ``gpu_orc_token_file`` (that GPU-Orc listens beyond loopback, so every request needs its token). Which
# of its models describes is chosen in the describer list of the main settings; the models themselves are not listed
# here, the machine's llama-swap reports them. Empty = describers only on this machine.
VISION_REMOTE_HOSTS = os.environ.get("VISION_REMOTE_HOSTS", "[]")
# Such a machine is off or asleep as a matter of course: one short look before every choice.
VISION_REMOTE_HEALTH_TIMEOUT_S = 0.5
# The reason a hold set from the status bar carries on that machine's GPU-Orc (its log, the TTS-Suite).
VISION_REMOTE_HOLD_REASON = "held from AIfred's status bar"
# The narrator chunks its text itself (NARRATE_CHUNK_LIMIT_CHARS), so the service gets each
# chunk whole: one audio per chunk, as the engine takes it.
NARRATE_SPEECH_UNIT = "whole"
# No pause markers for the narrator: it concatenates the audio of the chunks itself.
NARRATE_PARAGRAPH_PAUSE_MS = 0

# The entry of AIfred's TTS list that stands for the browser's own voice (Web Speech API on the
# user's device; the service cannot speak with it) and the unit it reads in when the user chose none.
TTS_BROWSER_ENGINE_KEY = "browser"
TTS_BROWSER_DEFAULT_UNIT: Unit = "sentence"
# Spoken reply in a browser window: silence between two paragraphs in ms (the service
# delivers a pause marker at each paragraph border; the page waits that long between two
# audio files). 0 = no pause, as the browser path always behaved.
BROWSER_PARAGRAPH_PAUSE_MS = int(os.environ.get("BROWSER_PARAGRAPH_PAUSE_MS", "0"))
# A bubble's replay is ONE audio file (the segments joined): no pause markers are asked for.
REPLAY_PARAGRAPH_PAUSE_MS = 0
# A device that speaks several agents in a row (a debate on the Echo): silence between two speakers in ms.
SPEAKER_CHANGE_PAUSE_MS = int(os.environ.get("SPEAKER_CHANGE_PAUSE_MS", "700"))
# AIfred's own text filter works on the stream: a bracket that is still open holds the text
# behind it back (the closing part may turn it into a timing remark or footer). Only until
# this many characters; a longer open bracket is prose, not an interface remark.
TTS_FILTER_MAX_HOLD_CHARS = 400

# Whisper STT Docker Service (faster-whisper, dual-device: CPU permanent + GPU with TTL)
WHISPER_SERVICE_URL = "http://localhost:5080"

# Audio upload for STT transcription: generous sanity cap only — local Whisper
# has no API limit (the old 25 MB was OpenAI's cloud upload cap). A 2 h meeting
# as uncompressed WAV is ~1.3 GB. NOTE: uploads through the nginx reverse proxy
# are additionally capped by its client_max_body_size.
AUDIO_UPLOAD_MAX_MB = env_int("AUDIO_UPLOAD_MAX_MB", 2048)

# Whisper transcribes each file in a single request (no chunking), so long
# recordings need a matching HTTP timeout. GPU large-v3 runs at roughly
# 10-20x realtime → 2 h audio ≈ 6-12 min.
WHISPER_TRANSCRIBE_TIMEOUT_S = 1800

# AIfred asks the STT-Suite with device "auto" (it takes a card only when there is room, else the
# CPU); a recording above this size goes to the CPU: the service's memory table is measured for
# dictations of about a minute (audio_processing.transcribe_audio_auto). A 2-minute voice memo is
# ~1-2 MB; meeting recordings are tens of MB.
WHISPER_GPU_MIN_FILE_MB = 10

# Duration estimation: processing time ≈ audio duration × realtime factor.
# Deliberately rough (content/VAD-dependent, accurate to ~1.5-2x) — good
# enough for proceed/abort decisions, not for progress bars.
WHISPER_RTF_GPU = 0.07   # medium float16 ≈ 15-20x realtime
# CPU engine of the STT-Suite (Parakeet fp32), measured 18.11.2026 on a 71 s recording: 0.064 warm,
# 0.18 cold (first request) — the cold value, so the estimate errs on the slow side.
WHISPER_RTF_CPU = 0.2

# Uploads whose estimated transcription time exceeds this ask the user for
# confirmation before starting (estimates beyond the transcribe timeout are
# rejected outright — they cannot succeed).
WHISPER_CONFIRM_THRESHOLD_S = 180

# HTTP timeouts of the STT client (aifred/lib/stt_client.py) for the short
# control calls; transcriptions use WHISPER_TRANSCRIBE_TIMEOUT_S.
WHISPER_HEALTH_TIMEOUT_S = 2
WHISPER_CONTROL_TIMEOUT_S = 5   # /status, /config
# A release request (POST /gpu/release) waits until the GPU worker has provably ended.
WHISPER_RELEASE_TIMEOUT_S = 60

# On-demand container start: how long to wait for the model to load, and how
# often to ask /health meanwhile.
WHISPER_START_TIMEOUT_S = 60
WHISPER_START_POLL_S = 1

# Transcripts longer than this are written to the workspace (data/documents/)
# as a text file instead of flooding the input field or a chat bubble — the
# agent can then process them with its file tools (translate_file, read_file,
# …). Below the threshold, file uploads show the full text in a chat bubble.
TRANSCRIPT_TO_WORKSPACE_THRESHOLD_CHARS = 4000

# Draft-sidecar headroom for calibration projection (--model-draft profiles,
# e.g. DSpark). The sidecar weights are exact (file size); this covers the
# draft's own KV cache (draft heads have 1-2 layers → small) plus its
# compute buffers. fit-params cannot load draft-head GGUFs ("failed to
# create llama_context"), so a parametric projection is not possible —
# the real verify probes measure the true footprint and the adaptive
# bias corrects any residual error.
LLAMACPP_DRAFT_SIDECAR_BUDGET_MIB = 2048

# Empirical ratio: MB of VRAM per context token
# Based on KV cache measurements and research:
# - LLaMA-2 7B: ~0.5 MB/token (research baseline)
# - Qwen3-4B Q4_K_M: ~0.15 MB/token (empirically tested, 120k tokens @ 21GB VRAM)
# - Qwen3-30B-A3B MoE Q4_K_M: ~0.10 MB/token (empirically tested, 26.2k tokens @ 22GB VRAM)
# Different ratios for Dense vs MoE models:
# - Dense models: Use all parameters → higher KV cache overhead → 0.15 MB/token
# - MoE models: Only activate subset of experts → lower KV cache overhead → 0.10 MB/token
VRAM_CONTEXT_RATIO_DENSE = 0.15  # ~150KB per token (Dense models)
VRAM_CONTEXT_RATIO_MOE = 0.10    # ~100KB per token (MoE models, 48% more context!)

# vLLM-Kalibration: Kurzkontext-Probe zusaetzlich zur Langkontext-Probe
# messen. Der Sieger wird nach dem LANG-Decode gekuert (Peuqui 2026-08-29:
# lange Sessions brauchen die Geschwindigkeit, kurze Turns sind eh schnell
# vorbei) — die Kurzprobe ist reine Information und kostet ~15-30 s pro
# Konstellation. Ausnahme: Traegt eine Sprosse zu wenig Fenster fuer den
# Langpunkt, laeuft die Kurzprobe IMMER als Ersatzmetrik.
# Baseline-Lauf 2026-08-29: True (beide Enden erfassen); fuer schnelle
# Alltagslaeufe danach auf False.
VLLM_CALIBRATION_SHORT_PROBE = True

# k-Sweep-Umfang: False = gespreizte Kandidaten (max, 5, 3, 2 — schnell);
# True = ALLE zulaessigen k von oben bis 1 durchmessen (Baseline-Modus,
# ~5-6 min je k und Topologie).
VLLM_CALIBRATION_K_EXHAUSTIVE = True

# Chunk-A/B am Gesamtsieger: EIN Gegen-Boot mit verdoppelter Chunk-Groesse
# (max_num_batched_tokens), dieselbe Siegerregel entscheidet. Die Achse ist
# modellspezifisch und nicht ableitbar (2026-08-30: 4096 = +2,7 % Prefill
# am 27B, aber -12 % am Flash-Next-Hybrid) — statt Formel entscheidet der
# eine Messpunkt, der zaehlt. Kostet einen Boot (~5-10 min).
VLLM_CALIBRATION_CHUNK_AB = True

# GMU-A/B am Gesamtsieger: EIN Gegen-Boot mit GMU-0,02. Erkennt WEICHEN
# Allokator-Druck, der keinen OOM wirft, sondern still Durchsatz frisst
# (Flash-Next 2026-08-30: GMU 0,95 halbierte den Long-Decode auf
# 12,6 tok/s, 0,93 = 28,3 — ohne jede Fehlermeldung). Kostet einen Boot.
VLLM_CALIBRATION_GMU_AB = True

# Compile-Cache der Kalibrationsboots: eigener VLLM_CACHE_ROOT, den der Lauf
# beim Start leert. Jeder Sonden-Boot legt ~0,7 GB torch_compile_cache unter
# einem Schluessel ab, den nur genau diese Konfiguration trifft (Kontext, k,
# Topologie); 30-40 Boots je Lauf fuellten am 06.09.2026 das Root-FS
# (103 GB) und toeteten den Lauf. Produktion behaelt vLLMs Standard-Cache
# und kompiliert nach einer Kalibration einmal kalt (~7 min).
VLLM_CALIBRATION_CACHE_ROOT = Path.home() / ".cache" / "vllm-calibration"
# Obergrenze des Kalibrations-Caches beim START eines Laufs (Sicherheitsnetz
# fuer abgebrochene Laeufe, aelteste Eintraege zuerst). Nach einem
# ABGESCHLOSSENEN Lauf wird der Cache komplett geleert (Peuqui 2026-09-13):
# seine Artefakte dienen nur den Sonden-Boots, die Produktion kompiliert
# unter ihrem eigenen Root ohnehin einmal neu; der naechste Lauf legt sich
# seine Eintraege einmalig wieder an (RTX 8000: ~5 min je kaltem Boot).
VLLM_CALIBRATION_CACHE_MAX_GIB = env_int("VLLM_CALIBRATION_CACHE_MAX_GIB", 40)
# Produktions-Cache (vLLMs Standard-Root, die llama-swap-Eintraege setzen
# keinen eigenen): jeder Betriebspunkt hinterlaesst ein AOT-Artefakt von
# 0,7-2,5 GB, und nichts raeumt die Artefakte geloeschter Modelle oder
# verworfener Betriebspunkte weg (12.09.2026: 50 Eintraege, 18 GB, gebraucht
# vier). Regel (Peuqui 2026-09-13): Eintraege, deren letzter Ladevorgang
# laenger als MAX_AGE_DAYS zurueckliegt, fliegen; darueber hinaus wird auf
# MAX_GIB gestutzt, am laengsten ungenutzt zuerst. Der letzte Ladevorgang
# ist die atime der Artefakte (relatime: mindestens taeglich aktualisiert).
# Ein geloeschter Eintrag legt sich beim naechsten Boot einmalig neu an.
VLLM_PRODUCTION_CACHE_ROOT = Path.home() / ".cache" / "vllm"
VLLM_PRODUCTION_CACHE_MAX_GIB = env_int("VLLM_PRODUCTION_CACHE_MAX_GIB", 40)
VLLM_PRODUCTION_CACHE_MAX_AGE_DAYS = env_int("VLLM_PRODUCTION_CACHE_MAX_AGE_DAYS", 21)

# Host-RAM-Wache der Kalibrationsboots: Anteil des GESAMTEN Arbeitsspeichers,
# der waehrend eines Boots verfuegbar bleiben muss. Faellt er darunter, wird
# der Boot abgebrochen und die Sprosse verworfen. Als Anteil statt fester
# GiB-Zahl, damit die Wache auf jedem Rechner dasselbe bedeutet: auf einem
# 30-GB-Host sind das 3 GiB, auf einem 128-GB-Host 12,8 GiB.
# Grund (06.09.2026): Ein Modell pinnte auf beiden TP-Raengen zusammen 14 GiB
# Embedding-Tabelle in 30 GB Host-RAM, der Kernel lagerte 16 GB ueber die
# USB-NVMe aus, der Rechner war 40 min nicht erreichbar und musste vom Strom
# getrennt werden. Swappen ist hier nie ein Betriebszustand, sondern das Ende
# der Erreichbarkeit.
VLLM_CALIBRATION_HOST_MEM_FLOOR_RATIO = 0.10

# Alltagskontext der Siegerregel (Token): die Turnzeit wird am Kurz- und am
# Langpunkt gerechnet und nach der Lage dieses Werts zwischen beiden
# gewichtet (Peuqui 2026-09-06: Lang- UND Kurzkontext zaehlen, Prefill auch).
# Default: ein Automatik-Turn mit allen Plugins — System-Prompt (~10.400)
# plus Tool-Schemata (~19.700, die Chat-Vorlage rendert sie in den
# System-Turn) plus eine kurze Historie; jeder Turn traegt das, auch der
# erste (gemessen 2026-09-06). Ohne Tools (Wissen-Modus) sind es ~12.000.
# Wer vor allem Dokumente einliest oder codet, setzt hoeher; ueberschreibbar
# per "workload_context_tokens" in data/vllm_runtime.yaml.
VLLM_CALIBRATION_WORKLOAD_CONTEXT_TOKENS = 30000

# ============================================================
# OLLAMA HYBRID MODE (CPU OFFLOAD) CONFIGURATION
# ============================================================
# When a model is larger than available VRAM, Ollama automatically offloads
# some layers to CPU/RAM. This "hybrid mode" requires careful RAM management
# to avoid swapping.

# Audio state cleanup configuration
AUDIO_STATE_CLEANUP_AGE_DAYS = 7        # Completed entries older than this are removed

# Debug logging — full toolkit JSON schemas (off by default; 70+ tools = log spam)
DEBUG_LOG_TOOLKIT_DEFINITIONS = False

# Audio index (SQLite/FTS5) — periodic mtime-based incremental sync
AUDIO_INDEX_SYNC_INTERVAL_HOURS = 24

# Media root — sandbox for the file-picker.
# Audio sources live as folders or symlinks under MEDIA_AUDIO_DIR. Anything
# outside this tree is unreachable from the picker UI, no path-traversal possible.
MEDIA_DIR = DATA_DIR / "media"
# Music in the browser: after the spoken reply interrupted it, it goes on this many seconds earlier (the listener finds
# the thread again); while it plays, its position is saved this often (resumed there next time).
AUDIO_RESUME_PRE_ROLL_SEC = 3
AUDIO_POSITION_SAVE_SEC = 30
# The folder a new audio source may come from (the audio player's picker.root overrides it): a source is a symlink
# under data/media/audio/ to a folder inside it, never outside (/api/audio/file serves what the sources hold).
AUDIO_PICKER_ROOT_DEFAULT = "/mnt"
MEDIA_AUDIO_DIR = MEDIA_DIR / "audio"
MEDIA_AUDIO_DIR.mkdir(parents=True, exist_ok=True)

# ============================================================
# AGENT MEMORY CONFIGURATION
# ============================================================
# Every entry goes into the context as an index line (recall_context): 200 lines are
# roughly 8k tokens. There is no upper limit, what is irrelevant gets cleaned up.
# The colour of a new agent's stripe at the left of its chat bubbles (#rrggbb, its editor changes it).
AGENT_DEFAULT_COLOR = "#7d8590"
AGENT_MEMORY_DISTANCE_THRESHOLD = 1.0  # Max distance for relevant memories (bge-m3 embeddings)
AGENT_MEMORY_RESULTS = 5             # Semantic hits shown with their content
AGENT_MEMORY_RECENT_COUNT = 3        # Newest entries shown with their content
AGENT_MEMORY_SUMMARY_MAX_CHARS = 160  # summary = the entry's index line; longer is refused
# The semantic search embeds the start of the request only: bge-m3 takes at most 8192 tokens at once and
# refuses more with an error that ended the whole answer (26.10.2026: 9,980 tokens). A token covers at least
# one character, so this many characters always fit; the beginning carries the topic anyway.
AGENT_MEMORY_QUERY_MAX_CHARS = 8000

# ============================================================
# SANDBOX (CODE EXECUTION) CONFIGURATION
# ============================================================
SANDBOX_TIMEOUT_SECONDS = env_int("SANDBOX_TIMEOUT_SECONDS", 120)  # Wall-clock limit per run; ending bwrap ends
                                     # everything in it. No CPU-time limit: it adds up all math threads
                                     # and killed multi-threaded numpy early, without a message.
SANDBOX_MAX_RAM_MB = env_int("SANDBOX_MAX_RAM_MB", 2048)  # RLIMIT_AS for subprocess (numpy/pandas need ~1GB)
SANDBOX_MAX_FILE_SIZE_MB = env_int("SANDBOX_MAX_FILE_SIZE_MB", 512)  # RLIMIT_FSIZE: single-file write cap inside the
                                     # sandbox — stops code filling the host disk/tmpfs.
SANDBOX_MAX_PROCESSES = env_int("SANDBOX_MAX_PROCESSES", 64)  # RLIMIT_NPROC: cap child processes so a fork bomb
                                     # can't multiply past the per-process RAM limit.
SANDBOX_MATH_THREADS = 4             # OpenBLAS/OpenMP thread pools: each thread reserves
                                     # address space — at 16 threads `import cv2` needed
                                     # ~2,9 GB and crashed against SANDBOX_MAX_RAM_MB.
SANDBOX_WORK_DIR = "/tmp/aifred_sandbox"

# Browser-Render-Tool (render_html): Playwright drives the SYSTEM Chrome
# (channel launch, no bundled browser) to render sandbox HTML, perform
# interactions (click/fill/drag) and capture console messages + screenshots
# so agents can verify their HTML/JS output actually works.
# Chat-Bubble-Emoji der Kanäle ohne Plugin (Plugins liefern es selbst: BaseChannel.emoji)
NON_PLUGIN_CHANNEL_EMOJIS = {"scheduler": "⏰", "webhook": "🪝", "vision": "📷", "inject": "📥", "intercom": "📣"}

BROWSER_RENDER_CHANNEL = "chrome"            # Playwright browser channel (system Chrome)
BROWSER_RENDER_TIMEOUT_SECONDS = 60          # hard cap for the whole render session
BROWSER_RENDER_WINDOW_SIZE = "1280,800"      # viewport for screenshots
BROWSER_RENDER_DEFAULT_WAIT_MS = 2000        # settle time after load (real time —
                                             # animations run live before the shot)
# Meldungen der Browser-Konsole, die der Render-Browser dem Modell nicht weitergibt (Regex, gesucht im Text): Hinweise
# des Grafiktreibers oder einer Bibliothek ohne Bedeutung für die Seite; jede Rückmeldung kostet das Modell sonst Token
# und nimmt ihm das Zeichen „keine Meldungen“.
BROWSER_CONSOLE_IGNORE_PATTERNS = (
    r"GL Driver Message \(OpenGL, Performance, .*\): GPU stall due to ReadPixels",   # Auslesen der Zeichenfläche für den Screenshot
)
BROWSER_RENDER_ACTION_TIMEOUT_MS = 5000      # per-action timeout (missing selector
                                             # fails fast instead of hanging)

# ============================================================
# EMAIL CONFIGURATION
# ============================================================
# Credentials managed by credential_broker.py (not as global variables!)
# Non-secret tuning values live plugin-local in
# aifred/plugins/channels/email_channel/config.py (each plugin owns its
# own configuration) — 
# EMAIL_MAX_PROCESS_ATTEMPTS moved there 2026-07-06.

# ============================================================
# DISCORD CONFIGURATION
# ============================================================
# Credentials managed by credential_broker.py (not as global variables!)

# ============================================================
# MESSAGE HUB CONFIGURATION
# ============================================================
# AIfred account that owns the sessions the hub creates (channels, scheduler,
# webhook) and counts as "owner" in the security checks. Required — written
# to .env by scripts/install-all.sh with the first user; the app refuses to
# start without it (aifred.py, _message_hub_lifespan).
MESSAGE_HUB_OWNER = os.environ.get("MESSAGE_HUB_OWNER", "")

# How long the server waits for the hub thread: to report its loop as started (start_all) and to end after the
# stop (stop_all). Both waits run off the server's event loop (asyncio.to_thread).
MESSAGE_HUB_THREAD_TIMEOUT_SEC = 10

# Scheduler: each run of a job sees what its previous runs delivered, so a
# job like "a new psalm every morning" does not repeat itself.
SCHEDULER_HISTORY_RUNS = 10            # runs stored per job (the page shows them; the next run is told their times)
SCHEDULER_CHECK_INTERVAL_SECONDS = 60     # how often the scheduler looks for due jobs
SCHEDULER_WEBHOOK_TIMEOUT_SECONDS = 30   # a job's webhook POST gives up after this long
PLAN_PART_TIMEOUT_SECONDS = env_int("PLAN_PART_TIMEOUT_SECONDS", 1800)  # one plan part (run + reminder) fails after this long; a hanging part blocked the serial scheduler loop and so every job (30 min ≈ 3x the average part, run 155: 4 parts in 33:47 min)
READER_PROXY_HOST = "r.jina.ai"          # reading proxy: https://<host>/<address> is the page <address> (not part of its identity, lib/tools/url_utils.py)
SCHEDULER_JOBS_FOLDER = "jobs"         # workspace folder with one folder per job: its notes and the data it keeps (lib/job_notes.py)
# File endings of the data tables a job keeps in its folder: when one lies there, the run is told to compute what it needs from
# it with a script it keeps beside it (prompts/<lang>/scheduler/notes_data.txt); the notes prompts ask for CSV.
SCHEDULER_DATA_TABLE_SUFFIXES = (".csv", ".tsv")

# ============================================================
# AUTH CONFIGURATION
# ============================================================
# Server-side lifetime of the signed login cookie. The expiry timestamp is
# PART of the HMAC signature (lib/auth) — after expiry the cookie is invalid
# on the server, no matter what the browser has stored. The cookie's max-age
# (api/login.py) uses the same value so both layers agree.
AUTH_COOKIE_MAX_AGE_DAYS = int(os.environ.get("AUTH_COOKIE_MAX_AGE_DAYS", "30"))

# ============================================================
# DOCUMENT UPLOAD & RAG CONFIGURATION
# ============================================================
DOCUMENTS_DIR = DATA_DIR / "documents"
DOCUMENT_CHUNK_SIZE = 800           # Tokens per chunk. With bge-m3 (8192 token
                                     # context) this leaves ample headroom even
                                     # for token-dense German+Hebrew content.
                                     # Larger chunks = richer semantic embeddings.
DOCUMENT_CHUNK_OVERLAP = 80         # Overlap between chunks (tokens, ~10% of chunk)
DOCUMENT_EMBED_BATCH_SIZE = 64      # Chunks pro Embed-API-Call beim Indexieren.
                                     # Wenn die ganze Datei (z.B. 2686 Bibel-Chunks)
                                     # in einem einzigen Ollama-Call landet, dauert
                                     # der >90 s und blockiert den Event-Loop
                                     # (unter Reflex killte granian den Worker, kein WS-Heartbeat). Mit 64er-Batches
                                     # dauert jeder Call ~3-4 s und der asyncio-Loop
                                     # bleibt responsiv. 64 ist ein Kompromiss
                                     # zwischen API-Overhead (kleinere Batches → mehr
                                     # Calls) und Worker-Responsiveness.
MAX_IMAGES_PER_MESSAGE = 12        # = --limit-mm-per-prompt image in den vLLM-Profilen
                                     # (llama-swap-Config); mehr lehnt vLLM mit 400 ab.
# Schützt den Arbeitsspeicher, nicht das Modell: So viel darf beim Lesen auf einmal im RAM
# liegen (eine Datei, eine Zeile, eine Webseite). Was das Modell sieht, regelt tool_output_cap.
READ_MEMORY_GUARD_BYTES = env_int("READ_MEMORY_GUARD_BYTES", 25 * 1024 * 1024)
# Standardmenge einer Liste oder Suche. Nur der erste Schritt: Die Antwort nennt die Gesamtzahl,
# und das Modell kann mehr holen. Eine Obergrenze gibt es nicht.
LIST_DEFAULT = env_int("LIST_DEFAULT", 20)
# read_file: from this size on, the tool's description tells the model to read in line ranges (reading a larger
# text file whole costs 10k+ tokens a time, and often again).
READ_FILE_CHUNK_THRESHOLD_KB = env_int("READ_FILE_CHUNK_THRESHOLD_KB", 30)
READ_FILE_RENDER_DPI = 150           # read_file: PDF pages without a text layer
                                     # (scans) are rendered as images at this
                                     # resolution (A4 ≈ 1240×1754 px) for vision_analyze.
READ_FILE_RENDER_MAX_PAGES = 12      # read_file: at most this many pages rendered per
                                     # call (= MAX_IMAGES_PER_MESSAGE); the model asks
                                     # for further pages via 'pages'.
# ChromaDB vector store endpoint (workspace ChromaDB tools, documents, agent memory).
CHROMA_HOST = os.environ.get("CHROMA_HOST", "localhost")
CHROMA_PORT = int(os.environ.get("CHROMA_PORT", "8000"))
EMBEDDING_USE_GPU = True           # True = GPU (~900MB VRAM, ~10× faster — needed for large docs), False = CPU
# Die Dokumentensuche vergleicht jede Frage mit jedem Abschnitt, ohne Vorauswahl
# (lib/document_search_index.py). Vielfalt (MMR) ordnet nur die besten Treffer um, alle
# übrigen behalten ihren Platz: Keiner fällt weg, sie sind seitenweise erreichbar.
DOCUMENT_SEARCH_DIVERSITY_WINDOW = 100
# k der Reciprocal Rank Fusion: Punkte je Rangliste = 1 / (k + Platz). Der übliche Wert;
# je kleiner, desto stärker zählen die ersten Plätze.
DOCUMENT_SEARCH_RANK_CONSTANT = 60
# Eigene Bestände mit eigenen Werkzeugen (search_bible, search_judaica): Eine Suche ohne
# Ordnerangabe lässt sie aus, mit folder="bibel" oder folder="judaica" sind sie erreichbar.
DOCUMENT_SEARCH_SEPARATE_CORPORA = ("bibel", "judaica")
DOCUMENT_SEARCH_NEIGHBOR_WINDOW = 1 # ±N neighbor chunks returned per hit. Compensates for
                                     # mid-sentence chunk cuts: a hit at chunk K also returns
                                     # K-1 and K+1 so the model sees the full sentence/paragraph
                                     # context, not just a fragment. 0 = off, 1 = standard, 2 = wide.
# Relevance gating for the search_documents tool. The aifred_documents
# collection uses ChromaDB's default L2 distance. Measured on the indexed
# Bible corpus (bge-m3 embeddings): a verbatim-quote query bottoms out at
# ~0.67, a topical query sits at ~0.77-1.07, clearly off-topic text lands
# at ~1.34+. There is no sharp relevance cliff — these thresholds only
# separate on-topic from off-topic and gate the pagination hint; they do
# NOT pinpoint an exact passage.
DOCUMENT_SEARCH_DISTANCE_MAX = 1.20    # Hits beyond this are dropped as off-topic.
DOCUMENT_SEARCH_DISTANCE_STRONG = 0.85 # Below = "high" relevance. The next-page hint
                                        # is only emitted while a page is still mostly
                                        # high-relevance hits.
# The ChromaDB collections of the documents and of the agents' memories. Another instance on the same
# ChromaDB (the Vue branch's test instance) sets its own names in its environment, else it reads and
# writes the production's documents and memories.
DOCUMENT_COLLECTION = os.environ.get("AIFRED_DOCUMENT_COLLECTION", "aifred_documents")
AGENT_MEMORY_COLLECTION_PREFIX = os.environ.get("AIFRED_AGENT_MEMORY_PREFIX", "agent_memory_")  # + agent id

# Tool-output budget — caps how many tokens a single tool result may occupy
# in the LLM conversation. A tool result that exceeds the budget is
# truncated (JSON-aware where possible) so the model still has room for
# its own answer. Computed dynamically from the active model's context
# window, not hard-coded — small models stay safe, large models stay free.
TOOL_OUTPUT_TOTAL_INPUT_RATIO = 0.75   # max share of context for combined input
                                        # (system + history + memory + tool result)
                                        # the remaining 25% is reserved for the answer
TOOL_OUTPUT_MIN_TOKENS = 2000          # floor — even on tight contexts the tool
                                        # may still emit at least this much, otherwise
                                        # results would be useless
DOCUMENT_ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".csv", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"}
# Extensions the workspace write_file tool may create/overwrite — text-based
# formats only (write_text would corrupt binary formats)
WORKSPACE_WRITE_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm"}
# Files the viewer shows as their raw text where the search index has no parser for them (an index parser comes first).
# Every HTML page AIfred shows (the viewer, the chat's embedded pages, any link to /_upload/…html) runs its scripts in a
# sandbox without an origin: it cannot reach AIfred's API with the login cookie. The one definition of that header.
PAGE_SANDBOX = "sandbox allow-scripts"
TEXT_PREVIEW_EXTENSIONS = WORKSPACE_WRITE_EXTENSIONS | {
    ".py", ".log", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".sh", ".js", ".ts", ".css", ".tsv", ".sql", ".rst", ".vue",
}

# ============================================================
# SECURITY CONFIGURATION
# ============================================================
SECURITY_AUDIT_DB = DATA_DIR / "security" / "audit.db"
# Papierkorb der Chats (lib/session_trash): ein gelöschter Chat liegt so lange darin, bevor die nächtliche Aufräumung ihn
# endgültig entfernt; vorher lässt er sich zurückholen oder von Hand leeren.
SESSION_TRASH_RETENTION_DAYS = 7
SECURITY_AUDIT_RETENTION_DAYS = 7       # tool_audit-Zeilen aelter als N Tage taeglich pruegen (sonst append-only unbegrenzt)
# Max tool calls per single LLM request (counter lives on the per-request
# ToolKit — every new user request starts at 0 again). Havarie-Deckel, kein
# Arbeits-Budget: ehrliche Selbsttest-Zyklen (Codine: schreiben → rendern →
# Screenshot → nachbessern) erreichten die alten 10 in Minuten und wurden
# beim finalen Verifikations-Render geblockt (2026-08-04). Echte Schleifen
# fängt SECURITY_MAX_IDENTICAL_TOOL_CALLS; dieser Deckel stoppt nur noch
# degenerierte Varianten-Ketten kleiner Modelle. 0 = deaktiviert.
# 2026-08-13: 50 → 100 — eine legitime Datei-Pipeline (Transkript in
# ~40 Chunks übersetzen + Datei-Ops) lief bei 50 gegen den Deckel.
SECURITY_MAX_TOOL_CHAIN_DEPTH = env_int("SECURITY_MAX_TOOL_CHAIN_DEPTH", 100)

# Maximum tool call rounds per LLM response — der harte Not-Aus der
# Loop-SCHLEIFE (nach Limit: Finalantwort ohne Tools erzwungen), während
# SECURITY_MAX_TOOL_CHAIN_DEPTH einzelne CALLS budgetiert (Modell bekommt
# Fehler-Results und kann reagieren). Beide teilen denselben Geist, daher
# SSOT: Rounds wird vom Call-Budget ABGELEITET statt separat gepflegt —
# zwei getrennte Zehner erzeugten 2026-08-04 den Bug, dass das Runden-
# Finale tools-lose Aufrufe erzwang, in denen DeepSeek seine Calls als
# rohen DSML-Text in die Bubble schrieb. Invariante Rounds >= Calls ist
# damit strukturell gesichert (eine Runde kann mehrere Calls enthalten,
# d.h. das Call-Budget erschöpft nie NACH den Runden). Fallback 100:
# Call-Budget 0 = "deaktiviert" darf den Not-Aus nicht mitdeaktivieren.
MAX_TOOL_ROUNDS = SECURITY_MAX_TOOL_CHAIN_DEPTH or 100

# Loop breaker für identische Tool-Calls (0 = aus). Schreib-Tools: derselbe Call
# mit denselben Argumenten wird nach so vielen Wiederholungen vor der Ausführung
# verweigert. Lese-Tools (Tier 0 oder read_only): verweigert wird erst, wenn derselbe Call so oft
# in Folge dasselbe Ergebnis lieferte — ein Wiederholen nach einer Änderung
# dazwischen (Schreibvorgang, Sub-Agent) geht durch.
SECURITY_MAX_IDENTICAL_TOOL_CALLS = env_int("SECURITY_MAX_IDENTICAL_TOOL_CALLS", 2)
SECURITY_RATE_LIMIT_WINDOW_SEC = env_int("SECURITY_RATE_LIMIT_WINDOW_SEC", 60)  # Rate limit window in seconds
# Tool calls a channel may make per window (0 = unlimited); each value can be set in .env as
# SECURITY_RATE_LIMIT_<CHANNEL> (e.g. SECURITY_RATE_LIMIT_CRON=40).
SECURITY_RATE_LIMITS: dict[str, int] = {
    source: env_int(f"SECURITY_RATE_LIMIT_{source.upper()}", default)
    for source, default in (
        ("browser", 0),
        ("email", 5),
        ("discord", 10),
        ("telegram", 10),
        ("ai_connect", 10),
        ("cron", 20),
        ("webhook", 3),
    )
}
# A channel that broke its limit this many times within the window is blocked for the cooldown.
SECURITY_RATE_BREAKER_THRESHOLD = env_int("SECURITY_RATE_BREAKER_THRESHOLD", 3)
SECURITY_RATE_BREAKER_COOLDOWN_SEC = env_int("SECURITY_RATE_BREAKER_COOLDOWN_SEC", 300)

# ============================================================
# HTML PREVIEW CONFIGURATION
# ============================================================
HTML_PREVIEW_MAX_FILES = env_int("HTML_PREVIEW_MAX_FILES", 200)  # LRU cache limit for data/html_preview/
# A collapsible in an answer (thinking, sources) is a box of its own with this height at most and a scrollbar of its
# own, as on the Reflex page; a sandbox page has its own limit. Reach the interface through /api/app/theme.css.
UI_THINKING_MAX_HEIGHT_DESKTOP = "450px"   # ~15-20 lines of text
UI_THINKING_MAX_HEIGHT_MOBILE = "40vh"     # narrow screens (max-width 760px)
UI_SANDBOX_MAX_HEIGHT = "60vh"             # details[data-sandbox]
# A pinned question shows this many lines, a link below it unfolds the rest (so a long question does not cover the chat).
UI_PINNED_QUESTION_LINES = 2
# A request in the history (the user's, a job's, a peer's) shows this many lines on the screen, "more" the rest.
UI_REQUEST_PREVIEW_LINES = 5
# The chat history's box; on a phone lower, so the input and the agents' row below it are in view when the page opens
# (dvh: the screen without the browser's bars; the rows below those, mode and Vigilantia, may lie below the edge).
UI_CHAT_HEIGHT_DESKTOP = "70vh"
UI_CHAT_HEIGHT_MOBILE = "59dvh"            # narrow screens (max-width 760px)
# The page's width, and the saved chats as a column at the left of the chat from this window width on (a switch of
# the device turns it into the accordion above the chat again); with the column the page may be wider, so the chat
# keeps its width.
UI_PAGE_MAX_WIDTH = "1200px"
UI_PAGE_MAX_WIDTH_WITH_SESSIONS = "1500px"
UI_SESSIONS_COLUMN_WIDTH = "280px"
UI_SESSIONS_COLUMN_MIN_WINDOW_PX = 1200
# The interface's text in two steps (theme.css: --text-base, --text-small): what one reads or writes in the base size,
# what accompanies it (time, metrics, status, hints) in the small one; headings larger, thinking 0.9 of the base.
UI_FONT_SIZE = "15px"
UI_FONT_SIZE_SMALL = "0.85rem"
SANDBOX_OUTPUT_DIR = DATA_DIR / "sandbox_output"
# Max size of a file a channel *_send tool may attach. Guards against a
# huge sandbox/upload file stalling the send or hitting provider limits
# (Telegram bot API: 50 MB, most SMTP: ~25 MB). env-overridable.
OUTBOUND_ATTACHMENT_MAX_BYTES = int(os.environ.get("OUTBOUND_ATTACHMENT_MAX_BYTES", str(20 * 1024 * 1024)))
# Vor einer Ansage/einem Alarm hält der Server einen laufenden Strom per _pause am Puck an
# und wartet so lange auf dessen Bestätigung; danach wird die Ansage verworfen (laut geloggt).
FREEECHO2_PAUSE_ACK_TIMEOUT_SEC = float(os.environ.get("FREEECHO2_PAUSE_ACK_TIMEOUT_SEC", "3"))
# Durchsage zwischen Pucks (Wake-Agent "intercom"): so lange nach einer Durchsage gilt „Antwort“ als Antwort an den
# Absender (Minuten), und so ähnlich muss ein gesprochener Raumname dem Raum mindestens klingen (0 bis 1).
# Plugin-Einstellungen des FreeEcho.2-Kanals; leer = diese Werte.
FREEECHO2_INTERCOM_REPLY_MINUTES = 10.0
FREEECHO2_INTERCOM_ROOM_SIMILARITY = 0.75
# Wie eine Durchsage im Zielraum läuft (Plugin-Einstellung FREEECHO2_INTERCOM_PLAYBACK): "recording" = die
# zugeschnittene Aufnahme des Sprechers, "voice" = der erkannte Text mit der Stimme „Ansagen“. Leer = Standard.
FREEECHO2_INTERCOM_PLAYBACK_MODES = ("recording", "voice")
FREEECHO2_INTERCOM_PLAYBACK_DEFAULT = "recording"
# Zuschnitt der Aufnahme einer Durchsage auf die Sprache (Sekunden vor dem ersten und nach dem letzten erkannten
# Wort): Das Ende der Spracherkennung ist bei Parakeet der Beginn des letzten Wortstücks, also zu früh, deshalb
# der größere Nachlauf; der Vorlauf ist klein, damit das eigene „Ping“ des Pucks davor wegfällt.
FREEECHO2_INTERCOM_SPEECH_LEAD_S = 0.1
FREEECHO2_INTERCOM_SPEECH_TRAIL_S = 0.4
# Tote Pucks: Der Puck pingt den Server in jedem Zustand alle 10 s und trennt selbst nach drei unbeantworteten.
# Kommt 30 s lang gar kein Frame, sind drei Pings ausgeblieben: die Verbindung ist tot (Strom weg, Socket halb offen)
# und der Raum wird abgemeldet.
FREEECHO2_SILENT_DISCONNECT_S = 30.0
# Erreichbarkeitsprobe vor einer Durchsage: so lange wartet der Server auf das PONG des Pucks (er antwortet in seiner
# Hauptschleife sofort).
FREEECHO2_PROBE_TIMEOUT_S = 2.0
# POST /api/audio/announce mit mehreren Absätzen (texts): Standardpause dazwischen in ms.
ANNOUNCE_PAUSE_MS = int(os.environ.get("ANNOUNCE_PAUSE_MS", "1000"))

# ============================================================
# XML TAG FORMATTING CONFIGURATION
# ============================================================
# Collapsible formatting for XML tags in AI responses
# Config dictionary defines icon, label and CSS class per tag
# ALL XML tags are recognized - this list is only for nice icons!
# Unknown tags automatically get "📄 Tagname" as fallback
def get_xml_tag_config(lang: str = "de") -> dict:
    """
    Get XML tag config with i18n labels.

    Args:
        lang: Language code ("de" or "en")

    Returns:
        Config dict with icon, label and CSS class per tag
    """
    # Import here to avoid circular imports
    from .i18n import t

    return {
        "think": {"icon": "💭", "label": t("collapsible_thinking", lang=lang), "class": "thinking-compact"},
        "analysis": {"icon": "🧠", "label": t("collapsible_thinking", lang=lang), "class": "thinking-compact"},  # GPT-OSS Harmony
        "data": {"icon": "📊", "label": t("collapsible_data", lang=lang), "class": "thinking-compact"},
        "python": {"icon": "🐍", "label": t("collapsible_python", lang=lang), "class": "thinking-compact"},
        "code": {"icon": "💻", "label": t("collapsible_code", lang=lang), "class": "thinking-compact"},
        "sql": {"icon": "🗃️", "label": t("collapsible_sql", lang=lang), "class": "thinking-compact"},
        "json": {"icon": "📋", "label": t("collapsible_json", lang=lang), "class": "thinking-compact"},
        "vlm_output": {"icon": "👁️", "label": t("collapsible_vlm", lang=lang), "class": "thinking-compact"},
        "image_descriptions": {"icon": "📷", "label": t("collapsible_image_descriptions", lang=lang), "class": "thinking-compact"},
    }



# ============================================================
# VISION/OCR CONFIGURATION
# ============================================================
# Maximum image dimension (longest edge) for Vision-LLM processing
# Images larger than this will be resized (preserving aspect ratio)
# Trade-offs:
# - 2048px: Fast inference (8-15s), low VRAM (~512MB), good for most documents
# - 3072px: Medium inference (15-25s), medium VRAM (~1-1.5GB), high detail
# - 4096px: Slow inference (25-40s), high VRAM (~2-3GB), excellent detail
VISION_MAX_IMAGE_DIMENSION = 3840  # 4K UHD - beste OCR-Qualität bei akzeptabler Inferenzzeit

# REMOVED: VISION_CONTEXT_LIMIT (v2.5.3)
# Vision context is now dynamically calculated using the same VRAM-based logic
# as the Main-LLM (via calculate_vram_based_context()). The model's intrinsic
# context limit serves as the upper bound instead of a hardcoded value.
# This allows Vision-LLMs with larger context (e.g., 131K for gemma3) to use
# more context when VRAM allows it.

# Sandbox output in the chat: height of the embedded page (formatting.build_sandbox_iframe)
SANDBOX_IFRAME_HEIGHT = "57vh"

# ============================================================
# CONFIG VALIDATION (Safety Checks)
# ============================================================
# No validation needed - token-based compression handles all edge cases
